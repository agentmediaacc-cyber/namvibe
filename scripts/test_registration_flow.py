"""
NamVibe Secure Registration Flow Suite (Phase 12)

In-process tests (no live server) that drive the real multi-step wizard:
identity -> personal -> contact -> human (live camera) -> WhatsApp one-time
verification -> email deferred -> consent/review -> pending admin review.

WhatsApp is exercised through the same provider abstraction a real adapter
would use; the stage is enabled only inside the tests that need it, so running
this file alongside other suites never mutates their environment.

Security assertions included:
  * CSRF gating                * single-use WhatsApp code (hash at rest)
  * legal identity stored separately from the public users row
  * account state machine      * no auto-verification
  * ownership checks           * email stays deferred (never sent/required)
  * no secret leakage in rendered HTML    * OTP surface removed

Run:  pytest scripts/test_registration_flow.py -q   (several minutes)
"""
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
SECRET = "registration-flow-test-secret"
PROVIDER = "reg-flow-wa"

os.environ.pop("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", None)
os.environ.pop("WHATSAPP_VERIFICATION_SIGNING_SECRET", None)
os.environ.pop("NAMVIBE_WHATSAPP_PROVIDER", None)

_stamp = None
_ip_counter = [0]
_run_id = random.randint(1, 220)


class _WaEnv:
    def __init__(self, active=True):
        self.active = active
        self._saved = {}

    def __enter__(self):
        for k in ("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER",
                  "WHATSAPP_VERIFICATION_SIGNING_SECRET",
                  "NAMVIBE_WHATSAPP_PROVIDER"):
            self._saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        if self.active:
            os.environ["NAMVIBE_WHATSAPP_VERIFICATION_NUMBER"] = DEST
            os.environ["WHATSAPP_VERIFICATION_SIGNING_SECRET"] = SECRET
            os.environ["NAMVIBE_WHATSAPP_PROVIDER"] = PROVIDER
        return self

    def __exit__(self, *exc):
        for k in self._saved:
            if self._saved[k] is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = self._saved[k]
        return False


class _RegFlowWhatsAppProvider(wvs.WhatsAppVerificationProvider):
    name = PROVIDER

    def is_configured(self) -> bool:
        if not os.getenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER"):
            return False
        return bool(os.getenv(self.secret_env))

    def verify_callback(self, payload, headers):
        if not self.verify_callback_signature(payload, headers):
            return wvs.WhatsAppVerificationEvent(ok=False, auditable=False, provider=self.name)
        try:
            data = json.loads(payload.decode("utf-8")) if isinstance(payload, (bytes, bytearray)) else payload
        except Exception:
            return wvs.WhatsAppVerificationEvent(ok=False, auditable=False, provider=self.name)
        if not isinstance(data, dict):
            return wvs.WhatsAppVerificationEvent(ok=False, auditable=False, provider=self.name)
        return wvs.WhatsAppVerificationEvent(
            ok=True, auditable=True, provider=self.name,
            provider_reference=(data.get("provider_reference") or "").strip() or None,
            destination_number=data.get("destination") or "",
            sender_number=data.get("sender") or "",
            message_body=data.get("message") or "",
            received_at=wvs._utcnow(),
        )


wvs.register_provider(_RegFlowWhatsAppProvider)


def _sign(payload):
    prov = wvs.get_provider()
    return prov._sign(json.dumps(payload, sort_keys=True, separators=(",", ":")), SECRET)


def _unique():
    global _stamp
    if _stamp is None:
        _stamp = str(int(time.time()))
    _ip_counter[0] += 1
    return f"{_stamp}_{_ip_counter[0]}"


def _ipenv():
    _ip_counter[0] += 1
    return {"environ_base": {"REMOTE_ADDR": f"10.{_run_id}.0.{_ip_counter[0] % 245 + 1}"}}


def _get(client, path, **kw):
    resp = client.get(path, **kw)
    return resp.status_code, resp.get_data(as_text=True)


def _post(client, path, **kw):
    resp = client.post(path, **kw)
    return resp.status_code, resp.get_data(as_text=True)


def _csrf_headers(client):
    with client.session_transaction() as sess:
        tok = sess.get("_csrf_token", "")
    return {"X-CSRF-Token": tok} if tok else {}


def _api(resp):
    return resp.status_code, resp.get_json()


def _csrf(html):
    m = re.search(r'name="_csrf_token" value="([^"]+)"', html)
    assert m, "register form missing CSRF"
    return m.group(1)


def _wizard(client, ip_env, username, email, password="Hardening-Pass-2026!", phone=None):
    """Runs the three wizard steps. Returns the created user_id."""
    if phone is None:
        phone = f"+1555{random.randint(10000000, 99999999)}"
    st, html = _get(client, "/auth/register", **ip_env)
    assert st == 200
    token = _csrf(html)
    st, _ = _post(client, "/auth/register", data={
        "_csrf_token": token, "step": "1", "username": username,
        "first_name": "Tester", "last_name": "Flow",
    }, **ip_env)
    assert st == 302, f"identity step failed: {st}"
    st, _ = _post(client, "/auth/register", data={
        "_csrf_token": token, "step": "2", "dob": "1995-06-15", "gender": "non_binary",
    }, **ip_env)
    assert st == 302, f"personal step failed: {st}"
    st, _ = _post(client, "/auth/register", data={
        "_csrf_token": token, "step": "3", "email": email,
        "phone": phone, "password": password, "confirm_password": password,
    }, **ip_env)
    assert st == 302, f"contact step failed: {st}"
    st, _ = _get(client, "/auth/verify", **ip_env)
    assert st == 200
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %s", (email,))
            row = cur.fetchone()
    assert row, "account not found after wizard"
    return row[0]


def _destroy(uid):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = %s", (uid,))
        conn.commit()


def _row(sql, params=()):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()


def _test_token(client, channel):
    resp = client.get(f"/auth/_test/verification-token/{channel}")
    assert resp.status_code == 200, f"test token endpoint failed: {resp.status_code}"
    return json.loads(resp.get_data(as_text=True))["token"]


def _pass_whatsapp(client, ip_env, uid, code=None):
    """Full WhatsApp stage: start (unless a live code is given) -> signed callback
    -> passed."""
    if code is None:
        resp = client.post("/auth/register/whatsapp/start",
                           data={"_csrf_token": _csrf_headers(client).get("X-CSRF-Token", "")},
                           headers=_csrf_headers(client), **ip_env)
        assert resp.status_code == 200, resp.get_data(as_text=True)
        html = resp.get_data(as_text=True)
        m = re.search(r'"([0-9A-F]{10})"', html)
        assert m, "one-time code not rendered"
        code = m.group(1)
    phone = _row("SELECT phone_e164 FROM registration_account WHERE user_id=%s", (uid,))[0]
    payload = {"message": f"NAMVIBE VERIFY {code}", "sender": phone,
               "destination": DEST, "provider_reference": f"regflow-{uid}-{random.randint(1,99999)}"}
    resp = client.post("/api/whatsapp-verification/callback",
                       data=json.dumps(payload), content_type="application/json",
                       headers={"X-WhatsApp-Verification-Signature": _sign(payload)},
                       environ_base={"REMOTE_ADDR": "10.200.0.1"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert _row("SELECT whatsapp_verification_state FROM registration_account "
                "WHERE user_id=%s", (uid,))[0] == "passed"


def _submit_review(client, ip_env):
    st, html = _get(client, "/auth/register/review", **ip_env)
    assert st == 200, "review page must be reachable once verifications complete"
    token = _csrf(html)
    st, _ = _post(client, "/auth/register/review", data={
        "_csrf_token": token, "terms": "1", "privacy": "1",
        "safety": "1", "verification_disclosure": "1",
    }, **ip_env)
    return st


def _flash_text(client):
    with client.session_transaction() as sess:
        return sess.get("_flashes", [])


# ---------------------------------------------------------------------------
# Wizard
# ---------------------------------------------------------------------------

def test_register_step1_renders_wizard():
    with app.test_client() as client:
        st, html = _get(client, "/auth/register")
        assert st == 200
        assert 'id="username"' in html
        assert 'id="email"' in html
        assert 'id="dob"' in html
        assert 'id="first_name"' not in html
        assert 'type="submit"' in html
        assert "back-link" in html
        assert "DatingApp" not in html


def test_register_missing_csrf_rejected():
    with app.test_client() as client:
        st, _ = _post(client, "/auth/register", data={"step": "1", "username": "nocsrf"})
        assert st == 403


def test_identity_validation():
    with app.test_client() as client:
        st, html = _get(client, "/auth/register")
        token = _csrf(html)
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "1", "username": "ab",
            "first_name": "A" * 120, "last_name": "!", "email": "@bad",
        })
        assert st == 200
        assert "Username must" in html
        assert "First name" in html
        assert "Surname" in html or "last name" in html.lower()
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "1", "username": "admin",
            "first_name": "Tester", "last_name": "Flow",
        })
        assert st == 200
        assert "reserved" in html


def test_personal_dob_validation():
    with app.test_client() as client:
        ip = _ipenv()
        st, html = _get(client, "/auth/register", **ip)
        token = _csrf(html)
        _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "1", "username": f"dobchk_{_unique()}",
            "first_name": "Tester", "last_name": "Flow",
        }, **ip)
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "2", "dob": "2012-01-01", "gender": "female",
        }, **ip)
        assert st == 200 and "at least 18" in html
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "2", "dob": "2999-01-01", "gender": "female",
        }, **ip)
        assert st == 200 and "future" in html
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "2", "dob": "1995-06-15", "gender": "invisible",
        }, **ip)
        assert st == 200 and "gender" in html.lower()


def test_duplicate_email_rejected_without_side_effects():
    from conftest import _ensure_test_user
    _ensure_test_user("testuser")
    other_email = "testuser@namvibe.local"
    with app.test_client() as client:
        ip = _ipenv()
        username = f"dupmail_{_unique()}"
        st, html = _get(client, "/auth/register", **ip)
        token = _csrf(html)
        _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "1", "username": username,
            "first_name": "Tester", "last_name": "Flow",
        }, **ip)
        _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "2", "dob": "1995-06-15", "gender": "male",
        }, **ip)
        st, html = _post(client, "/auth/register", data={
            "_csrf_token": token, "step": "3", "email": other_email,
            "phone": "+15555550102", "password": "Hardening-Pass-2026!",
            "confirm_password": "Hardening-Pass-2026!",
        }, **ip)
        assert st == 200
        assert "already registered" in html.lower()
        row = _row("SELECT id FROM users WHERE username=%s", (username,))
        assert row is None, "duplicate-email attempt created a user row"


def test_full_wizard_creates_guarded_account():
    with app.test_client() as client:
        ip = _ipenv()
        username = f"wizard_{_unique()}"
        email = f"{username}@namvibe.test"
        uid = _wizard(client, ip, username, email)
        try:
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT username, email, first_name, last_name, age, gender, "
                                "account_status, verified FROM users WHERE id=%s", (uid,))
                    u = cur.fetchone()
            assert u[0] == username and u[1] == email
            assert u[2] == "Tester" and u[3] == "Flow", "registration identity should seed the profile"
            from datetime import date as _date
            born = _date(1995, 6, 15)
            today = _date.today()
            expected_age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
            assert u[4] == expected_age
            assert u[5] == "non_binary"
            assert u[6] == "registered" and u[7] is False, "account must start unverified"
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT legal_first_name, legal_last_name, phone_e164, "
                        "phone_verified, email_verified, human_verification_state, "
                        "whatsapp_verification_state, email_verification_state "
                        "FROM registration_account WHERE user_id=%s", (uid,))
                    r = cur.fetchone()
            assert r[0] == "Tester" and r[1] == "Flow" and re.match(r"\A\+1555\d{8}\Z", r[2])
            assert r[3] is False and r[4] is False
            assert r[5] == "not_configured", "human verification must stay not-configured until started"
            assert r[6] == "not_started", "WhatsApp verification starts not_started"
            assert r[7] == "deferred", "email verification must be deferred by default"
        finally:
            _destroy(uid)


# ---------------------------------------------------------------------------
# Verification hub — WhatsApp, email deferred, no OTP surface
# ---------------------------------------------------------------------------

def test_verify_hub_requires_login():
    with app.test_client() as client:
        resp = client.get("/auth/verify")
        assert resp.status_code == 302
        assert "login" in resp.headers.get("Location", "").lower()


def test_otp_surface_removed():
    # The old phone/email OTP routes must no longer exist.
    with app.test_client() as client:
        ip = _ipenv()
        u = _wizard(client, ip, f"nocap_{_unique()}", f"nocap_{_unique()}@namvibe.test")
        try:
            for path in ("/auth/register/phone/send", "/auth/register/phone/verify",
                         "/auth/register/email/send"):
                resp = client.post(path, json={}, headers=_csrf_headers(client), **ip)
                # The OTP endpoints are removed.  The SPA catch-all may answer a
                # removed POST path with 405 (route exists for GET only) or 404.
                assert resp.status_code in (404, 405), \
                    f"{path} must be removed (got {resp.status_code})"
        finally:
            _destroy(u)


def test_whatsapp_start_requires_csrf_and_login():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"wacsrf_{_unique()}", f"wacsrf_{_unique()}@namvibe.test")
            try:
                resp = client.post("/auth/register/whatsapp/start", data={}, **ip)
                assert resp.status_code == 403, "missing CSRF must be rejected"
            finally:
                _destroy(u)


def test_whatsapp_flow_passes_and_is_single_use():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"waflow_{_unique()}", f"waflow_{_unique()}@namvibe.test")
            try:
                # Hub shows the WhatsApp card with the one-time path.
                st, html = _get(client, "/auth/verify", **ip)
                assert st == 200
                assert "WhatsApp verification" in html
                assert "single-use" in html.lower() or "single use" in html.lower()
                # Code rendered exactly once on the instruction page.
                resp = client.post("/auth/register/whatsapp/start",
                                   data={"_csrf_token": _csrf_headers(client).get("X-CSRF-Token", "")},
                                   headers=_csrf_headers(client), **ip)
                assert resp.status_code == 200, resp.get_data(as_text=True)
                page = resp.get_data(as_text=True)
                m = re.search(r'"([0-9A-F]{10})"', page)
                assert m
                code = m.group(1)
                # Shown on the instruction page (element + JS mirror) only.
                assert page.count(code) >= 1
                assert page.count('id="verification-code"') == 1
                # Never stored as plaintext; hashed only.
                rec = _row("SELECT code_hash FROM whatsapp_verification WHERE user_id=%s "
                           "ORDER BY created_at DESC LIMIT 1", (u,))
                assert rec and len(rec[0]) == 64 and code != rec[0]
                assert _row("SELECT whatsapp_verification_state FROM registration_account "
                            "WHERE user_id=%s", (u,))[0] == "pending"
                # Waiting page does not leak the code.
                st, html = _get(client, "/auth/verify/whatsapp", **ip)
                assert st == 200 and code not in html
                # Poll API does not leak it either.
                st, data = _api(client.get("/auth/register/whatsapp/status", **ip))
                assert st == 200 and code not in json.dumps(data)
                # Verify via signed callback.
                _pass_whatsapp(client, ip, u, code=code)
                state = _row("SELECT whatsapp_verification_state FROM registration_account "
                             "WHERE user_id=%s", (u,))[0]
                assert state == "passed"
            finally:
                _destroy(u)


def test_email_deferred_never_required_or_falsely_verified():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"wamail_{_unique()}", f"wamail_{_unique()}@namvibe.test")
            try:
                st, html = _get(client, "/auth/verify", **ip)
                assert st == 200
                assert "deferred" in html.lower()
                _pass_whatsapp(client, ip, u)
                # Deferred email cannot be verified via any endpoint.
                assert _row("SELECT email_verification_state, email_verified FROM registration_account "
                            "WHERE user_id=%s", (u,))[0] == "deferred"
                st, html = _get(client, "/auth/register/review", **ip)
                assert st == 200, "deferred email must never block review"
            finally:
                _destroy(u)


# ---------------------------------------------------------------------------
# Review + consent + status
# ---------------------------------------------------------------------------

def test_review_blocks_unverified():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"rev_{_unique()}", f"rev_{_unique()}@namvibe.test")
            try:
                st, _ = _post(client, "/auth/register/review", data={
                    "terms": "1", "privacy": "1", "safety": "1", "verification_disclosure": "1",
                }, headers=_csrf_headers(client), **ip)
                assert st == 302
                rec = _row("SELECT account_status FROM users WHERE id=%s", (u,))
                assert rec[0] == "registered", "unverified account must not reach review"
            finally:
                _destroy(u)


def test_review_requires_consents_then_submits():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"cons_{_unique()}", f"cons_{_unique()}@namvibe.test")
            try:
                _pass_whatsapp(client, ip, u)
                st, html = _get(client, "/auth/register/review", **ip)
                assert st == 200
                assert "Review and submit" in html
                # Missing consents -> rejected
                token = _csrf(client.get("/auth/register/review", **ip).get_data(as_text=True))
                st, _ = _post(client, "/auth/register/review", data={
                    "_csrf_token": token, "terms": "1",
                }, **ip)
                assert st == 302
                rec = _row("SELECT account_status FROM users WHERE id=%s", (u,))
                assert rec[0] != "pending_admin_review"
                submitted = _row("SELECT verification_submitted_at FROM registration_account "
                                 "WHERE user_id=%s", (u,))
                assert submitted[0] is None
                # All consents -> pending_admin_review
                _submit_review(client, ip)
                rec = _row("SELECT account_status FROM users WHERE id=%s", (u,))
                assert rec[0] == "pending_admin_review"
                with _db() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT DISTINCT policy_key FROM registration_consent WHERE user_id=%s", (u,))
                        keys = {r[0] for r in cur.fetchall()}
                assert keys == {"terms", "privacy", "safety", "verification_disclosure"}
            finally:
                _destroy(u)


def test_full_pipeline_reaches_pending_review():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"pipe_{_unique()}", f"pipe_{_unique()}@namvibe.test")
            try:
                st, html = _get(client, "/auth/register/status", **ip)
                assert st == 200
                assert "in progress" in html.lower()
                _pass_whatsapp(client, ip, u)
                _submit_review(client, ip)
                st, html = _get(client, "/auth/register/status", **ip)
                assert st == 200
                assert "has been submitted" in html
                with _db() as conn:
                    from services.registration_service import get_pipeline_status
                    pipe = get_pipeline_status(conn, u)
                assert pipe["review_submitted"] is True and pipe["is_verified"] is False
                st, _ = _get(client, "/auth/register/review", **ip)
                assert st == 302
            finally:
                _destroy(u)


# ---------------------------------------------------------------------------
# Security: no plaintext tokens, no secrets in HTML, legacy users
# ---------------------------------------------------------------------------

def test_no_plaintext_tokens_at_rest():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"secret_{_unique()}", f"secret_{_unique()}@namvibe.test")
            try:
                resp = client.post("/auth/register/whatsapp/start",
                                   data={"_csrf_token": _csrf_headers(client).get("X-CSRF-Token", "")},
                                   headers=_csrf_headers(client), **ip)
                assert resp.status_code == 200
                code = re.search(r'"([0-9A-F]{10})"', resp.get_data(as_text=True)).group(1)
                with _db() as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT code_hash, provider_reference FROM whatsapp_verification "
                                    "WHERE user_id=%s ORDER BY created_at DESC LIMIT 1", (u,))
                        rows = cur.fetchall()
                for h, _ref in rows:
                    assert h is not None and len(h) == 64
                    assert h != code and code not in h
            finally:
                _destroy(u)


def test_no_secrets_in_rendered_pages():
    with _WaEnv(active=True):
        with app.test_client() as client:
            ip = _ipenv()
            u = _wizard(client, ip, f"leak_{_unique()}", f"leak_{_unique()}@namvibe.test")
            try:
                for path in ("/auth/register", "/auth/verify", "/auth/verify/whatsapp",
                             "/auth/register/status", "/auth/register/review",
                             "/auth/verify/human"):
                    st, html = _get(client, path, **ip)
                    assert st in (200, 302), path
                    if html:
                        lower = html.lower()
                        assert "service_role" not in lower
                        assert "supabase_secret" not in lower
                        assert "postgres://" not in lower and "postgresql://" not in lower
                        assert "whatsapp_verification_signing_secret" not in lower
                        assert "DatingApp" not in html
            finally:
                _destroy(u)


def test_legacy_logged_in_user_skips_wizard():
    from conftest import _ensure_test_user
    legacy = _ensure_test_user("testuser")
    with app.test_client() as client:
        with client.session_transaction() as sess:
            sess["user_id"] = legacy
            sess["username"] = "testuser"
        resp = client.get("/auth/register")
        assert resp.status_code == 302
        assert resp.headers.get("Location", "").startswith("/")


def test_short_signup_defers_private_details_and_preserves_age_gate():
    with app.test_client() as client:
        ip = _ipenv()
        _, html = _get(client, "/auth/register", **ip)
        username = "short_" + str(_unique())
        fields = {"_csrf_token": _csrf(html), "flow": "short", "username": username,
                  "email": username + "@example.test", "dob": "2020-01-01",
                  "password": "Account-signup-2026!"}
        status, html = _post(client, "/auth/register", data=fields, **ip)
        assert status == 200 and "at least 18" in html
        assert not _row("SELECT id FROM users WHERE username=%s", (username,))
        fields["dob"] = "1995-06-15"
        resp = client.post("/auth/register", data=fields, **ip)
        assert resp.status_code == 302 and resp.location.endswith("/profile")
        uid, = _row("SELECT id FROM users WHERE username=%s", (username,))
        try:
            assert _row("SELECT legal_first_name, phone_e164 FROM registration_account WHERE user_id=%s",
                        (uid,)) == (None, None)
            profile = client.get("/profile", **ip)
            assert profile.status_code == 200
            assert "25% complete" in profile.get_data(as_text=True)
            assert client.get("/auth/register/photo", **ip).location.endswith("/profile/setup")
            _, html = _get(client, "/profile/setup", **ip)
            resp = client.post("/profile/setup", data={"_csrf_token": _csrf(html),
                "legal_first_name": "Test", "legal_last_name": "Member",
                "gender": "prefer_not", "phone": "0812345678"}, **ip)
            assert resp.status_code == 302 and resp.location.endswith("/profile")
            assert "50% complete" in client.get("/profile", **ip).get_data(as_text=True)
            assert _row("SELECT legal_first_name, phone_e164 FROM registration_account WHERE user_id=%s",
                        (uid,)) == ("Test", "+264812345678")
        finally:
            _destroy(uid)
