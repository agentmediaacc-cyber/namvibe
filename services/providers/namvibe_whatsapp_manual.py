"""First-party manual WhatsApp verification provider.

WhatsApp is opened by the member and the admin manually enters the sender
number and received code. No WhatsApp API, webhook, or external credential is
used by this provider.
"""
import os

from services.whatsapp_verification_service import (
    WhatsAppVerificationEvent,
    WhatsAppVerificationProvider,
    register_provider,
)


@register_provider
class NamVibeManualWhatsAppProvider(WhatsAppVerificationProvider):
    name = "namvibe_whatsapp_manual"
    signature_header = ""
    secret_env = ""
    requires_signature = False

    def is_configured(self) -> bool:
        from services.registration_service import validate_phone
        number = os.getenv("NAMVIBE_WHATSAPP_MANUAL_ADMIN_NUMBER", "")
        return bool(validate_phone(number)[0])

    def verify_callback(self, payload, headers, raw_body=None):
        return WhatsAppVerificationEvent(
            ok=False,
            auditable=False,
            provider=self.name,
            failure_reason="manual WhatsApp verification has no provider callback",
        )
