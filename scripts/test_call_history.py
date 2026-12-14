"""Tests for call history, missed calls and recordings persistence."""
import pytest

from conftest import _ensure_test_user


class TestCallHistory:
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
                cur.execute("DELETE FROM calls WHERE caller_id = %s", (uid,))
                cur.execute("DELETE FROM call_members WHERE user_id = %s", (uid,))

    def _make(self, conn, caller, callee, call_type="voice"):
        from services.call_service import create_call
        result = create_call(conn, caller, [callee], call_type=call_type)
        assert result["ok"], result
        return result["call_id"]

    def test_history_after_end(self):
        from app import app, _db
        from services.call_service import create_call, accept_call, end_call, call_history
        a = self._u("ch_end_a")
        b = self._u("ch_end_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            accept_call(conn, b, cid)
            end_call(conn, a, cid)
            ha = call_history(conn, a)
            hb = call_history(conn, b)
            assert any(h["call_id"] == cid for h in ha)
            assert any(h["call_id"] == cid for h in hb)
            row = next(h for h in ha if h["call_id"] == cid)
            assert row["status"] == "ended"
            assert row["direction"] == "outgoing"
            assert row["other_user_id"] == b

    def test_history_after_reject(self):
        from app import app, _db
        from services.call_service import create_call, reject_call, call_history
        a = self._u("ch_rej_a")
        b = self._u("ch_rej_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            reject_call(conn, b, cid)
            ha = call_history(conn, a)
            row = next(h for h in ha if h["call_id"] == cid)
            assert row["status"] == "rejected"
            assert row["direction"] == "outgoing"

    def test_history_after_cancel(self):
        from app import app, _db
        from services.call_service import create_call, cancel_call, call_history
        a = self._u("ch_can_a")
        b = self._u("ch_can_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            cancel_call(conn, a, cid)
            hb = call_history(conn, b)
            row = next(h for h in hb if h["call_id"] == cid)
            assert row["status"] == "cancelled"
            assert row["direction"] == "incoming"

    def test_missed_call_timeout(self):
        from app import app, _db
        from services.call_service import create_call, cleanup_expired_rooms, missed_calls
        from services.call_service import _utcnow, RING_TIMEOUT_SECONDS
        from datetime import timedelta
        a = self._u("ch_mis_a")
        b = self._u("ch_mis_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE calls SET created_at = %s WHERE id = %s",
                    (_utcnow() - timedelta(seconds=RING_TIMEOUT_SECONDS + 5), cid),
                )
            cleaned = cleanup_expired_rooms(conn)
            assert cleaned >= 1
            miss = missed_calls(conn, b)
            assert any(m["call_id"] == cid for m in miss)

    def test_mark_missed_read(self):
        from app import app, _db
        from services.call_service import create_call, cleanup_expired_rooms, missed_calls, mark_missed_read
        from services.call_service import _utcnow, RING_TIMEOUT_SECONDS
        from datetime import timedelta
        a = self._u("ch_read_a")
        b = self._u("ch_read_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            with conn.cursor() as cur:
                cur.execute("UPDATE calls SET created_at = %s WHERE id = %s",
                            (_utcnow() - timedelta(seconds=RING_TIMEOUT_SECONDS + 5), cid))
            cleanup_expired_rooms(conn)
            miss = missed_calls(conn, b)
            assert any(m["call_id"] == cid for m in miss)
            mark_missed_read(conn, b)
            miss = missed_calls(conn, b)
            row = next(m for m in miss if m["call_id"] == cid)
            assert row["is_read"] is True

    def test_duration_recorded(self):
        from app import app, _db
        from services.call_service import create_call, accept_call, end_call, call_history
        a = self._u("ch_dur_a")
        b = self._u("ch_dur_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            accept_call(conn, b, cid)
            end_call(conn, a, cid)
            ha = call_history(conn, a)
            row = next(h for h in ha if h["call_id"] == cid)
            assert row["duration_ms"] is not None
