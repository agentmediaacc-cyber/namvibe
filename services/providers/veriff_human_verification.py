"""Veriff adapter for NamVibe's human-verification provider contract.

This module contains no vendor credentials.  It uses the official session
endpoint and webhook HMAC contract, while leaving state transitions and
replay handling to the shared NamVibe service.
"""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from services.human_verification_service import (
    HV_ERROR, HV_EXPIRED, HV_FAILED, HV_PASSED, HumanVerificationProvider,
    HumanVerificationResult, ProviderSession, HUMAN_SESSION_TTL,
    register_provider,
)
from services.providers._common import callback_base_is_safe, callback_base_url


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise URLError("redirects are not permitted for provider requests")


@register_provider
class VeriffHumanVerificationProvider(HumanVerificationProvider):
    name = "veriff"
    signature_header = "X-HMAC-SIGNATURE"
    secret_env = "VERIFF_SHARED_SECRET"

    def _config(self):
        return {
            "api_key": os.getenv("VERIFF_API_KEY", "").strip(),
            "shared_secret": os.getenv("VERIFF_SHARED_SECRET", "").strip(),
            "base_url": os.getenv("VERIFF_BASE_URL", "").strip().rstrip("/"),
        }

    def is_configured(self):
        cfg = self._config()
        parsed = urlparse(cfg["base_url"])
        try:
            base = callback_base_url()
        except (TypeError, ValueError):
            return False
        return bool(
            cfg["api_key"] and cfg["shared_secret"] and
            parsed.scheme == "https" and parsed.netloc and
            callback_base_is_safe(base)
        )

    @staticmethod
    def _canonical(raw):
        if isinstance(raw, bytes):
            return raw
        return json.dumps(raw, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def _signature(self, raw, secret):
        return hmac.new(secret.encode("utf-8"), self._canonical(raw), hashlib.sha256).hexdigest()

    def _callback_url(self):
        return callback_base_url() + "/api/human-verification/callback"

    def create_session(self, *, user_id, purpose="member_registration", ip="", **kwargs):
        if not self.is_configured():
            return ProviderSession(provider=self.name, failure_reason="Veriff is not configured")
        cfg = self._config()
        timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        body = {
            "verification": {
                "callback": self._callback_url(),
                "vendorData": f"namvibe:{user_id}",
                "timestamp": timestamp,
            }
        }
        raw = self._canonical(body)
        request = Request(
            cfg["base_url"] + "/v1/sessions", data=raw, method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-AUTH-CLIENT": cfg["api_key"],
                "X-HMAC-SIGNATURE": self._signature(raw, cfg["shared_secret"]),
            },
        )
        try:
            with build_opener(_NoRedirect).open(request, timeout=8) as response:
                if not 200 <= response.status < 300:
                    return ProviderSession(provider=self.name, failure_reason="Veriff session request rejected")
                # Veriff's /v1/sessions contract authenticates the response
                # body with the same raw-byte HMAC scheme as its signed API
                # messages.  Authenticate before parsing or trusting fields.
                response_body = response.read()
                response_client = response.headers.get("X-AUTH-CLIENT", "")
                response_signature = response.headers.get("X-HMAC-SIGNATURE", "")
                expected_signature = self._signature(response_body, cfg["shared_secret"])
                if (
                    not response_client or
                    not hmac.compare_digest(response_client, cfg["api_key"]) or
                    not response_signature or
                    not hmac.compare_digest(response_signature, expected_signature)
                ):
                    return ProviderSession(
                        provider=self.name,
                        failure_reason="Unauthenticated Veriff session response",
                    )
                parsed = json.loads(response_body.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return ProviderSession(provider=self.name, failure_reason="Veriff session request failed")

        if not isinstance(parsed, dict) or parsed.get("status") != "success":
            return ProviderSession(provider=self.name, failure_reason="Veriff session request rejected")
        verification = parsed.get("verification")
        if not isinstance(verification, dict):
            return ProviderSession(provider=self.name, failure_reason="Malformed Veriff session response")
        reference = str(verification.get("id") or "").strip()
        launch_url = str(verification.get("url") or "").strip()
        if not reference or not launch_url.startswith("https://"):
            return ProviderSession(provider=self.name, failure_reason="Incomplete Veriff session response")
        from datetime import datetime as dt, timedelta
        return ProviderSession(
            ok=True, state="pending", provider=self.name,
            session_id=reference, provider_reference=reference,
            launch_url=launch_url, expires_at=dt.now(timezone.utc) + HUMAN_SESSION_TTL,
        )

    def verify_callback(self, payload, headers, raw_body=None):
        cfg = self._config()
        raw = raw_body if raw_body is not None else self._canonical(payload)
        provided = (headers or {}).get(self.signature_header, "")
        client = (headers or {}).get("X-AUTH-CLIENT", "")
        expected = self._signature(raw, cfg["shared_secret"]) if cfg["shared_secret"] else ""
        if not provided or not expected or not hmac.compare_digest(provided, expected):
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="invalid provider signature")
        if not client or not cfg["api_key"] or not hmac.compare_digest(client, cfg["api_key"]):
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="invalid provider client")
        try:
            data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="invalid provider payload")
        verification = data.get("verification") if isinstance(data, dict) else None
        if not isinstance(verification, dict):
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="invalid provider payload")
        reference = str(verification.get("id") or "").strip()
        status = str(verification.get("status") or "").strip().lower()
        if not reference:
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="missing provider reference")
        states = {
            "approved": (HV_PASSED, True), "success": (HV_PASSED, True),
            "declined": (HV_FAILED, False), "resubmission_requested": (HV_FAILED, False),
            "expired": (HV_EXPIRED, False), "review": (HV_ERROR, False),
            "pending": (HV_ERROR, False), "submitted": (HV_ERROR, False),
            "started": (HV_ERROR, False), "created": (HV_ERROR, False),
            "abandoned": (HV_ERROR, False),
            "error": (HV_ERROR, False),
        }
        if status not in states:
            return HumanVerificationResult(provider=self.name, auditable=False,
                                           failure_reason="unsupported provider status")
        state, ok = states[status]
        return HumanVerificationResult(
            ok=ok, state=state, provider=self.name, provider_reference=reference,
            session_id=reference, auditable=True,
            metadata={"provider_event_id": str(data.get("id") or reference)},
        )
