"""
NamVibe Notification System Tests
Tests notification API endpoints and service layer.
"""
import os, sys, json, time
import pytest
from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5001")


class TestNotificationAPI:
    """Tests the notification API endpoints using Playwright (XHR over cookies)."""

    def _api(self, pw, method, path, body=None):
        cookies = _get_profile_cookies()
        if not cookies:
            return {"ok": False, "data": None, "status": 0}
        b = pw.chromium.launch()
        ctx = b.new_context()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1",
                          "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        result = {"ok": False, "data": None, "status": 0}
        def handle_response(response):
            if path in response.url:
                result["status"] = response.status
                try:
                    result["data"] = response.json()
                    result["ok"] = True
                except Exception:
                    pass
        page.on("response", handle_response)
        try:
            page.goto(BASE, wait_until="domcontentloaded")
            page.evaluate(f"fetch('{BASE}{path}', {{method: '{method}', headers: {{'Content-Type': 'application/json'}}}})")
            page.wait_for_timeout(3000)
        except Exception:
            pass
        ctx.close(); b.close()
        return result

    def _api_post(self, pw, path, body=None):
        cookies = _get_profile_cookies()
        if not cookies:
            return {"ok": False, "data": None, "status": 0}
        b = pw.chromium.launch()
        ctx = b.new_context()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1",
                          "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        result = {"ok": False, "data": None, "status": 0}
        def handle_response(response):
            if path in response.url:
                result["status"] = response.status
                try:
                    result["data"] = response.json()
                    result["ok"] = True
                except Exception:
                    pass
        page.on("response", handle_response)
        try:
            page.goto(BASE + "/home", wait_until="domcontentloaded")
            token = page.evaluate("(document.querySelector('meta[name=\"csrf-token\"]') || {}).content || ''")
            opts = {"method": "POST", "headers": {"Content-Type": "application/json", "X-CSRF-Token": token}}
            if body:
                opts["body"] = body
            page.evaluate(f"fetch('{BASE}{path}', {json.dumps(opts)})")
            page.wait_for_timeout(3000)
        except Exception:
            pass
        ctx.close(); b.close()
        return result

    def test_list_notifications(self, pw):
        """GET /api/notifications returns a list."""
        result = self._api(pw, "GET", "/api/notifications")
        assert result["ok"], f"API call failed: {result}"
        data = result["data"]
        assert data is not None
        assert "notifications" in data
        assert "unread" in data
        assert isinstance(data["notifications"], list)
        assert isinstance(data["unread"], int)

    def test_notifications_unauthenticated(self, pw):
        """Unauthenticated request returns 401."""
        b = pw.chromium.launch()
        page = b.new_page()
        result = {}
        def handler(resp):
            if "/api/notifications" in resp.url and "read" not in resp.url:
                result["status"] = resp.status
        page.on("response", handler)
        page.goto(BASE + "/api/notifications", wait_until="networkidle")
        b.close()
        status = result.get("status", 0)
        assert status in (401, 302, 405), f"Expected 401/302/405, got {status}"


class TestNotificationService:
    """Tests the notification service directly."""

    def test_create_and_read(self, pw):
        """Create a notification via the service and verify it appears in the list."""
        from app import app, _db
        from services.notification_service import create_notification, get_user_notifications, get_unread_count, mark_as_read, mark_all_read, delete_notification

        uid = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")

        if not uid:
            pytest.skip("Could not resolve test user")

        with _db() as conn:
            notif_id = create_notification(conn, uid, "system",
                                           "Test notification title",
                                           message="Test message body")
            assert notif_id is not None, "create_notification returned None"
            assert isinstance(notif_id, int), f"Expected int, got {type(notif_id)}"

            notifs = get_user_notifications(conn, uid, limit=10)
            assert len(notifs) > 0, "No notifications returned"
            found = any(n.get("id") == notif_id for n in notifs)
            assert found, f"Notification id={notif_id} not found in list"

            unread = get_unread_count(conn, uid)
            assert unread >= 1, f"Expected >=1 unread, got {unread}"

            ok = mark_as_read(conn, notif_id, uid)
            assert ok, "mark_as_read returned False"

            unread2 = get_unread_count(conn, uid)
            assert unread2 < unread, f"Unread count should have decreased ({unread2} >= {unread})"

            ok2 = delete_notification(conn, notif_id, uid)
            assert ok2, "delete_notification returned False"

    def test_mark_all_read(self, pw):
        """mark_all_read should clear unread count."""
        from app import app, _db
        from services.notification_service import (
            create_notification, mark_all_read, get_unread_count
        )

        uid = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")

        if not uid:
            pytest.skip("Could not resolve test user")

        with _db() as conn:
            create_notification(conn, uid, "system", "Bulk test notification")
            create_notification(conn, uid, "system", "Another bulk test")

            before = get_unread_count(conn, uid)
            if before < 2:
                pytest.skip("Not enough notifications created")

            count = mark_all_read(conn, uid)
            assert count >= 1, f"Expected >=1 marked, got {count}"

            after = get_unread_count(conn, uid)
            assert after < before, f"Unread count should have decreased ({after} >= {before})"

    def test_actor_and_reference(self, pw):
        """Notifications with actor_id and reference fields should store correctly."""
        from app import app, _db
        from services.notification_service import create_notification, get_user_notifications

        uid = actor_id = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")
            actor_id = _ensure_test_user("otheruser")

        if not uid or not actor_id:
            pytest.skip("Could not resolve test users")

        with _db() as conn:
            nid = create_notification(conn, uid, "follow",
                                       f"User followed you",
                                       actor_id=actor_id,
                                       reference_type="user",
                                       reference_id=str(actor_id),
                                       link_url=f"/profile/@otheruser")
            assert nid is not None

            notifs = get_user_notifications(conn, uid, limit=10)
            for n in notifs:
                if n.get("id") == nid:
                    assert n.get("type") == "follow"
                    assert n.get("actor_id") == actor_id
                    assert n.get("reference_type") == "user"
                    assert n.get("link_url") is not None
                    break
            else:
                pytest.fail(f"Notification id={nid} not found")

    def test_polymorphic_reference_contract(self, pw):
        from uuid import uuid4
        from app import app, _db
        from services.notification_service import create_notification, get_user_notifications

        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")

        media_id = uuid4()
        with _db() as conn:
            uuid_nid = create_notification(
                conn, uid, "system", "Photo reference",
                reference_type="profile_photo", reference_id=media_id)
            bigint_nid = create_notification(
                conn, uid, "message", "Message reference",
                reference_type="message", reference_id=58)
            refs = {row[0]: row[1:] for row in conn.execute(
                "SELECT id, reference_id::text, reference_id_value, reference_id_kind "
                "FROM notifications WHERE id IN (%s, %s)", (uuid_nid, bigint_nid)
            ).fetchall()}
            assert refs[uuid_nid] == (str(media_id), str(media_id), "uuid")
            assert refs[bigint_nid] == (None, "58", "bigint")
            returned = get_user_notifications(conn, uid, limit=50)
            by_id = {row["id"]: row for row in returned}
            assert by_id[uuid_nid]["reference_id"] == str(media_id)
            assert by_id[bigint_nid]["reference_id"] == "58"

            for value, kind, entity in [("not-a-uuid", "uuid", "profile_photo"),
                                         ("5.8", "bigint", "message"),
                                         ("9223372036854775808", "bigint", "message")]:
                with pytest.raises(ValueError):
                    create_notification(conn, uid, "system", "Invalid reference",
                                        reference_type=entity,
                                        reference_id=value,
                                        reference_kind=kind)

    def test_legacy_uuid_reference_fallback(self, pw):
        from uuid import uuid4
        from app import app, _db
        from services.notification_service import get_user_notifications

        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")

        legacy_id = uuid4()
        with _db() as conn:
            row = conn.execute(
                "INSERT INTO notifications "
                "(user_id, type, title, reference_id) VALUES (%s, 'system', %s, %s) "
                "RETURNING id",
                (uid, "Legacy UUID reference", legacy_id),
            ).fetchone()
            notification_id = row[0]
            found = next(
                item for item in get_user_notifications(conn, uid, limit=100)
                if item["id"] == notification_id
            )
            assert found["reference_id"] == str(legacy_id)
            conn.execute("DELETE FROM notifications WHERE id=%s", (notification_id,))

    def test_has_unread(self, pw):
        """has_unread should return True when there are unread notifications."""
        from app import app, _db
        from services.notification_service import create_notification, has_unread, mark_all_read

        uid = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")

        if not uid:
            pytest.skip("Could not resolve test user")

        with _db() as conn:
            create_notification(conn, uid, "system", "Unread check")
            assert has_unread(conn, uid), "Expected has_unread=True after creating notification"

            mark_all_read(conn, uid)
            assert not has_unread(conn, uid), "Expected has_unread=False after mark_all_read"

    def test_create_bulk_notifications(self, pw):
        """create_bulk_notifications should create multiple notifications."""
        from app import app, _db
        from services.notification_service import create_bulk_notifications, get_user_notifications

        uid = uid2 = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")
            uid2 = _ensure_test_user("otheruser")

        if not uid or not uid2:
            pytest.skip("Could not resolve test users")

        with _db() as conn:
            ids = create_bulk_notifications(
                conn,
                [uid, uid2],
                "system",
                "Bulk title",
                message="Bulk message"
            )
            assert len(ids) == 2, f"Expected 2 ids, got {len(ids)}"

            notifs1 = get_user_notifications(conn, uid, limit=5)
            notifs2 = get_user_notifications(conn, uid2, limit=5)

            found1 = any(n.get("type") == "system" for n in notifs1)
            found2 = any(n.get("type") == "system" for n in notifs2)
            assert found1, "User 1 did not receive bulk notification"
            assert found2, "User 2 did not receive bulk notification"

    def test_delete_wrong_owner(self, pw):
        """Deleting another user's notification should return False."""
        from app import app, _db
        from services.notification_service import create_notification, delete_notification

        uid = uid2 = None
        with app.app_context():
            from conftest import _ensure_test_user
            uid = _ensure_test_user("testuser")
            uid2 = _ensure_test_user("otheruser")

        if not uid or not uid2:
            pytest.skip("Could not resolve test users")

        with _db() as conn:
            nid = create_notification(conn, uid, "system", "Ownership test")
            assert nid is not None

            ok = delete_notification(conn, nid, uid2)
            assert not ok, "Should not be able to delete another user's notification"

            ok = delete_notification(conn, nid, uid)
            assert ok, "Owner should be able to delete their notification"
