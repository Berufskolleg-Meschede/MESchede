"""Veröffentlicht den SPS-Produktbestand einmalig als Snapshot an das ERP (RabbitMQ)."""

import asyncio
import logging
import os
from collections.abc import Callable
from uuid import uuid4

from opcua import ua
from pika.exceptions import AMQPError

from app.clients.rabbitmq.base import RabbitMQClient
from app.domain.lager_snapshot import LagerSnapshot

logger = logging.getLogger(__name__)

# Feste Zuordnung aus dem SPS-Vertrag (docs/opc-ua-integration.md): Lagerfeld -> Produkt-ID.
PRODUCT_FIELDS = (
    (1, "salz_rot"),
    (2, "salz_silber"),
    (3, "salz_schwarz"),
    (4, "pfeffer_rot"),
    (5, "pfeffer_silber"),
    (6, "pfeffer_schwarz"),
)

# Fehler, nach denen eine erneute Veröffentlichung sinnvoll ist (SPS nicht lesbar, Broker nicht erreichbar).
PUBLISH_ERRORS = (OSError, TimeoutError, KeyError, ValueError, ua.UaError, AMQPError, RuntimeError)

MAX_ATTEMPTS = 10
RETRY_DELAY_S = 15.0


def snapshot_enabled() -> bool:
    """Kennzeichnet, ob ein RabbitMQ-Broker konfiguriert ist."""
    return bool(os.getenv("RABBITMQ_URL"))


def publish_storage_snapshot(
    snapshot: LagerSnapshot,
    client_factory: Callable[[], RabbitMQClient] = RabbitMQClient,
) -> int:
    """Veröffentlicht je Produkt eine Snapshot-Nachricht über eine Verbindung und gibt deren Anzahl zurück.

    Alle Nachrichten tragen den Lesezeitpunkt der SPS. Fehler (z. B. fehlende Broker-Bestätigung)
    werden weitergereicht; der Aufrufer liest dann neu und versucht es erneut.
    """
    publication_id = uuid4().hex
    with client_factory() as client:
        for product_id, field in PRODUCT_FIELDS:
            client.publish_storage_snapshot(
                product_id,
                getattr(snapshot.produkte, field),
                message_id=f"snapshot-{publication_id}-{product_id}",
                occurred_at=snapshot.observed_at,
            )
    return len(PRODUCT_FIELDS)


async def read_and_publish(gateway) -> LagerSnapshot:
    """Liest den SPS-Bestand und veröffentlicht ihn, ohne den Event-Loop zu blockieren.

    Wie ``GET /plc-storage/`` wird die Verbindung nach einem Lesefehler getrennt, damit der nächste
    Versuch sauber neu aufbaut.
    """
    try:
        snapshot = await gateway.read()
    except (OSError, TimeoutError, KeyError, ValueError, ua.UaError):
        try:
            await gateway.reconnect()
        except (OSError, ua.UaError):
            logger.warning("Die PLC-Verbindung konnte nicht sauber getrennt werden.")
        raise
    await asyncio.to_thread(publish_storage_snapshot, snapshot)
    return snapshot


class StorageSnapshotTrigger:
    """Startet die Veröffentlichung im Hintergrund, höchstens einmal gleichzeitig und mit Wiederholungen."""

    def __init__(self, gateway, max_attempts: int = MAX_ATTEMPTS, retry_delay_s: float = RETRY_DELAY_S) -> None:
        self.gateway = gateway
        self.max_attempts = max_attempts
        self.retry_delay_s = retry_delay_s
        self.task: asyncio.Task | None = None

    def __call__(self) -> None:
        """Rückruf des Workers, sobald die SPS lesbar ist; läuft bereits ein Task, passiert nichts."""
        if self.task is not None and not self.task.done():
            return
        self.task = asyncio.create_task(self._publish_with_retries(), name="mes-storage-snapshot")

    async def _publish_with_retries(self) -> None:
        """Liest und veröffentlicht, bis es klappt oder die Obergrenze erreicht ist."""
        for attempt in range(1, self.max_attempts + 1):
            try:
                snapshot = await read_and_publish(self.gateway)
            except PUBLISH_ERRORS as error:
                logger.warning("Lager-Snapshot nicht veröffentlicht (Versuch %s/%s): %s", attempt, self.max_attempts, error)
                if attempt < self.max_attempts:
                    await asyncio.sleep(self.retry_delay_s)
                continue
            logger.info("Lager-Snapshot veröffentlicht (Stand %s).", snapshot.observed_at.isoformat())
            return
        logger.error("Lager-Snapshot nach %s Versuchen aufgegeben; er wird bei der nächsten Auslösung erneut gesendet.", self.max_attempts)

    async def stop(self) -> None:
        """Beendet einen laufenden Task beim Herunterfahren."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
