# Integration view ("Vernetzung")

The frontend page `/integration` (navigation entry **Vernetzung**) shows the MES side of the ERP integration. It is read-only and only calls existing `GET` endpoints.

## What it shows

- **Readiness for ERP orders:** order admission (`GET /orders/input-context?order_type=production`; the ERP only sends orders while `available` is `true`), order worker (`GET /productionorder/queue-status`), PLC connection and freshness, and the dispatch lock (`dispatch` and `source` of `GET /productionorder/`). Each check shows the backend's reason verbatim; a summary line names every finding.
- **Orders from the ERP:** production orders whose ID starts with `ERP-FA-`, newest arrival first, with arrival (`accepted_at`), observed start and end, status and run phase, planned/good/failed quantities, and the review reason. The latest arrival is highlighted. The order ID opens the existing order detail dialog.
- **Outbound messages:** PLC storage watcher that produces the stock events since #107 (`plc_storage`: last read, last change, last error), RabbitMQ outbound backlog, last publication and last error, inbound consumer state (`GET /storage/status`), webhook targets and their last ten deliveries (`/webhooks/*`). An empty target list means `MES_WEBHOOK_TARGETS` is not set.

The page refreshes every 5 seconds. A failing endpoint only affects its own section and keeps the last loaded data visible.

## Limitations

- The MES does not log requests from the ERP. The latest arrival of an `ERP-FA-*` order is only an approximation of the last ERP contact.
- `GET /storage/status` has no outbound `configured` flag. A missing `RABBITMQ_URL` is only visible through the outbound `last_error` or missing publications. `last_published_at` resets on backend restart.

## Proxy configuration

Order data uses `/api/mes/*` (`MES_BACKEND_URL`); RabbitMQ and webhook status use `/api/*` (`BACKEND_INTERNAL_URL`). The production Compose file sets both to `http://backend:8000`.

Spec: [`docs/specs/integration-debug-view.md`](../specs/integration-debug-view.md).
