import sys, os
# Explicit test-environment flag: makes app.py register test-only endpoints
# (e.g. the /auth/_test/verification-token helper) in the pytest process.
# Production never sets this, so the endpoints are absent from the URL map.
os.environ.setdefault("ENABLE_TEST_ENDPOINTS", "1")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from test_db_guard import validate_explicit_test_dsn

# Never allow app.py or a fixture to inherit the developer's production
# DATABASE_URL.  A writable test run must explicitly provide a local DSN.
_EXPLICIT_TEST_DSN = os.environ.get("NAMVIBE_TEST_DATABASE_URL", "").strip()
if _EXPLICIT_TEST_DSN:
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    import secrets
    os.environ.setdefault("NAMVIBE_WALLET_MASTER_KEY", secrets.token_hex(32))
    os.environ["DATABASE_URL"] = _EXPLICIT_TEST_DSN
else:
    os.environ["DATABASE_URL"] = ""

TEST_USERS = {}
PROFILE_FIXTURE_USERS = {"testuser", "otheruser"}

def _ensure_test_user(username="testuser"):
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    if username in TEST_USERS:
        return TEST_USERS[username]
    from app import app, _query_one, _execute
    with app.app_context():
        if username in PROFILE_FIXTURE_USERS:
            _execute(
                "INSERT INTO users (username, email, password_hash, account_status) VALUES (%s, %s, %s, 'verified') "
                "ON CONFLICT (username) DO UPDATE SET account_status = 'verified'",
                (username, f"{username}@namvibe.local", "testpass123"),
            )
        else:
            _execute(
                "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s) "
                "ON CONFLICT (username) DO UPDATE SET username = EXCLUDED.username",
                (username, f"{username}@namvibe.local", "testpass123"),
            )
        row = _query_one("SELECT id FROM users WHERE username = %s", (username,))
        user_id = row[0] if row else 1
        try:
            if username in PROFILE_FIXTURE_USERS:
                _execute(
                    "UPDATE users SET first_name=%s, last_name=%s, age=%s, gender=%s, "
                    "location=%s, bio=%s, account_status='verified' WHERE id=%s",
                    ("Test" if username == "testuser" else "Other", "User", 25, "male",
                     "New York", "A disposable profile test user.", user_id),
                )
            else:
                _execute(
                    "UPDATE users SET first_name=%s, last_name=%s, age=%s, gender=%s, "
                    "location=%s WHERE id=%s",
                    ("Test" if username == "testuser" else "Other", "User", 25, "male",
                     "New York", user_id),
                )
        except Exception:
            pass
        if username in PROFILE_FIXTURE_USERS:
            _execute(
                "INSERT INTO profile_core (user_id, display_name, full_name, profile_status) "
                "VALUES (%s, %s, %s, 'active') "
                "ON CONFLICT (user_id) DO UPDATE SET profile_status='active', display_name=EXCLUDED.display_name, full_name=EXCLUDED.full_name",
                (user_id, username.title(), username.title()),
            )
            _execute("UPDATE profile_core SET occupation='Test engineer' WHERE user_id=%s", (user_id,))
    TEST_USERS[username] = user_id
    return user_id


def _get_profile_cookies(username="testuser"):
    # Keep the legacy browser suite self-contained when pointed at a disposable
    # database: both the signed-in fixture and its public comparison profile
    # must be active profile records, not merely rows in users.
    uid = _ensure_test_user(username)
    if username == "testuser":
        _ensure_test_user("otheruser")
    from app import app
    with app.test_client() as client:
        with client.session_transaction() as s:
            s["user_id"] = uid
            s["username"] = username
            s["avatar"] = ""
        cookie = client.get_cookie("session")
        if not cookie:
            return {}
        return {"session": cookie.value}


def _ensure_message_pair():
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    from app import app, _query_one, _execute
    with app.app_context():
        left = _ensure_test_user("testuser")
        right = _ensure_test_user("otheruser")
        a, b = (left, right) if left < right else (right, left)
        _execute(
            """
            INSERT INTO matches (user_id_1, user_id_2, compatibility, status, matched_via)
            VALUES (%s, %s, 90, 'matched', 'manual')
            ON CONFLICT DO NOTHING
            """,
            (a, b),
        )
        return a, b


@pytest.fixture
def pw():
    """Yields a function-scoped playwright instance.
    Each test gets a fresh sync_playwright context to avoid cross-file event loop issues."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        yield p


@pytest.fixture
def wallet_test_credits(monkeypatch):
    """Only seed synthetic credits inside isolated wallet tests."""
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    from services import coin_registry
    real = coin_registry.issue_credit

    def seed(db, uid, amount, txn, kind, ref):
        assert db.info.dbname.endswith("_test") and db.info.host in ("localhost", "127.0.0.1")
        if kind == "wallet_topup":
            return real(db,uid,amount,txn,kind,ref)
        coin_registry.mint(db,uid,amount,txn,kind=="gift_received")

    monkeypatch.setattr(coin_registry, "issue_credit", seed)
