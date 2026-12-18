"""Persistierte Webhook-Abonnements, Ereignisse und Zustellungen."""

from datetime import datetime
from enum import StrEnum
from sqlalchemy import JSON, Column, DateTime, Index, Text
from sqlmodel import Field, SQLModel


class WebhookEventType(StrEnum):
    """Versionierbare Ereignistypen der Registrierungsstelle."""

    ORDER_CREATED = "order.created"
    ORDER_STATUS_CHANGED = "order.status_changed"


class WebhookDeliveryState(StrEnum):
    """Dauerhafte Zustände je Ziel und Ereignis."""

    PENDING = "pending"
    SENDING = "sending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebhookSubscription(SQLModel, table=True):
    """Speichert den aktivierten Ereignisfilter eines konfigurierten Ziels."""

    __tablename__ = "webhook_subscription"

    target_id: str = Field(primary_key=True)
    enabled: bool
    event_types: list[str] = Field(sa_column=Column(JSON, nullable=False))


class WebhookEvent(SQLModel, table=True):
    """Speichert den unveränderlichen Inhalt für alle Zustellversuche."""

    __tablename__ = "webhook_event"

    id: str = Field(primary_key=True)
    event_type: str
    occurred_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    body: str = Field(sa_column=Column(Text, nullable=False))


class WebhookDelivery(SQLModel, table=True):
    """Verfolgt Versuch, Wartezeit und befristete Reservierung eines Ziels."""

    __tablename__ = "webhook_delivery"
    __table_args__ = (Index("ix_webhook_delivery_due", "state", "next_attempt_at"),)

    event_id: str = Field(foreign_key="webhook_event.id", primary_key=True)
    target_id: str = Field(foreign_key="webhook_subscription.target_id", primary_key=True, index=True)
    destination_fingerprint: str
    state: str = WebhookDeliveryState.PENDING.value
    attempt_count: int = 0
    next_attempt_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    claim_token: str | None = None
    last_http_status: int | None = None
    last_error: str | None = None
