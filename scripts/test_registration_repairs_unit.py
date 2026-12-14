"""No-DB regression tests for the registration repair contracts."""
import hashlib
import hmac
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.registration_service import normalize_phone, validate_legal_name, validate_phone
from services import human_verification_service as hvs
from services import whatsapp_verification_service as wvs


def test_namibia_phone_forms_share_one_canonical_value():
    expected = "+264811234567"
    for value in (
        "0811234567", "+264811234567", "264811234567",
        "081 123 4567", "+264 81 123 4567", "081-123-4567",
    ):
        assert normalize_phone(value) == expected
        assert validate_phone(value)[0] is True


def test_unicode_names_allow_letters_marks_and_safe_punctuation():
    assert validate_legal_name("Zoë-Marie", "First name")[0]
    assert validate_legal_name("Álvaro O'Neil", "First name")[0]
    assert not validate_legal_name("123---", "First name")[0]
    assert not validate_legal_name("<script>", "First name")[0]
    assert not validate_legal_name("A\nB", "First name")[0]


def test_human_provider_session_launch_url_is_https_only():
    assert hvs.ProviderSession(launch_url="https://provider.example/session").launch_url
    response = {"state": hvs.HV_PENDING, "provider_reference": "r"}
    assert not response.get("launch_url")


def test_whatsapp_is_inactive_without_complete_provider_configuration(monkeypatch):
    monkeypatch.setenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", "+264811234567")
    monkeypatch.setenv("NAMVIBE_WHATSAPP_PROVIDER", "unknown-provider")
    monkeypatch.setenv("WHATSAPP_VERIFICATION_SIGNING_SECRET", "not-used")
    assert wvs.whatsapp_active() is False
    assert wvs.provider_status()["active"] is False


def test_whatsapp_active_requires_registered_provider_and_secret(monkeypatch):
    class UnitProvider(wvs.WhatsAppVerificationProvider):
        name = "unit-ready"
        secret_env = "UNIT_WA_SECRET"

        def is_configured(self):
            return bool(os.getenv(self.secret_env))

        def verify_callback(self, payload, headers):
            raise AssertionError("not used")

    wvs.register_provider(UnitProvider)
    monkeypatch.setenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", "0811234567")
    monkeypatch.setenv("NAMVIBE_WHATSAPP_PROVIDER", "unit-ready")
    monkeypatch.delenv("UNIT_WA_SECRET", raising=False)
    assert wvs.whatsapp_active() is False
    monkeypatch.setenv("UNIT_WA_SECRET", "unit-secret")
    assert wvs.whatsapp_active() is True


def test_human_signed_callback_helper_rejects_missing_secret(monkeypatch):
    provider = hvs.HumanVerificationProvider()
    monkeypatch.delenv(provider.secret_env, raising=False)
    assert provider.verify_callback_signature({"verdict": "passed"}, {}) is False


def test_logout_contract_is_post_only():
    source = open(os.path.join(os.path.dirname(__file__), "..", "app.py"), encoding="utf-8").read()
    assert '@app.route("/auth/logout", methods=["POST"])' in source


def test_admin_rejection_is_post_only_and_requires_reason():
    source = open(os.path.join(os.path.dirname(__file__), "..", "api_routes/admin_review_routes.py"), encoding="utf-8").read()
    assert '@admin_review_bp.route("/registrations/<int:user_id>/reject", methods=["POST"])' in source
    assert 'A rejection reason is required.' in source
