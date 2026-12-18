"""Lager-Snapshot an das ERP: Format, Zuordnung, Auslöser, Wiederholung und Anfrage-Route."""

import asyncio
import json
from dataclasses import fields
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pika.exceptions import NackError

from app.clients.rabbitmq.base import RabbitMQClient
from app.domain.lager_snapshot import GehaeuseBestand, LagerSnapshot, ProduktBestand
from app.routers.storage_snapshot_router import router
from app.services import storage_snapshot
from app.services.storage_snapshot import PRODUCT_FIELDS, StorageSnapshotTrigger, publish_storage_snapshot
from app.workers.order_worker_host import OrderWorkerHost

OBSERVED_AT = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


def make_snapshot() -> LagerSnapshot:
    return LagerSnapshot(
        gehaeuse=GehaeuseBestand(gesamt=10, rot=3, silber=4, schwarz=3),
        deckel_blau=12,
        deckel_gruen=8,
        produkte=ProduktBestand(
            gesamt=21, salz_rot=1, salz_silber=2, salz_schwarz=3,
            pfeffer_rot=4, pfeffer_silber=5, pfeffer_schwarz=6,
        ),
        observed_at=OBSERVED_AT,
    )


class FakeClient:
    """Sammelt veröffentlichte Snapshots, ohne einen Broker zu benötigen."""

    instances: list["FakeClient"] = []

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.closed = False
        FakeClient.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def publish_storage_snapshot(self, product_id, quantity, message_id, occurred_at):
        self.calls.append((product_id, quantity, message_id, occurred_at))


@pytest.fixture(autouse=True)
def reset_fake_client():
    FakeClient.instances = []


# ---------------------------------------------------------------- AC-01 bis AC-03


def test_product_fields_cover_the_six_catalog_products_and_exist_on_the_snapshot():
    assert [product_id for product_id, _ in PRODUCT_FIELDS] == [1, 2, 3, 4, 5, 6]
    known = {field.name for field in fields(ProduktBestand)}
    assert {field for _, field in PRODUCT_FIELDS} <= known


def test_publish_sends_one_snapshot_per_product_over_one_connection():
    count = publish_storage_snapshot(make_snapshot(), client_factory=FakeClient)

    (client,) = FakeClient.instances
    assert count == 6 and client.closed
    assert [(product, quantity) for product, quantity, _, _ in client.calls] == [
        (1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6),
    ]
    assert {occurred_at for *_, occurred_at in client.calls} == {OBSERVED_AT}
    message_ids = [message_id for _, _, message_id, _ in client.calls]
    assert len(set(message_ids)) == 6
    assert len({message_id.rsplit("-", 1)[0] for message_id in message_ids}) == 1


def test_each_publication_gets_new_event_ids():
    publish_storage_snapshot(make_snapshot(), client_factory=FakeClient)
    publish_storage_snapshot(make_snapshot(), client_factory=FakeClient)

    first, second = FakeClient.instances
    assert not {call[2] for call in first.calls} & {call[2] for call in second.calls}


def test_client_publishes_snapshot_with_quantity_and_without_delta():
    client = RabbitMQClient(queue_name="lager", url="amqp://unused")
    channel = SimpleNamespace(calls=[], is_closed=False)
    channel.basic_publish = lambda **kwargs: channel.calls.append(kwargs)
    client._connect = lambda: None
    client._channel = channel

    client.publish_storage_snapshot(3, 7, message_id="snapshot-x-3", occurred_at=OBSERVED_AT)

    call = channel.calls[0]
    assert json.loads(call["body"]) == {
        "event_type": "snapshot", "event_id": "snapshot-x-3", "product_id": 3, "quantity": 7,
        "occurred_at": "2026-12-18T09:00:00Z",
    }
    assert call["routing_key"] == "lager"
    assert call["properties"].message_id == "snapshot-x-3"
    assert call["properties"].delivery_mode == 2
    assert call["mandatory"] is True


# ---------------------------------------------------------------- AC-05 Lesen, Wiederholung


def test_read_failure_reconnects_the_gateway_and_raises(monkeypatch):
    gateway = AsyncMock()
    gateway.read.side_effect = KeyError("Lager")

    with pytest.raises(KeyError):
        asyncio.run(storage_snapshot.read_and_publish(gateway))

    gateway.reconnect.assert_awaited_once()


def run_trigger(trigger: StorageSnapshotTrigger) -> None:
    async def scenario():
        trigger()
        await trigger.task

    asyncio.run(scenario())


def test_trigger_retries_until_the_publication_succeeds(monkeypatch):
    gateway = AsyncMock()
    gateway.read.side_effect = [OSError("SPS offline"), make_snapshot()]
    published = []
    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", published.append)

    run_trigger(StorageSnapshotTrigger(gateway, max_attempts=3, retry_delay_s=0))

    assert gateway.read.await_count == 2
    assert len(published) == 1


def test_trigger_gives_up_after_the_maximum_number_of_attempts(monkeypatch):
    gateway = AsyncMock()
    gateway.read.side_effect = OSError("SPS offline")
    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", lambda snapshot: None)

    run_trigger(StorageSnapshotTrigger(gateway, max_attempts=3, retry_delay_s=0))

    assert gateway.read.await_count == 3


def test_trigger_retries_after_a_broker_error(monkeypatch):
    gateway = AsyncMock()
    gateway.read.return_value = make_snapshot()
    outcomes = [NackError([]), None]

    def publish(snapshot):
        outcome = outcomes.pop(0)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", publish)

    run_trigger(StorageSnapshotTrigger(gateway, max_attempts=3, retry_delay_s=0))

    assert gateway.read.await_count == 2 and outcomes == []


def test_trigger_runs_at_most_once_at_a_time(monkeypatch):
    gateway = AsyncMock()
    gateway.read.return_value = make_snapshot()
    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", lambda snapshot: None)

    async def scenario():
        trigger = StorageSnapshotTrigger(gateway, retry_delay_s=0)
        trigger()
        first = trigger.task
        trigger()
        assert trigger.task is first
        await first

    asyncio.run(scenario())

    assert gateway.read.await_count == 1


# ---------------------------------------------------------------- AC-04 Auslöser im Worker


def make_host() -> OrderWorkerHost:
    return OrderWorkerHost(MagicMock(), MagicMock(), MagicMock(), leadership=MagicMock())


def test_worker_reports_the_transition_to_online_once():
    host = make_host()
    host.on_plc_online = MagicMock()

    host._notify_plc_state(False)
    host._notify_plc_state(True)
    host._notify_plc_state(True)
    host._notify_plc_state(False)
    host._notify_plc_state(True)

    assert host.on_plc_online.call_count == 2


def test_worker_without_callback_and_with_failing_callback_keeps_running():
    host = make_host()
    host._notify_plc_state(True)  # kein Rückruf gesetzt

    host = make_host()
    host.on_plc_online = MagicMock(side_effect=RuntimeError("boom"))
    host._notify_plc_state(True)

    assert host._plc_online is True


# ---------------------------------------------------------------- AC-06, AC-07 Anfrage-Route


def client_for(gateway) -> TestClient:
    application = FastAPI()
    application.state.plc_storage_gateway = gateway
    application.include_router(router)
    return TestClient(application)


@pytest.fixture
def broker_configured(monkeypatch):
    monkeypatch.setenv("RABBITMQ_URL", "amqp://unused")


def test_request_publishes_the_snapshot(broker_configured, monkeypatch):
    gateway = AsyncMock()
    gateway.read.return_value = make_snapshot()
    published = []
    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", published.append)

    response = client_for(gateway).post("/storage/snapshot")

    assert response.status_code == 200
    assert response.json() == {"published": 6, "observed_at": "2026-12-18T09:00:00+00:00"}
    assert len(published) == 1


def test_request_returns_503_when_the_plc_cannot_be_read(broker_configured):
    gateway = AsyncMock()
    gateway.read.side_effect = KeyError("Lager")

    assert client_for(gateway).post("/storage/snapshot").status_code == 503


def test_request_returns_503_when_the_broker_does_not_confirm(broker_configured, monkeypatch):
    gateway = AsyncMock()
    gateway.read.return_value = make_snapshot()

    def publish(snapshot):
        raise NackError([])

    monkeypatch.setattr(storage_snapshot, "publish_storage_snapshot", publish)

    assert client_for(gateway).post("/storage/snapshot").status_code == 503


def test_request_returns_503_without_a_configured_broker(monkeypatch):
    monkeypatch.delenv("RABBITMQ_URL", raising=False)
    gateway = AsyncMock()

    response = client_for(gateway).post("/storage/snapshot")

    assert response.status_code == 503
    gateway.read.assert_not_awaited()
