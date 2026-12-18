from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pika
from dotenv import load_dotenv

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(dotenv_path=_BACKEND_ROOT / ".env")

DEFAULT_OUTBOUND_QUEUE = "storage"


def outbound_queue_name() -> str:
    """Name der ERP-seitigen Ausgangsqueue für Lagerbewegungen."""
    return os.getenv("RABBITMQ_STORAGE_OUTBOUND_QUEUE") or DEFAULT_OUTBOUND_QUEUE


class RabbitMQClient:
    """Veröffentlicht Nachrichten mit Publisher-Confirms über eine wiederverwendbare Verbindung."""

    def __init__(self, queue_name: str | None = None, url: str | None = None) -> None:
        self.queue_name = queue_name or outbound_queue_name()
        self.url = url or os.getenv("RABBITMQ_URL")
        if not self.url:
            raise RuntimeError("RABBITMQ_URL is not configured in .env")

        self._connection: pika.BlockingConnection | None = None
        self._channel: pika.adapters.blocking_connection.BlockingChannel | None = None

    def _connect(self) -> None:
        """Establish connection and channel if not already connected."""
        if self._connection is None or self._connection.is_closed:
            self._connection = pika.BlockingConnection(pika.URLParameters(self.url))
            self._channel = None

        if self._channel is None or self._channel.is_closed:
            self._channel = self._connection.channel()
            self._channel.queue_declare(queue=self.queue_name, durable=True)
            self._channel.confirm_delivery()

    def publish_storage_message(
        self,
        product_id: int,
        quantity_delta: int,
        message_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> None:
        """Veröffentlicht eine Lagerbewegung (Format v1) und wartet auf die Broker-Bestätigung.

        Mit aktivierten Publisher-Confirms gibt pika ``None`` zurück und meldet eine
        fehlende Bestätigung ausschließlich über ``NackError``/``UnroutableError``.
        """
        payload: dict = {
            "product_id": product_id,
            "quantity_delta": quantity_delta,
            "event_type": "delta",
        }
        if message_id is not None:
            payload["event_id"] = message_id
        if occurred_at is not None:
            if occurred_at.tzinfo is None:
                occurred_at = occurred_at.replace(tzinfo=timezone.utc)
            payload["occurred_at"] = occurred_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        self._connect()
        self._channel.basic_publish(
            exchange="",
            routing_key=self.queue_name,
            body=json.dumps(payload),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=message_id,
                content_type="application/json",
            ),
            mandatory=True,
        )

    def publish_storage_snapshot(
        self,
        product_id: int,
        quantity: int,
        message_id: str,
        occurred_at: datetime,
    ) -> None:
        """Veröffentlicht den Lagerbestand eines Produkts (Snapshot) und wartet auf die Broker-Bestätigung.

        Das Format entspricht dem ``snapshot`` der Eingangsqueue: ``quantity`` statt ``quantity_delta``.
        """
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        payload = {
            "event_type": "snapshot",
            "event_id": message_id,
            "product_id": product_id,
            "quantity": quantity,
            "occurred_at": occurred_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        self._connect()
        self._channel.basic_publish(
            exchange="",
            routing_key=self.queue_name,
            body=json.dumps(payload),
            properties=pika.BasicProperties(
                delivery_mode=2,
                message_id=message_id,
                content_type="application/json",
            ),
            mandatory=True,
        )

    def close(self) -> None:
        """Close the connection explicitly."""
        if self._connection and self._connection.is_open:
            self._connection.close()
        self._connection = None
        self._channel = None

    def __enter__(self) -> RabbitMQClient:
        self._connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

