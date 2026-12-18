"""Publishes durable stock deltas to the ERP-facing RabbitMQ queue."""

import threading
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import Engine, func
from sqlmodel import Session, select

from app.clients.rabbitmq.base import RabbitMQClient
from app.models.storage_outbox_event import StorageOutboxEvent


_BATCH_SIZE = 100
_MAX_BATCHES_PER_RUN = 10

_status_lock = threading.Lock()
_status: dict = {"last_published_at": None, "last_error": None}


def get_outbox_dispatch_status() -> dict:
    """Thread-sichere Momentaufnahme des letzten Veröffentlichungsversuchs."""
    with _status_lock:
        return dict(_status)


def _set_status(**values: object) -> None:
    with _status_lock:
        _status.update(values)


def _reset_status_for_tests() -> None:
    _set_status(last_published_at=None, last_error=None)


def outbox_backlog_statement():
    """Abfrage für Anzahl und ältestes noch nicht bestätigtes Ausgangsereignis."""
    return (
        select(func.count(), func.min(StorageOutboxEvent.created_at))
        .where(StorageOutboxEvent.published_at.is_(None))
    )


def backlog_from_row(row) -> dict:
    count, oldest = row
    if oldest is not None and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)
    return {
        "pending_count": int(count or 0),
        "oldest_pending_at": oldest.isoformat() if oldest is not None else None,
    }


def _publish_batch(engine: Engine, client_holder: dict, client_factory, batch_size: int) -> tuple[int, int]:
    """Veröffentlicht einen Batch; bestätigte Ereignisse werden auch bei Teilfehlern gespeichert.

    Gibt (veröffentlicht, gelesen) zurück.
    """
    published = 0
    with Session(engine, expire_on_commit=False) as session:
        events = session.exec(
            select(StorageOutboxEvent)
            .where(StorageOutboxEvent.published_at.is_(None))
            .order_by(StorageOutboxEvent.created_at, StorageOutboxEvent.event_id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        ).all()
        if not events:
            session.rollback()
            return 0, 0
        try:
            if client_holder.get("client") is None:
                client = client_factory()
                client.__enter__()
                client_holder["client"] = client
            client = client_holder["client"]
            for event in events:
                client.publish_storage_message(
                    event.product_id,
                    event.quantity_delta,
                    message_id=event.event_id,
                    occurred_at=event.created_at,
                )
                event.published_at = datetime.now(timezone.utc)
                published += 1
        finally:
            # Bereits vom Broker bestätigte Ereignisse dürfen nicht erneut gesendet werden.
            session.commit()
    return published, len(events)


def publish_pending_storage_events(
    engine: Engine,
    client_factory: Callable[[], RabbitMQClient] = RabbitMQClient,
    batch_size: int = _BATCH_SIZE,
    max_batches: int = _MAX_BATCHES_PER_RUN,
) -> int:
    """Publishes pending events and marks them sent only after broker confirmation."""
    client_holder: dict = {"client": None}
    total = 0
    try:
        for _ in range(max_batches):
            published, read = _publish_batch(engine, client_holder, client_factory, batch_size)
            total += published
            if read < batch_size:
                break
    except Exception as error:
        _set_status(last_error=f"{type(error).__name__}: {error}"[:300])
        raise
    finally:
        client = client_holder.get("client")
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
    if total:
        _set_status(last_published_at=datetime.now(timezone.utc).isoformat(), last_error=None)
    else:
        _set_status(last_error=None)
    return total
