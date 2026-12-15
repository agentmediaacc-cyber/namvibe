"""Local, encrypted Web Push with a simulated push provider."""
import base64
import secrets
import time

import pytest
from conftest import _ensure_test_user
from services import call_push


@pytest.fixture
def device(tmp_path, monkeypatch):
    call_push.load_lib()
    monkeypatch.setenv("NAMVIBE_CALL_PUSH_ROOT", str(tmp_path))
    call_push.configure()
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization as ser
    key = ec.generate_private_key(ec.SECP256R1())
    auth = secrets.token_bytes(16)
    public = key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    subscription = {"endpoint": "https://fcm.googleapis.com/fcm/send/local-fixture",
                    "keys": {"auth": enc(auth), "p256dh": enc(public)}}
    return key, auth, subscription


def test_opt_in_and_remove(device):
    from app import app
    from scripts.test_social_identity import client_for
    user = _ensure_test_user("pushfixture")
    client = client_for(app, user, "pushfixture")
    path = "/api/calls/push"
    assert app.test_client().get(path).status_code == 401
    assert client.get(path).json["enabled"] is False
    sub = device[2]
    for invalid in ("http://fcm.googleapis.com/x", "https://invalid.example/test", "https://127.0.0.1/"):
        assert client.post(path, json=dict(sub,endpoint=invalid)).status_code == 400
    assert client.post(path, json=sub).status_code == 200
    assert client.get(path).json["enabled"] is True
    assert client.delete(path).status_code == 200
    assert client.get(path).json["enabled"] is False
    assert client.post(path, json=sub).status_code == 200
    client.post("/auth/logout")
    with call_push.storage() as db:
        assert db.execute("SELECT count(*) FROM devices").fetchone()[0] == 0


def test_encryption_expiration_and_pruning(monkeypatch, device):
    import requests
    import http_ece
    import json
    key, auth, sub = device
    call_push.enroll(17, "device", sub)
    call_push.enroll(18, "device", sub)
    assert not call_push.enabled(17, "device")
    received = []

    def deliver(session, method, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        assert url == sub["endpoint"]
        payload = http_ece.decrypt(kwargs["data"], private_key=key, auth_secret=auth, version="aes128gcm")
        received.append(json.loads(payload))
        res = requests.Response()
        res.status_code = 410
        res._content = b"expired"
        return res

    monkeypatch.setattr(requests.Session, "request", deliver)
    expiry = int(time.time()) + 45
    call_push._deliver(18, 45, expiry - 90)
    call_push._deliver(17, 45, expiry)
    assert not received
    call_push._deliver(18, 45, expiry)
    assert received == [{"call":45, "expires":expiry}]
    assert not call_push.enabled(18, "device")
