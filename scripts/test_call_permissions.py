"""Security & permission tests for the calling system."""
import pytest

from conftest import _ensure_test_user


@pytest.fixture
def signing_secret(monkeypatch):
    """Exercise the real token signer offline without production credentials."""
    import secrets
    from services import livekit_service as livekit

    secret = secrets.token_hex(32)
    monkeypatch.setattr(livekit, "_LIVEKIT_API_KEY", secrets.token_hex(12))
    monkeypatch.setattr(livekit, "_LIVEKIT_API_SECRET", secret)
    monkeypatch.setattr(livekit, "_LIVEKIT_URL", "https://livekit.invalid")
    monkeypatch.setattr(livekit, "_LIVEKIT_WS_URL", "wss://livekit.invalid")
    monkeypatch.setattr(livekit, "_ready", True)
    return secret


class TestCallPermissions:
    def _u(self, name):
        from app import app
        with app.app_context():
            uid = _ensure_test_user(name)
            if not uid:
                pytest.skip(f"Could not create user {name}")
            return uid

    def _clean(self, conn, *user_ids):
        with conn.cursor() as cur:
            for uid in user_ids:
                cur.execute("DELETE FROM call_events WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM call_history WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM missed_calls WHERE user_id = %s OR caller_id = %s", (uid, uid))
                cur.execute("DELETE FROM call_recordings WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM call_devices WHERE user_id = %s", (uid,))
                cur.execute("DELETE FROM calls WHERE caller_id = %s", (uid,))
                cur.execute("DELETE FROM call_members WHERE user_id = %s", (uid,))

    def _make(self, conn, caller, callee, call_type="voice"):
        from services.call_service import create_call
        result = create_call(conn, caller, [callee], call_type=call_type)
        assert result["ok"], result
        return result["call_id"]

    def test_get_call_requires_membership(self):
        from app import app, _db
        from services.call_service import create_call, get_call
        a = self._u("cp_get_a")
        b = self._u("cp_get_b")
        c = self._u("cp_get_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            cid = self._make(conn, a, b)
            assert get_call(conn, cid, c) is None

    def test_accept_requires_membership(self):
        from app import app, _db
        from services.call_service import create_call, accept_call
        a = self._u("cp_acc_a")
        b = self._u("cp_acc_b")
        c = self._u("cp_acc_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            cid = self._make(conn, a, b)
            result = accept_call(conn, c, cid)
            assert result["error"] == "not_a_member"

    def test_end_requires_membership(self):
        from app import app, _db
        from services.call_service import create_call, end_call
        a = self._u("cp_end_a")
        b = self._u("cp_end_b")
        c = self._u("cp_end_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            cid = self._make(conn, a, b)
            result = end_call(conn, c, cid)
            assert result["error"] == "not_a_member"

    def test_cancel_requires_owner(self):
        from app import app, _db
        from services.call_service import create_call, cancel_call
        a = self._u("cp_can_a")
        b = self._u("cp_can_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            assert cancel_call(conn, b, cid)["error"] == "not_owner"

    def test_token_requires_active_member(self, signing_secret):
        from app import app, _db
        from services.call_service import create_call, end_call, get_call_token
        a = self._u("cp_tok_a")
        b = self._u("cp_tok_b")
        c = self._u("cp_tok_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            cid = self._make(conn, a, b)
            result = get_call_token(conn, c, cid)
            assert result["error"] == "not_a_member"
            result = get_call_token(conn, a, cid)
            assert result["ok"] is True
            assert result["token"]
            assert result["room"]
            assert result["ws_url"]
            end_call(conn, a, cid)
            result = get_call_token(conn, a, cid)
            assert result["error"] == "call_not_active"

    def test_token_does_not_include_secrets(self, signing_secret):
        from app import app, _db
        from services.call_service import create_call, get_call_token
        a = self._u("cp_se_a")
        b = self._u("cp_se_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = get_call_token(conn, a, cid)
            assert result["ok"]
            assert signing_secret not in str(result)
            payload = result["token"]
            import os
            for secret in ("LIVEKIT_API_SECRET",):
                val = os.environ.get(secret)
                if val:
                    assert val not in payload
            assert "api_key" not in result
            assert "secret" not in str(result)

    def test_webrtc_config_no_secrets(self):
        from app import app
        from services.livekit_service import webrtc_config
        cfg = webrtc_config()
        assert "ws_url" in cfg or "wsUrl" in cfg
        serialized = str(cfg)
        import os
        val = os.environ.get("LIVEKIT_API_SECRET")
        if val:
            assert val not in serialized

    def test_upsert_device_requires_id(self):
        from app import app, _db
        from services.call_service import upsert_call_device
        a = self._u("cp_dev_a")
        with _db() as conn:
            self._clean(conn, a)
            result = upsert_call_device(conn, a, "audio_input", "")
            assert not result["ok"]

    def test_rate_limited_create(self):
        from app import app, _db
        from services.call_service import create_call, cancel_call
        a = self._u("cp_rl_a")
        b = self._u("cp_rl_b")
        with _db() as conn:
            self._clean(conn, a, b)
            for _ in range(3):
                result = create_call(conn, a, [b])
                assert result["ok"]
                assert cancel_call(conn, a, result["call_id"])["ok"]
            result = create_call(conn, a, [b])
            assert result["ok"]
            assert cancel_call(conn, a, result["call_id"])["ok"]


def test_concurrent_dial_creates_one_invitation():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app import app, _db
    from services.call_service import create_call

    caller, callee = [_ensure_test_user(n) for n in ("doublecaller", "doublereceiver")]
    with _db() as db:
        db.execute("DELETE FROM calls WHERE caller_id=%s", (caller,))
    ready = Barrier(2)

    def dial(kind):
        with app.app_context(), _db() as db:
            ready.wait(timeout=10)
            return create_call(db, caller, [callee], kind)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(dial, ["voice", "video"]))
    assert sum(result["ok"] for result in results) == 1
    assert any(result.get("error") == "already_ringing" for result in results)
    with _db() as db:
        assert db.execute("SELECT count(*) FROM calls WHERE caller_id=%s", (caller,)).fetchone()[0] == 1
