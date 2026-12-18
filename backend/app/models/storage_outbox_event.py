"""Dauerhafte RabbitMQ-Ausgangsereignisse für Lagerbewegungen."""

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime, Index
from sqlmodel import Field, SQLModel


class StorageOutboxEvent(SQLModel, table=True):
    """Hält Lagerbewegungen bis zur bestätigten Veröffentlichung erneut zustellbar.

    ``item`` kennzeichnet einen Lagerplatz der PLC (z. B. ``produkt.salz_rot``).
    ``product_id`` stammt aus den früheren auftragsbasierten Ereignissen; solche Einträge
    werden nicht mehr erzeugt, bereits vorgemerkte aber noch zugestellt.
    """

    __tablename__ = "storage_outbox_event"
    __table_args__ = (
        CheckConstraint("event_type IN ('delta', 'snapshot')", name="ck_storage_outbox_event_type"),
        CheckConstraint("product_id IS NOT NULL OR item IS NOT NULL", name="ck_storage_outbox_target"),
        Index("ix_storage_outbox_pending", "published_at", "created_at"),
    )

    event_id: str = Field(primary_key=True, max_length=128)
    event_type: str = Field(default="delta", max_length=16)
    item: str | None = Field(default=None, max_length=64)
    product_id: int | None = Field(default=None)
    quantity_delta: int | None = Field(default=None)
    quantity: int | None = Field(default=None)
    created_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            default=lambda: datetime.now(timezone.utc),
        )
    )
    published_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class PlcStorageState(SQLModel, table=True):
    """Zuletzt gemeldeter Bestand je PLC-Lagerplatz als Vergleichsbasis für Änderungen."""

    __tablename__ = "plc_storage_state"

    item: str = Field(primary_key=True, max_length=64)
    quantity: int
    observed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
