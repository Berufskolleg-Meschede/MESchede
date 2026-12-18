"""FastAPI-Anwendung mit einem gemeinsamen, injizierbaren Auftragsworker."""

from contextlib import asynccontextmanager
import asyncio
import logging
import os
from dataclasses import replace

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.clients.plc_order_gateway import PlcOrderGateway
from app.clients.plc_storage_gateway import PlcStorageGateway
from app.db.db import async_session_factory
from app.repositories.order_repository import OrderRepository
from app.repositories.webhook_repository import WebhookRepository
from app.routers import storage_router, productionorders_router, deliveryorders_router, orders_router, settings_router
from app.routers.analytics_router import router as analytics_router
from app.routers.plc_storage_router import router as plc_storage_router
from app.routers.storage_snapshot_router import router as storage_snapshot_router
from app.routers.webhooks_router import router as webhooks_router
from app.services import settings_service
from app.services.analytics import mark_interrupted_runs_unknown
from app.services.storage_snapshot import StorageSnapshotTrigger, snapshot_enabled
from app.services.plc_storage_events import PlcStorageWatcher
from app.settings import OrderSettings
from app.webhook_settings import WebhookSettings
from app.workers import production_queue, delivery_queue
from app.workers.order_worker_host import OrderWorkerHost
from app.workers.storage_consumer import start_storage_consumer, stop_storage_consumer
from app.workers.webhook_sender import webhook_sender


logging.basicConfig(level=logging.INFO)
logging.getLogger("opcua").setLevel(logging.WARNING)


def create_app(worker: OrderWorkerHost | None = None, storage_gateway: PlcStorageGateway | None = None,
               webhook_settings: WebhookSettings | None = None) -> FastAPI:
    """Erlaubt isolierte Testabhängigkeiten ohne eine echte PLC-Verbindung."""

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        """Setzt Services zusammen und beendet den Worker nach auslaufendem I/O."""
        webhook_config = webhook_settings if webhook_settings is not None else WebhookSettings.from_environment()
        host = worker
        if host is None:
            from app.db.session import engine

            async with async_session_factory() as session:
                configured = await settings_service.load_settings(session)
            await asyncio.to_thread(mark_interrupted_runs_unknown)
            base_settings = OrderSettings.from_environment()
            poll_interval = configured.polling_interval_ms / 1000
            settings = replace(
                base_settings,
                poll_interval_s=poll_interval,
                stale_after_s=max(base_settings.stale_after_s, poll_interval * 2),
            )
            host = OrderWorkerHost(
                OrderRepository(engine),
                PlcOrderGateway(os.getenv("OPC_UA_URL", ""), settings_provider=settings_service.get_current_settings),
                settings,
                catalog_gateway=PlcOrderGateway(os.getenv("OPC_UA_URL", ""), settings_provider=settings_service.get_current_settings),
            )
        webhooks = WebhookRepository(host.repository.engine, webhook_config)
        host.repository.webhooks = webhooks if webhook_config.targets else None
        application.state.webhooks = webhooks
        application.state.order_worker = host
        production_queue.bind_worker(host)
        delivery_queue.bind_worker(host)
        start_storage_consumer()
        gateway = storage_gateway
        if gateway is None:
            gateway = PlcStorageGateway(
                os.getenv("OPC_UA_URL", ""), settings_provider=settings_service.get_current_settings,
            )
        application.state.plc_storage_gateway = gateway
        snapshot_trigger = None
        if snapshot_enabled():
            snapshot_trigger = StorageSnapshotTrigger(gateway)
            host.on_plc_online = snapshot_trigger
        if worker is None and os.getenv("OPC_UA_URL"):
            host.storage_watcher = PlcStorageWatcher(
                host.repository.engine, gateway,
                interval_s=float(os.getenv("PLC_STORAGE_POLL_INTERVAL_S", "2")),
            )
        await host.start()
        try:
            async with webhook_sender(webhooks):
                yield
        finally:
            await host.stop()
            if snapshot_trigger is not None:
                await snapshot_trigger.stop()
            await gateway.close()
            stop_storage_consumer()

    application = FastAPI(lifespan=lifespan, docs_url=None)
    swagger_ui_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "swagger-ui")
    application.mount("/docs/assets", StaticFiles(directory=swagger_ui_dir), name="swagger-ui-assets")

    @application.get("/docs", include_in_schema=False)
    async def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url=application.openapi_url,
            title=f"{application.title} - Swagger UI",
            swagger_js_url="/docs/assets/swagger-ui-bundle.js",
            swagger_css_url="/docs/assets/swagger-ui.css",
        )

    for router in (
        storage_router.router, productionorders_router.router,
        deliveryorders_router.router, orders_router.router, settings_router.router,
        analytics_router, plc_storage_router, storage_snapshot_router, webhooks_router,
    ):
        application.include_router(router)
    return application


app = create_app()
