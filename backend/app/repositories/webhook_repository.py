"""Transaktionale Webhook-Erzeugung und kurzlebige Zustellreservierungen."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import Engine, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, select

from app.domain.order_run import OrderRun, RunPhase
from app.models.mes_order import MesOrderRecord
from app.models.order_run_record import OrderRunRecord
from app.models.webhook import (
    WebhookDelivery, WebhookDeliveryState, WebhookEvent, WebhookEventType, WebhookSubscription,
)
from app.webhook_settings import WebhookSettings


RETRY_DELAYS = (30, 120, 600, 3600, 21600)
LEASE_DURATION = timedelta(seconds=30)


@dataclass(frozen=True)
class WebhookClaim:
    """Belegt die befristete Zuständigkeit für genau einen Versuch."""

    event_id: str
    target_id: str
    destination_fingerprint: str
    token: str
    attempt_count: int
    body: str


@dataclass(frozen=True)
class WebhookResult:
    """Erfasst das Ergebnis ohne den Antwortkörper des Empfängers."""

    http_status: int | None = None
    error: str | None = None
    retryable: bool = False


class WebhookRepository:
    """Koordiniert die Outbox und Abonnements über PostgreSQL."""

    def __init__(self, engine: Engine, settings: WebhookSettings) -> None:
        self.engine = engine
        self.settings = settings

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """Begrenzt sämtliche eigenen Reservierungen auf eine DB-Transaktion."""
        with Session(self.engine, expire_on_commit=False) as session, session.begin():
            yield session

    def record_order_event(
        self, session: Session, order: MesOrderRecord, run: OrderRunRecord,
        occurred_at: datetime, previous_status: str | None = None,
    ) -> None:
        """Erzeugt das Ereignis und seinen Verteiler innerhalb der Auftragstransaktion."""
        event_type = WebhookEventType.ORDER_CREATED if previous_status is None else WebhookEventType.ORDER_STATUS_CHANGED
        subscriptions = session.exec(
            select(WebhookSubscription)
            .where(WebhookSubscription.enabled, WebhookSubscription.target_id.in_(self.settings.targets))
            .order_by(WebhookSubscription.target_id)
            .with_for_update(read=True)
        ).all()
        targets = [sub.target_id for sub in subscriptions if event_type.value in sub.event_types]
        if not targets:
            return
        event_id = str(uuid4())
        data = {
            "order_ref": order.id,
            "order_type": order.order_type,
            "order_id": order.order_id,
            "run_id": run.id,
            "version": run.version,
            "status": OrderRun(RunPhase(run.phase)).status,
        }
        if previous_status is not None:
            data["previous_status"] = previous_status
        body = json.dumps({
            "id": event_id, "type": event_type.value, "schema_version": 1,
            "occurred_at": occurred_at.isoformat().replace("+00:00", "Z"), "data": data,
        }, ensure_ascii=False, separators=(",", ":"))
        session.add(WebhookEvent(id=event_id, event_type=event_type.value, occurred_at=occurred_at, body=body))
        session.flush()
        session.add_all([
            WebhookDelivery(
                event_id=event_id, target_id=target_id, next_attempt_at=occurred_at,
                destination_fingerprint=self.settings.targets[target_id].fingerprint,
            ) for target_id in targets
        ])

    def subscriptions(self) -> list[WebhookSubscription]:
        """Listet die vorkonfigurierten Ziele mit ihren aktuellen Abonnements."""
        with self.transaction() as session:
            saved = {
                row.target_id: row for row in session.exec(
                    select(WebhookSubscription).where(WebhookSubscription.target_id.in_(self.settings.targets))
                ).all()
            }
            return [
                saved.get(target_id) or WebhookSubscription(target_id=target_id, enabled=False, event_types=[])
                for target_id in sorted(self.settings.targets)
            ]

    def put_subscription(self, target_id: str, enabled: bool, event_types: list[str]) -> WebhookSubscription:
        """Speichert den Filter und beendet bei Deaktivierung noch offene Zustellungen."""
        values = {"enabled": enabled, "event_types": event_types}
        with self.transaction() as session:
            session.execute(
                insert(WebhookSubscription).values(target_id=target_id, **values)
                .on_conflict_do_update(index_elements=[WebhookSubscription.target_id], set_=values)
            )
            if not enabled:
                session.execute(
                    update(WebhookDelivery)
                    .where(WebhookDelivery.target_id == target_id,
                           WebhookDelivery.state.in_([WebhookDeliveryState.PENDING, WebhookDeliveryState.SENDING]))
                    .values(state=WebhookDeliveryState.CANCELLED, claim_token=None, last_error="subscription_disabled")
                )
            return WebhookSubscription(target_id=target_id, **values)

    def deliveries(self, target_id: str, offset: int, limit: int) -> list[tuple[WebhookDelivery, WebhookEvent]]:
        """Lädt eine Seite der jüngsten Zustellungen für ein Ziel."""
        with self.transaction() as session:
            return list(session.exec(
                select(WebhookDelivery, WebhookEvent).join(WebhookEvent)
                .where(WebhookDelivery.target_id == target_id)
                .order_by(WebhookEvent.occurred_at.desc(), WebhookDelivery.event_id)
                .offset(offset).limit(limit)
            ).all())

    def claim(self, now: datetime) -> WebhookClaim | None:
        """Reserviert eine fällige Zustellung ohne auf andere Sender zu warten."""
        with self.transaction() as session:
            pair = session.exec(
                select(WebhookDelivery, WebhookEvent).join(WebhookEvent)
                .where(WebhookDelivery.state.in_([WebhookDeliveryState.PENDING, WebhookDeliveryState.SENDING]),
                       WebhookDelivery.next_attempt_at <= now)
                .order_by(WebhookDelivery.next_attempt_at, WebhookDelivery.event_id, WebhookDelivery.target_id)
                .limit(1).with_for_update(of=WebhookDelivery, skip_locked=True)
            ).first()
            if pair is None:
                return None
            delivery, event = pair
            if delivery.attempt_count > len(RETRY_DELAYS):
                delivery.state = WebhookDeliveryState.FAILED
                delivery.claim_token = None
                delivery.last_http_status = None
                delivery.last_error = "lease_expired"
                return None
            token = str(uuid4())
            delivery.state = WebhookDeliveryState.SENDING
            delivery.claim_token = token
            delivery.attempt_count += 1
            delivery.next_attempt_at = now + LEASE_DURATION
            return WebhookClaim(event.id, delivery.target_id, delivery.destination_fingerprint,
                                token, delivery.attempt_count, event.body)

    def finish(self, claim: WebhookClaim, result: WebhookResult, now: datetime) -> None:
        """Schreibt das Ergebnis nur für die weiterhin aktuelle Reservierung."""
        state = WebhookDeliveryState.SUCCEEDED if result.error is None else WebhookDeliveryState.FAILED
        next_attempt_at = now
        if result.retryable and claim.attempt_count <= len(RETRY_DELAYS):
            state = WebhookDeliveryState.PENDING
            next_attempt_at += timedelta(seconds=RETRY_DELAYS[claim.attempt_count - 1])
        with self.transaction() as session:
            session.execute(
                update(WebhookDelivery)
                .where(WebhookDelivery.event_id == claim.event_id, WebhookDelivery.target_id == claim.target_id,
                       WebhookDelivery.claim_token == claim.token, WebhookDelivery.state == WebhookDeliveryState.SENDING)
                .values(state=state, next_attempt_at=next_attempt_at, claim_token=None,
                        last_http_status=result.http_status, last_error=result.error)
            )
