"""Lädt freigegebene Ziele und Geheimnisse aus der Deployment-Konfiguration."""

import base64
import binascii
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

import httpx


@dataclass(frozen=True)
class WebhookTarget:
    """Bindet die HTTPS-Adresse an das Signaturgeheimnis eines Empfängers."""

    url: str
    secret: bytes = field(repr=False)

    @property
    def fingerprint(self) -> str:
        """Bindet eine ausstehende Zustellung an ihre ursprüngliche Adresse."""
        return hashlib.sha256(self.url.encode()).hexdigest()


@dataclass(frozen=True)
class WebhookSettings:
    """Begrenzt die Registrierung auf einen administrierten Satz von Zielen."""

    targets: dict[str, WebhookTarget] = field(default_factory=dict)
    ca_file: str | None = None

    @classmethod
    def from_environment(cls) -> "WebhookSettings":
        """Lädt und validiert die einmalig beim Backendstart gelesene Konfiguration."""
        raw_targets = os.getenv("MES_WEBHOOK_TARGETS", "").strip() or "{}"
        try:
            entries = json.loads(raw_targets)
        except ValueError:
            raise ValueError("MES_WEBHOOK_TARGETS muss ein JSON-Objekt sein.") from None
        if not isinstance(entries, dict):
            raise ValueError("MES_WEBHOOK_TARGETS muss ein JSON-Objekt sein.")
        targets = {target_id: _target(target_id, value) for target_id, value in entries.items()}
        return cls(targets=targets, ca_file=os.getenv("MES_WEBHOOK_CA_FILE") or None)


def _target(target_id: str, entry: object) -> WebhookTarget:
    """Prüft eine feste HTTPS-Adresse und dekodiert das Signaturgeheimnis."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", target_id) or not isinstance(entry, dict):
        raise ValueError("Ungültiger Eintrag in MES_WEBHOOK_TARGETS.")
    raw_url, encoded_secret = entry.get("url"), entry.get("secret")
    if not isinstance(raw_url, str) or any(char.isspace() for char in raw_url):
        raise ValueError(f"Webhook-Ziel {target_id} benötigt eine gültige HTTPS-URL.")
    try:
        url = httpx.URL(raw_url)
    except (httpx.InvalidURL, ValueError):
        raise ValueError(f"Webhook-Ziel {target_id} benötigt eine gültige HTTPS-URL.") from None
    if url.scheme != "https" or not url.host or url.userinfo or "?" in raw_url or "#" in raw_url:
        raise ValueError(f"Webhook-Ziel {target_id} benötigt HTTPS ohne Zugangsdaten, Query oder Fragment.")
    if not isinstance(encoded_secret, str) or not encoded_secret.startswith("whsec_"):
        raise ValueError(f"Webhook-Ziel {target_id} benötigt ein Signaturgeheimnis im Format whsec_.")
    try:
        secret = base64.b64decode(encoded_secret.removeprefix("whsec_"), validate=True)
    except (ValueError, binascii.Error):
        raise ValueError(f"Webhook-Ziel {target_id} benötigt ein Base64-Signaturgeheimnis.") from None
    if not 24 <= len(secret) <= 64:
        raise ValueError(f"Das Signaturgeheimnis für Webhook-Ziel {target_id} benötigt 24 bis 64 Bytes.")
    return WebhookTarget(str(url), secret)
