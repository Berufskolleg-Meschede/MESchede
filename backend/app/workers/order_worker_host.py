"""Lebenszyklus des einzigen gemeinsamen Produktions-/Lieferworkers."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace

from opcua import ua
from sqlalchemy.exc import SQLAlchemyError
from app.clients.plc_order_gateway import PlcGateway
from app.domain.order_run import OrderConflict, OrderType
from app.repositories.order_repository import OrderRepository
from app.repositories.worker_leadership import WorkerLeadership
from app.services.order_dispatch_service import OrderDispatchService
from app.services.order_input_service import OrderInputService
from app.services.order_recovery_service import OrderRecoveryService
from app.services.storage_outbox import publish_pending_storage_events
from app.settings import OrderSettings


logger = logging.getLogger(__name__)


class OrderWorkerHost:
    """Besitzt Hintergrundtask, Verbindungen und Diagnose; Fachregeln bleiben in Services."""

    def __init__(self, repository: OrderRepository, gateway: PlcGateway, settings: OrderSettings,
                 leadership=None, catalog_gateway: PlcGateway | None = None) -> None:
        """Setzt austauschbare Services zusammen, ohne beim Konstruktorstart die PLC zu kontaktieren."""
        self.repository = repository
        self.gateway = gateway
        self.settings = settings
        self.leadership = leadership or WorkerLeadership(repository.engine)
        self.dispatch = OrderDispatchService(repository, gateway, settings, self.leadership)
        self.recovery = OrderRecoveryService(repository)
        self.catalog_gateway = catalog_gateway or gateway
        self.input_service = OrderInputService(repository, self.catalog_gateway, settings)
        self.catalog_task: asyncio.Task | None = None
        self.task: asyncio.Task | None = None
        self.phase = "stopped"
        self.last_error: str | None = None
        self.recovering = True
        self._next_storage_outbox_attempt = 0.0
        # Optionaler Rückruf, sobald die PLC (wieder) lesbar ist; z. B. für den Lager-Snapshot.
        self.on_plc_online: Callable[[], None] | None = None
        self._plc_online = False
        # Optional: erkennt PLC-Lageränderungen; läuft nur mit Leadership, damit genau eine
        # Instanz Änderungen meldet.
        self.storage_watcher = None

    @property
    def running(self) -> bool:
        """Kennzeichnet echte Task-Liveness statt nur einer gespeicherten Online-Annahme."""
        return self.task is not None and not self.task.done()

    async def start(self) -> None:
        """Initialisiert nach Migration die Persistenz und startet genau einen Task."""
        if self.running:
            return
        await asyncio.to_thread(self.repository.initialize)
        self.phase = "starting"
        self.task = asyncio.create_task(self._run(), name="mes-order-worker")
        self.task.add_done_callback(self._finished)
        self.catalog_task = asyncio.create_task(self._synchronize_catalog(), name="mes-product-catalog")

    async def _synchronize_catalog(self) -> None:
        """Aktualisiert den DB-Katalog unabhängig von der Startvergabe und erhält Fehlerstände."""
        try:
            while True:
                for kind in OrderType:
                    try:
                        await self.input_service.synchronize(kind)
                    except (OSError, TimeoutError, KeyError, ValueError, ua.UaError, SQLAlchemyError) as error:
                        logger.warning("Produktkatalog-Abgleich fehlgeschlagen: %s", error)
                await asyncio.sleep(self.settings.catalog_refresh_interval_s)
        finally:
            if self.catalog_gateway is not self.gateway:
                await self.catalog_gateway.close()

    def _finished(self, task: asyncio.Task) -> None:
        """Macht einen unbehandelten Taskausstieg sofort sichtbar."""
        if task.cancelled():
            self.phase = "stopped"
            return
        error = task.exception()
        if error is not None:
            self.phase = "failed"
            self.last_error = str(error)
            logger.error("Der Auftragsworker wurde unerwartet beendet.", exc_info=(type(error), error, error.__traceback__))

    def update_poll_interval(self, interval_s: float) -> None:
        """Übernimmt ein bestätigtes Anlagenintervall in Polling und Dispatch."""
        self.settings = replace(
            self.settings,
            poll_interval_s=interval_s,
            stale_after_s=max(self.settings.stale_after_s, interval_s * 2),
        )
        self.dispatch.settings = self.settings
        self.input_service.settings = self.settings

    async def _run(self) -> None:
        """Beobachtet beide Slots, bevor der gemeinsame Dispatch weitergeführt wird."""
        try:
            while True:
                self.phase = "waiting_for_leadership"
                if not await self.leadership.acquire():
                    await asyncio.sleep(self.settings.poll_interval_s)
                    continue
                await self.leadership.assert_owned()
                if self.storage_watcher is not None:
                    await self.storage_watcher.tick()
                now = asyncio.get_running_loop().time()
                if now >= self._next_storage_outbox_attempt:
                    try:
                        await asyncio.to_thread(publish_pending_storage_events, self.repository.engine)
                        self._next_storage_outbox_attempt = now
                    except Exception as error:
                        self._next_storage_outbox_attempt = now + 5.0
                        logger.warning("RabbitMQ-Ausgangsereignisse bleiben zur erneuten Zustellung offen: %s", error)
                self.phase = "observing_plc"
                try:
                    observations = await self._observe()
                    self._notify_plc_state(len(observations) == len(OrderType))
                    if self.recovering:
                        await self._recover(observations)
                        self.recovering = False
                    self.phase = "dispatching"
                    await self.dispatch.tick(observations)
                except (OrderConflict, ValueError, OSError, ua.UaError) as error:
                    await self._fail_active(error)
                except SQLAlchemyError as error:
                    self.last_error = str(error)
                    logger.warning("Datenbank vorübergehend nicht verfügbar; der Worker versucht es erneut.", exc_info=error)
                self.phase = "waiting_for_poll"
                await asyncio.sleep(self.settings.poll_interval_s)
        finally:
            try:
                await self.gateway.close()
            finally:
                await self.leadership.close()

    def _notify_plc_state(self, online: bool) -> None:
        """Meldet den Übergang auf lesbar (auch der erste Erfolg nach dem Start) genau einmal."""
        if online and not self._plc_online and self.on_plc_online is not None:
            try:
                self.on_plc_online()
            except Exception:
                logger.exception("Der Rückruf bei lesbarer PLC ist fehlgeschlagen.")
        self._plc_online = online

    async def _observe(self) -> dict:
        """Aktualisiert Quellen unabhängig und erhält deren letzten Erfolgszeitpunkt bei Fehlern."""
        observations = {}
        for kind in OrderType:
            try:
                observation = await self.gateway.read(kind)
                await asyncio.to_thread(self.repository.source_success, kind, observation.observed_at)
                observations[kind] = observation
            except (OSError, TimeoutError, KeyError, ValueError, ua.UaError) as error:
                self.last_error = str(error)
                await asyncio.to_thread(self.repository.source_failure, kind, str(error))
        if len(observations) != len(OrderType):
            await asyncio.to_thread(self.repository.block, "Die PLC-Verbindung ist nicht für beide Slots verfügbar.")
            reconnect = getattr(self.gateway, "reconnect", None)
            if reconnect is not None:
                try:
                    await reconnect()
                except (OSError, ua.UaError):
                    logger.warning("Die PLC-Verbindung konnte nicht sauber getrennt werden.")
        else:
            await asyncio.to_thread(self.repository.block, None)
        return observations

    async def _recover(self, observations: dict) -> None:
        """Gleicht die persistierte Reservierung vor einer weiteren Übergabe ab."""
        active, _ = await asyncio.to_thread(self.repository.active_order)
        if active is not None:
            await asyncio.to_thread(self.recovery.reconcile, active, observations)

    async def _fail_active(self, error: Exception) -> None:
        """Sichert Ausführungsunsicherheit, statt einen Fehlerauftrag aus der Queue zu verlieren."""
        self.last_error = str(error)
        _, state = await asyncio.to_thread(self.repository.active_order)
        if state.active_run_id:
            await asyncio.to_thread(self.repository.require_review, state.active_run_id, str(error))
        else:
            await asyncio.to_thread(self.repository.block, str(error))
        logger.warning("Die Auftragsverarbeitung benötigt einen Abgleich: %s", error)

    async def stop(self) -> None:
        """Stoppt die Auswahl; ein laufender I/O-Aufruf wird vom Gateway vor Lockfreigabe beendet."""
        tasks = [task for task in (self.task, self.catalog_task) if task is not None]
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                logger.error("Hintergrundtask beim Beenden fehlgeschlagen.",
                             exc_info=(type(result), result, result.__traceback__))
        self.phase = "stopped"

    def diagnostics(self, kind: OrderType) -> dict:
        """Liefert Workerinformationen ohne Verbindung oder Schreiben zur PLC."""
        stored = self.repository.diagnostics(kind)
        return {
            "worker_running": self.running, "worker_phase": self.phase,
            **stored,
            "last_error": self.last_error,
        }
