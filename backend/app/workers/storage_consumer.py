"""Consume and persist inventory events from the configured RabbitMQ queue."""

import json
import logging
import os
import threading
from datetime import datetime, timezone

import pika
from pika.exceptions import AMQPConnectionError, ChannelClosedByBroker
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.models.article import Article
from app.models.storage import Storage, StorageEvent

logger = logging.getLogger(__name__)
_MAX_DATABASE_INTEGER = 2_147_483_647
_stop_event = threading.Event()
_status_lock = threading.Lock()
_worker_thread: threading.Thread | None = None
_connection: pika.BlockingConnection | None = None
_status = {
    "configured": False,
    "connected": False,
    "last_error": None,
    "last_message_at": None,
    "queue": None,
    "dead_letter_queue": None,
    "rejected_count": 0,
    "last_rejected_at": None,
}


def get_storage_consumer_status() -> dict:
    """Return a thread-safe snapshot of RabbitMQ consumer health."""
    with _status_lock:
        return dict(_status)


def _set_status(**values: object) -> None:
    with _status_lock:
        _status.update(values)


def _parse_event(body: bytes, broker_message_id: str | None) -> dict:
    """Validate the proposed inventory event envelope before persistence."""
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("Die RabbitMQ-Nachricht muss ein JSON-Objekt sein.")

    event_id = payload.get("event_id") or broker_message_id
    if not isinstance(event_id, str) or not event_id.strip() or len(event_id) > 128:
        raise ValueError("Die RabbitMQ-Nachricht benötigt eine eindeutige event_id.")

    event_type = payload.get("event_type")
    if event_type not in ("snapshot", "delta"):
        raise ValueError("event_type muss 'snapshot' oder 'delta' sein.")

    product_id = payload.get("product_id")
    if type(product_id) is not int or product_id <= 0 or product_id > _MAX_DATABASE_INTEGER:
        raise ValueError("product_id muss eine positive Ganzzahl sein.")

    raw_time = payload.get("occurred_at")
    if not isinstance(raw_time, str):
        raise ValueError("occurred_at muss einen ISO-8601-Zeitpunkt enthalten.")
    occurred_at = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
    if occurred_at.tzinfo is None:
        raise ValueError("occurred_at muss eine Zeitzone enthalten.")
    occurred_at = occurred_at.astimezone(timezone.utc).replace(tzinfo=None)

    quantity = payload.get("quantity")
    quantity_delta = payload.get("quantity_delta")
    if event_type == "snapshot":
        if type(quantity) is not int or quantity < 0 or quantity > _MAX_DATABASE_INTEGER:
            raise ValueError("Ein Snapshot benötigt eine nicht negative quantity.")
        if quantity_delta is not None:
            raise ValueError("Ein Snapshot darf quantity_delta nicht enthalten.")
    else:
        if (
            type(quantity_delta) is not int
            or quantity_delta == 0
            or abs(quantity_delta) > _MAX_DATABASE_INTEGER
        ):
            raise ValueError("Eine Änderung benötigt eine von null verschiedene quantity_delta.")
        if quantity is not None:
            raise ValueError("Eine Änderung darf quantity nicht enthalten.")

    return {
        "event_id": event_id.strip(),
        "event_type": event_type,
        "product_id": product_id,
        "occurred_at": occurred_at,
        "quantity": quantity,
        "quantity_delta": quantity_delta,
    }


def _persist_event(event: dict, session_factory=None) -> bool:
    """Apply one idempotent inventory event; return false for a duplicate."""
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal

    with session_factory() as session:
        existing_event = session.get(StorageEvent, event["event_id"])
        if existing_event is not None:
            return False

        article = session.get(Article, event["product_id"])
        if article is None:
            raise ValueError(f"Unbekannte product_id {event['product_id']}.")

        stock = session.execute(
            select(Storage)
            .where(Storage.article_id == event["product_id"])
            .with_for_update()
        ).scalars().all()
        if len(stock) > 1:
            raise ValueError(
                f"Für product_id {event['product_id']} existiert mehr als ein Lagerdatensatz."
            )
        stock = stock[0] if stock else None
        if stock is None:
            stock = Storage(article_id=event["product_id"], quantity=None)

        if stock.updated_at is not None and event["occurred_at"] < stock.updated_at:
            session.add(StorageEvent(
                event_id=event["event_id"],
                article_id=event["product_id"],
                event_type=event["event_type"],
                occurred_at=event["occurred_at"],
            ))
            session.add(stock)
            session.commit()
            return True

        if event["event_type"] == "snapshot":
            stock.quantity = event["quantity"]
        elif stock.quantity is None:
            raise ValueError("Eine Änderung kann ohne vorherigen Snapshot nicht angewendet werden.")
        else:
            updated_quantity = stock.quantity + event["quantity_delta"]
            if updated_quantity < 0 or updated_quantity > _MAX_DATABASE_INTEGER:
                raise ValueError("Die Änderung würde einen ungültigen Bestand erzeugen.")
            stock.quantity = updated_quantity

        stock.updated_at = event["occurred_at"]
        session.add(stock)
        session.add(StorageEvent(
            event_id=event["event_id"],
            article_id=event["product_id"],
            event_type=event["event_type"],
            occurred_at=event["occurred_at"],
        ))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            if session.get(StorageEvent, event["event_id"]) is not None:
                return False
            raise
        return True


def dead_letter_queue_name(inbound_queue: str) -> str:
    """Name der Dead-Letter-Queue; ohne Konfiguration ``<eingangsqueue>.dead-letter``."""
    return os.getenv("RABBITMQ_STORAGE_DEAD_LETTER_QUEUE") or f"{inbound_queue}.dead-letter"


def _reject(channel, method, properties, body: bytes, reason: str, dead_letter_channel, dead_letter_queue) -> None:
    """Leitet eine nicht verarbeitbare Nachricht in die DLQ, bevor das Original bestätigt wird."""
    if dead_letter_channel is not None and dead_letter_queue:
        headers = dict(getattr(properties, "headers", None) or {})
        headers["x-mes-reject-reason"] = reason[:500]
        headers["x-mes-rejected-at"] = datetime.now(timezone.utc).isoformat()
        headers["x-mes-source-queue"] = getattr(method, "routing_key", None) or ""
        dead_letter_channel.basic_publish(
            exchange="",
            routing_key=dead_letter_queue,
            body=body,
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=getattr(properties, "message_id", None),
                content_type=getattr(properties, "content_type", None),
                headers=headers,
            ),
            mandatory=True,
        )
        channel.basic_ack(delivery_tag=method.delivery_tag)
    else:
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    with _status_lock:
        _status["rejected_count"] += 1
        _status["last_rejected_at"] = datetime.now(timezone.utc).isoformat()


def _on_message(
    channel,
    method,
    properties,
    body: bytes,
    dead_letter_channel=None,
    dead_letter_queue: str | None = None,
    session_factory=None,
) -> None:
    """Validate and persist a delivered message before acknowledging it.

    Ungültige Nachrichten landen in der DLQ. Datenbankfehler werden weitergereicht, damit die
    Nachricht unbestätigt bleibt und nach dem Wiederverbinden erneut zugestellt wird.
    """
    try:
        event = _parse_event(body, properties.message_id)
        _persist_event(event, session_factory)
    except (ValueError, TypeError, json.JSONDecodeError) as error:
        logger.warning("RabbitMQ-Lagerereignis verworfen: %s", error)
        _reject(channel, method, properties, body, str(error), dead_letter_channel, dead_letter_queue)
        return
    except SQLAlchemyError:
        _set_status(last_error="Datenbank nicht verfügbar; die Nachricht wird erneut zugestellt.")
        raise

    _set_status(last_message_at=datetime.now(timezone.utc).isoformat(), last_error=None)
    channel.basic_ack(delivery_tag=method.delivery_tag)


def _describe_error(error: Exception, queue_name: str) -> str:
    """Übersetzt Verbindungsfehler in eine für Betreiber verständliche Meldung."""
    if isinstance(error, ChannelClosedByBroker) and error.reply_code == 404:
        return f"Eingangsqueue '{queue_name}' existiert auf dem Broker nicht."
    if isinstance(error, ChannelClosedByBroker) and error.reply_code == 403:
        return f"Keine Berechtigung für Queue '{queue_name}' oder die Dead-Letter-Queue."
    if isinstance(error, AMQPConnectionError):
        return f"RabbitMQ nicht erreichbar ({type(error).__name__})."
    if isinstance(error, SQLAlchemyError):
        return "Datenbank nicht verfügbar; Nachrichten werden erneut zugestellt."
    return f"Verbindung fehlgeschlagen ({type(error).__name__})."


def _reset_status_for_tests() -> None:
    _set_status(
        configured=False, connected=False, last_error=None, last_message_at=None, queue=None,
        dead_letter_queue=None, rejected_count=0, last_rejected_at=None,
    )


def _consume_loop(session_factory=None) -> None:
    """Reconnect to the configured inbound queue until application shutdown."""
    global _connection
    rabbitmq_url = os.getenv("RABBITMQ_URL")
    queue_name = os.getenv("RABBITMQ_STORAGE_INBOUND_QUEUE")
    if not rabbitmq_url or not queue_name or queue_name == "storage":
        _set_status(configured=False, connected=False)
        logger.warning(
            "RabbitMQ-Lagerconsumer deaktiviert: RABBITMQ_URL und eine separate "
            "RABBITMQ_STORAGE_INBOUND_QUEUE werden benötigt."
        )
        return

    dead_letter_queue = dead_letter_queue_name(queue_name)
    _set_status(configured=True, queue=queue_name, dead_letter_queue=dead_letter_queue)
    while not _stop_event.is_set():
        try:
            _connection = pika.BlockingConnection(pika.URLParameters(rabbitmq_url))
            dead_letter_channel = _connection.channel()
            dead_letter_channel.queue_declare(queue=dead_letter_queue, durable=True)
            dead_letter_channel.confirm_delivery()
            channel = _connection.channel()
            channel.queue_declare(queue=queue_name, passive=True)
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(
                queue=queue_name,
                on_message_callback=lambda ch, method, props, body: _on_message(
                    ch, method, props, body, dead_letter_channel, dead_letter_queue, session_factory,
                ),
            )
            _set_status(connected=True, last_error=None)
            channel.start_consuming()
        except Exception as error:
            _set_status(connected=False, last_error=_describe_error(error, queue_name))
            if not _stop_event.is_set():
                logger.warning(
                    "RabbitMQ-Lagerconsumer getrennt (%s); erneuter Versuch folgt.",
                    type(error).__name__,
                )
                _stop_event.wait(5)
        finally:
            _set_status(connected=False)
            if _connection is not None and _connection.is_open:
                _connection.close()
            _connection = None


def start_storage_consumer(session_factory=None) -> None:
    """Start the inventory consumer when a distinct inbound queue is configured."""
    global _worker_thread
    if _worker_thread is not None and _worker_thread.is_alive():
        return
    _stop_event.clear()
    _worker_thread = threading.Thread(
        target=_consume_loop,
        args=(session_factory,),
        name="storage-rabbitmq-consumer",
        daemon=True,
    )
    _worker_thread.start()


def stop_storage_consumer() -> None:
    """Stop the consumer and close its active RabbitMQ connection."""
    global _worker_thread, _connection
    _stop_event.set()
    active_connection = _connection
    if active_connection is not None and active_connection.is_open:
        active_connection.add_callback_threadsafe(active_connection.close)
    if _worker_thread is not None:
        _worker_thread.join(timeout=10)
    _worker_thread = None
    _set_status(connected=False)
