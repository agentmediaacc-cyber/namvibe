"""Network-free contract tests for the Meta WhatsApp webhook adapter."""
import hashlib
import hmac
import json

from services.providers import meta_whatsapp_verification as mw


SECRET = "test-meta-app-secret"


def _configure(monkeypatch):
    monkeypatch.setenv("NAMVIBE_WHATSAPP_PROVIDER", "meta_cloud")
    monkeypatch.setenv("META_WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("META_WHATSAPP_VERIFY_TOKEN", "test-webhook-token")
    monkeypatch.setenv("META_WHATSAPP_PHONE_NUMBER_ID", "phone-number-id")
    monkeypatch.setenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", "+264811234567")
    monkeypatch.setenv("APP_BASE_URL", "https://namvibe.example.test")


def _body(payload):
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _signature(body):
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def _message_payload(message_type="text"):
    message = {
        "id": "wamid.TEST-1",
        "from": "264811234567",
        "timestamp": "1727000000",
        "type": message_type,
    }
    if message_type == "text":
        message["text"] = {"body": "NAMVIBE VERIFY ABCDEF1234"}
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{
        "value": {"metadata": {
            "phone_number_id": "phone-number-id",
            "display_phone_number": "264812345678",
        }, "messages": [message]}, "field": "messages"
    }]}]}


def test_incomplete_configuration_is_inactive(monkeypatch):
    monkeypatch.delenv("META_WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("META_WHATSAPP_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("META_WHATSAPP_PHONE_NUMBER_ID", raising=False)
    assert not mw.MetaCloudWhatsAppProvider().is_configured()


def test_webhook_challenge_uses_constant_time_token_check(monkeypatch):
    _configure(monkeypatch)
    provider = mw.MetaCloudWhatsAppProvider()
    assert provider.verify_webhook_challenge("subscribe", "test-webhook-token")
    assert not provider.verify_webhook_challenge("subscribe", "wrong")
    assert not provider.verify_webhook_challenge("other", "test-webhook-token")


def test_valid_raw_signature_normalizes_message(monkeypatch):
    _configure(monkeypatch)
    provider = mw.MetaCloudWhatsAppProvider()
    body = _body(_message_payload())
    event = provider.verify_callback({}, {"X-Hub-Signature-256": _signature(body)}, raw_body=body)
    assert event.auditable is True
    assert event.provider == "meta_cloud"
    assert event.provider_reference == "wamid.TEST-1"
    assert event.sender_number == "+264811234567"
    assert event.destination_number == "+264812345678"
    assert event.received_at.tzinfo is not None
    assert event.received_at.utcoffset().total_seconds() == 0
    assert event.message_body == "NAMVIBE VERIFY ABCDEF1234"


def test_invalid_or_missing_signature_rejected(monkeypatch):
    _configure(monkeypatch)
    provider = mw.MetaCloudWhatsAppProvider()
    body = _body(_message_payload())
    assert not provider.verify_callback({}, {}, raw_body=body).auditable
    assert not provider.verify_callback({}, {"X-Hub-Signature-256": "sha256=bad"}, raw_body=body).auditable


def test_delivery_and_non_text_events_are_ignored_after_authentication(monkeypatch):
    _configure(monkeypatch)
    provider = mw.MetaCloudWhatsAppProvider()
    status_body = _body({"object": "whatsapp_business_account", "entry": [{"changes": [{
        "value": {"statuses": [{"id": "wamid.STATUS"}]}, "field": "messages"
    }]}]})
    status = provider.verify_callback({}, {"X-Hub-Signature-256": _signature(status_body)}, raw_body=status_body)
    assert status.ignored is True
    media_body = _body(_message_payload("image"))
    media = provider.verify_callback({}, {"X-Hub-Signature-256": _signature(media_body)}, raw_body=media_body)
    assert media.ignored is True


def test_wrong_phone_number_id_is_rejected(monkeypatch):
    _configure(monkeypatch)
    provider = mw.MetaCloudWhatsAppProvider()
    payload = _message_payload()
    payload["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "other"
    body = _body(payload)
    event = provider.verify_callback({}, {"X-Hub-Signature-256": _signature(body)}, raw_body=body)
    assert event.auditable is False
