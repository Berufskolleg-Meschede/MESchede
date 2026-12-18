"""Anfrage eines Lager-Snapshots: liest die SPS und veröffentlicht den Bestand über RabbitMQ."""

import logging

from fastapi import APIRouter, HTTPException, Request

from app.services.storage_snapshot import PUBLISH_ERRORS, PRODUCT_FIELDS, read_and_publish, snapshot_enabled

router = APIRouter(prefix="/storage", tags=["storage"])

logger = logging.getLogger(__name__)


@router.post("/snapshot")
async def request_storage_snapshot(request: Request):
    """Veröffentlicht den aktuellen SPS-Produktbestand einmalig an das ERP; die Daten kommen über RabbitMQ."""
    if not snapshot_enabled():
        raise HTTPException(status_code=503, detail="RabbitMQ ist nicht konfiguriert (RABBITMQ_URL fehlt).")
    gateway = request.app.state.plc_storage_gateway
    try:
        snapshot = await read_and_publish(gateway)
    except PUBLISH_ERRORS as error:
        logger.warning("Lager-Snapshot auf Anfrage nicht veröffentlicht: %s", error)
        raise HTTPException(status_code=503, detail=str(error) or type(error).__name__) from error
    return {"published": len(PRODUCT_FIELDS), "observed_at": snapshot.observed_at.isoformat()}
