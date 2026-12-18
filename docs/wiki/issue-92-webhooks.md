# Outbound order webhooks

MESchede sends `order.created` and `order.status_changed` events for production and delivery orders. External systems can subscribe to either event. Order status follows the dashboard. `in_progress` starts with preparation, and `completed` starts when the PLC reports completion. The ERP consumes stock movements directly from RabbitMQ.

## Configure a receiver

1. Add the receiver ID to `MES_WEBHOOK_TARGETS` in the backend environment. Provide its HTTPS `url` and its own `whsec_` signing `secret`. Set `MES_WEBHOOK_CA_FILE` to the internal CA bundle path when applicable.
2. Restart the backend. Open Swagger at `/docs` from the isolated network and list receiver IDs with `GET /webhooks/subscriptions`.
3. Use `PUT /webhooks/subscriptions/{target_id}` with `{"enabled":true,"event_types":["order.created","order.status_changed"]}`. Use `GET /webhooks/subscriptions/{target_id}/deliveries` to view delivery states and errors.

MESchede stores pending deliveries in PostgreSQL and sends them in the background. The receiver verifies the Standard Webhooks headers, records `webhook-id` when processing the event, and returns a `2xx` response for an accepted event or a previously processed duplicate. Retries reuse the event ID. Receivers that track current order status can use `data.version` to apply the newest state for each `data.order_ref`.
