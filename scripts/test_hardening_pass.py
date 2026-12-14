"""
NamVibe Hardening Pass regression tests (Phase 1 + H2/M4/L1/L9).

Covers:
  * H1  — test-only verification-token endpoint is absent from the URL map in
          non-test configuration and 404s for non-loopback clients with the
          flag enabled.
  * H2  — users.account_status is authoritative for protected zones
          (posts, live, matching, messaging, member-only profiles) while
          legacy (non-funnel) accounts keep working.
  * M4  — a verified phone number cannot be claimed by a second account.
  * L1  — the typed password is never echoed back into the re-rendered form.
  * L9  — the funnel's legal date of birth is never copied to the public
          profile_core payload.
"""
import json
import os
import random
import subprocess
import sys
import time
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app, _db

_run_id = uuid.uuid4().hex[:8]


def _unique(label):
    return f"hf_{_run_id}_{label}_{random.randint(1000, 9999)}"


def _funnel_user(status):
    """Create a real funnel user row with the given account_status."""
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
                " created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, 25, 'non_binary', %s, 'not_configured', NOW(), NOW())",
                (uid, "LegalFirst", "LegalSurname", "1995-06-15", phone),
            )
        conn.commit()
    return uid, username


def _legacy_user():
    """A pre-funnel account: a users row with NO registration_account row."""
    username = _unique("legacy")
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, account_status) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (username, f"{username}@namvibe.test", "testpass123", "registered"),
            )
            uid = cur.fetchone()[0]
        conn.commit()
    return uid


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


def _login_session(client, uid, username):
    with client.session_transaction() as sess:
        sess.clear()
        sess["user_id"] = uid
        sess["username"] = username
        sess["_csrf_token"] = "test-csrf-token-value"


class TestH1EndpointGating:

    def test_not_registered_in_prod_config(self):
        """Fresh interpreter without the test flag must not expose the route."""
        env = dict(os.environ)
        env["ENABLE_TEST_ENDPOINTS"] = "0"
        env.pop("APP_ENV", None)
        env.pop("FLASK_ENV", None)
        code = (
            "from app import app; "
            "print(any('verification-token' in r.rule for r in app.url_map.iter_rules()))"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
        assert out.returncode == 0, out.stderr
        assert "False" in out.stdout, f"route leaked in prod config: {out.stdout}"

    def test_runtime_flag_defense_in_depth(self):
        """Even with the route present, the handler refuses when the flag or
        loopback requirement is not satisfied."""
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = 1
        old = app.config["ALLOW_TEST_VERIFICATION_ENDPOINT"]
        try:
            app.config["ALLOW_TEST_VERIFICATION_ENDPOINT"] = False
            resp = client.get("/auth/_test/verification-token/phone")
            assert resp.status_code == 404
        finally:
            app.config["ALLOW_TEST_VERIFICATION_ENDPOINT"] = old

        with client.session_transaction() as sess:
            sess["user_id"] = 1
        resp = client.get(
            "/auth/_test/verification-token/phone",
            environ_base={"REMOTE_ADDR": "203.0.113.5"},
        )
        assert resp.status_code == 404, "non-loopback client must be refused"

    def test_registered_in_test_config(self):
        client = app.test_client()
        resp = client.get("/auth/_test/verification-token/bogus")
        assert resp.status_code in (401, 404, 400), "endpoint exists under test flag"


class TestH2AccountStatusEnforcement:
    """users.account_status must gate protected zones."""

    def test_pending_funnel_user_blocked_from_member_zones(self):
        uid, username = _funnel_user("email_pending")  # still not verified
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            resp = client.post("/api/posts/create", json={"content": "hello"}, headers=headers)
            assert resp.status_code == 403, "funnel-pending user must be refused posts"
            assert resp.get_json().get("error") == "Account restricted"

            resp = client.post("/api/live/start", json={}, headers=headers)
            assert resp.status_code == 403, "funnel-pending user must be refused live start"

            resp = client.get("/matches")
            assert resp.status_code == 302, "pending user redirected away from matching"
            assert "/auth/register/status" in (resp.headers.get("Location") or "")

            resp = client.get("/messages")
            assert resp.status_code in (302, 403), "pending user cannot reach inbox"
        finally:
            _cleanup([uid])

    def test_blocked_funnel_user_blocked(self):
        uid, username = _funnel_user("blocked")
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            resp = client.post("/api/posts/create", json={"content": "hello"}, headers=headers)
            assert resp.status_code == 403
        finally:
            _cleanup([uid])

    def test_verified_funnel_user_allowed(self):
        uid, username = _funnel_user("verified")
        client = app.test_client()
        _login_session(client, uid, username)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        try:
            resp = client.post("/api/posts/create", json={"content": ""}, headers=headers)
            assert resp.status_code != 403, "verified funnel user must reach the route"
            assert resp.status_code != 401
        finally:
            _cleanup([uid])

    def test_legacy_account_keeps_access(self):
        """Pre-funnel accounts (no registration_account row) are grandfathered."""
        uid = _legacy_user()
        client = app.test_client()
        _login_session(client, uid, None)
        headers = {"X-CSRF-Token": "test-csrf-token-value"}
        resp = client.post("/api/posts/create", json={"content": ""}, headers=headers)
        assert resp.status_code != 403, "legacy member must keep access"

    def test_member_only_profile_view_requires_granted_member(self):
        from services.profile_service import update_privacy_v2, is_profile_visible_to
        uid = _legacy_user()
        target = _funnel_user("verified")  # verified funnel target
        pending = _funnel_user("registered")  # pending funnel viewer
        try:
            with _db() as conn:
                update_privacy_v2(conn, target[0], {"profile_visibility": "members"})
            with _db() as conn:
                assert is_profile_visible_to(conn, target[0], pending[0]) is False
                assert is_profile_visible_to(conn, target[0], uid) is True
        finally:
            _cleanup([pending[0], target[0]])


class TestM4PhoneUniqueness:

    def test_duplicate_verified_phone_rejected(self):
        from services.registration_service import create_account
        phone = f"+1555{random.randint(10000000, 99999999)}"
        with _db() as conn:
            import services.registration_service as svc
            first_ok, first_id, _ = create_account(conn, {
                "username": _unique("phone1"),
                "legal_first_name": "One",
                "legal_last_name": "User",
                "dob": "1994-03-03",
                "gender": "female",
                "phone_e164": phone,
                "email": f"{_unique('e1')}@namvibe.test",
                "password": "Hardening-Pass-2026!",
            })
            assert first_ok
            with conn.cursor() as cur:
                cur.execute("UPDATE registration_account SET phone_verified=TRUE WHERE user_id=%s", (first_id,))
            second_ok, _second_id, errors = create_account(conn, {
                "username": _unique("phone2"),
                "legal_first_name": "Two",
                "legal_last_name": "User",
                "dob": "1993-02-02",
                "gender": "male",
                "phone_e164": phone,
                "email": f"{_unique('e2')}@namvibe.test",
                "password": "Hardening-Pass-2026!",
            })
            assert second_ok is False, "same verified phone must be rejected"
            assert errors.get("phone")
            conn.rollback()
        _cleanup([first_id])


class TestL1NoPasswordEcho:

    def test_password_not_echoed_on_error(self):
        import re as _re
        client = app.test_client()
        client.get("/auth/register")
        cookie_token = _csrf_from(client)
        secret_pw = "Echo-Check-2026-Zz9"
        resp = client.post("/auth/register", data={
            "_csrf_token": cookie_token,
            "step": "3",
            "email": "fresh@namvibe.test",
            "phone": "+15550100999",
            "password": secret_pw,
            "confirm_password": secret_pw,
        }, headers={"X-CSRF-Token": cookie_token}, environ_base={"REMOTE_ADDR": "10.9.0.3"})
        body = resp.get_data(as_text=True)
        assert secret_pw not in body, "typed password leaked into re-rendered form"
        assert not _re.search(r'value="[^"]*%s[^"]*"' % secret_pw, body)
        assert resp.status_code == 200


class TestL9LegalDobIsolation:

    def test_legal_dob_never_copied_to_public_profile_core(self):
        uid, username = _funnel_user("registered")
        try:
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT date_of_birth FROM profile_core WHERE user_id = %s",
                        (uid,),
                    )
                    row = cur.fetchone()
                assert row is None or row[0] is None, \
                    "legal registration DOB must never surface in profile_core"
        finally:
            _cleanup([uid])


class TestM6RegistrationDraftPrivacy:
    """M6: the wizard's legal PII must live server-side, never in the
    client-readable Flask session cookie. The cookie holds only an opaque
    token for a registration_draft row keyed by its SHA-256 hash."""

    _counter = [0]

    @classmethod
    def _ip(cls):
        cls._counter[0] += 1
        return {"REMOTE_ADDR": f"10.59.92.{100 + (cls._counter[0] % 100)}"}

    @staticmethod
    def _draft_row(token):
        import hashlib
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT token_hash, data, updated_at FROM registration_draft "
                    "WHERE token_hash = %s",
                    (hashlib.sha256(token.encode("utf-8")).hexdigest(),),
                )
                return cur.fetchone()

    @staticmethod
    def _wizard_step(client, step, fields, ip):
        token = _csrf_from(client)
        resp = client.post("/auth/register", data={"_csrf_token": token, "step": step, **fields},
                           headers={"X-CSRF-Token": token}, environ_base=ip)
        assert resp.status_code == 302, resp.get_data(as_text=True)[:400]

    def _wizard_to_step2(self, client, username, first, last, dob, gender):
        ip = self._ip()
        assert client.get("/auth/register", environ_base=ip).status_code == 200
        self._wizard_step(client, "1", {"username": username, "first_name": first, "last_name": last}, ip)
        token = _csrf_from(client)
        assert client.get("/auth/register?step=2", headers={"X-CSRF-Token": token}, environ_base=ip).status_code == 200
        self._wizard_step(client, "2", {"dob": dob, "gender": gender}, ip)

    def test_session_holds_only_opaque_token_not_pii(self):
        import re as _re
        client = app.test_client()
        first = "MayaAdèle"
        last = "Durand"
        dob = "1995-06-15"
        username = _unique("draftok")
        self._wizard_to_step2(client, username, first, last, dob, "non_binary")
        token = None
        with client.session_transaction() as sess:
            assert "reg_draft" not in sess, "legacy reg_draft key must be gone"
            assert "reg_draft_id" in sess
            token = sess["reg_draft_id"]
            assert isinstance(token, str) and _re.fullmatch(r"[0-9a-f]{64}", token)
            dumped = json.dumps(dict(sess), default=str)
            for pii in (first, last, "1995-06-15", username):
                assert pii not in dumped, f"legal PII leaked into session cookie: {pii}"
        row = self._draft_row(token)
        assert row is not None, "draft must exist server-side"
        token_hash, data, _updated = row
        assert token_hash != token and len(token_hash) == 64, "token must be hashed at rest"
        assert data.get("username") == username
        assert data.get("first_name") == first
        assert data.get("last_name") == last
        assert data.get("dob") == dob
        assert data.get("gender") == "non_binary"
        with _db() as conn:
            from services.registration_draft_service import destroy_draft
            destroy_draft(conn, token)

    def test_full_wizard_creates_account_and_destroys_draft(self):
        client = app.test_client()
        first = "Fiona"
        last = "Robert"
        username = _unique("flowok")
        self._wizard_to_step2(client, username, first, last, "1988-11-21", "female")
        with client.session_transaction() as sess:
            token = sess["reg_draft_id"]
        ip = self._ip()
        token_csrf = _csrf_from(client)
        email = f"{username}@namvibe.test"
        resp = client.post("/auth/register", data={
            "_csrf_token": token_csrf, "step": "3",
            "email": email,
            "phone": f"+1555{random.randint(10000000, 99999999)}",
            "password": "M6-DraftPass-2026!",
            "confirm_password": "M6-DraftPass-2026!",
        }, headers={"X-CSRF-Token": token_csrf}, environ_base=ip)
        assert resp.status_code == 302, resp.get_data(as_text=True)[:400]
        assert resp.headers.get("Location", "").endswith("/auth/verify")
        uid = None
        with client.session_transaction() as sess:
            uid = sess.get("user_id")
            assert "reg_draft_id" not in sess, "draft token must be removed after completion"
            sess.pop("user_id", None)
            sess.pop("username", None)
            sess.clear()
        assert uid is not None
        try:
            assert self._draft_row(token) is None, "server draft must be destroyed"
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT legal_first_name, legal_last_name FROM registration_account "
                        "WHERE user_id = %s", (uid,))
                    reg = cur.fetchone()
            assert reg == (first, last)
        finally:
            _cleanup([uid])

    def test_cross_session_cannot_read_draft(self):
        from services.registration_draft_service import load_draft
        client_a = app.test_client()
        first = "AdèleSolo"
        self._wizard_to_step2(client_a, _unique("owner"), first, "Owner", "1992-04-04", "male")
        with client_a.session_transaction() as sess:
            token_a = sess["reg_draft_id"]
        client_b = app.test_client()
        ip = self._ip()
        resp = client_b.get("/auth/register", environ_base=ip)
        assert "AdèleSolo" not in resp.get_data(as_text=True), "stranger session saw draft PII"
        with client_b.session_transaction() as sess:
            assert "reg_draft_id" not in sess
        with _db() as conn:
            assert load_draft(conn, token_a + "deadbeef") == {}, "unknown token must read as empty"
            assert load_draft(conn, "not-a-valid-token") == {}
        with _db() as conn:
            from services.registration_draft_service import destroy_draft
            destroy_draft(conn, token_a)

    def test_expired_draft_rejected_and_purged(self):
        import hashlib
        from services.registration_draft_service import (
            new_token, create_draft, load_draft, purge_expired,
        )
        token = new_token()
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with _db() as conn:
            create_draft(conn, token, {"username": _unique("aged"), "first_name": "Old", "last_name": "Draft"})
            with conn.cursor() as cur:
                cur.execute("UPDATE registration_draft SET updated_at = NOW() - INTERVAL '8 days' "
                            "WHERE token_hash = %s", (token_hash,))
            conn.commit()
            assert load_draft(conn, token) == {}, "expired draft must be rejected"
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM registration_draft WHERE token_hash = %s", (token_hash,))
                assert cur.fetchone() is None, "expired draft must be deleted on access"


class TestSecurityHeaders:

    def test_referrer_policy_present(self):
        client = app.test_client()
        resp = client.get("/")
        assert resp.headers.get("Referrer-Policy") == "same-origin"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])