import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.messaging_service as messaging


class FakeCursor:
    def __init__(self, handler):
        self.handler = handler
        self.description = None
        self.rowcount = 0
        self.rows = []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        self.rows, self.description, self.rowcount = self.handler(sql, params)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConn:
    def __init__(self, handler):
        self.handler = handler

    def cursor(self):
        return FakeCursor(self.handler)


def _bundle():
    return {
        "matches": [{"id": 1}],
        "privacy": {"allow_messages": "matches"},
    }


def test_message_authorization_requires_match_or_public_policy(monkeypatch):
    monkeypatch.setattr("services.authz_service.member_access", lambda conn, uid: (True, None))
    calls = []

    def handler(sql, params):
        calls.append(sql)
        up = sql.upper()
        if "FROM PROFILE_PRIVACY" in up:
            return [(1, "matches")], [("id",), ("allow_messages",)], 1
        if "FROM MATCHES" in up:
            return [(1,)], [("id",)], 1
        if "FROM USERS" in up:
            return [("registered", False)], [("account_status",), ("in_pipeline",)], 1
        return [], None, 0

    ok, reason = messaging._user_can_message(FakeConn(handler), 1, 2)
    assert ok is True
    assert reason == ""
    assert any("PROFILE_PRIVACY" in sql.upper() for sql in calls)


def test_send_message_creates_conversation_and_message(monkeypatch):
    monkeypatch.setattr("services.authz_service.member_access", lambda conn, uid: (True, None))
    state = {"conversation": False}

    def handler(sql, params):
        up = sql.upper()
        if "FROM PROFILE_PRIVACY" in up:
            return [(1, "everyone")], [("id",), ("allow_messages",)], 1
        if "FROM USERS" in up:
            return [("registered", False)], [("account_status",), ("in_pipeline",)], 1
        if "INSERT INTO CONVERSATIONS" in up:
            state["conversation"] = True
            return [("conv-1", 1, 2, None, None, None, None)], [("id",), ("user_id_1",), ("user_id_2",), ("created_at",), ("updated_at",), ("last_message_at",), ("last_message_id",)], 1
        if "INSERT INTO MESSAGES" in up:
            return [("msg-1", "2026-07-24T00:00:00Z")], [("id",), ("created_at",)], 1
        if "FROM MATCHES" in up:
            return [(1,)], [("id",)], 1
        return [], None, 0

    result = messaging.send_message(FakeConn(handler), 1, 2, "hello", attachment={"mime_type": "text/plain", "size": 10})
    assert result["ok"] is True
    assert state["conversation"] is True


def test_edit_delete_react_and_typing_helpers(monkeypatch):
    def handler(sql, params):
        up = sql.upper()
        if "SELECT" in up and "FROM MESSAGES" in up:
            return [(5, "c1", 1, 2, "hi", "text", "", "", "", None, None, None, None, None, "sent", "2026-07-24T00:00:00Z", None, False, None, None, None)], [
                ("id",), ("conversation_id",), ("sender_id",), ("recipient_id",), ("content",), ("message_type",),
                ("attachment_url",), ("attachment_name",), ("attachment_mime",), ("attachment_size",), ("reply_to_id",),
                ("edited_at",), ("read_at",), ("delivered_at",), ("delivery_status",), ("created_at",),
                ("forwarded_from_id",), ("is_draft",), ("deleted_at",), ("deleted_for_everyone_at",), ("client_request_id",),
            ], 1
        if "JOIN CONVERSATION_PARTICIPANTS" in up:
            return [("c1", 1, 2, None, None, None, None, None, None, None, 0)], [
                ("id",), ("user_id_1",), ("user_id_2",), ("last_message_at",), ("last_message_id",), ("updated_at",),
                ("archived_at",), ("muted_until",), ("pinned_at",), ("hidden_at",), ("last_read_message_id",),
            ], 1
        if "UPDATE MESSAGES" in up or "INSERT INTO MESSAGE_REACTIONS" in up or "INSERT INTO MESSAGE_TYPING_STATE" in up:
            return [(1,)], [("id",)], 1
        return [], None, 0

    conn = FakeConn(handler)
    assert messaging.edit_message(conn, "m1", 1, "edit")
    assert messaging.delete_message_for_me(conn, "5", 1)
    assert messaging.react_message(conn, "5", 1, "❤️")
    assert messaging.set_typing(conn, "c1", 1, True) is None


def test_message_pagination_and_drafts(monkeypatch):
    rows = {
        "conversations": [
            ("c1", 1, 2, None, None, "2026-07-24T00:00:00Z", None, None, None, None, 2, "bob", "Bob", "", "", False, None, 0, "hello"),
            ("c2", 1, 3, None, None, "2026-07-24T01:00:00Z", None, None, None, None, 3, "cara", "Cara", "", "", False, None, 1, "hi"),
        ],
        "messages": [
            (2, "c1", 1, 2, "older", "text", "", "", "", None, None, None, None, None, "sent", "2026-07-24T00:10:00Z", None, False, None, None, None, [], []),
            (3, "c1", 2, 1, "newer", "text", "", "", "", None, None, None, None, None, "sent", "2026-07-24T00:11:00Z", None, False, None, None, None, [], []),
        ],
    }

    def handler(sql, params):
        up = sql.upper()
        if "FROM CONVERSATIONS" in up:
            return rows["conversations"] + [(None,) * 19], [("id",), ("user_id_1",), ("user_id_2",), ("last_message_at",), ("last_message_id",), ("updated_at",), ("archived_at",), ("muted_until",), ("pinned_at",), ("hidden_at",), ("other_id",), ("username",), ("first_name",), ("last_name",), ("avatar",), ("is_online",), ("last_active",), ("unread_count",), ("last_message_preview",)], 2
        if "FROM MESSAGES" in up:
            return rows["messages"] + [(None,) * 22], [("id",), ("conversation_id",), ("sender_id",), ("recipient_id",), ("content",), ("message_type",), ("attachment_url",), ("attachment_name",), ("attachment_mime",), ("attachment_size",), ("reply_to_id",), ("edited_at",), ("read_at",), ("delivered_at",), ("delivery_status",), ("created_at",), ("forwarded_from_id",), ("is_draft",), ("deleted_at",), ("deleted_for_everyone_at",), ("client_request_id",), ("reactions",), ("receipts",)], 2
        if "INSERT INTO MESSAGE_DRAFTS" in up:
            return [(1,)], [("id",)], 1
        return [], None, 0

    conn = FakeConn(handler)
    conversations, cursor = messaging.list_conversations_page(conn, 1, limit=1)
    assert len(conversations) == 1
    assert cursor is not None
    messages, msg_cursor = messaging.list_messages(conn, "c1", 1, limit=1)
    assert len(messages) == 1
    assert msg_cursor is not None
    assert messaging.save_draft(conn, "c1", 1, "draft text", {"mime_type": "text/plain"}) is True


def test_cursor_roundtrip_uses_last_separator():
    cursor = messaging._make_cursor("2026-07-24T00:11:00Z", "abc-123")
    assert cursor is not None
    parsed = messaging._parse_cursor(cursor)
    assert parsed is not None
    ts, mid = parsed
    assert ts.isoformat().startswith("2026-07-24T00:11:00")
    assert mid == "abc-123"


def test_react_and_delete_require_conversation_membership():
    executed = []

    def handler(sql, params):
        executed.append(sql)
        up = sql.upper()
        if "SELECT" in up and "FROM MESSAGES" in up:
            return [(9, "cX", 1, 2, "private", "text", "", "", "", None, None, None, None, None, "sent", "2026-07-24T00:00:00Z", None, False, None, None, None)], [
                ("id",), ("conversation_id",), ("sender_id",), ("recipient_id",), ("content",), ("message_type",),
                ("attachment_url",), ("attachment_name",), ("attachment_mime",), ("attachment_size",), ("reply_to_id",),
                ("edited_at",), ("read_at",), ("delivered_at",), ("delivery_status",), ("created_at",),
                ("forwarded_from_id",), ("is_draft",), ("deleted_at",), ("deleted_for_everyone_at",), ("client_request_id",),
            ], 1
        if "FROM MATCHES" in up:
            return [(1,)], [("id",)], 1
        return [], None, 0

    conn = FakeConn(handler)
    assert messaging.delete_message_for_me(conn, "9", 3) is False
    assert messaging.react_message(conn, "9", 3, "❤️") is False
    assert messaging.remove_reaction(conn, "9", 3, "❤️") is False
    assert not any("UPDATE MESSAGES" in sql.upper() or "INSERT INTO MESSAGE_REACTIONS" in sql.upper() or "DELETE FROM MESSAGE_REACTIONS" in sql.upper() for sql in executed)


def test_mark_read_writes_idempotent_receipts():
    executed = []

    def handler(sql, params):
        executed.append((sql, params))
        up = sql.upper()
        if "UPDATE MESSAGES" in up:
            return [(10,), (11,)], [("id",)], 2
        if "INSERT INTO MESSAGE_READ_RECEIPTS" in up:
            return [], None, 2
        if "UPDATE CONVERSATION_PARTICIPANTS" in up:
            return [], None, 1
        return [], None, 0

    conn = FakeConn(handler)
    messaging.mark_read(conn, "c1", 2)
    assert any("MESSAGE_READ_RECEIPTS" in sql.upper() for sql, _ in executed)
    assert any("LAST_SEEN_AT" in sql.upper() for sql, _ in executed)


def test_thread_for_accepted_friend_without_dating_match(monkeypatch):
    monkeypatch.setattr("services.authz_service.member_access", lambda conn, uid: (True, None))
    monkeypatch.setattr("services.friend_service.are_friends", lambda conn, a, b: True)
    monkeypatch.setattr(messaging, "_get_match_row", lambda *args: None)
    monkeypatch.setattr(messaging, "get_privacy", lambda conn, uid: {"allow_messages": "matches"})
    monkeypatch.setattr(messaging, "_ensure_conversation", lambda conn, a, b: {"id": "friend-conversation"})
    conn = FakeConn(lambda sql, params: ([(2,)], [("id",)], 1) if "SELECT id FROM users" in sql else ([], None, 0))
    conv, uid, error = messaging.get_conversation(conn, 1, "friend")
    assert (conv, uid, error) == ({"id": "friend-conversation"}, 2, None)
    monkeypatch.setattr(messaging, "get_privacy", lambda conn, uid: {"allow_messages": "nobody"})
    assert messaging.get_conversation(conn, 1, "friend")[0] is None
    monkeypatch.setattr(messaging, "get_privacy", lambda conn, uid: {"allow_messages": "matches"})
    monkeypatch.setattr("services.friend_service.are_friends", lambda conn, a, b: False)
    assert messaging.get_conversation(conn, 1, "friend")[0] is None
