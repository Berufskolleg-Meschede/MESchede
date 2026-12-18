"""Registrierung und Zustellübersicht für Webhook-Empfänger."""

import asyncio
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from app.models.webhook import WebhookDeliveryState, WebhookEventType
from app.repositories.webhook_repository import WebhookRepository


router = APIRouter(prefix="/webhooks", tags=["webhooks"])


class EventTypeView(BaseModel):
    type: WebhookEventType
    description: str


class SubscriptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={
        "examples": [{"enabled": True, "event_types": ["order.created", "order.status_changed"]}],
    })

    enabled: bool
    event_types: set[WebhookEventType] = Field(min_length=1)


class SubscriptionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    target_id: str
    enabled: bool
    event_types: list[WebhookEventType]


class DeliveryView(BaseModel):
    event_id: str
    event_type: WebhookEventType
    occurred_at: datetime
    state: WebhookDeliveryState
    attempt_count: int
    last_http_status: int | None
    last_error: str | None


def get_webhook_repository(request: Request) -> WebhookRepository:
    repository: WebhookRepository | None = getattr(request.app.state, "webhooks", None)
    if repository is None:
        raise HTTPException(503, "Die Webhook-Verwaltung ist noch nicht gestartet.")
    return repository


async def _execute(operation, *args):
    try:
        return await asyncio.to_thread(operation, *args)
    except SQLAlchemyError as error:
        raise HTTPException(503, "Die Webhook-Daten sind derzeit nicht erreichbar.") from error


def _require_target(repository: WebhookRepository, target_id: str) -> None:
    if target_id not in repository.settings.targets:
        raise HTTPException(404, "Das Webhook-Ziel ist nicht freigegeben.")


@router.get("/event-types", response_model=list[EventTypeView])
async def event_types():
    return [
        EventTypeView(type=WebhookEventType.ORDER_CREATED, description="Produktions- oder Lieferauftrag angenommen."),
        EventTypeView(type=WebhookEventType.ORDER_STATUS_CHANGED, description="Fachlicher Auftragsstatus geändert."),
    ]


@router.get("/subscriptions", response_model=list[SubscriptionView])
async def subscriptions(repository: WebhookRepository = Depends(get_webhook_repository)):
    return await _execute(repository.subscriptions)


@router.put("/subscriptions/{target_id}", response_model=SubscriptionView)
async def put_subscription(target_id: str, payload: SubscriptionInput,
                           repository: WebhookRepository = Depends(get_webhook_repository)):
    """Aktiviert oder ändert ein Abo für eine Ziel-ID aus der Empfängerliste."""
    _require_target(repository, target_id)
    return await _execute(repository.put_subscription, target_id, payload.enabled, sorted(payload.event_types))


@router.get("/subscriptions/{target_id}/deliveries", response_model=list[DeliveryView])
async def deliveries(target_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
                     repository: WebhookRepository = Depends(get_webhook_repository)):
    _require_target(repository, target_id)
    rows = await _execute(repository.deliveries, target_id, offset, limit)
    return [DeliveryView(
        event_id=event.id, event_type=event.event_type, occurred_at=event.occurred_at, state=delivery.state,
        attempt_count=delivery.attempt_count, last_http_status=delivery.last_http_status, last_error=delivery.last_error,
    ) for delivery, event in rows]
