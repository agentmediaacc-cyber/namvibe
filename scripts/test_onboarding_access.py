"""Regression tests for the centralized completed-onboarding feature gate.

These tests use only the explicit local test database supplied by conftest.py.
They intentionally exercise both browser redirects and direct JSON APIs.
"""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import _db, app
from services.authz_service import resolve_user_state


REQUIRED_CONSENTS = ("terms", "privacy", "safety", "verification_disclosure")


def _create_user(status="verified", complete=False, consents=4):
    suffix = uuid.uuid4().hex[:10]
    username = f"nv_guard_{suffix}"
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, account_status) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (username, f"{username}@namvibe.test", "not-a-real-password", status),
            )
            uid = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO registration_account "
                "(user_id, legal_first_name, legal_last_name, date_of_birth, "
                " age_at_registration, gender, phone_e164, human_verification_state, "
                " whatsapp_verification_state, email_verification_state, created_at, updated_at) "
                "VALUES (%s, 'Guard', 'User', '1995-06-15', 31, 'other', %s, "
                "'passed', 'passed', 'deferred', NOW(), NOW())",
                (uid, f"+1555{int(suffix[:8], 16) % 100000000:08d}"),
            )
            cur.execute(
                "INSERT INTO profile_onboarding (user_id, completed) VALUES (%s, %s)",
                (uid, complete),
            )
            for policy_key in REQUIRED_CONSENTS[:consents]:
                cur.execute(
                    "INSERT INTO registration_consent "
                    "(user_id, policy_key, policy_version) VALUES (%s, %s, 'test-v1')",
                    (uid, policy_key),
                )
        conn.commit()
    return uid, username


def _delete_user(uid):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM users WHERE id=%s", (uid,))
        conn.commit()


def _session(client, uid, username):
    with client.session_transaction() as sess:
        sess.clear()
        sess["user_id"] = uid
        sess["username"] = username
        sess["_csrf_token"] = "onboarding-guard-test-csrf"


def _assert_onboarding_redirect(response):
    assert response.status_code == 302
    assert "/profile/onboarding" in (response.headers.get("Location") or "")


def test_optional_profile_fields_do_not_block_direct_chat_or_profile():
    uid, username = _create_user(complete=False)
    try:
        with _db() as conn:
            state = resolve_user_state(conn, uid)
        assert state["state"] == "ONBOARDING_REQUIRED"
        assert state["next_path"] == "/profile/onboarding"

        client = app.test_client()
        _session(client, uid, username)
        assert client.get("/profile").status_code == 200
        _assert_onboarding_redirect(client.get("/matches"))
        assert client.get("/messages").status_code == 200
        _assert_onboarding_redirect(client.get("/messages/groups"))

        api = client.post(
            "/api/matching/preferences",
            json={},
            headers={"X-CSRF-Token": "onboarding-guard-test-csrf"},
        )
        assert api.status_code == 403
        assert api.get_json()["error"] == "Onboarding required"

        send = client.post(
            "/messages/api/send",
            json={"recipient": "missing_" + uuid.uuid4().hex[:16], "content": "blocked"},
            headers={"X-CSRF-Token": "onboarding-guard-test-csrf"},
        )
        assert send.status_code == 400
        assert send.get_json()["error"] == "User not found."

        # The setup route itself must remain reachable.
        assert client.get("/profile/onboarding").status_code == 200
    finally:
        _delete_user(uid)


def test_completed_onboarding_unlocks_profile_matching_and_messages():
    uid, username = _create_user(complete=True)
    try:
        with _db() as conn:
            state = resolve_user_state(conn, uid)
        assert state["state"] == "ACTIVE"
        assert state["allowed"] is True

        client = app.test_client()
        _session(client, uid, username)
        assert "/profile/onboarding" not in (client.get("/profile").headers.get("Location") or "")
        assert "/profile/onboarding" not in (client.get("/matches").headers.get("Location") or "")
        assert "/profile/onboarding" not in (client.get("/messages").headers.get("Location") or "")
    finally:
        _delete_user(uid)


@pytest.mark.parametrize(
    "status,consents,complete,expected_state,expected_next",
    [
        ("registered", 0, False, "VERIFICATION_REQUIRED", "/auth/verify"),
        ("pending_admin_review", 0, False, "REVIEW_REQUIRED", "/auth/register/status"),
        ("verified", 0, False, "CONSENT_REQUIRED", "/auth/register/review"),
        ("verified", 4, False, "ONBOARDING_REQUIRED", "/profile/onboarding"),
        ("verified", 4, True, "ACTIVE", None),
        ("suspended", 4, True, "RESTRICTED", "/auth/register/status"),
    ],
)
def test_canonical_state_priority(status, consents, complete, expected_state, expected_next):
    uid, _ = _create_user(status=status, complete=complete, consents=consents)
    try:
        with _db() as conn:
            state = resolve_user_state(conn, uid)
        assert state["state"] == expected_state
        assert state["next_path"] == expected_next
    finally:
        _delete_user(uid)
