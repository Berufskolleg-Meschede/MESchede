"""Echte HTTP-Verträge ohne Anlagenzugriff und ohne Projektkonfiguration."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.domain.order_run import OrderType
from app.main import create_app
from app.routers import productionorders_router,deliveryorders_router,orders_router
from app.settings import OrderSettings
from app.workers.order_worker_host import OrderWorkerHost
from app.repositories.product_catalog_repository import ProductCatalogRepository
from app.models.order_input import CatalogProduct, OrderCatalog
from datetime import datetime, timezone
from tests.order_fakes import FakeLeadership,SimulatedGateway
from tests.test_order_services import running_order


def client_for(repository, *, queue_debug_delete_enabled=False):
    """Injiziert den echten Repository; GET und Reviews verbinden niemals zur PLC."""
    gateway = SimulatedGateway()
    seed_catalog(repository)
    settings = OrderSettings(queue_debug_delete_enabled=queue_debug_delete_enabled)
    host = OrderWorkerHost(repository,gateway,settings,FakeLeadership())
    host.task = MagicMock()
    host.task.done.return_value = False
    application = FastAPI()
    application.state.order_worker = host
    for router in (productionorders_router.router,deliveryorders_router.router,orders_router.router):
        application.include_router(router)
    return TestClient(application),gateway


def seed_catalog(repository):
    """Speichert ausdrücklich synthetische Produktdaten als Voraussetzung der Annahme."""
    for kind in OrderType:
        ProductCatalogRepository(repository.engine).save(kind, OrderCatalog(
            products=[CatalogProduct(product_id=1, product_text="Testprodukt")],
            capacity=33, observed_at=datetime.now(timezone.utc),
        ))


def test_pages_filter_before_pagination_and_share_global_review(order_repository,order_payload):
    stored = running_order(order_repository,order_payload(1,'1'))
    order_repository.require_review(stored.run.id,'Testunterbrechung')
    order_repository.admit(OrderType.PRODUCTION,order_payload(2,'2'))
    order_repository.admit(OrderType.DELIVERY,order_payload(3,'3'))
    client,gateway = client_for(order_repository)
    page = client.get('/productionorder/',params={'search':' 0002 ','limit':1}).json()
    assert page['filtered_total'] == 1 and page['total'] == 2
    assert page['orders'][0]['order_id'] == '2'
    assert page['summary']['review_required'] == 1
    delivery = client.get('/deliveryorder/').json()
    assert [item['order_type'] for item in delivery['orders']] == ['delivery']
    assert delivery['reviews'][0]['order_type'] == 'production'
    assert delivery['waiting'][0]['queue_position'] == 2
    overview = client.get('/orders/overview').json()
    assert overview['combined']['total'] == 3
    assert overview['dispatch']['blocked']
    assert gateway.reads == 0 and gateway.events == []


@pytest.mark.parametrize('amount',[-1,1.5,True,3])
def test_review_http_rejects_invalid_quantities(order_repository,order_payload,amount):
    stored = running_order(order_repository,order_payload())
    order_repository.require_review(stored.run.id,'Testunterbrechung')
    version = order_repository.snapshot().orders[0].run.version
    client,gateway = client_for(order_repository)
    response = client.post(f'/orders/runs/{stored.run.id}/reviews',json={
        'request_id':str(uuid4()),'expected_version':version,'outcome':'completed','good_quantity':amount,
    })
    assert response.status_code == 422
    assert order_repository.snapshot().orders[0].run.review_required
    assert gateway.events == []


def test_http_review_without_note_is_idempotent_and_keeps_reservation(order_repository,order_payload):
    stored = running_order(order_repository,order_payload())
    order_repository.require_review(stored.run.id,'Testunterbrechung')
    client,gateway = client_for(order_repository)
    payload = {'request_id':str(uuid4()),'expected_version':order_repository.snapshot().orders[0].run.version,'outcome':'completed'}
    endpoint = f'/orders/runs/{stored.run.id}/reviews'
    first = client.post(endpoint,json=payload)
    assert first.status_code == 200
    assert client.post(endpoint,json=payload).json() == first.json()
    assert client.post(endpoint,json={**payload,'request_id':str(uuid4())}).status_code == 409
    view = client.get('/productionorder/test-1').json()
    assert view['has_manual_review'] and view['good_quantity'] is None
    assert order_repository.snapshot().dispatch.active_run_id == stored.run.id
    assert gateway.events == []


def test_injected_app_lifespan_works_without_live_plc(order_repository,order_payload):
    seed_catalog(order_repository)
    gateway = SimulatedGateway()
    leadership = FakeLeadership()
    leadership.owned = False
    host = OrderWorkerHost(order_repository, gateway, OrderSettings(), leadership)
    with TestClient(create_app(host)) as client:
        response = client.post('/deliveryorder/',json=order_payload().model_dump(mode='json'))
        assert response.status_code == 202
        assert client.get('/orders/overview').json()['delivery']['pending'] == 1
    assert gateway.closed and not host.running
    assert gateway.events == []


@pytest.mark.parametrize("kind", list(OrderType))
def test_debug_delete_removes_only_the_selected_queued_order(order_repository, order_payload, kind):
    payload = order_payload(order_id="Debug / Auftrag #1")
    other_kind = OrderType.DELIVERY if kind == OrderType.PRODUCTION else OrderType.PRODUCTION
    target = order_repository.admit(kind, payload)
    other = order_repository.admit(other_kind, payload)
    client, gateway = client_for(order_repository, queue_debug_delete_enabled=True)
    collection = f"/{kind.value}order/"
    endpoint = collection + quote(payload.order_id, safe="")
    params = {"run_id": target.run.id}

    assert client.get(collection).json()["queue_debug_delete_enabled"] is True
    response = client.delete(endpoint, params=params)
    assert response.status_code == 204 and response.content == b""
    assert client.get(endpoint).status_code == 404
    assert client.get(collection).json()["waiting"] == []
    overview = client.get("/orders/overview").json()
    assert [(order["run_id"], order["queue_position"]) for order in overview["waiting"]] == [(other.run.id, 1)]

    recreated = order_repository.admit(kind, payload)
    assert recreated.run.id != target.run.id
    assert client.delete(endpoint, params=params).status_code == 404
    assert client.get(endpoint).json()["run_id"] == recreated.run.id
    assert gateway.reads == 0 and gateway.events == []


def test_debug_delete_is_disabled_by_default(order_repository, order_payload):
    target = order_repository.admit(OrderType.PRODUCTION, order_payload())
    client, _ = client_for(order_repository)
    assert client.get("/productionorder/").json()["queue_debug_delete_enabled"] is False
    assert client.delete("/productionorder/test-1", params={"run_id": target.run.id}).status_code == 404
    assert order_repository.queue_size(OrderType.PRODUCTION) == 1


def test_debug_delete_and_dispatch_cannot_both_claim_the_same_run(order_repository, order_payload):
    target = order_repository.admit(OrderType.PRODUCTION, order_payload())
    client, gateway = client_for(order_repository, queue_debug_delete_enabled=True)
    with ThreadPoolExecutor(max_workers=2) as executor:
        reservation = executor.submit(order_repository.reserve_next)
        deletion = executor.submit(client.delete, "/productionorder/test-1", params={"run_id": target.run.id})
        reserved, response = reservation.result(), deletion.result()

    snapshot = order_repository.snapshot()
    if reserved is None:
        assert response.status_code == 204 and snapshot.orders == ()
    else:
        assert response.status_code == 409
        assert snapshot.dispatch.active_run_id == target.run.id
        assert snapshot.orders[0].run.phase == "preparing"
        assert len(snapshot.orders[0].units) == 2
    assert gateway.events == []


def test_debug_delete_rejects_a_reserved_run(order_repository, order_payload):
    target = order_repository.admit(OrderType.DELIVERY, order_payload())
    order_repository.reserve_next()
    client, _ = client_for(order_repository, queue_debug_delete_enabled=True)
    assert client.delete("/deliveryorder/test-1", params={"run_id": target.run.id}).status_code == 409
    assert order_repository.snapshot().dispatch.active_run_id == target.run.id


def test_retry_cannot_recreate_a_concurrently_deleted_order_without_validation(
    order_repository, order_payload, monkeypatch,
):
    payload = order_payload()
    order_repository.admit(OrderType.PRODUCTION, payload)
    client, _ = client_for(order_repository, queue_debug_delete_enabled=True)
    detail = order_repository.order_detail

    def lookup_before_deletion(kind, order_id):
        stored, source = detail(kind, order_id)
        order_repository.delete_queued(kind, order_id, stored.run.id)
        return stored, source

    monkeypatch.setattr(order_repository, "order_detail", lookup_before_deletion)
    response = client.post("/productionorder/", json=payload.model_dump(mode="json"))
    assert response.status_code == 409
    assert order_repository.queue_size(OrderType.PRODUCTION) == 0
