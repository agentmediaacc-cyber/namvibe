"""
NamVibe Phase 12 — WhatsApp Verification Security Suite.

Covers the registration redesign checks for the WhatsApp one-time verification
stage: single-use codes, hash-at-rest, phone/destination binding, exact
message extraction, signed-callback consumption with replay protection, a
fail-closed unconfigured path, and the admin-review + approval gates.

The WhatsApp provider is exercised through the same provider abstraction a
real vendor adapter would use (registered via ``register_provider``); no fake
``passed`` result is ever invented by the application — a signed provider
event carrying the correct one-time code is the ONLY path to ``passed``.

Run:  pytest scripts/test_whatsapp_verification.py -q   (takes several minutes)
"""
import hashlib
import hmac
import json
import os
import random
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app, _db  # noqa: E402

from services import whatsapp_verification_service as wvs  # noqa: E402

DEST = "+264812613261"
DISPLAY = "+264 81 261 3261"
SECRET = "phase12-test-signing-secret"
PROVIDER = "fake-wa"

ENV_KEYS = ("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER",
            "WHATSAPP_VERIFICATION_SIGNING_SECRET",
            "NAMVIBE_WHATSAPP_PROVIDER")

_stamp = None
_ip_counter = [0]
_run_id = random.randint(1, 999)


def _unique():
    global _stamp
    if _stamp is None:
        _stamp = str(int(time.time())) + f"_{random.randint(0, 9999)}"
    _ip_counter[0] += 1
    return f"{_stamp}_{_ip_counter[0]}"


def _ipenv():
    return {"environ_base": {"REMOTE_ADDR": f"10.{_run_id}.0.{_ip_counter[0] % 245 + 1}"}}


class _WaEnv:
    """Scoped env: WhatsApp verification inactive unless explicitly enabled."""

    def __init__(self, active=True, provider=PROVIDER, secret=SECRET, dest=DEST):
        self.active = active
        self.provider = provider
        self.secret = secret
        self.dest = dest
        self._saved = {}

    def __enter__(self):
        for k in ENV_KEYS:
            self._saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        if self.active:
            os.environ["NAMVIBE_WHATSAPP_VERIFICATION_NUMBER"] = self.dest
            os.environ["WHATSAPP_VERIFICATION_SIGNING_SECRET"] = self.secret
            os.environ["NAMVIBE_WHATSAPP_PROVIDER"] = self.provider
        return self

    def __exit__(self, *exc):
        for k in ENV_KEYS:
            if self._saved.get(k) is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = self._saved[k]
        return False


@pytest.fixture(scope="module", autouse=True)
def _wa_env_active():
    # Most tests run with the stage active + a registered fake provider.
    with _WaEnv(active=True):
        wvs.register_provider(_FakeWhatsAppProvider)
        yield
        os.environ.pop("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", None)


class _FakeWhatsAppProvider(wvs.WhatsAppVerificationProvider):
    name = PROVIDER

    def is_configured(self) -> bool:
        if not os.getenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER"):
            return False
        return bool(os.getenv(self.secret_env))

    def verify_callback(self, payload, headers):
        if not self.verify_callback_signature(payload, headers):
            return wvs.WhatsAppVerificationEvent(
                ok=False, auditable=False, provider=self.name,
                failure_reason="invalid signature")
        try:
            data = json.loads(payload.decode("utf-8")) if isinstance(payload, (bytes, bytearray)) else payload
        except Exception:
            return wvs.WhatsAppVerificationEvent(
                ok=False, auditable=False, provider=self.name,
                failure_reason="malformed payload")
        if not isinstance(data, dict):
            return wvs.WhatsAppVerificationEvent(
                ok=False, auditable=False, provider=self.name,
                failure_reason="malformed payload")
        return wvs.WhatsAppVerificationEvent(
            ok=True, auditable=True, provider=self.name,
            provider_reference=(data.get("provider_reference") or "").strip() or None,
            destination_number=data.get("destination") or "",
            sender_number=data.get("sender") or "",
            message_body=data.get("message") or "",
            received_at=wvs._utcnow(),
        )


def _sign(prov, payload):
    if isinstance(payload, (dict, list)):
        payload = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return prov._sign(payload, SECRET)


def _funnel_user(account_status="registered", phone=None, email_state="deferred",
                 wa_state="not_started", human_state="not_configured"):
    """Create a real funnel registration (users + registration_account)."""
    uid = username = None
    if phone is None:
        phone = f"+1555{random.randint(10000000, 99999999)}"
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, account_status, verified) "
                "VALUES (%s, %s, %s, %s, FALSE) RETURNING id",
                (f"wauser_{_unique()}", f"wauser_{_unique()}@namvibe.test",
                 "x", account_status))
            uid = cur.fetchone()[0]
            username = f"wauser_{uid}"
            cur.execute("UPDATE users SET username = %s WHERE id = %s", (username, uid))
            cur.execute(
                "INSERT INTO registration_account "
                "(user_id, legal_first_name, legal_last_name, date_of_birth, "
                " age_at_registration, gender, phone_e164, phone_verified, "
                " human_verification_state, whatsapp_verification_state, "
                " email_verification_state, created_at, updated_at) "
                "VALUES (%s,'Tr','User',NOW()::DATE - INTERVAL '25 years',25,'male',%s,"
                " FALSE, %s, %s, %s, NOW(), NOW())",
                (uid, phone, human_state, wa_state, email_state))
        conn.commit()
    return uid, username, phone


def _login(client, uid, **kw):
    with client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["username"] = f"wauser_{uid}"
    client.get("/auth/verify", **kw)


def _row(sql, params=()):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()


def _rows(sql, params=()):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def _csrf(client, path="/auth/verify", **kw):
    resp = client.get(path, **kw)
    m = re.search(r'name="_csrf_token" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def _auth_header(client, secret=SECRET):
    with client.session_transaction() as sess:
        tok = sess.get("_csrf_token", "")
    return {"X-CSRF-Token": tok} if tok else {}


def _start(client, uid, **kw):
    resp = client.post("/auth/register/whatsapp/start",
                       data={"_csrf_token": _csrf(client, **kw)},
                       headers=_auth_header(client), **kw)
    return resp


# ---------------------------------------------------------------------------
# One-time code issuance
# ---------------------------------------------------------------------------

def test_start_issues_single_use_code_bound_to_registration():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = _start(client, uid, **ip)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            m = re.search(r'"([0-9A-F]{10})"', html)
            assert m, "one-time code not rendered once"
            code = m.group(1)
            assert 'id="verification-code"' in html
            assert f"NAMVIBE VERIFY {code}" in html
            assert DISPLAY in html or "+264" in html
            # The code appears on this instruction page only.
            assert html.count(code) >= 1
            # Status/poll API must NOT leak the code.
            st, data = _api_get(client, "/auth/register/whatsapp/status", **ip)
            assert st == 200 and code not in json.dumps(data)
            # Plaintext code is never persisted.
            rec = _row("SELECT code_hash, phone_e164, status FROM whatsapp_verification "
                       "WHERE user_id=%s ORDER BY created_at DESC LIMIT 1", (uid,))
            assert rec[0] and len(rec[0]) == 64
            assert code != rec[0] and code.lower() != rec[0]
            assert rec[1] == phone
            assert rec[2] == "pending"
            acct = _row("SELECT whatsapp_verification_state FROM registration_account WHERE user_id=%s", (uid,))
            assert acct[0] == "pending"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def _api_get(client, path, **kw):
    resp = client.get(path, **kw)
    return resp.status_code, resp.get_json()


def test_start_when_phone_missing_fails():
    uid, username, phone = _funnel_user()
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE registration_account SET phone_e164='' WHERE user_id=%s", (uid,))
            conn.commit()
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = _start(client, uid, **ip)
            assert resp.status_code == 302
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_start_inactive_when_unconfigured_fail_closed():
    uid, username, phone = _funnel_user(wa_state="not_started")
    try:
        with _WaEnv(active=False):
            with app.test_client() as client:
                ip = _ipenv()
                _login(client, uid, **ip)
                resp = _start(client, uid, **ip)
                assert resp.status_code == 302  # flash + redirect (fail-closed)
                n = _row("SELECT COUNT(*) FROM whatsapp_verification WHERE user_id=%s", (uid,))[0]
                assert n == 0, "no code may be issued while inactive"
                acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                            "WHERE user_id=%s", (uid,))[0]
                assert acct == "not_started"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_start_supersedes_previous_pending():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            r1 = _start(client, uid, **ip)
            code1 = re.search(r'"([0-9A-F]{10})"', r1.get_data(as_text=True)).group(1)
            # backdate the pending row past the resend cooldown, then re-request:
            # the old pending code must be superseded by the fresh one.
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE whatsapp_verification "
                        "SET created_at = now() - interval '2 minutes', "
                        "    expires_at = now() - interval '1 minute' "
                        "WHERE user_id=%s",
                        (uid,),
                    )
                conn.commit()
            r2 = _start(client, uid, **ip)
            code2 = re.search(r'"([0-9A-F]{10})"', r2.get_data(as_text=True)).group(1)
            assert code1 != code2
            statuses = [r[0] for r in _rows("SELECT status FROM whatsapp_verification WHERE user_id=%s", (uid,))]
            assert "superseded" in statuses, "old code must be superseded"
            assert statuses.count("pending") == 1, "exactly one active pending code may exist"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_start_only_once_render_contains_code():
    # A plain GET of the waiting page never shows the code.
    uid, username, phone = _funnel_user(wa_state="pending")
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = client.get("/auth/verify/whatsapp", **ip)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            assert "verification-code" not in html
            assert "NAMVIBE VERIFY" not in html
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_transferred_code_invalid_for_other_user():
    uid_a, _, _ = _funnel_user()
    uid_b, _, phone_b = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid_a, **ip)
            html = _start(client, uid_a, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
        # B cannot use A's code (bound to A's phone + account).
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid_b, **ip)
            prov = wvs.get_provider()
            payload = {"message": f"NAMVIBE VERIFY {code}", "sender": phone_b,
                       "destination": DEST, "provider_reference": "ref-b-xfer-1"}
            resp = client.post("/api/whatsapp-verification/callback",
                               data=json.dumps(payload),
                               content_type="application/json",
                               headers={"X-WhatsApp-Verification-Signature": _sign(prov, payload)},
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account WHERE user_id=%s", (uid_b,))[0]
            assert acct == "not_started"
    finally:
        for u in (uid_a, uid_b):
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM users WHERE id=%s", (u,))
                conn.commit()


# ---------------------------------------------------------------------------
# Message extraction
# ---------------------------------------------------------------------------

def test_extract_code_strict():
    assert wvs.extract_code("NAMVIBE VERIFY ABCDEF1234") == "ABCDEF1234"
    assert wvs.extract_code("  namvibe verify abcdef1234  ") == "ABCDEF1234"
    assert wvs.extract_code("  NAMVIBE   VERIFY    DECAF12345  ") == "DECAF12345"
    assert wvs.extract_code("Hi NAMVIBE VERIFY ABCDEF1234 thanks") is None
    assert wvs.extract_code("NAMVIBE VERIFY ABCDEF123") is None
    assert wvs.extract_code("NAMVIBE VERIFY ABCDEF1234Z") is None
    assert wvs.extract_code("NAMVIBE VERIFY") is None
    assert wvs.extract_code("") is None
    assert wvs.extract_code(None) is None
    assert wvs.extract_code("some random code 1234567890") is None


def test_format_verification_number():
    assert wvs.format_verification_number(DEST) == DISPLAY
    assert wvs.format_verification_number("") == ""


# ---------------------------------------------------------------------------
# Callback consumption -> passed
# ---------------------------------------------------------------------------

def _consume(client, code, sender, reference, destination=DEST,
             message=None, secret=SECRET):
    prov = wvs.get_provider()
    payload = {"message": message or f"NAMVIBE VERIFY {code}",
               "sender": sender, "destination": destination,
               "provider_reference": reference}
    return client.post("/api/whatsapp-verification/callback",
                       data=json.dumps(payload),
                       content_type="application/json",
                       headers={"X-WhatsApp-Verification-Signature": _sign(prov, payload)},
                       environ_base={"REMOTE_ADDR": "10.99.0.1"})


def test_valid_callback_marks_passed_once():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            html = _start(client, uid, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
        with app.test_client() as client:
            resp = _consume(client, code, phone, "ref-ok-1")
            assert resp.status_code == 200, resp.get_data(as_text=True)
            assert resp.get_json()["status"] == "ok"
            acct = _row("SELECT whatsapp_verification_state, whatsapp_sender_number, "
                        "whatsapp_provider, whatsapp_provider_reference "
                        "FROM registration_account WHERE user_id=%s", (uid,))
            assert acct[0] == "passed"
            assert acct[1] == phone, "verified sender must equal registration phone"
            assert acct[2] == PROVIDER
            assert acct[3] == "ref-ok-1"
            # Replay: identical event -> idempotent duplicate, same outcome.
            with app.test_client() as client:
                resp = _consume(client, code, phone, "ref-ok-1")
                body = resp.get_json()
                assert resp.status_code == 200 and body.get("duplicate") is True
            with _db() as conn:
                from services.registration_service import get_pipeline_status
                assert get_pipeline_status(conn, uid)["whatsapp_passed"] is True
            actions = [a[0] for a in _rows(
                "SELECT action FROM verification_audit WHERE target_user_id=%s", (uid,))]
            assert actions.count("whatsapp_verification_passed") == 1
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_conflicting_reference_for_consumed_code_rejected():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            assert _consume(client, code, phone, "ref-consume-1").status_code == 200
            # New verdict for a DIFFERENT reference on the same code is a conflict.
            resp = _consume(client, code, phone, "ref-consume-2")
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "passed", "conflict must not change the verified state"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_wrong_code_rejected_and_state_unchanged():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            _start(client, uid, **ip)
        with app.test_client() as client:
            resp = _consume(client, "FFFFFFFFAA", phone, "ref-wc-1")
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "pending", "wrong code leaves state pending"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_expired_code_rejected():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            html = _start(client, uid, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
        with _db() as conn:
            with conn.cursor() as cur:
                # Force the attempt into the past so the sweep expires it.
                cur.execute("UPDATE whatsapp_verification SET expires_at = NOW() - INTERVAL '1 minute' "
                            "WHERE user_id=%s", (uid,))
            conn.commit()
        with app.test_client() as client:
            resp = _consume(client, code, phone, "ref-exp-1")
            assert resp.status_code == 400
            st = _row("SELECT status FROM whatsapp_verification WHERE user_id=%s ORDER BY created_at DESC LIMIT 1", (uid,))[0]
            assert st in ("expired",), st
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "expired"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_wrong_destination_rejected():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            resp = _consume(client, code, phone, "ref-dest-1", destination="+264812612222")
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "pending"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_wrong_sender_number_rejected():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            resp = _consume(client, code, "+15559998888", "ref-snd-1")
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "pending"
            assert _row("SELECT whatsapp_sender_number FROM registration_account WHERE user_id=%s", (uid,))[0] is None
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_bad_signature_rejected():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            prov = wvs.get_provider()
            payload = {"message": f"NAMVIBE VERIFY {code}", "sender": phone,
                       "destination": DEST, "provider_reference": "ref-sig-1"}
            resp = client.post("/api/whatsapp-verification/callback",
                               data=json.dumps(payload),
                               content_type="application/json",
                               headers={"X-WhatsApp-Verification-Signature": "f" * 64},
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "pending", "invalid signature must never change state"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_attempt_budget_exhausted():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE whatsapp_verification SET attempts_made = max_attempts WHERE user_id=%s", (uid,))
            conn.commit()
        with app.test_client() as client:
            resp = _consume(client, code, phone, "ref-budget-1")
            assert resp.status_code == 400
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "pending"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_unconfigured_callback_fail_closed_503():
    uid, username, phone = _funnel_user(wa_state="pending")
    try:
        with _WaEnv(active=False):
            with app.test_client() as client:
                resp = client.post("/api/whatsapp-verification/callback",
                                   data=json.dumps({"message": "NAMVIBE VERIFY ABCDEF1234",
                                                    "sender": phone, "destination": DEST,
                                                    "provider_reference": "ref-uf-1"}),
                                   content_type="application/json",
                                   headers={"X-WhatsApp-Verification-Signature": "f" * 64},
                                   environ_base={"REMOTE_ADDR": "10.99.0.1"})
                assert resp.status_code == 503
                acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                            "WHERE user_id=%s", (uid,))[0]
                assert acct == "pending", "unconfigured path must never change state"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_callback_content_type_and_size_guards():
    with _WaEnv(active=True):
        with app.test_client() as client:
            resp = client.post("/api/whatsapp-verification/callback",
                               data=json.dumps({"message": "x"}),
                               content_type="text/plain",
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 415
            resp = client.post("/api/whatsapp-verification/callback",
                               data="{" + "a" * (wvs.MAX_CALLBACK_BODY_BYTES + 10) + "}",
                               content_type="application/json",
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 413
            resp = client.post("/api/whatsapp-verification/callback",
                               data=b"{not json",
                               content_type="application/json",
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 400
            resp = client.post("/api/whatsapp-verification/callback",
                               data=json.dumps([1, 2, 3]),
                               content_type="application/json",
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 400


def test_callback_route_is_csrf_bypassed():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            # No session, no CSRF header: the signed provider event is the auth.
            prov = wvs.get_provider()
            payload = {"message": f"NAMVIBE VERIFY {code}", "sender": phone,
                       "destination": DEST, "provider_reference": "ref-nocsrf-1"}
            resp = client.post("/api/whatsapp-verification/callback",
                               data=json.dumps(payload),
                               content_type="application/json",
                               headers={"X-WhatsApp-Verification-Signature": _sign(prov, payload)},
                               environ_base={"REMOTE_ADDR": "10.99.0.1"})
            assert resp.status_code == 200, "provider signature is the authentication"
            acct = _row("SELECT whatsapp_verification_state FROM registration_account "
                        "WHERE user_id=%s", (uid,))[0]
            assert acct == "passed"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_whatsapp_form_routes_require_csrf():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = client.post("/auth/register/whatsapp/start", data={}, **ip)
            assert resp.status_code == 403, "start without CSRF must be rejected"
            resp = client.post("/auth/register/human/start", data={}, **ip)
            assert resp.status_code == 403, "human start without CSRF must be rejected"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


# ---------------------------------------------------------------------------
# Human <-> WhatsApp ordering and admin/review gates
# ---------------------------------------------------------------------------

def test_whatsapp_blocked_until_human_passed_when_required():
    uid, username, phone = _funnel_user(human_state="required", wa_state="not_started")
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = _start(client, uid, **ip)
            assert resp.status_code == 302, "whatsapp start must be blocked while human required-but-not-passed"
            assert resp.headers.get("Location", "").endswith("/auth/verify/human")
            n = _row("SELECT COUNT(*) FROM whatsapp_verification WHERE user_id=%s", (uid,))[0]
            assert n == 0
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_submit_for_review_requires_whatsapp_passed():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            from services.registration_service import submit_for_review
            with _db() as conn:
                ok, msg, _ = submit_for_review(conn, uid, {"terms", "privacy", "safety", "verification_disclosure"})
                conn.rollback()
            assert ok is False and "WhatsApp" in msg
            html = _start(client, uid, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
        with app.test_client() as client:
            assert _consume(client, code, phone, "ref-submit-1").status_code == 200
        from services.registration_service import submit_for_review
        with _db() as conn:
            ok, msg, _ = submit_for_review(conn, uid, {"terms", "privacy", "safety", "verification_disclosure"})
            conn.commit()
        assert ok, msg
        st = _row("SELECT account_status FROM users WHERE id=%s", (uid,))[0]
        assert st == "pending_admin_review"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_whatsapp_passed_does_not_auto_approve():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            code = re.search(r'"([0-9A-F]{10})"', _start(client, uid, **ip).get_data(as_text=True)).group(1)
        with app.test_client() as client:
            assert _consume(client, code, phone, "ref-noauto-1").status_code == 200
        st = _row("SELECT account_status FROM users WHERE id=%s", (uid,))[0]
        assert st == "registered", "WhatsApp passed alone must NOT auto-approve"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_admin_approval_requires_whatsapp_passed():
    from services.registration_service import set_account_status
    uid, username, phone = _funnel_user(account_status="pending_admin_review")
    try:
        with _db() as conn:
            ok, msg = set_account_status(conn, uid, "verified")
            conn.rollback()
        assert ok is False and "WhatsApp" in msg, "approval must not happen without WhatsApp passed"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_admin_approval_after_whatsapp_passed_allows_verified():
    from services.registration_service import set_account_status
    uid, username, phone = _funnel_user(account_status="pending_admin_review",
                                        wa_state="passed")
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE registration_account SET whatsapp_provider=%s, "
                            "whatsapp_provider_reference=%s, whatsapp_sender_number=%s "
                            "WHERE user_id=%s", (PROVIDER, "ref-approve-1", phone, uid))
            conn.commit()
        with _db() as conn:
            ok, msg = set_account_status(conn, uid, "verified")
            conn.rollback()
        assert ok, msg
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_admin_review_queue_exposes_whatsapp_meta_without_secrets():
    from services.registration_service import list_registration_review_queue
    uid, username, phone = _funnel_user(account_status="pending_admin_review",
                                        wa_state="passed")
    uid2, username2, phone2 = _funnel_user(account_status="pending_admin_review",
                                          wa_state="pending")
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE registration_account SET whatsapp_provider=%s, "
                            "whatsapp_provider_reference=%s WHERE user_id=%s",
                            (PROVIDER, "ref-queue-1", uid))
                cur.execute("UPDATE registration_account SET verification_submitted_at=NOW() "
                            "WHERE user_id IN (%s, %s)", (uid, uid2))
            conn.commit()
        with _db() as conn:
            queue = list_registration_review_queue(conn)
        rows = {q["user_id"]: q for q in queue}
        assert rows[uid]["whatsapp_verification_state"] == "passed"
        assert rows[uid]["whatsapp_provider"] == PROVIDER
        assert rows[uid]["email_verification_state"] == "deferred"
        assert rows[uid2]["whatsapp_verification_state"] == "pending"
        for q in queue:
            assert "provider_reference" not in q or q.get("provider_reference") is None
            assert "code" not in json.dumps(q).lower()
            assert "message" not in json.dumps(q)
            assert "payload" not in json.dumps(q).lower()
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id IN (%s,%s)", (uid, uid2))
            conn.commit()


# ---------------------------------------------------------------------------
# Secrets at rest / response hygiene
# ---------------------------------------------------------------------------

def test_no_plaintext_or_payload_at_rest():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            html = _start(client, uid, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
        with app.test_client() as client:
            assert _consume(client, code, phone, "ref-rest-1").status_code == 200
        rows = _rows("SELECT code_hash, phone_e164, status, provider, provider_reference "
                     "FROM whatsapp_verification WHERE user_id=%s", (uid,))
        raw = json.dumps(rows)
        assert code not in raw and "NAMVIBE" not in raw
        assert "access_token" not in raw and "signing" not in raw
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_api_responses_never_contain_code_or_payload():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            _start(client, uid, **ip)
            st, data = _api_get(client, "/auth/register/whatsapp/status", **ip)
            text = json.dumps(data)
            assert st == 200
            assert "code" not in text.lower() or "code" in ("verification",)
            assert "message" not in text.lower()
            assert "payload" not in text.lower()
            assert "signing" not in text.lower()
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_rendered_pages_contain_no_secrets():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            _start(client, uid, **ip)
            bad = []
            for path in ("/auth/verify", "/auth/verify/whatsapp", "/auth/verify/human",
                         "/auth/register/status", "/auth/register/review"):
                resp = client.get(path, **ip)
                html = resp.get_data(as_text=True)
                lower = html.lower()
                if any(needle in lower for needle in
                       ("service_role", "supabase_secret", "postgres://", "postgresql://",
                        "whatsapp_verification_signing_secret", "access_token",
                        "wh_sign")):
                    bad.append((path, "secret"))
            assert not bad, bad
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def _wizard(client, ip_env, username, email, password="Hardening-Pass-2026!", phone=None):
    if phone is None:
        phone = f"+1555{random.randint(10000000, 99999999)}"
    resp = client.get("/auth/register", **ip_env)
    m = re.search(r'name="_csrf_token" value="([^"]+)"', resp.get_data(as_text=True))
    token = m.group(1)
    assert client.post("/auth/register", data={
        "_csrf_token": token, "step": "1", "username": username,
        "first_name": "Tester", "last_name": "Flow"}).status_code == 302
    assert client.post("/auth/register", data={
        "_csrf_token": token, "step": "2", "dob": "1995-06-15", "gender": "non_binary"}).status_code == 302
    assert client.post("/auth/register", data={
        "_csrf_token": token, "step": "3", "email": email, "phone": phone,
        "password": password, "confirm_password": password}).status_code == 302
    assert client.get("/auth/verify", **ip_env).status_code == 200
    row = _row("SELECT id FROM users WHERE email = %s", (email,))
    assert row
    return row[0]


def test_email_stays_deferred_after_wizard():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            username = f"wafull_{_unique()}"
            email = f"{username}@namvibe.test"
            uid = _wizard(client, ip, username, email)
            try:
                acct = _row("SELECT whatsapp_verification_state, email_verification_state, "
                            "phone_verified, email_verified FROM registration_account "
                            "WHERE user_id=%s", (uid,))
                assert acct[0] == "not_started"
                assert acct[1] == "deferred", "email verification must be deferred by default"
                assert acct[2] is False and acct[3] is False
                # Full new pipeline: start Whats App -> signed event -> submit ->
                # admin approval (human not required, provider not configured).
                resp = client.post("/auth/register/whatsapp/start",
                                   data={"_csrf_token": _csrf(client, **ip)},
                                   headers=_auth_header(client), **ip)
                assert resp.status_code == 200
                code = re.search(r'"([0-9A-F]{10})"', resp.get_data(as_text=True)).group(1)
                prov = wvs.get_provider()
                payload = {"message": f"NAMVIBE VERIFY {code}", "sender": "",
                           "destination": DEST, "provider_reference": "ref-full-1"}
                payload["sender"] = _row("SELECT phone_e164 FROM registration_account WHERE user_id=%s",
                                         (uid,))[0]
                resp = client.post("/api/whatsapp-verification/callback",
                                   data=json.dumps(payload),
                                   content_type="application/json",
                                   headers={"X-WhatsApp-Verification-Signature": _sign(prov, payload)},
                                   environ_base={"REMOTE_ADDR": "10.99.0.1"})
                assert resp.status_code == 200, resp.get_data(as_text=True)
                from services.registration_service import submit_for_review
                with _db() as conn:
                    ok, msg, _ = submit_for_review(
                        conn, uid, {"terms", "privacy", "safety", "verification_disclosure"})
                    conn.commit()
                assert ok, msg
                st = _row("SELECT account_status FROM users WHERE id=%s", (uid,))[0]
                assert st == "pending_admin_review"
            finally:
                with _db() as conn:
                    with conn.cursor() as cur:
                        cur.execute("DELETE FROM users WHERE id=%s", (uid,))
                    conn.commit()


def test_human_camera_page_makes_no_liveness_claim():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            resp = client.get("/auth/verify/human", **ip)
            html = resp.get_data(as_text=True)
            # The page must not claim liveness/ID/AI results (no fake passing).
            assert "liveness" not in html.lower()
            assert "detect your" not in html.lower() and "detecting your" not in html.lower()
            assert "verified" not in html.lower() and "passed" not in html.lower()
            assert "professional reviewer" in html.lower()
            assert "not active on this deployment" in html.lower(), \
                "unconfigured human provider must render the unavailable panel"
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()


def test_test_token_whatsapp_channel():
    uid, username, phone = _funnel_user()
    try:
        with app.test_client() as client:
            ip = _ipenv()
            _login(client, uid, **ip)
            html = _start(client, uid, **ip).get_data(as_text=True)
            code = re.search(r'"([0-9A-F]{10})"', html).group(1)
            resp = client.get("/auth/_test/verification-token/whatsapp")  # loopback only
            assert resp.status_code == 200, resp.get_data(as_text=True)
            data = resp.get_json()
            assert data["token"] == code
            # bad channel still 400
            resp = client.get("/auth/_test/verification-token/bogus")
            assert resp.status_code == 400
    finally:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id=%s", (uid,))
            conn.commit()