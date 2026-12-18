"""Sendet bestätigte Datenbankereignisse unabhängig vom SPS-Worker."""

import asyncio
import base64
import hmac
import logging
import ssl
from contextlib import asynccontextmanager, suppress

import httpx
from sqlalchemy.exc import SQLAlchemyError

from app.repositories.order_repository import utc_now
from app.repositories.webhook_repository import WebhookClaim, WebhookRepository, WebhookResult
from app.webhook_settings import WebhookTarget


logger = logging.getLogger(__name__)
REQUEST_TIMEOUT = 5.0


def signature_headers(event_id: str, timestamp: int, body: bytes, secret: bytes) -> dict[str, str]:
    """Signiert die übertragenen Bytes nach dem symmetrischen Webhook-Format."""
    signed_content = f"{event_id}.{timestamp}.".encode() + body
    signature = base64.b64encode(hmac.digest(secret, signed_content, "sha256")).decode("ascii")
    return {
        "content-type": "application/json",
        "webhook-id": event_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": f"v1,{signature}",
    }


async def send_webhook(client: httpx.AsyncClient, claim: WebhookClaim,
                       target: WebhookTarget | None) -> WebhookResult:
    """Liefert eine Zustellung mit begrenzter Dauer aus und bewertet den HTTP-Status."""
    if target is None or target.fingerprint != claim.destination_fingerprint:
        return WebhookResult(error="destination_changed")
    body = claim.body.encode("utf-8")
    headers = signature_headers(claim.event_id, int(utc_now().timestamp()), body, target.secret)
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            async with client.stream("POST", target.url, content=body, headers=headers,
                                     follow_redirects=False) as response:
                status = response.status_code
    except (TimeoutError, httpx.TimeoutException):
        return WebhookResult(error="timeout", retryable=True)
    except httpx.RequestError:
        return WebhookResult(error="connection_error", retryable=True)

    if 200 <= status < 300:
        return WebhookResult(http_status=status)
    return WebhookResult(http_status=status, error="http_error", retryable=status in {408, 429} or status >= 500)


async def _run(repository: WebhookRepository, client: httpx.AsyncClient) -> None:
    """Verarbeitet fällige Zustellungen und wartet bei leerer oder unerreichbarer Outbox."""
    while True:
        try:
            claim = await asyncio.to_thread(repository.claim, utc_now())
            if claim is not None:
                result = await send_webhook(client, claim, repository.settings.targets.get(claim.target_id))
                await asyncio.to_thread(repository.finish, claim, result, utc_now())
                continue
        except SQLAlchemyError:
            logger.warning("Webhook-Zustellungen sind vorübergehend nicht in PostgreSQL verfügbar.")
        await asyncio.sleep(1)


@asynccontextmanager
async def webhook_sender(repository: WebhookRepository):
    """Besitzt den HTTP-Client und stoppt den Hintergrundtask beim Herunterfahren."""
    if not repository.settings.targets:
        yield
        return
    ca_file = repository.settings.ca_file
    verify = ssl.create_default_context(cafile=ca_file) if ca_file else True
    async with httpx.AsyncClient(verify=verify, trust_env=False, timeout=REQUEST_TIMEOUT) as client:
        task = asyncio.create_task(_run(repository, client), name="mes-webhook-sender")
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
