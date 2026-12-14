"""Meta WhatsApp Cloud webhook adapter for NamVibe verification."""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone

from services.providers._common import callback_base_is_safe, callback_base_url
from services.registration_service import normalize_phone
from services.whatsapp_verification_service import (
    DEFAULT_SIGNATURE_HEADER, WhatsAppVerificationEvent,
    WhatsAppVerificationProvider, register_provider,
)


@register_provider
class MetaCloudWhatsAppProvider(WhatsAppVerificationProvider):
    name = "meta_cloud"
    signature_header = "X-Hub-Signature-256"
    secret_env = "META_WHATSAPP_APP_SECRET"

    def _config(self):
        return {
            "app_secret": os.getenv("META_WHATSAPP_APP_SECRET", "").strip(),
            "verify_token": os.getenv("META_WHATSAPP_VERIFY_TOKEN", "").strip(),
            "phone_number_id": os.getenv("META_WHATSAPP_PHONE_NUMBER_ID", "").strip(),
        }

    def is_configured(self):
        cfg = self._config()
        try:
            base = callback_base_url()
        except (TypeError, ValueError):
            return False
        return bool(cfg["app_secret"] and cfg["verify_token"] and
                    cfg["phone_number_id"] and callback_base_is_safe(base))

    def verify_webhook_challenge(self, mode, token):
        cfg = self._config()
        return bool(mode == "subscribe" and cfg["verify_token"] and token and
                    hmac.compare_digest(str(token), cfg["verify_token"]))

    @staticmethod
    def _raw(payload, raw_body):
        if raw_body is not None:
            return raw_body if isinstance(raw_body, bytes) else str(raw_body).encode("utf-8")
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def _signature_valid(self, raw_body, headers):
        secret = self._config()["app_secret"]
        provided = (headers or {}).get(self.signature_header, "")
        if not secret or not provided.startswith("sha256="):
            return False
        digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(provided, "sha256=" + digest)

    @staticmethod
    def _timestamp(value):
        try:
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        except (TypeError, ValueError, OSError, OverflowError):
            return None

    def verify_callback(self, payload, headers, raw_body=None):
        raw = self._raw(payload, raw_body)
        if not self._signature_valid(raw, headers):
            return WhatsAppVerificationEvent(provider=self.name, failure_reason="invalid provider signature")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
            return WhatsAppVerificationEvent(provider=self.name, failure_reason="invalid provider payload")
        if not isinstance(data, dict):
            return WhatsAppVerificationEvent(provider=self.name, failure_reason="invalid provider payload")

        # Meta sends status/read/delivery events alongside messages. They are
        # authenticated but irrelevant to NamVibe verification and should be
        # acknowledged without touching any account state.
        messages = []
        metadata = {}
        for entry in data.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                metadata = value.get("metadata") or metadata
                messages.extend(value.get("messages") or [])
        if not messages:
            return WhatsAppVerificationEvent(
                ok=True, auditable=True, provider=self.name, ignored=True,
            )

        message = messages[0] if isinstance(messages[0], dict) else {}
        if message.get("type") != "text" or not isinstance(message.get("text"), dict):
            return WhatsAppVerificationEvent(
                ok=True, auditable=True, provider=self.name, ignored=True,
            )
        cfg = self._config()
        if str(metadata.get("phone_number_id") or "") != cfg["phone_number_id"]:
            return WhatsAppVerificationEvent(provider=self.name,
                                             failure_reason="unexpected phone number id")
        reference = str(message.get("id") or "").strip()
        sender = normalize_phone(message.get("from") or "")
        destination = normalize_phone(
            metadata.get("display_phone_number") or metadata.get("phone_number") or "")
        body = str((message.get("text") or {}).get("body") or "")
        received_at = self._timestamp(message.get("timestamp"))
        if not reference or not sender or not destination or not body or received_at is None:
            return WhatsAppVerificationEvent(provider=self.name,
                                             failure_reason="incomplete message event")
        return WhatsAppVerificationEvent(
            ok=True, auditable=True, provider=self.name,
            provider_reference=reference, destination_number=destination,
            sender_number=sender, message_body=body, received_at=received_at,
        )
