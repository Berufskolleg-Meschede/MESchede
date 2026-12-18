"""Webhook-Verträge mit isoliertem PostgreSQL und simuliertem HTTPS-Empfänger."""

import asyncio
import base64
import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel

from app.domain.order_run import OrderType, RunPhase
from app.domain.plc_snapshot import PlcSnapshot
from app.main import create_app
from app.models.order_dto import ReviewRequest
from app.models.webhook import WebhookEventType
from app.repositories.order_repository import utc_now
from app.repositories.webhook_repository import LEASE_DURATION, RETRY_DELAYS, WebhookClaim, WebhookRepository, WebhookResult
from app.routers import webhooks_router
from app.services.product_result_service import ProductResultService
from app.services.run_review_service import RunReviewService
from app.settings import OrderSettings
from app.webhook_settings import WebhookSettings, WebhookTarget
from app.workers import webhook_sender
from app.workers.order_worker_host import OrderWorkerHost
from tests.order_fakes import FakeLeadership, SimulatedGateway
from tests.test_orders_api import client_for, seed_catalog


SECRET = bytes(range(32))
TARGET = WebhookTarget("https://erp.example.invalid/mes", SECRET)
SUBSCRIPTION = {"enabled": True, "event_types": ["order.created", "order.status_changed"]}


@pytest.fixture
def webhooks(order_repository):
    tables = [table for table in SQLModel.metadata.sorted_tables if table.name.startswith("webhook_")]
    SQLModel.metadata.create_all(order_repository.engine, tables=tables)
    settings = WebhookSettings(targets={
        "erp": TARGET,
        "audit": WebhookTarget("https://audit.example.invalid/mes", SECRET[::-1]),
    })
    repository = WebhookRepository(order_repository.engine, settings)
    order_repository.webhooks = repository
    return repository


@pytest.mark.parametrize("kind,endpoint", [(OrderType.PRODUCTION, "/productionorder/"), (OrderType.DELIVERY, "/deliveryorder/")])
def test_webhook_api_admission_filtering_and_dashboard_status(webhooks, order_repository, order_payload, kind, endpoint):
    client, _ = client_for(order_repository)
    client.app.state.webhooks = webhooks
    client.app.include_router(webhooks_router.router)
    assert client.get("/webhooks/event-types").status_code == 200
    assert {item["target_id"] for item in client.get("/webhooks/subscriptions").json()} == {"erp", "audit"}
    assert client.put("/webhooks/subscriptions/unknown", json=SUBSCRIPTION).status_code == 404
    assert client.put("/webhooks/subscriptions/erp",
                      json={**SUBSCRIPTION, "event_types": ["stock.updated"]}).status_code == 422
    assert client.put("/webhooks/subscriptions/erp", json=SUBSCRIPTION).status_code == 200
    assert client.put("/webhooks/subscriptions/audit",
                      json={"enabled": True, "event_types": ["order.status_changed"]}).status_code == 200

    payload = order_payload(order_id="ERP-1").model_dump(mode="json")
    response = client.post(endpoint, json=payload)
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    assert client.post(endpoint, json=payload).status_code == 202
    order_repository.reserve_next()
    order_repository.transition(run_id, RunPhase.START_PENDING)
    service = ProductResultService(order_repository, OrderSettings())
    finished = PlcSnapshot(kind, 1, 1, 5, utc_now())
    service.observe(run_id, finished)
    service.observe(run_id, finished)
    order_repository.transition(run_id, RunPhase.AWAITING_RESET)
    order_repository.transition(run_id, RunPhase.COMPLETED)

    rows = webhooks.deliveries("erp", 0, 20)
    events = [json.loads(event.body) for _, event in reversed(rows)]
    assert [event["type"] for event in events] == ["order.created", "order.status_changed", "order.status_changed"]
    assert [event["data"]["status"] for event in events] == ["pending", "in_progress", "completed"]
    assert [event["data"]["previous_status"] for event in events[1:]] == ["pending", "in_progress"]
    assert {event["data"]["order_type"] for event in events} == {kind.value}
    assert events[0]["data"]["order_ref"] == response.json()["order_ref"]
    assert {delivery.event_id for delivery, _ in webhooks.deliveries("audit", 0, 20)} == {event["id"] for event in events[1:]}
    path = "/webhooks/subscriptions/erp/deliveries"
    assert {row["event_id"] for row in client.get(path).json()} == {event["id"] for event in events}
    assert len(client.get(path, params={"limit": 1}).json()) == 1


def test_rollback_and_review_transitions(webhooks, order_repository, order_payload, monkeypatch):
    webhooks.put_subscription("erp", True, SUBSCRIPTION["event_types"])
    payload = order_payload()
    with monkeypatch.context() as patch:
        record = webhooks.record_order_event

        def fail_after_recording(*args):
            record(*args)
            raise RuntimeError("synthetic rollback")

        patch.setattr(webhooks, "record_order_event", fail_after_recording)
        with pytest.raises(RuntimeError, match="synthetic rollback"):
            order_repository.admit(OrderType.PRODUCTION, payload)
    assert order_repository.order_detail(OrderType.PRODUCTION, payload.order_id) is None
    assert not webhooks.deliveries("erp", 0, 10)

    stored = order_repository.admit(OrderType.PRODUCTION, payload)
    order_repository.reserve_next()
    order_repository.return_prepared_to_queue(stored.run.id)
    order_repository.reserve_next()
    order_repository.require_review(stored.run.id, "Testunterbrechung")
    run = order_repository.snapshot().orders[0].run
    request = ReviewRequest(request_id=uuid4(), expected_version=run.version, outcome="interrupted")
    service = RunReviewService(order_repository)
    assert service.review(run.id, request) == service.review(run.id, request)
    events = [json.loads(event.body) for _, event in reversed(webhooks.deliveries("erp", 0, 10))]
    assert [event["data"]["status"] for event in events] == [
        "pending", "in_progress", "pending", "in_progress", "review_required", "error",
    ]


def test_claim_expiry_retry_and_deactivation(webhooks, order_repository, order_payload):
    webhooks.put_subscription("erp", True, [WebhookEventType.ORDER_CREATED])
    order_repository.admit(OrderType.PRODUCTION, order_payload())
    now = utc_now()
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(webhooks.claim, [now, now]))
    claim, = [claim for claim in claims if claim is not None]
    assert claim.attempt_count == 1
    assert webhooks.claim(now + LEASE_DURATION - timedelta(seconds=1)) is None

    restarted = WebhookRepository(webhooks.engine, webhooks.settings)
    now += LEASE_DURATION
    reclaimed = restarted.claim(now)
    assert reclaimed.event_id == claim.event_id and reclaimed.body == claim.body
    assert reclaimed.token != claim.token and reclaimed.attempt_count == 2
    webhooks.finish(claim, WebhookResult(http_status=200), now)
    restarted.finish(reclaimed, WebhookResult(503, "http_error", True), now)
    assert webhooks.claim(now) is None
    now += timedelta(seconds=RETRY_DELAYS[1])
    retry = webhooks.claim(now)
    assert retry.event_id == claim.event_id and retry.attempt_count == 3

    webhooks.put_subscription("erp", False, [WebhookEventType.ORDER_CREATED])
    webhooks.finish(retry, WebhookResult(http_status=200), now)
    webhooks.put_subscription("erp", True, [WebhookEventType.ORDER_CREATED])
    assert webhooks.claim(now + LEASE_DURATION) is None
    delivery, _ = webhooks.deliveries("erp", 0, 10)[0]
    assert delivery.state == "cancelled" and delivery.attempt_count == 3


def test_retry_limit_preserves_the_order(webhooks, order_repository, order_payload):
    webhooks.put_subscription("erp", True, [WebhookEventType.ORDER_CREATED])
    stored = order_repository.admit(OrderType.PRODUCTION, order_payload())
    now = utc_now()
    for delay in RETRY_DELAYS:
        claim = webhooks.claim(now)
        webhooks.finish(claim, WebhookResult(error="timeout", retryable=True), now)
        now += timedelta(seconds=delay)
    last_claim = webhooks.claim(now)
    webhooks.finish(last_claim, WebhookResult(error="timeout", retryable=True), now)
    assert webhooks.claim(now + timedelta(days=1)) is None
    delivery, _ = webhooks.deliveries("erp", 0, 10)[0]
    assert (delivery.state, delivery.attempt_count, delivery.last_error) == ("failed", len(RETRY_DELAYS) + 1, "timeout")
    assert order_repository.reserve_next().run.id == stored.run.id


@pytest.mark.parametrize("status,error,retry", [(204, None, False), (302, "http_error", False),
                                                 (422, "http_error", False), (429, "http_error", True)])
def test_sender_uses_standard_signature_and_never_follows_redirects(status, error, retry):
    claim = WebhookClaim("evt-1", "erp", TARGET.fingerprint, "token", 1, '{"text":"Aufträge"}')
    requests = []

    def receiver(request):
        requests.append(request)
        assert str(request.url) == TARGET.url
        assert request.method == "POST" and request.content == claim.body.encode()
        timestamp = request.headers["webhook-timestamp"]
        signed = f"evt-1.{timestamp}.".encode() + request.content
        expected = base64.b64encode(hmac.new(SECRET, signed, hashlib.sha256).digest()).decode()
        assert request.headers["webhook-id"] == claim.event_id
        assert request.headers["webhook-signature"] == f"v1,{expected}"
        return httpx.Response(status, headers={"Location": "https://unused.example.invalid/"})

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(receiver), follow_redirects=True) as client:
            assert await webhook_sender.send_webhook(client, claim, TARGET) == WebhookResult(status, error, retry)
            changed = WebhookTarget("https://new.example.invalid/mes", SECRET)
            assert (await webhook_sender.send_webhook(client, claim, changed)).error == "destination_changed"

    asyncio.run(send())
    assert len(requests) == 1


def test_sender_retries_on_timeout():
    claim = WebhookClaim("evt-1", "erp", TARGET.fingerprint, "token", 1, "{}")

    def receiver(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)

    async def send():
        async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
            assert await webhook_sender.send_webhook(client, claim, TARGET) == WebhookResult(error="timeout", retryable=True)

    asyncio.run(send())


def test_configuration_validates_fixed_https_targets(monkeypatch):
    secret = "whsec_" + base64.b64encode(SECRET).decode()
    monkeypatch.setenv("MES_WEBHOOK_TARGETS", json.dumps({"erp": {"url": TARGET.url, "secret": secret}}))
    assert WebhookSettings.from_environment() == WebhookSettings(targets={"erp": TARGET})

    monkeypatch.setenv("MES_WEBHOOK_TARGETS", json.dumps({"erp": {"url": "http://erp.example.invalid", "secret": secret}}))
    with pytest.raises(ValueError, match="HTTPS"):
        WebhookSettings.from_environment()


def test_app_lifecycle_sends_order_events(webhooks, order_repository, order_payload, monkeypatch):
    seed_catalog(order_repository)
    leadership = FakeLeadership()
    leadership.owned = False
    host = OrderWorkerHost(order_repository, SimulatedGateway(), OrderSettings(), leadership)
    received: list[dict] = []
    send_webhook = webhook_sender.send_webhook

    def receiver(request):
        received.append(json.loads(request.content))
        return httpx.Response(204)

    async def send_to_test_receiver(_, claim, target):
        async with httpx.AsyncClient(transport=httpx.MockTransport(receiver)) as client:
            return await send_webhook(client, claim, target)

    monkeypatch.setattr(webhook_sender, "send_webhook", send_to_test_receiver)
    with TestClient(create_app(host, webhook_settings=webhooks.settings)) as client:
        schema = client.get("/openapi.json").json()
        assert "security" not in schema["paths"]["/webhooks/subscriptions/{target_id}"]["put"]
        assert schema["components"]["schemas"]["SubscriptionInput"]["examples"] == [SUBSCRIPTION]
        assert client.put("/webhooks/subscriptions/erp",
                          json={"enabled": True, "event_types": ["order.created"]}).status_code == 200
        for endpoint, number in (("/productionorder/", 1), ("/deliveryorder/", 2)):
            assert client.post(endpoint, json=order_payload(number).model_dump(mode="json")).status_code == 202

        async def await_deliveries():
            async with asyncio.timeout(5):
                while True:
                    rows = await asyncio.to_thread(webhooks.deliveries, "erp", 0, 10)
                    if len(rows) == 2 and all(delivery.state == "succeeded" for delivery, _ in rows):
                        return
                    await asyncio.sleep(.05)

        asyncio.run(await_deliveries())
    assert {event["data"]["order_type"] for event in received} == {"production", "delivery"}
