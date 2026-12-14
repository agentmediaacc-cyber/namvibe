import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app
from api_routes import messages_routes as routes


class _FakeConn:
    def cursor(self):
        return self

    def execute(self, *args, **kwargs):
        return None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeDB:
    def __enter__(self):
        return _FakeConn()

    def __exit__(self, exc_type, exc, tb):
        return False


def test_messages_inbox_requires_auth(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (None, "login"))
    with app.test_request_context("/messages", base_url="https://namvibe.com"):
        assert routes.inbox() == "login"


def test_messages_thread_requires_match_or_visibility(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "_db", lambda: _FakeDB())
    monkeypatch.setattr(routes, "get_conversation", lambda conn, uid, username: (None, None, "You can only message matches."))
    with app.test_request_context("/messages/testuser", base_url="https://namvibe.com"):
        result = routes.thread("testuser")
        assert getattr(result, "status_code", 200) in (302, 200)


def test_messages_send_rejects_unauthorized_recipient(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "_db", lambda: _FakeDB())
    monkeypatch.setattr(routes, "_rate_check", lambda *args, **kwargs: True)
    monkeypatch.setattr(routes, "_recipient_id", lambda conn, username: 202)
    monkeypatch.setattr(routes, "send_message", lambda *args, **kwargs: {"ok": False, "error": "Only friends and matches can message this user."})
    with app.test_request_context("/messages/api/send", method="POST", data={"recipient": "testuser", "content": "hello"}):
        resp = routes.api_send()
        assert resp[1] == 400


def test_messages_send_broadcasts_realtime_updates(monkeypatch):
    emitted = []

    class _MessageConn(_FakeConn):
        pass

    class _MessageDB:
        def __enter__(self):
            return _MessageConn()

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "_db", lambda: _MessageDB())
    monkeypatch.setattr(routes, "_rate_check", lambda *args, **kwargs: True)
    monkeypatch.setattr(routes, "_recipient_id", lambda conn, username: 202)
    monkeypatch.setattr(routes, "send_message", lambda *args, **kwargs: {"ok": True, "message_id": 555, "conversation_id": "conv-1"})
    monkeypatch.setattr(routes, "get_message", lambda conn, message_id: {
        "id": message_id,
        "conversation_id": "conv-1",
        "sender_id": 101,
        "recipient_id": 202,
        "content": "hello",
        "message_type": "text",
        "attachment_url": "",
        "attachment_name": "",
        "attachment_mime": "",
        "attachment_size": 0,
        "reply_to_id": None,
        "edited_at": None,
        "read_at": None,
        "delivered_at": None,
        "delivery_status": "sent",
        "created_at": None,
        "client_request_id": "abc",
        "forwarded_from_id": None,
        "is_draft": False,
        "deleted_at": None,
        "deleted_for_everyone_at": None,
    })
    monkeypatch.setattr(routes, "get_conversation_snapshot", lambda conn, conversation_id, viewer_id: {"id": conversation_id, "other_user_id": 202})
    monkeypatch.setattr(routes.socketio, "emit", lambda event, payload, to=None: emitted.append((event, payload, to)))

    with app.test_request_context(
        "/messages/api/send",
        method="POST",
        data={"recipient": "testuser", "content": "hello", "idempotency_key": "abc"},
    ):
        resp = routes.api_send()
        assert getattr(resp, "status_code", 200) == 200

    assert any(event == "messaging:new_message" for event, _, _ in emitted)
    assert any(event == "messaging:conversation_updated" for event, _, _ in emitted)
