"""Web Push for opted-in browsers on the single NamVibe application host."""
import base64
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Timer
from urllib.parse import urlsplit

log = logging.getLogger(__name__)
_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="call-alert")
_slots = BoundedSemaphore(64)


def root():
    path = Path(os.getenv("NAMVIBE_CALL_PUSH_ROOT", Path.home() / ".namvibe" / "call_push")).resolve()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def keys():
    # No key material in source, environment dumps, logs or HTTP responses.
    return json.loads((root() / "identity.json").read_text())


def load_lib():
    lib = root() / "lib"
    if lib.is_dir() and str(lib) not in sys.path:
        sys.path.append(str(lib))


def configure():
    # An isolated dependency directory avoids changes to other deployed apps.
    load_lib()
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization as ser
    from pywebpush import webpush
    path = root() / "identity.json"
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        def encode(value):
            return base64.urlsafe_b64encode(value).decode().rstrip("=")
        data = dict(public=encode(key.public_key().public_bytes(ser.Encoding.X962, ser.PublicFormat.UncompressedPoint)),
                    private=encode(key.private_bytes(ser.Encoding.DER, ser.PrivateFormat.PKCS8, ser.NoEncryption())))
        with open(path, "x", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            json.dump(data, stream)
    with storage() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS devices (
            token TEXT PRIMARY KEY, uid INTEGER NOT NULL, endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL, auth TEXT NOT NULL, updated INTEGER NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS devices_uid ON devices(uid)")


@contextmanager
def storage():
    path = root() / "devices.sqlite"
    db = sqlite3.connect(path, timeout=3)
    path.chmod(0o600)
    try:
        with db:
            yield db
    finally:
        db.close()


def validate(data):
    load_lib()
    from cryptography.hazmat.primitives.asymmetric import ec
    if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
        raise ValueError()
    endpoint = data.get("endpoint")
    if not isinstance(endpoint, str) or len(endpoint) > 3072 or not re.fullmatch(r"https://[A-Za-z0-9.\-]+/[!-~]+", endpoint):
        raise ValueError()
    parts = urlsplit(endpoint)
    if parts.fragment or not parts.hostname or parts.hostname not in {
        "fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com",
        "push.services.mozilla.com"
    } and not parts.hostname.endswith((".notify.windows.com", ".push.apple.com")):
        raise ValueError()
    def unpack(field, size):
        value = data["keys"].get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,90}={0,2}", value):
            raise ValueError()
        raw = base64.urlsafe_b64decode(value + "===")
        if len(raw) != size:
            raise ValueError()
        return raw
    unpack("auth", 16)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unpack("p256dh", 65))
    return endpoint, data["keys"]["p256dh"], data["keys"]["auth"]


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def enroll(uid, token, subscription):
    endpoint, public, auth = validate(subscription)
    with storage() as db:
        db.execute("INSERT OR REPLACE INTO devices VALUES (?,?,?,?,?,?)",
                   (fingerprint(token), uid, endpoint, public, auth, int(time.time())))
        db.execute("""DELETE FROM devices WHERE uid=? AND token NOT IN
            (SELECT token FROM devices WHERE uid=? ORDER BY updated DESC,rowid DESC LIMIT 8)""", (uid, uid))


def revoke(token):
    if token:
        with storage() as db:
            db.execute("DELETE FROM devices WHERE token=?", (fingerprint(token),))


def enabled(uid, token):
    if not token:
        return False
    with storage() as db:
        return bool(db.execute("SELECT 1 FROM devices WHERE uid=? AND token=?", (uid, fingerprint(token))).fetchone())


def _send_device(uid, token, call_id, expires, call_type=None):
    # Resolve the current subscription at send time so logout cancels pending tests.
    with storage() as db:
        row = db.execute("SELECT endpoint,p256dh,auth FROM devices WHERE uid=? AND token=?",
                         (uid, token)).fetchone()
    if not row or expires <= time.time():
        return
    endpoint, public, auth = row
    load_lib()
    from pywebpush import webpush, WebPushException
    import requests

    class ProviderSession(requests.Session):
        def request(self, *args, **kwargs):
            kwargs["allow_redirects"] = False
            return super().request(*args, **kwargs)

    ttl = min(45, int(expires - time.time()))
    if ttl <= 0:
        return
    payload = {"test": True} if call_id is None else {"call": call_id}
    payload["expires"] = expires
    if call_id is not None and call_type in ("voice","video","group"):
        payload["call_type"] = call_type
    topic = "nv-device-test" if call_id is None else "nv-call-" + str(call_id)
    try:
        with ProviderSession() as client:
            response = webpush(subscription_info={"endpoint": endpoint, "keys": {"p256dh": public, "auth": auth}},
                data=json.dumps(payload), ttl=ttl, timeout=5,
                vapid_private_key=keys()["private"], vapid_claims={"sub": "https://namvibe.com"},
                headers={"Urgency": "high", "Topic": topic}, requests_session=client)
            if not 200 <= response.status_code < 300:
                log.warning("Call push declined (%s)", response.status_code)
    except WebPushException as error:
        status = getattr(error.response, "status_code", None)
        if status in (404, 410):
            with storage() as db:
                db.execute("DELETE FROM devices WHERE token=? AND endpoint=? AND uid=?", (token, endpoint, uid))
        else:
            log.warning("Call push declined (%s)", status)
    except Exception as exc:
        log.warning("Call notification failed (%s)", type(exc).__name__)


def _deliver(uid, call_id, expires, call_type=None):
    kind_args = (call_type,) if call_type is not None else ()
    with storage() as db:
        tokens = db.execute("SELECT token FROM devices WHERE uid=? ORDER BY updated DESC", (uid,)).fetchall()
    if len(tokens) < 2:
        if tokens:
            _send_device(uid, tokens[0][0], call_id, expires, *kind_args)
        return
    # Separate from the dispatch pool so a slow provider cannot stall other devices.
    jobs = [_devices.submit(_send_device, uid, token, call_id, expires, *kind_args) for (token,) in tokens]
    for job in jobs:
        job.result()


_devices = ThreadPoolExecutor(max_workers=8, thread_name_prefix="call-device")
_test_slots = BoundedSemaphore(12)


def schedule_test(uid, token):
    if not enabled(uid, token) or not _test_slots.acquire(blocking=False):
        return False
    device = fingerprint(token)

    def send():
        try:
            _send_device(uid, device, None, int(time.time()) + 45)
        except Exception as exc:
            log.warning("Device test unavailable (%s)", type(exc).__name__)
        finally:
            _test_slots.release()

    timer = Timer(15, send)
    timer.daemon = True
    timer.start()
    return True


def notify(uid, call_id, call_type=None):
    expires = int(time.time()) + 45
    if not _slots.acquire(blocking=False):
        log.warning("Call notification queue full")
        return
    def send():
        try:
            _deliver(uid, call_id, expires, call_type)
        except Exception as exc:
            log.warning("Call notification unavailable (%s)", type(exc).__name__)
        finally:
            _slots.release()
    try:
        _workers.submit(send)
    except RuntimeError:
        _slots.release()
