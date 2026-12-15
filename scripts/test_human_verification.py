"""
NamVibe Phase 11 — Human/Liveness verification architecture tests.

Verifies the server-side provider contract without any fake liveness:

  * An unconfigured provider can NEVER move a user toward ``passed``.
  * The only path to ``passed`` is a real (test) provider registered through
    the provider seam, creating a camera session and delivering a signed
    callback that carries a ``provider_reference``.
  * The admin approval gate refuses to mark an account verified until human
    verification is ``passed`` with a valid provider reference.
  * No biometric material (image/video/embedding) is stored; provider secrets
    never reach HTML/API output.
"""
import json
import os
import random
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app, _db

from services import human_verification_service as hvs

_run_id = uuid.uuid4().hex[:8]

FAKE_PROVIDER_NAME = "fakelive"
FAKE_SECRET = "phase11-test-secret-x0"

_ISOLATE_WA_KEYS = (
    "NAMVIBE_WHATSAPP_VERIFICATION_NUMBER",
    "NAMVIBE_WHATSAPP_VERIFICATION_NUMBER_DISPLAY",
    "WHATSAPP_VERIFICATION_SIGNING_SECRET",
    "NAMVIBE_WHATSAPP_PROVIDER",
)


@pytest.fixture(scope="module", autouse=True)
def _whatsapp_scoped_inactive_for_human_suite():
    saved = {k: os.environ.get(k) for k in _ISOLATE_WA_KEYS}
    for k in _ISOLATE_WA_KEYS:
        os.environ.pop(k, None)
    yield
    for k in _ISOLATE_WA_KEYS:
        if saved.get(k) is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = saved[k]


def _unique(label):
    return f"p11_{_run_id}_{label}_{random.randint(1000, 9999)}"


def _funnel_user(status, human_state="not_configured", provider="none",
                 reference=None, expires_at=None):
    """Funnel user row + registration_account with the chosen human state."""
    username = _unique(status)
    email = f"{username}@namvibe.test"
    phone = f"+1555{random.randint(10000000, 99999999)}"
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, account_status) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (username, email, "testpass123", status),
            )
            uid = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO registration_account "
                "(user_id, legal_first_name, legal_last_name, date_of_birth, "
                " age_at_registration, gender, phone_e164, human_verification_state, "
                " human_provider, human_provider_reference, human_expires_at, "
                " created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, 25, 'non_binary', %s, %s, %s, %s, %s, NOW(), NOW())",
                (uid, "LegalFirst", "LegalSurname", "1995-06-15", phone,
                 human_state, provider, reference, expires_at),
            )
        conn.commit()
    return uid, username


def _drop_user(uid):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = %s", (uid,))
        conn.commit()


def _cleanup(user_ids):
    for uid in user_ids:
        try:
            _drop_user(uid)
        except Exception:
            pass


def _csrf_from(client):
    with client.session_transaction() as sess:
        return sess.get("_csrf_token", "")


def _login_session(client, uid, username, role=None):
    with client.session_transaction() as sess:
        sess.clear()
        sess["user_id"] = uid
        sess["username"] = username
        if role:
            sess["role"] = role
        sess["_csrf_token"] = "test-csrf-token-value"


class _FakeLiveProvider(hvs.HumanVerificationProvider):
    """Test provider that implements the real contract.  Not a liveness
    shortcut: it is only reachable through the provider seam and its signed
    callback is the sole way to surface ``passed``."""

    name = FAKE_PROVIDER_NAME
    secret_env = "HUMAN_VERIFICATION_SIGNING_SECRET"

    def is_configured(self):
        return bool(os.getenv(self.secret_env))

    def create_session(self, *, user_id, purpose="member_registration", ip="", **kwargs):
        if not self.is_configured():
            return hvs.ProviderSession(
                ok=False, state=hvs.HV_ERROR, provider=self.name,
                failure_reason="provider not configured",
            )
        ref = f"{self.name}_{user_id}_{uuid.uuid4().hex[:12]}"
        return hvs.ProviderSession(
            ok=True, state=hvs.HV_PENDING, provider=self.name,
            session_id=ref, provider_reference=ref,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )

    def verify_callback(self, payload, headers):
        if not self.verify_callback_signature(payload, headers):
            return hvs.HumanVerificationResult(
                ok=False, state=hvs.HV_ERROR, provider=self.name,
                auditable=False, failure_reason="callback signature invalid",
            )
        data = payload or {}
        ref = data.get("provider_reference")
        verdict = data.get("verdict", "failed")
        if verdict == "passed" and ref:
            return hvs.HumanVerificationResult(
                ok=True, state=hvs.HV_PASSED, provider=self.name,
                provider_reference=ref, captured_at=datetime.now(timezone.utc),
                confidence=0.95, session_id=data.get("session_id"),
            )
        return hvs.HumanVerificationResult(
            ok=False, state=hvs.HV_FAILED, provider=self.name,
            provider_reference=ref, failure_reason="camera liveness not confirmed",
        )


hvs.register_provider(_FakeLiveProvider)


def _configure(monkeypatch):
    monkeypatch.setenv("HUMAN_VERIFICATION_PROVIDER", FAKE_PROVIDER_NAME)
    monkeypatch.setenv("HUMAN_VERIFICATION_SIGNING_SECRET", FAKE_SECRET)


def _new_pending_user():
    return _funnel_user("registered", "required", provider=FAKE_PROVIDER_NAME)


def _start_pending(conn, uid):
    prov = hvs.get_provider(FAKE_PROVIDER_NAME)
    ok, payload = hvs.submit_human_verification(conn, uid, ip="10.0.0.1")
    assert ok, payload
    return prov, payload["provider_reference"]


def _sign(prov, payload):
    return {prov.signature_header: prov._sign(payload, os.getenv(prov.secret_env))}


class TestProviderContract:

    def test_unconfigured_provider_never_passes(self):
        """Default state must be inert: sessions and callbacks are errors."""
        prov = hvs.get_provider("unconfigured")
        assert prov.is_configured() is False
        sess = prov.create_session(user_id=7)
        assert sess.ok is False and sess.state != hvs.HV_PASSED
        result = prov.verify_callback({"verdict": "passed"}, {})
        assert result.auditable is False
        assert result.state == hvs.HV_NOT_CONFIGURED and result.state != hvs.HV_PASSED

    def test_unknown_provider_falls_back_to_unconfigured(self):
        prov = hvs.get_provider("does_not_exist")
        assert prov.name == "unconfigured"
        assert prov.is_configured() is False

    def test_normalize_legacy_states(self):
        assert hvs.normalize_human_state("unattempted") == hvs.HV_REQUIRED
        assert hvs.normalize_human_state("attempted") == hvs.HV_PENDING
        assert hvs.normalize_human_state("rejected") == hvs.HV_FAILED
        assert hvs.normalize_human_state("bogus") == hvs.HV_NOT_CONFIGURED

    def test_begin_requires_configured_provider(self, monkeypatch):
        monkeypatch.delenv("HUMAN_VERIFICATION_SIGNING_SECRET", raising=False)
        monkeypatch.setenv("HUMAN_VERIFICATION_PROVIDER", FAKE_PROVIDER_NAME)
        uid, username = _funnel_user("registered", "not_configured")
        try:
            with _db() as conn:
                ok, payload = hvs.begin_human_verification(conn, uid)
                assert ok is False
                assert payload.get("error") == hvs._NOT_CONFIGURED_MSG
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_begin_moves_required_and_audits(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = _funnel_user("registered", "not_configured")
        try:
            with _db() as conn:
                ok, payload = hvs.begin_human_verification(conn, uid)
                assert ok is True and payload["state"] == hvs.HV_REQUIRED
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_REQUIRED and state["required"] is True
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT action FROM verification_audit "
                        "WHERE target_user_id = %s ORDER BY id DESC LIMIT 1",
                        (uid,),
                    )
                    action = cur.fetchone()[0]
                assert action == "human_verification_started"
                # Idempotent
                ok2, payload2 = hvs.begin_human_verification(conn, uid)
                assert ok2 is True and payload2["state"] == hvs.HV_REQUIRED
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_submit_creates_pending_session_with_reference(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = _funnel_user("registered", "not_configured")
        try:
            with _db() as conn:
                hvs.begin_human_verification(conn, uid)
                ok, payload = hvs.submit_human_verification(conn, uid, ip="10.0.0.1")
                assert ok is True and payload["state"] == hvs.HV_PENDING
                assert payload["provider_reference"]
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PENDING
                assert state["provider"] == FAKE_PROVIDER_NAME
                assert state["provider_reference"] == payload["provider_reference"]
                assert state["expires_at"] is not None
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_submit_refuses_unconfigured(self, monkeypatch):
        monkeypatch.delenv("HUMAN_VERIFICATION_SIGNING_SECRET", raising=False)
        monkeypatch.setenv("HUMAN_VERIFICATION_PROVIDER", FAKE_PROVIDER_NAME)
        uid, username = _funnel_user("registered", "required")
        try:
            with _db() as conn:
                ok, payload = hvs.submit_human_verification(conn, uid, ip="10.0.0.1")
                assert ok is False and payload.get("error") == hvs._NOT_CONFIGURED_MSG
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_expired_sessions_move_to_expired(self, monkeypatch):
        _configure(monkeypatch)
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        uid, username = _funnel_user("registered", "pending", provider=FAKE_PROVIDER_NAME,
                                     reference="old-1", expires_at=past)
        try:
            with _db() as conn:
                count = hvs.expire_stale_human_sessions(conn)
                assert count >= 1
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_EXPIRED
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT action FROM verification_audit "
                        "WHERE target_user_id = %s ORDER BY id DESC LIMIT 1",
                        (uid,),
                    )
                    assert cur.fetchone()[0] == "human_verification_expired"
                conn.rollback()
        finally:
            _cleanup([uid])


class TestProviderCallback:

    def _pending_user(self):
        return _funnel_user("registered", "required", provider=FAKE_PROVIDER_NAME)

    def _start_session(self, conn, uid):
        prov = hvs.get_provider(FAKE_PROVIDER_NAME)
        ok, payload = hvs.submit_human_verification(conn, uid, ip="10.0.0.1")
        assert ok, payload
        return prov, payload["provider_reference"]

    def _signed(self, prov, payload):
        headers = {
            prov.signature_header: prov._sign(
                payload, os.getenv(prov.secret_env)),
        }
        return payload, headers

    def test_signed_passed_callback_sets_passed_and_audits(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                payload = {"verdict": "passed", "provider_reference": ref,
                           "session_id": "sess-1"}
                ok, result = hvs.handle_provider_callback(
                    conn, *self._signed(prov, payload), provider_name=FAKE_PROVIDER_NAME)
                assert ok is True and result["state"] == hvs.HV_PASSED
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PASSED
                assert state["provider_reference"] == ref
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT action FROM verification_audit "
                        "WHERE target_user_id = %s AND action = 'human_verification_passed'",
                        (uid,),
                    )
                    assert cur.fetchone() is not None
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_repeated_callback_is_idempotent(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                payload = {"verdict": "passed", "provider_reference": ref}
                call = self._signed(prov, payload)
                ok, first = hvs.handle_provider_callback(
                    conn, *call, provider_name=FAKE_PROVIDER_NAME)
                assert ok and first["state"] == hvs.HV_PASSED
                ok2, second = hvs.handle_provider_callback(
                    conn, *call, provider_name=FAKE_PROVIDER_NAME)
                assert ok2 is True and second.get("duplicate") is True
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_bad_signature_callback_rejected(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                payload = {"verdict": "passed", "provider_reference": ref}
                # Sign with a secret other than the configured FAKE_SECRET.
                headers = {prov.signature_header: prov._sign(payload, "wrong-secret")}
                ok, result = hvs.handle_provider_callback(
                    conn, payload, headers, provider_name=FAKE_PROVIDER_NAME)
                assert ok is False
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PENDING
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_unknown_reference_rejected(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                payload = {"verdict": "passed", "provider_reference": "never-existed"}
                ok, result = hvs.handle_provider_callback(
                    conn, *self._signed(prov, payload),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok is False and result["error"] == "unknown provider reference"
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PENDING
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_passed_requires_provider_reference(self, monkeypatch):
        """A 'passed' verdict without a provider reference must never set the
        state to passed: defensively downgraded at the result layer."""
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                payload = {"verdict": "passed", "provider_reference": None}
                ok, result = hvs.handle_provider_callback(
                    conn, *self._signed(prov, payload),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok is False
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] != hvs.HV_PASSED  # never passed
                # Defense-in-depth at the result layer: even a provider result
                # claiming passed without a reference is downgraded.
                forged = hvs.HumanVerificationResult(
                    ok=True, state=hvs.HV_PASSED, provider=FAKE_PROVIDER_NAME,
                    provider_reference=None,
                )
                ok2, out = hvs._apply_result(conn, uid, forged, FAKE_PROVIDER_NAME)
                assert ok2 is True and out["state"] == hvs.HV_ERROR
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_ERROR  # downgraded, never passed
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_passed_is_terminal(self, monkeypatch):
        _configure(monkeypatch)
        uid, username = self._pending_user()
        try:
            with _db() as conn:
                prov, ref = self._start_session(conn, uid)
                hvs.handle_provider_callback(
                    conn, *self._signed(prov, {"verdict": "passed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                ok, result = hvs.handle_provider_callback(
                    conn, *self._signed(prov, {"verdict": "failed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok is False  # PASSED is terminal; a later 'failed' is an invalid transition
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PASSED
                conn.rollback()
        finally:
            _cleanup([uid])


class TestAdminApprovalGate:
    """set_account_status('verified') must be refused until passed+reference."""

    def _approve(self, conn, uid):
        from services.registration_service import set_account_status
        return set_account_status(conn, uid, "verified")

    def test_required_blocks_approval(self):
        uid, username = _funnel_user("pending_admin_review", "required")
        try:
            with _db() as conn:
                ok, msg = self._approve(conn, uid)
                assert ok is False
                assert "human verification" in msg.lower()
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_failed_blocks_approval(self):
        uid, username = _funnel_user("pending_admin_review", "failed")
        try:
            with _db() as conn:
                ok, _ = self._approve(conn, uid)
                assert ok is False
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_passed_without_reference_blocks_approval(self):
        uid, username = _funnel_user("pending_admin_review", "passed",
                                     provider=FAKE_PROVIDER_NAME, reference=None)
        try:
            with _db() as conn:
                ok, msg = self._approve(conn, uid)
                assert ok is False
                assert "provider reference" in msg.lower()
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_passed_with_reference_allows_approval(self):
        uid, username = _funnel_user("pending_admin_review", "passed",
                                     provider=FAKE_PROVIDER_NAME, reference="ref-ok-1")
        try:
            with _db() as conn:
                ok, msg = self._approve(conn, uid)
                assert ok is True, msg
                with conn.cursor() as cur:
                    cur.execute("SELECT account_status FROM users WHERE id=%s", (uid,))
                    assert cur.fetchone()[0] == "verified"
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_not_configured_keeps_legacy_approval_path(self):
        uid, username = _funnel_user("pending_admin_review", "not_configured")
        try:
            with _db() as conn:
                ok, msg = self._approve(conn, uid)
                assert ok is True, msg
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_human_passed_user_can_reach_member_zones(self):
        uid, username = _funnel_user("verified", "passed",
                                     provider=FAKE_PROVIDER_NAME, reference="ref-ok-2")
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            # The member gate also requires policy consent and completed onboarding.
            assert client.post("/api/posts/create",json={"content":"hi"},headers=headers).status_code == 403
            with _db() as db:
                assert db.info.dbname.endswith("_test")
                for key in ("terms","privacy","safety","verification_disclosure"):
                    db.execute("INSERT INTO registration_consent(user_id,policy_key,policy_version) VALUES(%s,%s,'qa')",(uid,key))
                db.execute("INSERT INTO profile_onboarding(user_id,completed) VALUES(%s,true)",(uid,))
            resp = client.post("/api/posts/create", json={"content": "hi"}, headers=headers)
            assert resp.status_code != 403
        finally:
            _cleanup([uid])

    def test_human_failed_user_blocked_from_member_zones(self):
        uid, username = _funnel_user("pending_admin_review", "failed")
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            resp = client.post("/api/posts/create", json={"content": "hi"}, headers=headers)
            assert resp.status_code == 403
        finally:
            _cleanup([uid])


class TestSecurityBoundaries:

    def test_no_biometric_columns(self):
        """No raw image/video/embedding material may be persisted."""
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'registration_account'",
                )
                cols = {r[0] for r in cur.fetchall()}
        for banned in ("image", "photo", "video", "embedding", "template",
                       "napshot", "scan", "faceprint"):
            assert not any(banned in c for c in cols), f"biometric column leaked: {banned}"

    def test_no_human_verification_route_exists(self):
        """Only the signed provider callback webhook may exist.  There is no
        browser/API path a client can call to mark a registration ``passed``."""
        routes = [r.rule for r in app.url_map.iter_rules()]
        allowed = {"/api/human-verification/callback"}
        hv_routes = [r for r in routes if ("human-verification" in r
                     or "liveness" in r or "human_verification" in r)]
        assert set(hv_routes) == allowed
        for needle in ("liveness", "human_verification"):
            assert not any(needle in r for r in routes)

    def test_provider_secret_not_in_html(self, monkeypatch):
        _configure(monkeypatch)
        client = app.test_client()
        try:
            for path in ("/auth/register", "/auth/login"):
                resp = client.get(path)
                body = resp.get_data(as_text=True)
                assert FAKE_SECRET not in body, f"secret leaked into {path}"
        finally:
            monkeypatch.delenv("HUMAN_VERIFICATION_SIGNING_SECRET", raising=False)

    def test_h1_endpoint_not_registered_in_prod_config(self):
        env = dict(os.environ)
        env["ENABLE_TEST_ENDPOINTS"] = "0"
        env.pop("APP_ENV", None)
        env.pop("FLASK_ENV", None)
        code = (
            "from app import app; "
            "print(any('verification-token' in r.rule for r in app.url_map.iter_rules()))"
        )
        out = subprocess.run([sys.executable, "-c", code],
                             capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        assert "False" in out.stdout, f"route leaked in prod config: {out.stdout}"

    def test_h2_account_status_still_authoritative(self):
        uid, username = _funnel_user("email_pending", "not_configured")
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            resp = client.post("/api/posts/create", json={"content": "x"}, headers=headers)
            assert resp.status_code == 403
            assert resp.get_json().get("error") == "Account restricted"
        finally:
            _cleanup([uid])


class TestCallbackRoute:
    """HTTP surface: exactly ONE signed provider webhook, fail-closed."""

    client = app.test_client()

    def test_unconfigured_callback_is_inert(self):
        resp = self.client.post(
            "/api/human-verification/callback",
            json={"verdict": "passed", "provider_reference": "anything"})
        assert resp.status_code == 503
        assert FAKE_SECRET not in resp.get_data(as_text=True)

    def test_wrong_content_type_rejected(self, monkeypatch):
        _configure(monkeypatch)
        resp = self.client.post("/api/human-verification/callback",
                                data="{}", content_type="text/plain")
        assert resp.status_code == 415

    def test_oversized_body_rejected(self, monkeypatch):
        _configure(monkeypatch)
        payload = {"padding": "x" * (64 * 1024 + 10)}
        resp = self.client.post("/api/human-verification/callback",
                                data=json.dumps(payload),
                                content_type="application/json")
        assert resp.status_code == 413

    def test_malformed_json_rejected(self, monkeypatch):
        _configure(monkeypatch)
        resp = self.client.post("/api/human-verification/callback",
                                data="{not-json",
                                content_type="application/json")
        assert resp.status_code == 400

    def test_non_dict_rejected(self, monkeypatch):
        _configure(monkeypatch)
        resp = self.client.post("/api/human-verification/callback",
                                data=json.dumps(["passed"]),
                                content_type="application/json")
        assert resp.status_code == 400

    def test_invalid_signature_rejected_state_unchanged(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                conn.commit()
            payload = {"verdict": "passed", "provider_reference": ref}
            headers = {prov.signature_header: prov._sign(payload, "wrong-secret")}
            resp = self.client.post("/api/human-verification/callback",
                                    data=json.dumps(payload),
                                    content_type="application/json",
                                    headers=headers)
            assert resp.status_code == 400
            with _db() as conn:
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PENDING
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_valid_signed_callback_sets_passed(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                conn.commit()
            payload = {"verdict": "passed", "provider_reference": ref}
            headers = _sign(prov, payload)
            resp = self.client.post("/api/human-verification/callback",
                                    data=json.dumps(payload),
                                    content_type="application/json",
                                    headers=headers)
            assert resp.status_code == 200
            assert resp.get_json()["status"] == "ok"
            with _db() as conn:
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PASSED
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_duplicate_callback_via_route_is_idempotent(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                conn.commit()
            payload = {"verdict": "passed", "provider_reference": ref}
            headers = _sign(prov, payload)
            first = self.client.post("/api/human-verification/callback",
                                     data=json.dumps(payload),
                                     content_type="application/json",
                                     headers=headers)
            second = self.client.post("/api/human-verification/callback",
                                      data=json.dumps(payload),
                                      content_type="application/json",
                                      headers=headers)
            assert first.status_code == 200
            assert second.status_code == 200 and second.get_json().get("duplicate") is True
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT action FROM verification_audit "
                        "WHERE target_user_id = %s AND action = 'human_verification_passed'",
                        (uid,))
                    assert cur.fetchone() is not None
                conn.rollback()
        finally:
            _cleanup([uid])


class TestReplayProtection:
    """One-time consumption ledger: first verdict applies; replays stay inert."""

    def test_ledger_has_single_row_after_duplicate(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                payload = {"verdict": "passed", "provider_reference": ref}
                headers = _sign(prov, payload)
                ok, first = hvs.handle_provider_callback(
                    conn, payload, headers, provider_name=FAKE_PROVIDER_NAME)
                assert ok and first["state"] == hvs.HV_PASSED
                ok2, second = hvs.handle_provider_callback(
                    conn, payload, headers, provider_name=FAKE_PROVIDER_NAME)
                assert ok2 and second.get("duplicate") is True
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT COUNT(*) FROM human_verification_callback "
                        "WHERE user_id = %s AND provider_reference = %s",
                        (uid, ref))
                    assert cur.fetchone()[0] == 1
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_conflicting_verdict_rejected_for_consumed_reference(self, monkeypatch):
        """Even if the in-memory state diverges, the ledger rejects a second
        (different) verdict for a consumed reference."""
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                ok, _ = hvs.handle_provider_callback(
                    conn, {"verdict": "failed", "provider_reference": ref},
                    _sign(prov, {"verdict": "failed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok
                # Simulate state divergence to force the ledger check.
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE registration_account SET human_verification_state = 'pending' "
                        "WHERE user_id = %s", (uid,))
                ok2, out = hvs.handle_provider_callback(
                    conn, {"verdict": "passed", "provider_reference": ref},
                    _sign(prov, {"verdict": "passed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok2 is False
                assert out["error"] == "provider callback already processed"
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_PENDING  # unchanged
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_expired_session_cannot_become_passed(self, monkeypatch):
        _configure(monkeypatch)
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        uid, _ = _funnel_user("registered", "pending", provider=FAKE_PROVIDER_NAME,
                              reference="exp-ref-1", expires_at=past)
        try:
            with _db() as conn:
                hvs.expire_stale_human_sessions(conn)
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_EXPIRED
                prov = hvs.get_provider(FAKE_PROVIDER_NAME)
                ok, out = hvs.handle_provider_callback(
                    conn, {"verdict": "passed", "provider_reference": "exp-ref-1"},
                    _sign(prov, {"verdict": "passed", "provider_reference": "exp-ref-1"}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok is False  # an expired session can never revive
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_EXPIRED
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_failed_cannot_directly_become_passed(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                ok, _ = hvs.handle_provider_callback(
                    conn, {"verdict": "failed", "provider_reference": ref},
                    _sign(prov, {"verdict": "failed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_FAILED
                ok2, out = hvs.handle_provider_callback(
                    conn, {"verdict": "passed", "provider_reference": ref},
                    _sign(prov, {"verdict": "passed", "provider_reference": ref}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok2 is False
                state = hvs.human_verification_status(conn, uid)
                assert state["state"] == hvs.HV_FAILED
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_callback_cannot_target_another_user(self, monkeypatch):
        """A callback is bound to the provider reference of its own session;
        delivering B's reference can never change A's state."""
        _configure(monkeypatch)
        uid_a, _ = _new_pending_user()
        uid_b, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref_a = _start_pending(conn, uid_a)
                _, ref_b = _start_pending(conn, uid_b)
                assert ref_a != ref_b
                ok, out = hvs.handle_provider_callback(
                    conn, {"verdict": "passed", "provider_reference": ref_b},
                    _sign(prov, {"verdict": "passed", "provider_reference": ref_b}),
                    provider_name=FAKE_PROVIDER_NAME)
                assert ok and out["state"] == hvs.HV_PASSED
                state_a = hvs.human_verification_status(conn, uid_a)
                state_b = hvs.human_verification_status(conn, uid_b)
                assert state_a["state"] == hvs.HV_PENDING
                assert state_b["state"] == hvs.HV_PASSED
                conn.rollback()
        finally:
            _cleanup([uid_a, uid_b])


class TestAdminReviewSurface:
    """Minimal, fail-closed admin review endpoints (Phase 11B)."""

    ADMIN_HEADERS = {"X-CSRF-Token": "test-csrf-token-value"}

    @pytest.fixture
    def reviewer(self):
        uid, name = _funnel_user("verified","passed",provider=FAKE_PROVIDER_NAME,reference=_unique("staff"))
        try:
            self._grant_review(uid)
            yield uid, name
        finally:
            _cleanup([uid])

    def _grant_review(self, uid):
        with _db() as db:
            assert db.info.dbname.endswith("_test")
            db.execute("INSERT INTO staff_accounts(user_id,role_code,status) VALUES (%s,'admin','active')",(uid,))

    def test_role_string_is_not_review_authority(self):
        client = app.test_client()
        _login_session(client,999999001,"adminuser",role="admin")
        assert client.get("/admin/review/registrations").status_code == 403

    def _approved_target(self):
        return _funnel_user("pending_admin_review", "passed",
                            provider=FAKE_PROVIDER_NAME,
                            reference=f"aref-{random.randint(1000, 999999)}")

    def test_unauthenticated_rejected(self):
        client = app.test_client()
        with client.session_transaction() as sess:
            sess.clear()
            sess["_csrf_token"] = "test-csrf-token-value"
        resp = client.get("/admin/review/registrations")
        assert resp.status_code == 401
        resp2 = client.post("/admin/review/registrations/1/approve",
                            headers=self.ADMIN_HEADERS)
        assert resp2.status_code == 401

    def test_non_admin_member_rejected(self):
        uid, username = _funnel_user("verified", "not_configured")
        client = app.test_client()
        _login_session(client, uid, username)
        try:
            resp = client.get("/admin/review/registrations")
            assert resp.status_code == 403
        finally:
            _cleanup([uid])

    def test_member_cannot_approve(self):
        uid, username = _funnel_user("verified", "not_configured")
        target_uid, _ = self._approved_target()
        client = app.test_client()
        _login_session(client, uid, username)
        try:
            resp = client.post(f"/admin/review/registrations/{target_uid}/approve",
                               headers=self.ADMIN_HEADERS)
            assert resp.status_code == 403
        finally:
            _cleanup([uid, target_uid])

    def test_admin_approves_passed_with_reference(self, reviewer):
        target_uid, _ = self._approved_target()
        client = app.test_client()
        _login_session(client, *reviewer)
        try:
            resp = client.post(f"/admin/review/registrations/{target_uid}/approve",
                               headers=self.ADMIN_HEADERS)
            assert resp.status_code == 200
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT account_status FROM users WHERE id=%s", (target_uid,))
                    assert cur.fetchone()[0] == "verified"
                    cur.execute(
                        "SELECT action FROM verification_audit "
                        "WHERE target_user_id = %s AND action = 'admin_approve'",
                        (target_uid,))
                    assert cur.fetchone() is not None
                conn.rollback()
        finally:
            _cleanup([target_uid])

    def test_admin_approval_refused_for_non_passed_states(self, reviewer):
        target_uid, _ = _funnel_user("pending_admin_review", "required")
        client = app.test_client()
        _login_session(client, *reviewer)
        try:
            resp = client.post(f"/admin/review/registrations/{target_uid}/approve",
                               headers=self.ADMIN_HEADERS)
            assert resp.status_code == 400
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT account_status FROM users WHERE id=%s", (target_uid,))
                    assert cur.fetchone()[0] == "pending_admin_review"
                conn.rollback()
        finally:
            _cleanup([target_uid])

    def test_admin_cannot_self_approve(self):
        target_uid, username = self._approved_target()
        client = app.test_client()
        self._grant_review(target_uid)
        _login_session(client, target_uid, username)
        try:
            resp = client.post(f"/admin/review/registrations/{target_uid}/approve",
                               headers=self.ADMIN_HEADERS)
            assert resp.status_code == 400
            assert "self" in resp.get_json()["error"].lower()
        finally:
            _cleanup([target_uid])

    def test_approve_requires_csrf(self, reviewer):
        target_uid, _ = self._approved_target()
        client = app.test_client()
        _login_session(client, *reviewer)
        try:
            resp = client.post(f"/admin/review/registrations/{target_uid}/approve")
            assert resp.status_code == 403
        finally:
            _cleanup([target_uid])

    def test_queue_lists_only_pending_and_omits_pii(self, reviewer):
        target_uid, _ = self._approved_target()
        client = app.test_client()
        _login_session(client, *reviewer)
        try:
            resp = client.get("/admin/review/registrations")
            assert resp.status_code == 200
            rows = resp.get_json()["registrations"]
            assert any(r["user_id"] == target_uid for r in rows)
            for r in rows:
                assert set(r.keys()) == {
                    "user_id", "username", "account_status",
                    "human_verification_state", "human_provider",
                    "whatsapp_verification_state", "whatsapp_provider",
                    "email_verification_state",
                    "submitted_at", "created_at",
                }
                assert "provider_reference" not in r
                assert "phone" not in json.dumps(r).lower()
        finally:
            _cleanup([target_uid])


class TestPrivacyHardening:
    """Phase 11B: metadata allowlist, no payload/biometric storage, secret
    never echoed."""

    def test_metadata_allowlist_drops_biometric_and_credentials(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                forged = hvs.HumanVerificationResult(
                    ok=False, state=hvs.HV_FAILED, provider=FAKE_PROVIDER_NAME,
                    provider_reference=ref, failure_reason="sensor",
                    metadata={
                        "face_embedding": "c2Vuc29yZW1iZWRkaW5n",
                        "access_token": "AT123",
                        "vendor_internal": {"a": 1},
                        "session_id": "sess-ok",
                        "provider_region": "eu-west",
                    })
                ok, out = hvs._apply_result(conn, uid, forged, FAKE_PROVIDER_NAME)
                assert ok and out["state"] == hvs.HV_FAILED
                from services.registration_service import get_registration_account
                meta = get_registration_account(conn, uid)["human_metadata"]
                for banned in ("face_embedding", "access_token", "vendor_internal"):
                    assert banned not in meta, f"leaked: {banned}"
                assert meta.get("session_id") == "sess-ok"
                assert meta.get("provider_region") == "eu-west"
                conn.rollback()
        finally:
            _cleanup([uid])

    def test_callback_ledger_stores_no_payload_or_biometrics(self):
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'human_verification_callback'")
                cols = {r[0] for r in cur.fetchall()}
        for banned in ("payload", "body", "request", "image", "photo", "video",
                       "embedding", "template", "scan", "faceprint"):
            assert not any(banned in c for c in cols), f"leaked: {banned}"

    def test_sanitize_metadata_rejects_non_dict(self):
        assert hvs.sanitize_metadata(None) == {}
        assert hvs.sanitize_metadata(["x"]) == {}
        assert hvs.sanitize_metadata({"session_id": 1234}) == {"session_id": 1234}

    def test_provider_secret_never_in_callback_responses(self, monkeypatch):
        _configure(monkeypatch)
        uid, _ = _new_pending_user()
        client = app.test_client()
        try:
            with _db() as conn:
                prov, ref = _start_pending(conn, uid)
                conn.commit()
            payload = {"verdict": "failed", "provider_reference": ref}
            resp = client.post("/api/human-verification/callback",
                               data=json.dumps(payload),
                               content_type="application/json",
                               headers=_sign(prov, payload))
            assert resp.status_code == 200
            assert FAKE_SECRET not in resp.get_data(as_text=True)
        finally:
            _cleanup([uid])

def test_first_party_camera_resume_and_turn_timeout(monkeypatch):
    monkeypatch.setenv("HUMAN_VERIFICATION_PROVIDER","namvibe_human")
    monkeypatch.setenv("NAMVIBE_HUMAN_ENABLED","1")
    with _db() as conn:
        assert conn.info.dbname.endswith("_test")
    uid,name = _funnel_user("registered","required","namvibe_human")
    try:
        c=app.test_client()
        _login_session(c,uid,name)
        assert c.get("/auth/verify").status_code==200
        html=c.get("/auth/verify/human")
        assert html.status_code==200 and html.data.count(b'id="btn-human-submit"')==1
        assert b'camera-scanline' not in html.data
        def start():
            result=c.post("/auth/register/human/submit",json={},
                          headers={"X-CSRF-Token":"test-csrf-token-value"})
            assert result.status_code==200
            return result.json["challenge"]
        initial=start()
        assert initial["step"]=="CENTER"
        assert start()["challenge_nonce"]==initial["challenge_nonce"]
        with _db() as conn:
            conn.execute("""UPDATE namvibe_human_challenge SET current_step=1,
                step_started_at=now()-interval '20 seconds' WHERE user_id=%s""",(uid,))
        fresh=start()
        assert fresh["step"]=="CENTER" and fresh["challenge_nonce"]!=initial["challenge_nonce"]
    finally:
        _drop_user(uid)
