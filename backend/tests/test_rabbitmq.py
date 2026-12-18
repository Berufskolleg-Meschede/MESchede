"""Nachweise für die RabbitMQ-Anbindung: Outbox-Ausgang, Consumer-Eingang und Status.

Unit-Tests laufen ohne Broker. Integrationstests benötigen ``TEST_RABBITMQ_URL`` (und für
PostgreSQL ``TEST_ORDER_DATABASE_URL``) und verwenden ausschließlich einen eigenen Test-Broker.
"""

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pika
import pytest
from pika.exceptions import NackError
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, select

from app.clients.rabbitmq.base import RabbitMQClient
from app.models.article import Article
from app.models.storage import Storage, StorageEvent
from app.models.storage_outbox_event import StorageOutboxEvent
from app.services import storage_outbox
from app.services.storage_outbox import (
    get_outbox_dispatch_status,
    outbox_payload,
    publish_pending_storage_events,
)
from app.workers import storage_consumer
from app.workers.storage_consumer import _on_message, get_storage_consumer_status


# --------------------------------------------------------------------------- Hilfen


def _sqlite_engine(*tables):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine, tables=[t.__table__ for t in tables])
    return engine


@pytest.fixture(autouse=True)
def _reset_module_status():
    storage_outbox._reset_status_for_tests()
    storage_consumer._reset_status_for_tests()
    yield
    storage_consumer.stop_storage_consumer()


@pytest.fixture
def outbox_engine():
    engine = _sqlite_engine(StorageOutboxEvent)
    yield engine
    engine.dispose()


@pytest.fixture
def inventory_engine():
    engine = _sqlite_engine(Article, Storage, StorageEvent)
    with Session(engine) as session:
        session.add(Article(id=17, name="Stahlträger", description="Testartikel", price=1.0))
        session.commit()
    yield engine
    engine.dispose()


def _add_events(engine, count, start=0, delta=1):
    base = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
    with Session(engine) as session:
        for index in range(start, start + count):
            session.add(StorageOutboxEvent(
                event_id=f"mes-order:run:{index}",
                product_id=17,
                quantity_delta=delta,
                created_at=base + timedelta(seconds=index),
            ))
        session.commit()


def _pending_ids(engine):
    with Session(engine) as session:
        return [e.event_id for e in session.exec(
            select(StorageOutboxEvent)
            .where(StorageOutboxEvent.published_at.is_(None))
            .order_by(StorageOutboxEvent.event_id)
        ).all()]


class FakeClient:
    """Zeichnet Veröffentlichungen auf; ``fail_at`` lässt die n-te (1-basiert) scheitern."""

    instances: list["FakeClient"] = []
    published: list[str] = []
    fail_at: int | None = None
    error: Exception = RuntimeError("Broker weg")

    def __init__(self):
        FakeClient.instances.append(self)
        self.closed = False

    def __enter__(self):
        return self

    def publish_storage_event(self, payload, message_id):
        if FakeClient.fail_at is not None and len(FakeClient.published) + 1 == FakeClient.fail_at:
            raise FakeClient.error
        FakeClient.published.append(message_id)

    def close(self):
        self.closed = True

    @classmethod
    def reset(cls, fail_at=None, error=None):
        cls.instances, cls.published, cls.fail_at = [], [], fail_at
        cls.error = error or RuntimeError("Broker weg")


class FakeChannel:
    def __init__(self):
        self.acked, self.nacked, self.published = [], [], []

    def basic_ack(self, delivery_tag):
        self.acked.append(delivery_tag)

    def basic_nack(self, delivery_tag, requeue):
        self.nacked.append((delivery_tag, requeue))

    def basic_publish(self, exchange, routing_key, body, properties, mandatory=False):
        self.published.append(SimpleNamespace(routing_key=routing_key, body=body, properties=properties))


def _delivery(tag=1):
    return SimpleNamespace(delivery_tag=tag, routing_key="lager.in")


def _props(message_id=None):
    return pika.BasicProperties(message_id=message_id, content_type="application/json")


def _snapshot(event_id="snap-1", product_id=17, quantity=10, at="2026-12-18T08:00:00Z"):
    return json.dumps({
        "event_id": event_id, "event_type": "snapshot", "product_id": product_id,
        "quantity": quantity, "occurred_at": at,
    }).encode()


def _delta(event_id="delta-1", product_id=17, quantity_delta=2, at="2026-12-18T09:00:00Z"):
    return json.dumps({
        "event_id": event_id, "event_type": "delta", "product_id": product_id,
        "quantity_delta": quantity_delta, "occurred_at": at,
    }).encode()


def _stock(engine, article_id=17):
    with Session(engine) as session:
        row = session.exec(select(Storage).where(Storage.article_id == article_id)).first()
        return None if row is None else row.quantity


def _wait_for(predicate, timeout=15.0, interval=0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# --------------------------------------------------------------------------- U1–U3 Ausgang


def test_u1_batch_uses_one_connection_and_marks_all_published(outbox_engine):
    FakeClient.reset()
    _add_events(outbox_engine, 3)

    assert publish_pending_storage_events(outbox_engine, client_factory=FakeClient) == 3

    assert FakeClient.published == ["mes-order:run:0", "mes-order:run:1", "mes-order:run:2"]
    assert len(FakeClient.instances) == 1 and FakeClient.instances[0].closed
    assert _pending_ids(outbox_engine) == []
    assert get_outbox_dispatch_status()["last_published_at"] is not None


def test_u2_partial_failure_keeps_confirmed_events_and_never_resends_them(outbox_engine):
    FakeClient.reset(fail_at=2)
    _add_events(outbox_engine, 3)

    with pytest.raises(RuntimeError):
        publish_pending_storage_events(outbox_engine, client_factory=FakeClient)
    assert _pending_ids(outbox_engine) == ["mes-order:run:1", "mes-order:run:2"]
    assert "Broker weg" in get_outbox_dispatch_status()["last_error"]

    FakeClient.reset()
    assert publish_pending_storage_events(outbox_engine, client_factory=FakeClient) == 2
    assert FakeClient.published == ["mes-order:run:1", "mes-order:run:2"]
    assert get_outbox_dispatch_status()["last_error"] is None


def test_u3_broker_nack_leaves_event_pending(outbox_engine):
    FakeClient.reset(fail_at=1, error=NackError([]))
    _add_events(outbox_engine, 1)

    with pytest.raises(NackError):
        publish_pending_storage_events(outbox_engine, client_factory=FakeClient)

    assert _pending_ids(outbox_engine) == ["mes-order:run:0"]
    assert get_outbox_dispatch_status()["last_error"].startswith("NackError")


def test_no_pending_events_opens_no_connection(outbox_engine):
    FakeClient.reset()
    assert publish_pending_storage_events(outbox_engine, client_factory=FakeClient) == 0
    assert FakeClient.instances == []


def test_backlog_is_drained_in_several_batches_with_one_connection(outbox_engine):
    FakeClient.reset()
    _add_events(outbox_engine, 5)

    assert publish_pending_storage_events(outbox_engine, client_factory=FakeClient, batch_size=2) == 5
    assert len(FakeClient.instances) == 1
    assert _pending_ids(outbox_engine) == []


def test_backlog_drain_is_bounded_per_run(outbox_engine):
    FakeClient.reset()
    _add_events(outbox_engine, 5)

    assert publish_pending_storage_events(
        outbox_engine, client_factory=FakeClient, batch_size=2, max_batches=2,
    ) == 4
    assert _pending_ids(outbox_engine) == ["mes-order:run:4"]


def test_client_treats_none_return_of_confirmed_publish_as_success():
    """pika 1.x liefert bei Publisher-Confirms immer None; das ist kein Fehler."""
    client = RabbitMQClient(queue_name="lager", url="amqp://unused")
    channel = SimpleNamespace(calls=[], is_closed=False)
    channel.basic_publish = lambda **kwargs: channel.calls.append(kwargs)  # gibt None zurück
    client._connect = lambda: None
    client._channel = channel

    client.publish_storage_event({"item": "deckel.blau", "quantity_delta": -1}, message_id="plc-storage:1")

    call = channel.calls[0]
    assert json.loads(call["body"]) == {"item": "deckel.blau", "quantity_delta": -1}
    assert call["routing_key"] == "lager"
    assert call["properties"].message_id == "plc-storage:1"
    assert call["properties"].delivery_mode == 2
    assert call["properties"].content_type == "application/json"
    assert call["mandatory"] is True


def test_payload_for_plc_delta_snapshot_and_legacy_order_event():
    at = datetime(2026, 12, 18, 8, 0, tzinfo=timezone.utc)
    delta = StorageOutboxEvent(event_id="e1", event_type="delta", item="produkt.salz_rot",
                               quantity_delta=-2, quantity=3, created_at=at)
    snapshot = StorageOutboxEvent(event_id="e2", event_type="snapshot", item="deckel.blau",
                                  quantity=7, created_at=at)
    legacy = StorageOutboxEvent(event_id="mes-order:r:0", product_id=17, quantity_delta=1,
                                created_at=at.replace(tzinfo=None))

    assert outbox_payload(delta) == {
        "event_id": "e1", "event_type": "delta", "occurred_at": "2026-12-18T08:00:00Z",
        "source": "plc_storage", "item": "produkt.salz_rot", "product_id": 1, "quantity_delta": -2, "quantity": 3,
    }
    assert outbox_payload(snapshot) == {
        "event_id": "e2", "event_type": "snapshot", "occurred_at": "2026-12-18T08:00:00Z",
        "source": "plc_storage", "item": "deckel.blau", "quantity": 7,
    }
    assert outbox_payload(legacy) == {
        "event_id": "mes-order:r:0", "event_type": "delta", "occurred_at": "2026-12-18T08:00:00Z",
        "source": "order", "product_id": 17, "quantity_delta": 1,
    }


# --------------------------------------------------------------------------- U4–U7 Eingang


def test_u4_invalid_json_goes_to_dead_letter_queue(inventory_engine):
    channel, dlq = FakeChannel(), FakeChannel()

    _on_message(channel, _delivery(), _props("m-1"), b"{kaputt", dlq, "lager.in.dead-letter",
                sessionmaker(bind=inventory_engine))

    assert channel.acked == [1] and channel.nacked == []
    assert dlq.published[0].routing_key == "lager.in.dead-letter"
    assert dlq.published[0].body == b"{kaputt"
    assert dlq.published[0].properties.headers["x-mes-reject-reason"]
    assert dlq.published[0].properties.message_id == "m-1"
    assert get_storage_consumer_status()["rejected_count"] == 1


def test_u5_unknown_product_goes_to_dead_letter_queue_without_stock_change(inventory_engine):
    channel, dlq = FakeChannel(), FakeChannel()

    _on_message(channel, _delivery(), _props(), _snapshot(product_id=999), dlq, "dlq",
                sessionmaker(bind=inventory_engine))

    assert "999" in dlq.published[0].properties.headers["x-mes-reject-reason"]
    assert channel.acked == [1]
    assert _stock(inventory_engine, 999) is None


def test_u5b_without_dead_letter_channel_the_message_is_rejected_not_requeued(inventory_engine):
    channel = FakeChannel()
    _on_message(channel, _delivery(7), _props(), b"[]", None, None, sessionmaker(bind=inventory_engine))
    assert channel.nacked == [(7, False)]


def test_u6_database_error_is_neither_acked_nor_rejected():
    channel, dlq = FakeChannel(), FakeChannel()

    def broken_factory():
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    with pytest.raises(OperationalError):
        _on_message(channel, _delivery(), _props(), _snapshot(), dlq, "dlq", broken_factory)

    assert channel.acked == [] and channel.nacked == [] and dlq.published == []
    assert "Datenbank" in get_storage_consumer_status()["last_error"]


def test_u7_valid_message_is_persisted_and_acked(inventory_engine):
    channel = FakeChannel()
    factory = sessionmaker(bind=inventory_engine)

    _on_message(channel, _delivery(1), _props(), _snapshot(quantity=10), FakeChannel(), "dlq", factory)
    _on_message(channel, _delivery(2), _props(), _delta(quantity_delta=-3), FakeChannel(), "dlq", factory)

    assert channel.acked == [1, 2]
    assert _stock(inventory_engine) == 7
    assert get_storage_consumer_status()["last_message_at"] is not None


# --------------------------------------------------------------------------- U8 Status


def test_u8_status_reports_inbound_and_outbound_and_keeps_flat_fields(monkeypatch):
    from app.routers import storage_router

    oldest = datetime(2026, 12, 18, 7, 0, tzinfo=timezone.utc)

    class FakeSession:
        async def execute(self, statement):
            return SimpleNamespace(one=lambda: (4, oldest))

    status = asyncio.run(storage_router.get_storage_status(FakeSession()))

    for key in ("configured", "connected", "last_error", "last_message_at", "stale_after_seconds"):
        assert key in status
    assert status["inbound"]["rejected_count"] == 0
    assert status["outbound"]["pending_count"] == 4
    assert status["outbound"]["oldest_pending_at"] == oldest.isoformat()
    assert "last_published_at" in status["outbound"]
    assert set(status["plc_storage"]) == {"last_observed_at", "last_change_at", "last_error"}


# --------------------------------------------------------------------------- U9 Erzeugung (PostgreSQL)


def test_u9_order_results_no_longer_create_stock_events(order_repository, order_payload):
    """Lagerbewegungen kommen jetzt ausschließlich aus der PLC-Lagerbeobachtung (keine Doppelzählung)."""
    from app.services.product_result_service import ProductResultService
    from app.settings import OrderSettings
    from tests.test_order_services import finished_snapshot, running_order

    stored = running_order(order_repository, order_payload())
    settings = OrderSettings(contract_verified=True, product_results={11: "good", 12: "failed"})
    ProductResultService(order_repository, settings).observe(stored.run.id, finished_snapshot(order_repository))

    with Session(order_repository.engine) as session:
        assert session.exec(select(StorageOutboxEvent)).all() == []


# --------------------------------------------------------------------------- Integration (echter Broker)


def _queue_messages(url, queue):
    connection = pika.BlockingConnection(pika.URLParameters(url))
    try:
        channel = connection.channel()
        messages = []
        while True:
            method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
            if method is None:
                return messages
            messages.append((properties, body))
    finally:
        connection.close()


def _declare(url, queue):
    connection = pika.BlockingConnection(pika.URLParameters(url))
    try:
        connection.channel().queue_declare(queue=queue, durable=True)
    finally:
        connection.close()


def _publish(url, queue, body, message_id=None):
    connection = pika.BlockingConnection(pika.URLParameters(url))
    try:
        channel = connection.channel()
        channel.confirm_delivery()
        channel.basic_publish(
            exchange="", routing_key=queue, body=body,
            properties=pika.BasicProperties(delivery_mode=2, message_id=message_id),
        )
    finally:
        connection.close()


def _queue_depth(url, queue):
    connection = pika.BlockingConnection(pika.URLParameters(url))
    try:
        return connection.channel().queue_declare(queue=queue, passive=True).method.message_count
    finally:
        connection.close()


def test_i1_outbox_message_arrives_in_format_v1(isolated_rabbitmq, outbox_engine):
    url, prefix, _ = isolated_rabbitmq
    queue = f"{prefix}.out"
    _add_events(outbox_engine, 1, delta=-1)

    published = publish_pending_storage_events(
        outbox_engine, client_factory=lambda: RabbitMQClient(queue_name=queue, url=url),
    )

    assert published == 1 and _pending_ids(outbox_engine) == []
    [(properties, body)] = _queue_messages(url, queue)
    assert properties.message_id == "mes-order:run:0"
    assert properties.delivery_mode == 2
    assert properties.content_type == "application/json"
    assert json.loads(body) == {
        "event_id": "mes-order:run:0", "event_type": "delta", "occurred_at": "2026-12-18T08:00:00Z",
        "source": "order", "product_id": 17, "quantity_delta": -1,
    }


def test_i2_unreachable_broker_keeps_event_and_delivers_exactly_once_later(isolated_rabbitmq, outbox_engine):
    url, prefix, _ = isolated_rabbitmq
    queue = f"{prefix}.out"
    _add_events(outbox_engine, 2)
    broken = "amqp://guest:guest@127.0.0.1:1/?connection_attempts=1&socket_timeout=1"

    with pytest.raises(Exception):
        publish_pending_storage_events(
            outbox_engine, client_factory=lambda: RabbitMQClient(queue_name=queue, url=broken),
        )
    assert len(_pending_ids(outbox_engine)) == 2
    assert get_outbox_dispatch_status()["last_error"]

    factory = lambda: RabbitMQClient(queue_name=queue, url=url)  # noqa: E731
    assert publish_pending_storage_events(outbox_engine, client_factory=factory) == 2
    assert publish_pending_storage_events(outbox_engine, client_factory=factory) == 0
    assert [p.message_id for p, _ in _queue_messages(url, queue)] == ["mes-order:run:0", "mes-order:run:1"]


@pytest.fixture
def running_consumer(isolated_rabbitmq, inventory_engine, monkeypatch):
    url, prefix, _ = isolated_rabbitmq
    queue = f"{prefix}.in"
    monkeypatch.setenv("RABBITMQ_URL", url)
    monkeypatch.setenv("RABBITMQ_STORAGE_INBOUND_QUEUE", queue)
    monkeypatch.delenv("RABBITMQ_STORAGE_DEAD_LETTER_QUEUE", raising=False)

    def start(declare=True):
        if declare:
            _declare(url, queue)
        storage_consumer.start_storage_consumer(sessionmaker(bind=inventory_engine))
        return url, queue

    yield start
    storage_consumer.stop_storage_consumer()


def test_i3_snapshot_then_delta_over_real_broker(running_consumer, inventory_engine):
    url, queue = running_consumer()
    assert _wait_for(lambda: get_storage_consumer_status()["connected"])

    _publish(url, queue, _snapshot(quantity=10))
    _publish(url, queue, _delta(quantity_delta=5))

    assert _wait_for(lambda: _stock(inventory_engine) == 15)
    assert _wait_for(lambda: _queue_depth(url, queue) == 0)


def test_i4_duplicate_delivery_changes_stock_once(running_consumer, inventory_engine):
    url, queue = running_consumer()
    assert _wait_for(lambda: get_storage_consumer_status()["connected"])

    _publish(url, queue, _snapshot(quantity=10))
    _publish(url, queue, _delta(event_id="d-1", quantity_delta=1))
    _publish(url, queue, _delta(event_id="d-1", quantity_delta=1))

    assert _wait_for(lambda: _queue_depth(url, queue) == 0)
    assert _stock(inventory_engine) == 11


def test_i5_invalid_message_lands_in_dead_letter_queue(running_consumer, inventory_engine):
    url, queue = running_consumer()
    assert _wait_for(lambda: get_storage_consumer_status()["connected"])

    _publish(url, queue, b"kein json", message_id="bad-1")

    assert _wait_for(lambda: get_storage_consumer_status()["rejected_count"] == 1)
    assert _queue_depth(url, queue) == 0
    [(properties, body)] = _queue_messages(url, f"{queue}.dead-letter")
    assert body == b"kein json"
    assert properties.message_id == "bad-1"
    assert properties.headers["x-mes-reject-reason"]


def test_i6_missing_queue_is_reported_and_consumer_recovers(running_consumer):
    url, queue = running_consumer(declare=False)

    assert _wait_for(lambda: "existiert" in (get_storage_consumer_status()["last_error"] or ""))
    status = get_storage_consumer_status()
    assert status["configured"] and not status["connected"]

    _declare(url, queue)
    assert _wait_for(lambda: get_storage_consumer_status()["connected"], timeout=15)


def test_i7_consumer_stops_promptly(running_consumer):
    running_consumer()
    assert _wait_for(lambda: get_storage_consumer_status()["connected"])

    started = time.monotonic()
    storage_consumer.stop_storage_consumer()

    assert time.monotonic() - started < 10
    assert storage_consumer._worker_thread is None
    assert not get_storage_consumer_status()["connected"]


def test_i8_concurrent_dispatchers_publish_each_event_once(isolated_rabbitmq, order_engine):
    url, prefix, _ = isolated_rabbitmq
    queue = f"{prefix}.out"
    _add_events(order_engine, 60)
    factory = lambda: RabbitMQClient(queue_name=queue, url=url)  # noqa: E731
    results, errors = [], []

    def run():
        try:
            results.append(publish_pending_storage_events(order_engine, client_factory=factory, batch_size=10))
        except Exception as error:  # pragma: no cover - Diagnose
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert sum(results) == 60
    ids = [p.message_id for p, _ in _queue_messages(url, queue)]
    assert len(ids) == 60 and len(set(ids)) == 60
