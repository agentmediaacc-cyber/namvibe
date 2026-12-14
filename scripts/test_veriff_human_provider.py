"""Network-free contract tests for the Veriff human-verification adapter."""
import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest

from services.human_verification_service import HV_FAILED, HV_PASSED
from services.providers import veriff_human_verification as vh


SECRET = "test-veriff-shared-secret"


def _configure(monkeypatch):
    monkeypatch.setenv("HUMAN_VERIFICATION_PROVIDER", "veriff")
    monkeypatch.setenv("VERIFF_API_KEY", "test-api-key")
    monkeypatch.setenv("VERIFF_SHARED_SECRET", SECRET)
    monkeypatch.setenv("VERIFF_BASE_URL", "https://station.example.test")
    monkeypatch.setenv("APP_BASE_URL", "https://namvibe.example.test")


class _Response:
    status = 201

    def __init__(self, value, *, raw=None, headers=None, status=201):
        self.value = json.dumps(value).encode("utf-8") if raw is None else raw
        self.headers = headers or {}
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.value


class _Opener:
    def __init__(self, response):
        self.response = response
        self.request = None

    def open(self, request, timeout):
        self.request = request
        assert timeout == 8
        return self.response


def _signed(body):
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def _session_response(body, *, client="test-api-key", signature=True, status=201):
    headers = {"X-AUTH-CLIENT": client}
    if signature:
        headers["X-HMAC-SIGNATURE"] = _signed(body)
    return _Response({}, raw=body, headers=headers, status=status)


def _session_body(value):
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def test_incomplete_configuration_is_inactive(monkeypatch):
    monkeypatch.delenv("VERIFF_API_KEY", raising=False)
    monkeypatch.delenv("VERIFF_SHARED_SECRET", raising=False)
    monkeypatch.delenv("VERIFF_BASE_URL", raising=False)
    assert not vh.VeriffHumanVerificationProvider().is_configured()


def test_session_creation_sends_minimal_contract_and_normalizes_response(monkeypatch):
    _configure(monkeypatch)
    body = _session_body({"status": "success", "verification": {
        "id": "veriff-session-1", "url": "https://station.example.test/s/1"}})
    opener = _Opener(_session_response(body))
    monkeypatch.setattr(vh, "build_opener", lambda *_args: opener)
    provider = vh.VeriffHumanVerificationProvider()
    session = provider.create_session(user_id=42)
    assert session.ok is True
    assert session.provider_reference == "veriff-session-1"
    assert session.launch_url.startswith("https://")
    payload = json.loads(opener.request.data)
    assert payload["verification"]["vendorData"] == "namvibe:42"
    assert payload["verification"]["callback"].endswith("/api/human-verification/callback")
    assert "person" not in payload["verification"]


@pytest.mark.parametrize("response", [
    {"status": "success", "verification": {"id": "x", "url": "http://unsafe.test"}},
    {"status": "success", "verification": {"url": "https://example.test"}},
    {"status": "success", "verification": {"id": "x"}},
])
def test_invalid_session_response_fails_closed(monkeypatch, response):
    _configure(monkeypatch)
    body = _session_body(response)
    opener = _Opener(_session_response(body))
    monkeypatch.setattr(vh, "build_opener", lambda *_args: opener)
    result = vh.VeriffHumanVerificationProvider().create_session(user_id=42)
    assert result.ok is False


@pytest.mark.parametrize("case", [
    "missing_signature", "invalid_signature", "wrong_client", "changed_body",
    "malformed_json", "missing_id", "missing_url", "http_url",
])
def test_session_response_authentication_and_shape_fail_closed(monkeypatch, case):
    _configure(monkeypatch)
    valid = _session_body({"status": "success", "verification": {
        "id": "veriff-session-1", "url": "https://station.example.test/s/1"}})
    if case == "missing_signature":
        opener = _Opener(_session_response(valid, signature=False))
    elif case == "invalid_signature":
        opener = _Opener(_Response({}, raw=valid, headers={
            "X-AUTH-CLIENT": "test-api-key", "X-HMAC-SIGNATURE": "bad"}))
    elif case == "wrong_client":
        opener = _Opener(_session_response(valid, client="wrong-api-key"))
    elif case == "changed_body":
        signed = _signed(valid)
        changed = valid.replace(b"veriff-session-1", b"spoofed-session-1")
        opener = _Opener(_Response({}, raw=changed, headers={
            "X-AUTH-CLIENT": "test-api-key", "X-HMAC-SIGNATURE": signed}))
    elif case == "malformed_json":
        body = b"{not-json"
        opener = _Opener(_session_response(body))
    else:
        payload = {"status": "success", "verification": {
            "id": "veriff-session-1", "url": "https://station.example.test/s/1"}}
        if case == "missing_id":
            payload["verification"].pop("id")
        elif case == "missing_url":
            payload["verification"].pop("url")
        else:
            payload["verification"]["url"] = "http://unsafe.test/s/1"
        opener = _Opener(_session_response(_session_body(payload)))
    monkeypatch.setattr(vh, "build_opener", lambda *_args: opener)
    result = vh.VeriffHumanVerificationProvider().create_session(user_id=42)
    assert result.ok is False


def test_session_network_failure_fails_closed(monkeypatch):
    _configure(monkeypatch)

    class FailingOpener:
        def open(self, *_args, **_kwargs):
            raise TimeoutError("test timeout")

    monkeypatch.setattr(vh, "build_opener", lambda *_args: FailingOpener())
    assert vh.VeriffHumanVerificationProvider().create_session(user_id=42).ok is False


def test_raw_body_signature_and_status_mapping(monkeypatch):
    _configure(monkeypatch)
    provider = vh.VeriffHumanVerificationProvider()
    body = json.dumps({"id": "event-1", "verification": {
        "id": "session-1", "status": "approved"}}, separators=(",", ":")).encode()
    result = provider.verify_callback({}, {
        "X-HMAC-SIGNATURE": _signed(body),
        "X-AUTH-CLIENT": "test-api-key",
    }, raw_body=body)
    assert result.ok is True
    assert result.state == HV_PASSED
    assert result.provider_reference == "session-1"

    altered = body.replace(b"approved", b"declined")
    bad = provider.verify_callback({}, {"X-HMAC-SIGNATURE": _signed(body)}, raw_body=altered)
    assert bad.auditable is False


@pytest.mark.parametrize("status", ["declined", "resubmission_requested", "review", "pending", "expired", "abandoned"])
def test_non_success_and_unknown_statuses_never_pass(monkeypatch, status):
    _configure(monkeypatch)
    provider = vh.VeriffHumanVerificationProvider()
    body = json.dumps({"verification": {"id": "session-1", "status": status}}, separators=(",", ":")).encode()
    result = provider.verify_callback({}, {
        "X-HMAC-SIGNATURE": _signed(body), "X-AUTH-CLIENT": "test-api-key",
    }, raw_body=body)
    assert result.auditable is True
    assert result.state != HV_PASSED
    unknown = json.dumps({"verification": {"id": "session-2", "status": "future_state"}}, separators=(",", ":")).encode()
    rejected = provider.verify_callback({}, {
        "X-HMAC-SIGNATURE": _signed(unknown), "X-AUTH-CLIENT": "test-api-key",
    }, raw_body=unknown)
    assert rejected.auditable is False


def test_missing_or_invalid_signature_rejected(monkeypatch):
    _configure(monkeypatch)
    provider = vh.VeriffHumanVerificationProvider()
    body = b'{"verification":{"id":"session-1","status":"approved"}}'
    assert not provider.verify_callback({}, {}, raw_body=body).auditable
    assert not provider.verify_callback({}, {"X-HMAC-SIGNATURE": "bad"}, raw_body=body).auditable
