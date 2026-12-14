"""First-party NamVibe human-verification provider.

The provider owns no camera data and has no external API.  Challenge state is
created and consumed by ``human_verification_service``.  This adapter exists
to keep the existing provider seam intact and deliberately reports itself as
configured only when the local challenge feature is enabled.
"""
import os
import secrets
from datetime import datetime, timedelta, timezone

from services.human_verification_service import (
    HV_ERROR,
    HV_NOT_CONFIGURED,
    HumanVerificationProvider,
    HumanVerificationResult,
    ProviderSession,
    register_provider,
)


@register_provider
class NamVibeHumanVerificationProvider(HumanVerificationProvider):
    name = "namvibe_human"
    signature_header = "X-NamVibe-Human-Signature"
    secret_env = "NAMVIBE_HUMAN_INTERNAL_SECRET"

    def is_configured(self) -> bool:
        return os.getenv("NAMVIBE_HUMAN_ENABLED", "1").strip().lower() not in {
            "0", "false", "no", "off"
        }

    def create_session(self, *, user_id, purpose="member_registration", ip="", **kwargs):
        if not self.is_configured():
            return ProviderSession(
                ok=False, state=HV_NOT_CONFIGURED, provider=self.name,
                failure_reason="NamVibe human verification is disabled",
            )
        ttl = max(60, min(int(os.getenv("NAMVIBE_HUMAN_SESSION_TTL_SECONDS", "180")), 600))
        reference = "nhv_" + secrets.token_urlsafe(18)
        now = datetime.now(timezone.utc)
        return ProviderSession(
            ok=True,
            state="pending",
            provider=self.name,
            session_id=reference,
            provider_reference=reference,
            expires_at=now + timedelta(seconds=ttl),
        )

    def verify_callback(self, payload, headers, raw_body=None):
        # There is no external callback for the first-party provider.  Browser
        # evidence is accepted only by the server-side challenge endpoints.
        return HumanVerificationResult(
            ok=False,
            state=HV_ERROR,
            provider=self.name,
            auditable=False,
            failure_reason="first-party human verification has no provider callback",
        )
