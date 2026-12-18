"""Erkennt Bestandsänderungen der PLC-Lager und merkt sie für RabbitMQ vor.

Jede Änderung eines Lagerplatzes wird in derselben Transaktion als Outbox-Ereignis gespeichert,
in der auch der neue Vergleichsstand gesichert wird. So geht keine Änderung verloren und keine
wird doppelt gemeldet, auch nicht nach einem Neustart.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.domain.lager_snapshot import LagerSnapshot
from app.models.storage_outbox_event import PlcStorageState, StorageOutboxEvent

logger = logging.getLogger(__name__)

_MAX_DATABASE_INTEGER = 2_147_483_647

#: Feste Schlüssel der Lagerplätze, wie sie in den RabbitMQ-Nachrichten erscheinen.
STORAGE_ITEMS = (
    "gehaeuse.rot",
    "gehaeuse.silber",
    "gehaeuse.schwarz",
    "deckel.blau",
    "deckel.gruen",
    "produkt.salz_rot",
    "produkt.salz_silber",
    "produkt.salz_schwarz",
    "produkt.pfeffer_rot",
    "produkt.pfeffer_silber",
    "produkt.pfeffer_schwarz",
)

_status_lock = threading.Lock()
_status: dict = {"last_observed_at": None, "last_change_at": None, "last_error": None}


def get_plc_storage_watch_status() -> dict:
    with _status_lock:
        return dict(_status)


def _set_status(**values: object) -> None:
    with _status_lock:
        _status.update(values)


def _reset_status_for_tests() -> None:
    _set_status(last_observed_at=None, last_change_at=None, last_error=None)


def snapshot_quantities(snapshot: LagerSnapshot) -> dict[str, int]:
    """Bildet den PLC-Snapshot auf die festen Lagerplatzschlüssel ab (ohne Summenfelder)."""
    produkte = snapshot.produkte
    return {
        "gehaeuse.rot": snapshot.gehaeuse.rot,
        "gehaeuse.silber": snapshot.gehaeuse.silber,
        "gehaeuse.schwarz": snapshot.gehaeuse.schwarz,
        "deckel.blau": snapshot.deckel_blau,
        "deckel.gruen": snapshot.deckel_gruen,
        "produkt.salz_rot": produkte.salz_rot,
        "produkt.salz_silber": produkte.salz_silber,
        "produkt.salz_schwarz": produkte.salz_schwarz,
        "produkt.pfeffer_rot": produkte.pfeffer_rot,
        "produkt.pfeffer_silber": produkte.pfeffer_silber,
        "produkt.pfeffer_schwarz": produkte.pfeffer_schwarz,
    }


def _valid_quantity(value) -> bool:
    return type(value) is int and 0 <= value <= _MAX_DATABASE_INTEGER


def record_plc_storage_snapshot(engine: Engine, snapshot: LagerSnapshot) -> int:
    """Vergleicht mit dem zuletzt gemeldeten Stand und merkt Änderungen vor.

    Ein Lagerplatz ohne bisherigen Stand erzeugt ein ``snapshot``-Ereignis mit dem absoluten
    Bestand, jede spätere Änderung ein ``delta``-Ereignis. Gibt die Anzahl neuer Ereignisse zurück.
    """
    observed_at = snapshot.observed_at
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    quantities = snapshot_quantities(snapshot)
    invalid = sorted(item for item, value in quantities.items() if not _valid_quantity(value))
    if invalid:
        logger.warning("Ungültige PLC-Lagerwerte werden übersprungen: %s", ", ".join(invalid))

    created = 0
    with Session(engine) as session:
        states = {
            state.item: state
            for state in session.exec(select(PlcStorageState).with_for_update()).all()
        }
        for item in STORAGE_ITEMS:
            quantity = quantities[item]
            if not _valid_quantity(quantity):
                continue
            state = states.get(item)
            if state is None:
                session.add(PlcStorageState(item=item, quantity=quantity, observed_at=observed_at))
                session.add(StorageOutboxEvent(
                    event_id=f"plc-storage:{uuid4()}", event_type="snapshot", item=item,
                    quantity=quantity, created_at=observed_at,
                ))
                created += 1
            elif state.quantity != quantity:
                session.add(StorageOutboxEvent(
                    event_id=f"plc-storage:{uuid4()}", event_type="delta", item=item,
                    quantity_delta=quantity - state.quantity, quantity=quantity, created_at=observed_at,
                ))
                state.quantity = quantity
                state.observed_at = observed_at
                session.add(state)
                created += 1
        session.commit()

    now = datetime.now(timezone.utc).isoformat()
    _set_status(last_observed_at=now, last_error=None)
    if created:
        _set_status(last_change_at=now)
    return created


class PlcStorageWatcher:
    """Liest die PLC-Lager in festem Abstand; wird nur vom Worker mit Leadership aufgerufen."""

    def __init__(self, engine: Engine, gateway, interval_s: float = 2.0, clock=time.monotonic) -> None:
        self.engine = engine
        self.gateway = gateway
        self.interval_s = interval_s
        self.clock = clock
        self._next_attempt = 0.0

    async def tick(self) -> int:
        """Liest und vergleicht, sobald das Intervall abgelaufen ist; Fehler bleiben folgenlos."""
        now = self.clock()
        if now < self._next_attempt:
            return 0
        self._next_attempt = now + self.interval_s
        try:
            snapshot = await self.gateway.read()
            return await asyncio.to_thread(record_plc_storage_snapshot, self.engine, snapshot)
        except Exception as error:
            _set_status(last_error=f"{type(error).__name__}: {error}"[:300])
            logger.warning("PLC-Lagerstand konnte nicht abgeglichen werden: %s", error)
            try:
                await self.gateway.reconnect()
            except Exception:
                logger.debug("PLC-Lagerverbindung konnte nicht zurückgesetzt werden.", exc_info=True)
            return 0
