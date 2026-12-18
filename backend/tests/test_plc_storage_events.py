"""Nachweise: jede PLC-Lageränderung wird genau einmal für RabbitMQ vorgemerkt und zugestellt."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pika
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, select

from app.clients.rabbitmq.base import RabbitMQClient
from app.domain.lager_snapshot import GehaeuseBestand, LagerSnapshot, ProduktBestand
from app.models.storage_outbox_event import PlcStorageState, StorageOutboxEvent
from app.services import plc_storage_events
from app.services.plc_storage_events import (
    STORAGE_ITEMS,
    PlcStorageWatcher,
    get_plc_storage_watch_status,
    record_plc_storage_snapshot,
)
from app.services.storage_outbox import publish_pending_storage_events

T0 = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)


def lager(at=T0, gehaeuse=(5, 4, 3), deckel=(10, 9), produkte=(1, 2, 3, 4, 5, 6)) -> LagerSnapshot:
    rot, silber, schwarz = gehaeuse
    return LagerSnapshot(
        gehaeuse=GehaeuseBestand(gesamt=rot + silber + schwarz, rot=rot, silber=silber, schwarz=schwarz),
        deckel_blau=deckel[0],
        deckel_gruen=deckel[1],
        produkte=ProduktBestand(sum(produkte), *produkte),
        observed_at=at,
    )


@pytest.fixture(autouse=True)
def _reset_status():
    plc_storage_events._reset_status_for_tests()


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine, tables=[StorageOutboxEvent.__table__, PlcStorageState.__table__])
    yield engine
    engine.dispose()


def events(engine):
    with Session(engine) as session:
        return session.exec(select(StorageOutboxEvent).order_by(StorageOutboxEvent.item)).all()


def states(engine):
    with Session(engine) as session:
        return {s.item: s.quantity for s in session.exec(select(PlcStorageState)).all()}


# --------------------------------------------------------------------------- Erkennung


def test_first_observation_reports_absolute_stock_of_every_item(engine):
    assert record_plc_storage_snapshot(engine, lager()) == len(STORAGE_ITEMS) == 11

    by_item = {e.item: e for e in events(engine)}
    assert set(by_item) == set(STORAGE_ITEMS)
    assert all(e.event_type == "snapshot" and e.quantity_delta is None for e in by_item.values())
    assert by_item["gehaeuse.rot"].quantity == 5
    assert by_item["deckel.gruen"].quantity == 9
    assert by_item["produkt.pfeffer_schwarz"].quantity == 6
    assert states(engine)["produkt.salz_rot"] == 1


def test_unchanged_stock_reports_nothing(engine):
    record_plc_storage_snapshot(engine, lager())
    assert record_plc_storage_snapshot(engine, lager(at=T0 + timedelta(seconds=2))) == 0
    assert len(events(engine)) == 11


def test_every_change_in_all_three_storages_is_reported_as_delta(engine):
    record_plc_storage_snapshot(engine, lager())
    # Gehäuse rot entnommen (-1), Deckel blau verbraucht (-1), Salzstreuer rot eingelagert (+1),
    # Pfefferstreuer schwarz nachgefüllt (+3).
    later = lager(at=T0 + timedelta(seconds=2), gehaeuse=(4, 4, 3), deckel=(9, 9), produkte=(2, 2, 3, 4, 5, 9))

    assert record_plc_storage_snapshot(engine, later) == 4

    deltas = {e.item: (e.quantity_delta, e.quantity) for e in events(engine) if e.event_type == "delta"}
    assert deltas == {
        "gehaeuse.rot": (-1, 4),
        "deckel.blau": (-1, 9),
        "produkt.salz_rot": (1, 2),
        "produkt.pfeffer_schwarz": (3, 9),
    }
    assert states(engine)["produkt.pfeffer_schwarz"] == 9


def test_sum_of_deltas_always_matches_plc_stock(engine):
    sequence = [lager(at=T0 + timedelta(seconds=i), produkte=(i % 4, 2, 3, 4, 5, 6)) for i in range(10)]
    for snapshot in sequence:
        record_plc_storage_snapshot(engine, snapshot)

    total = 0
    for event in events(engine):
        if event.item == "produkt.salz_rot":
            total = event.quantity if event.event_type == "snapshot" else total + event.quantity_delta
    assert total == sequence[-1].produkte.salz_rot


def test_invalid_plc_values_are_skipped_without_losing_valid_ones(engine):
    record_plc_storage_snapshot(engine, lager())
    broken = lager(at=T0 + timedelta(seconds=2), deckel=(-1, 8))
    broken = replace(broken, gehaeuse=replace(broken.gehaeuse, rot=None))

    assert record_plc_storage_snapshot(engine, broken) == 1  # nur deckel.gruen 9 -> 8
    assert states(engine)["deckel.blau"] == 10
    assert states(engine)["gehaeuse.rot"] == 5


def test_state_survives_restart_so_nothing_is_reported_twice(engine):
    record_plc_storage_snapshot(engine, lager())
    record_plc_storage_snapshot(engine, lager(deckel=(8, 9)))
    # "Neustart": neue Engine-Nutzung, gleiche Datenbank
    assert record_plc_storage_snapshot(engine, lager(deckel=(8, 9))) == 0
    assert len(events(engine)) == 12


def test_postgres_change_detection_with_row_locks(order_engine):
    record_plc_storage_snapshot(order_engine, lager())
    assert record_plc_storage_snapshot(order_engine, lager(produkte=(0, 2, 3, 4, 5, 6))) == 1
    with Session(order_engine) as session:
        delta = session.exec(select(StorageOutboxEvent).where(StorageOutboxEvent.event_type == "delta")).one()
    assert (delta.item, delta.quantity_delta, delta.quantity) == ("produkt.salz_rot", -1, 0)
    assert delta.created_at.tzinfo is not None


# --------------------------------------------------------------------------- Watcher


class FakeGateway:
    def __init__(self, snapshots=None, error=None):
        self.snapshots = list(snapshots or [])
        self.error = error
        self.reads = 0
        self.reconnects = 0

    async def read(self):
        self.reads += 1
        if self.error is not None:
            raise self.error
        return self.snapshots.pop(0)

    async def reconnect(self):
        self.reconnects += 1


def test_watcher_respects_interval(engine):
    clock = [100.0]
    gateway = FakeGateway([lager(), lager(deckel=(9, 9))])
    watcher = PlcStorageWatcher(engine, gateway, interval_s=2.0, clock=lambda: clock[0])

    assert asyncio.run(watcher.tick()) == 11
    clock[0] += 1.0
    assert asyncio.run(watcher.tick()) == 0 and gateway.reads == 1
    clock[0] += 1.5
    assert asyncio.run(watcher.tick()) == 1 and gateway.reads == 2
    assert get_plc_storage_watch_status()["last_change_at"] is not None


def test_watcher_survives_plc_errors_and_reconnects(engine):
    gateway = FakeGateway(error=OSError("PLC weg"))
    watcher = PlcStorageWatcher(engine, gateway, interval_s=0)

    assert asyncio.run(watcher.tick()) == 0
    assert gateway.reconnects == 1
    assert "PLC weg" in get_plc_storage_watch_status()["last_error"]
    assert events(engine) == []


def test_worker_host_runs_watcher_only_with_leadership():
    """Der Watcher wird im Worker-Loop erst nach erworbener Leadership aufgerufen."""
    import inspect
    from app.workers.order_worker_host import OrderWorkerHost

    source = inspect.getsource(OrderWorkerHost._run)
    assert source.index("leadership.assert_owned()") < source.index("storage_watcher.tick()")


# --------------------------------------------------------------------------- Ende-zu-Ende mit echtem Broker


def test_plc_change_arrives_in_rabbitmq(isolated_rabbitmq, engine):
    url, prefix, _ = isolated_rabbitmq
    queue = f"{prefix}.out"
    factory = lambda: RabbitMQClient(queue_name=queue, url=url)  # noqa: E731

    record_plc_storage_snapshot(engine, lager())
    record_plc_storage_snapshot(engine, lager(at=T0 + timedelta(seconds=2), produkte=(2, 2, 3, 4, 5, 6)))
    assert publish_pending_storage_events(engine, client_factory=factory) == 12

    connection = pika.BlockingConnection(pika.URLParameters(url))
    try:
        channel = connection.channel()
        bodies = []
        while True:
            method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
            if method is None:
                break
            bodies.append(json.loads(body))
            assert properties.message_id == bodies[-1]["event_id"]
    finally:
        connection.close()

    assert [b["event_type"] for b in bodies].count("snapshot") == 11
    [delta] = [b for b in bodies if b["event_type"] == "delta"]
    assert delta == {
        "event_id": delta["event_id"], "event_type": "delta", "occurred_at": "2026-12-18T08:00:02Z",
        "source": "plc_storage", "item": "produkt.salz_rot", "product_id": 1, "quantity_delta": 1, "quantity": 2,
    }
