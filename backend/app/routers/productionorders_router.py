"""Produktionsaufträge annehmen, lesen und in Testumgebungen löschen."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.domain.order_run import OrderType
from app.models.order_dto import OrderDetailView, OrderPageView, OrderPayload
from app.routers.order_dependencies import admit_order, delete_queued_order, execute_order_operation, get_order_worker
from app.services.order_query_service import OrderQueryService
from app.workers.order_worker_host import OrderWorkerHost


router = APIRouter(prefix="/productionorder", tags=["productionorder"])


@router.get("/", response_model=OrderPageView)
async def list_productionorders(
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    search: str = Query("", max_length=200),
    status: str | None = Query(None, pattern="^(pending|in_progress|error|completed|review_required)$"),
    worker: OrderWorkerHost = Depends(get_order_worker),
):
    """Liefert nur Produktionsaufträge mit gemeinsamer globaler Reihenfolge."""
    query = OrderQueryService(worker.repository, worker.settings)
    return await execute_order_operation(lambda: query.page(OrderType.PRODUCTION, worker.running, offset, limit, search, status))


@router.get("/queue-status")
async def get_production_queue_status(worker: OrderWorkerHost = Depends(get_order_worker)):
    """Liest Diagnosen ohne Kontakt zur PLC."""
    return await execute_order_operation(lambda: worker.diagnostics(OrderType.PRODUCTION))


@router.get("/{order_id:path}", response_model=OrderDetailView)
async def get_productionorder(order_id: str, worker: OrderWorkerHost = Depends(get_order_worker)):
    """Löst eine fachliche ID innerhalb des Produktionsbereichs auf."""
    query = OrderQueryService(worker.repository, worker.settings)
    return await execute_order_operation(lambda: query.detail(OrderType.PRODUCTION, order_id))


@router.delete("/{order_id:path}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_productionorder(order_id: str, run_id: UUID, worker: OrderWorkerHost = Depends(get_order_worker)) -> None:
    """Löscht einen noch wartenden Produktionsauftrag anhand seiner Lauf-ID."""
    await delete_queued_order(worker, OrderType.PRODUCTION, order_id, str(run_id))


@router.post("/", status_code=status.HTTP_202_ACCEPTED)
async def post_productionorder(payload: OrderPayload, worker: OrderWorkerHost = Depends(get_order_worker)):
    """Bestätigt nach Speicherung die Annahme, nicht den PLC-Start."""
    return await admit_order(worker, OrderType.PRODUCTION, payload)
