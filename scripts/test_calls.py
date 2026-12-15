"""Tests for the calling system (core lifecycle)."""
import pytest

from conftest import _ensure_test_user


class TestCalls:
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

    def test_redial_expires_only_old_invitations(self):
        from app import _db
        from services.call_service import create_call, get_call
        a, b = self._u("retry_call_a"), self._u("retry_call_b")
        with _db() as conn:
            self._clean(conn, a, b)
            old = self._make(conn, a, b)
            assert create_call(conn, a, [b])["error"] == "already_ringing"
            conn.execute("UPDATE calls SET created_at=now()-interval '61 seconds' WHERE id=%s", (old,))
            new = self._make(conn, a, b)
            assert get_call(conn, old, a)["status"] == "missed"
            assert get_call(conn, new, a)["status"] == "ringing"
            assert conn.execute("SELECT count(*) FROM missed_calls WHERE call_id=%s AND user_id=%s", (old,b)).fetchone()[0] == 1
            self._clean(conn, a, b)

    def test_create_voice_call(self):
        from app import app, _db
        from services.call_service import create_call, get_call
        a = self._u("c_create_a")
        b = self._u("c_create_b")
        with _db() as conn:
            self._clean(conn, a, b)
            result = create_call(conn, a, [b], call_type="voice")
            assert result["ok"]
            call = get_call(conn, result["call_id"], a)
            assert call["call_type"] == "voice"
            assert call["status"] == "ringing"
            assert len(call["members"]) == 2
            assert call["room_name"].startswith("call_")

    def test_create_video_call(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_vid_a")
        b = self._u("c_vid_b")
        with _db() as conn:
            self._clean(conn, a, b)
            result = create_call(conn, a, [b], call_type="video")
            assert result["ok"]
            assert result["call_id"]

    def test_invalid_call_type(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_type_a")
        b = self._u("c_type_b")
        with _db() as conn:
            self._clean(conn, a, b)
            result = create_call(conn, a, [b], call_type="fax")
            assert not result["ok"]
            assert result["error"] == "invalid_call_type"

    def test_no_callee(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_noc_a")
        with _db() as conn:
            self._clean(conn, a)
            result = create_call(conn, a, [])
            assert not result["ok"]
            assert result["error"] == "no_callee"

    def test_group_call_requires_two(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_grp_a")
        b = self._u("c_grp_b")
        with _db() as conn:
            self._clean(conn, a, b)
            result = create_call(conn, a, [b], call_type="group")
            assert not result["ok"]
            assert result["error"] == "group_requires_2"

    def test_group_call_three(self):
        from app import app, _db
        from services.call_service import create_call, get_call
        a = self._u("c_gr3_a")
        b = self._u("c_gr3_b")
        c = self._u("c_gr3_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            result = create_call(conn, a, [b, c], call_type="group")
            assert result["ok"], result
            call = get_call(conn, result["call_id"], a)
            assert len(call["members"]) == 3

    def test_self_call_fails(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_self_a")
        with _db() as conn:
            self._clean(conn, a)
            result = create_call(conn, a, [a])
            assert not result["ok"]
            assert result["error"] == "self_call"

    def test_accept_call(self):
        from app import app, _db
        from services.call_service import create_call, accept_call, get_call
        a = self._u("c_acc_a")
        b = self._u("c_acc_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = accept_call(conn, b, cid)
            assert result["ok"]
            call = get_call(conn, cid, a)
            assert call["status"] == "ongoing"
            members = {m["user_id"]: m["join_status"] for m in call["members"]}
            assert members[b] == "joined"

    def test_accept_not_member_fails(self):
        from app import app, _db
        from services.call_service import create_call, accept_call
        a = self._u("c_anm_a")
        b = self._u("c_anm_b")
        c = self._u("c_anm_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            cid = self._make(conn, a, b)
            result = accept_call(conn, c, cid)
            assert not result["ok"]
            assert result["error"] == "not_a_member"

    def test_reject_call(self):
        from app import app, _db
        from services.call_service import create_call, reject_call, get_call
        a = self._u("c_rej_a")
        b = self._u("c_rej_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = reject_call(conn, b, cid)
            assert result["ok"]
            call = get_call(conn, cid, a)
            assert call["status"] == "rejected"

    def test_cancel_call(self):
        from app import app, _db
        from services.call_service import create_call, cancel_call, get_call
        a = self._u("c_can_a")
        b = self._u("c_can_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = cancel_call(conn, a, cid)
            assert result["ok"]
            assert get_call(conn, cid, a)["status"] == "cancelled"

    def test_cancel_not_owner_fails(self):
        from app import app, _db
        from services.call_service import create_call, cancel_call
        a = self._u("c_cno_a")
        b = self._u("c_cno_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = cancel_call(conn, b, cid)
            assert not result["ok"]
            assert result["error"] == "not_owner"

    def test_end_call(self):
        from app import app, _db
        from services.call_service import create_call, accept_call, end_call, get_call
        a = self._u("c_end_a")
        b = self._u("c_end_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            accept_call(conn, b, cid)
            result = end_call(conn, a, cid)
            assert result["ok"]
            assert get_call(conn, cid, a)["status"] == "ended"

    def test_join_leave(self):
        from app import app, _db
        from services.call_service import create_call, join_call, leave_call, get_call
        a = self._u("c_jl_a")
        b = self._u("c_jl_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            assert join_call(conn, b, cid)["ok"]
            call = get_call(conn, cid, a)
            members = {m["user_id"]: m["join_status"] for m in call["members"]}
            assert members[b] == "joined"
            assert leave_call(conn, b, cid)["ok"]
            call = get_call(conn, cid, a)
            members = {m["user_id"]: m["join_status"] for m in call["members"]}
            assert members[b] == "left"

    def test_mute_toggles(self):
        from app import app, _db
        from services.call_service import create_call, mute_audio, mute_video, toggle_camera, toggle_screen_share
        a = self._u("c_mut_a")
        b = self._u("c_mut_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            assert mute_audio(conn, a, cid, True)["ok"]
            assert mute_video(conn, a, cid, True)["ok"]
            assert toggle_camera(conn, a, cid, False)["ok"]
            assert toggle_screen_share(conn, a, cid, True)["ok"]
            with conn.cursor() as cur:
                cur.execute("SELECT audio_muted, video_muted, screen_share FROM call_members WHERE call_id = %s AND user_id = %s", (cid, a))
                row = cur.fetchone()
                assert row[0] is True and row[1] is True and row[2] is True

    def test_record_stop(self):
        from app import app, _db
        from services.call_service import create_call, record_call, stop_recording
        a = self._u("c_rec_a")
        b = self._u("c_rec_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            result = record_call(conn, a, cid)
            assert result["ok"]
            rec_id = result["recording_id"]
            assert stop_recording(conn, a, cid, recording_id=rec_id)["ok"]
            with conn.cursor() as cur:
                cur.execute("SELECT status FROM call_recordings WHERE id = %s", (rec_id,))
                assert cur.fetchone()[0] == "completed"

    def test_devices(self):
        from app import app, _db
        from services.call_service import upsert_call_device, get_call_devices
        a = self._u("c_dev_a")
        with _db() as conn:
            self._clean(conn, a)
            assert upsert_call_device(conn, a, "audio_input", "mic-1", "Built-in Mic")["ok"]
            assert upsert_call_device(conn, a, "video", "cam-1", "FaceTime HD")["ok"]
            devices = get_call_devices(conn, a)
            types = [d["device_type"] for d in devices]
            assert "audio_input" in types and "video" in types

    def test_active_calls(self):
        from app import app, _db
        from services.call_service import create_call, active_calls
        a = self._u("c_act_a")
        b = self._u("c_act_b")
        with _db() as conn:
            self._clean(conn, a, b)
            cid = self._make(conn, a, b)
            calls = active_calls(conn, b)
            assert any(c["id"] == cid for c in calls)

    def test_blocked_relationship_fails(self):
        from app import app, _db
        from services.call_service import create_call
        a = self._u("c_blk_a")
        b = self._u("c_blk_b")
        with _db() as conn:
            self._clean(conn, a, b)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO profile_blocked (blocker_id, blocked_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (a, b))
            result = create_call(conn, a, [b])
            assert not result["ok"]
            assert result["error"] == "blocked"

    def test_answer_retry_and_stale_decline(self):
        from app import _db
        from services.call_service import accept_call, reject_call, incoming_calls
        caller, callee = self._u("retry_caller"), self._u("retry_callee")
        with _db() as conn:
            self._clean(conn, caller, callee)
            cid = self._make(conn, caller, callee)
            assert incoming_calls(conn, callee)[0]["join_status"] == "pending"
            assert not accept_call(conn, caller, cid)["ok"]
            assert accept_call(conn, callee, cid)["ok"]
            assert accept_call(conn, callee, cid)["already_joined"]
            assert not reject_call(conn, callee, cid)["ok"]
            assert incoming_calls(conn, callee)[0]["join_status"] == "joined"
            assert conn.execute("SELECT count(*) FROM call_events WHERE call_id=%s AND event_type='call_accepted'", (cid,)).fetchone()[0] == 1
