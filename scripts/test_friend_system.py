"""
NamVibe Friend System Tests
Verifies send, accept, reject, cancel, remove, duplicate prevention,
blocked users, privacy, notifications, and mutual friends.
"""
import os, sys, pytest
from conftest import _ensure_test_user

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5001")


class TestFriendService:
    def _u(self, name):
        from app import app
        with app.app_context():
            uid = _ensure_test_user(name)
            if not uid:
                pytest.skip(f"Could not create user {name}")
            # Exercise eligible users in the guarded test DB. The default
            # @namvibe.local fixtures are intentionally hidden from discovery.
            from app import _execute
            _execute("UPDATE users SET email=%s WHERE id=%s", (name + "@friends.invalid", uid))
            return uid

    def _clean(self, conn, *user_ids):
        with conn.cursor() as cur:
            for uid in user_ids:
                cur.execute("DELETE FROM friend_requests WHERE sender_id = %s OR receiver_id = %s", (uid, uid))
                cur.execute("DELETE FROM friends WHERE user_one = %s OR user_two = %s", (uid, uid))

    def test_send_request(self):
        from app import app, _db
        from services.friend_service import send_request, get_friend_requests, get_sent_requests
        a = self._u("fs_send_a"); b = self._u("fs_send_b")
        with _db() as conn:
            self._clean(conn, a, b)
            result = send_request(conn, a, b, "Hi!")
            assert result["ok"]
            assert result["status"] == "pending"
            received = get_friend_requests(conn, b)
            assert len(received) == 1 and received[0]["sender_id"] == a
            sent = get_sent_requests(conn, a)
            assert len(sent) == 1

    def test_self_request_fails(self):
        from app import app, _db
        from services.friend_service import send_request
        a = self._u("fs_self")
        with _db() as conn:
            result = send_request(conn, a, a)
            assert not result["ok"] and result["error"] == "self"

    def test_duplicate_request_fails(self):
        from app import app, _db
        from services.friend_service import send_request
        a = self._u("fs_dup_a"); b = self._u("fs_dup_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            result = send_request(conn, a, b)
            assert not result["ok"] and result["error"] == "request_pending"

    def test_accept_request(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests, are_friends, get_friend_count
        a = self._u("fs_acc_a"); b = self._u("fs_acc_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            assert len(received) == 1
            result = accept_request(conn, b, received[0]["id"])
            assert result["ok"] and result["status"] == "accepted"
            assert are_friends(conn, a, b)
            assert get_friend_count(conn, a) == 1 and get_friend_count(conn, b) == 1

    def test_accept_wrong_user_fails(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests
        a = self._u("fs_wrong_a"); b = self._u("fs_wrong_b"); c = self._u("fs_wrong_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            result = accept_request(conn, c, received[0]["id"])
            assert not result["ok"] and result["error"] == "not_yours"

    def test_reject_request(self):
        from app import app, _db
        from services.friend_service import send_request, reject_request, get_friend_requests
        a = self._u("fs_rej_a"); b = self._u("fs_rej_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            result = reject_request(conn, b, received[0]["id"])
            assert result["ok"] and result["status"] == "rejected"
            assert len(get_friend_requests(conn, b)) == 0

    def test_cancel_request(self):
        from app import app, _db
        from services.friend_service import send_request, cancel_request, get_sent_requests
        a = self._u("fs_can_a"); b = self._u("fs_can_b")
        with _db() as conn:
            self._clean(conn, a, b)
            sr = send_request(conn, a, b)
            assert sr["ok"] and "request_id" in sr
            result = cancel_request(conn, a, sr["request_id"])
            assert result["ok"] and result["status"] == "cancelled"
            assert len(get_sent_requests(conn, a)) == 0

    def test_remove_friend(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, remove_friend, are_friends, get_friend_requests
        a = self._u("fs_rem_a"); b = self._u("fs_rem_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            accept_request(conn, b, received[0]["id"])
            assert are_friends(conn, a, b)
            result = remove_friend(conn, a, b)
            assert result["ok"]
            assert not are_friends(conn, a, b)

    def test_mutual_accept(self):
        from app import app, _db
        from services.friend_service import send_request, are_friends, get_friend_count
        a = self._u("fs_mut_a"); b = self._u("fs_mut_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, b, a)["ok"]
            sr2 = send_request(conn, a, b)
            assert sr2["ok"] and sr2["status"] == "accepted" and sr2.get("mutual") is True
            assert are_friends(conn, a, b)
            assert get_friend_count(conn, a) == 1 and get_friend_count(conn, b) == 1

    def test_blocked_user_cannot_request(self):
        from app import app, _db
        from services.friend_service import send_request
        a = self._u("fs_blk_a"); b = self._u("fs_blk_b")
        with _db() as conn:
            self._clean(conn, a, b)
            with conn.cursor() as cur:
                cur.execute("INSERT INTO profile_blocked (blocker_id, blocked_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (b, a))
        with _db() as conn:
            result = send_request(conn, a, b)
            assert not result["ok"] and result["error"] == "blocked"

    def test_already_friends_fails(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests
        a = self._u("fs_af_a"); b = self._u("fs_af_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            accept_request(conn, b, received[0]["id"])
            result = send_request(conn, a, b)
            assert not result["ok"] and result["error"] == "already_friends"

    def test_get_friends_list(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests, get_friends
        a = self._u("fs_lst_a"); b = self._u("fs_lst_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            accept_request(conn, b, received[0]["id"])
            fa = get_friends(conn, a); fb = get_friends(conn, b)
        assert len(fa) == 1 and fa[0]["id"] == b
        assert len(fb) == 1 and fb[0]["id"] == a

    def test_friend_status(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests, get_friend_status
        a = self._u("fs_sta_a"); b = self._u("fs_sta_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert get_friend_status(conn, a, b) == "none"
            assert send_request(conn, a, b)["ok"]
            assert get_friend_status(conn, a, b) == "request_sent"
            assert get_friend_status(conn, b, a) == "request_received"
            received = get_friend_requests(conn, b)
            accept_request(conn, b, received[0]["id"])
            assert get_friend_status(conn, a, b) == "friends"
            assert get_friend_status(conn, b, a) == "friends"

    def test_reject_then_resend(self):
        from app import app, _db
        from services.friend_service import send_request, reject_request, get_friend_requests
        a = self._u("fs_rsnd_a"); b = self._u("fs_rsnd_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            received = get_friend_requests(conn, b)
            reject_request(conn, b, received[0]["id"])
            result = send_request(conn, a, b)
            assert result["ok"] and result["status"] == "pending"

    def test_mutual_friend_count(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests, get_mutual_friend_count
        a = self._u("fs_mfc_a"); b = self._u("fs_mfc_b"); c = self._u("fs_mfc_c")
        with _db() as conn:
            self._clean(conn, a, b, c)
            assert send_request(conn, a, b)["ok"]
            accept_request(conn, b, get_friend_requests(conn, b)[0]["id"])
            assert send_request(conn, a, c)["ok"]
            accept_request(conn, c, get_friend_requests(conn, c)[0]["id"])
            assert send_request(conn, b, c)["ok"]
            accept_request(conn, c, get_friend_requests(conn, c)[0]["id"])
        assert get_mutual_friend_count(conn, a, b) >= 1

    def test_notifications_created(self):
        from app import app, _db
        from services.friend_service import send_request, accept_request, get_friend_requests
        from services.notification_service import get_user_notifications
        a = self._u("fs_ntf_a"); b = self._u("fs_ntf_b")
        with _db() as conn:
            self._clean(conn, a, b)
            assert send_request(conn, a, b)["ok"]
            notifs_b = get_user_notifications(conn, b, limit=5)
            assert any(n["type"] == "friend_request" for n in notifs_b), \
                f"Notif types: {[n['type'] for n in notifs_b]}"
            received = get_friend_requests(conn, b)
            accept_request(conn, b, received[0]["id"])
            notifs_a = get_user_notifications(conn, a, limit=10)
            assert any(n["type"] == "friend_accept" for n in notifs_a)

    def test_suggest_friends(self):
        from app import app, _db
        from services.friend_service import suggest_friends
        a = self._u("fs_sug_a")
        with _db() as conn:
            self._clean(conn, a)
            suggestions = suggest_friends(conn, a, limit=5)
            assert isinstance(suggestions, list)

    def test_get_friend_request_id(self):
        from app import app, _db
        from services.friend_service import send_request, get_friend_request_id
        a = self._u("fs_gid_a"); b = self._u("fs_gid_b")
        with _db() as conn:
            self._clean(conn, a, b)
            sr = send_request(conn, a, b)
            assert sr["ok"] and "request_id" in sr
            assert get_friend_request_id(conn, a, b) == sr["request_id"]
            assert get_friend_request_id(conn, b, a) is None
