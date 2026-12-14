import os
import sys
from contextlib import contextmanager

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app
from extensions import socketio
from api_routes import messages_socket as sockets


class _FakeCursor:
    def __init__(self, state):
        self.state = state

    def execute(self, sql, params=None):
        up = sql.upper()
        if "UPDATE USERS SET IS_ONLINE = TRUE" in up:
            self.state["users"][params[0]]["online"] = True
            self.state["users"][params[0]]["last_active"] = "2026-07-24T00:00:00+00:00"
        elif "UPDATE USERS SET IS_ONLINE = %S" in up:
            self.state["users"][params[1]]["online"] = bool(params[0])
            self.state["users"][params[1]]["last_active"] = "2026-07-24T00:00:00+00:00"

    def fetchone(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeConn:
    def __init__(self, state):
        self.state = state

    def cursor(self):
        return _FakeCursor(self.state)


def _fake_db(state):
    @contextmanager
    def _ctx():
        yield _FakeConn(state)
    return _ctx


def _make_state():
    return {
        "users": {
            1: {"username": "testuser", "active": True, "online": False, "last_active": "2026-07-24T00:00:00+00:00"},
            2: {"username": "otheruser", "active": True, "online": False, "last_active": "2026-07-24T00:00:00+00:00"},
            3: {"username": "thirduser", "active": True, "online": False, "last_active": "2026-07-24T00:00:00+00:00"},
            4: {"username": "socketdisabled", "active": False, "online": False, "last_active": "2026-07-24T00:00:00+00:00"},
        },
        "matches": {(1, 2)},
        "blocked": set(),
        "conversations": {
            "conv-1": {"id": "conv-1", "user_id_1": 1, "user_id_2": 2, "last_message_id": None, "last_message_at": None},
        },
        "participants": {
            ("conv-1", 1): {"hidden_at": None, "archived_at": None, "muted_until": None, "pinned_at": None, "last_seen_at": None, "last_read_message_id": None},
            ("conv-1", 2): {"hidden_at": None, "archived_at": None, "muted_until": None, "pinned_at": None, "last_seen_at": None, "last_read_message_id": None},
        },
        "messages": {},
        "typing": {},
        "next_message_id": 1,
        "presence_events": [],
    }


def _patch_socket(monkeypatch, state):
    from collections import defaultdict

    monkeypatch.setattr(sockets, "_redis", lambda: None)
    monkeypatch.setattr(sockets, "_SID_ROOMS", defaultdict(set))
    monkeypatch.setattr(sockets, "_SID_USER", {})
    monkeypatch.setattr(sockets, "_LOCAL_ONLINE", defaultdict(set))
    monkeypatch.setattr(sockets, "_LOCAL_RATES", defaultdict(list))

    def is_account_active(_conn, user_id):
        return state["users"].get(user_id, {}).get("active", False)

    def can_view_field(_conn, target_id, viewer_id, field_name):
        if viewer_id == target_id:
            return True
        if (viewer_id, target_id) in state["blocked"] or (target_id, viewer_id) in state["blocked"]:
            return False
        return True

    def user_can_message(_conn, sender_id, recipient_id):
        if sender_id == recipient_id:
            return False, "You cannot message yourself."
        if not is_account_active(None, sender_id) or not is_account_active(None, recipient_id):
            return False, "Messaging is unavailable."
        if (sender_id, recipient_id) in state["blocked"] or (recipient_id, sender_id) in state["blocked"]:
            return False, "Messaging is unavailable."
        if tuple(sorted((sender_id, recipient_id))) not in state["matches"]:
            return False, "Only matches can message this user."
        return True, ""

    def load_conversation(_conn, user_id, conversation_id):
        conv = state["conversations"].get(conversation_id)
        if not conv:
            return None, "Conversation unavailable."
        if user_id not in (conv["user_id_1"], conv["user_id_2"]):
            return None, "Conversation unavailable."
        other_id = conv["user_id_2"] if conv["user_id_1"] == user_id else conv["user_id_1"]
        allowed, reason = user_can_message(None, user_id, other_id)
        if not allowed:
            return None, reason
        return {
            "id": conversation_id,
            "user_id_1": conv["user_id_1"],
            "user_id_2": conv["user_id_2"],
            "other_user_id": other_id,
            "last_message_id": conv["last_message_id"],
            "last_message_at": conv["last_message_at"],
            "updated_at": conv["last_message_at"],
            "archived_at": None,
            "muted_until": None,
            "pinned_at": None,
            "hidden_at": None,
            "last_read_message_id": state["participants"][(conversation_id, user_id)]["last_read_message_id"],
        }, None

    def send_message(_conn, sender_id, recipient_id, content, reply_to_id=None, attachment=None, message_type="text", idempotency_key=None):
        allowed, reason = user_can_message(None, sender_id, recipient_id)
        if not allowed:
            return {"ok": False, "error": reason}
        if idempotency_key:
            for msg in state["messages"].values():
                if msg["sender_id"] == sender_id and msg.get("client_request_id") == idempotency_key:
                    return {"ok": True, "message_id": msg["id"], "conversation_id": msg["conversation_id"]}
        conv_id = "conv-1"
        message_id = state["next_message_id"]
        state["next_message_id"] += 1
        message = {
            "id": message_id,
            "conversation_id": conv_id,
            "sender_id": sender_id,
            "recipient_id": recipient_id,
            "content": content,
            "message_type": message_type,
            "attachment_url": (attachment or {}).get("url", ""),
            "attachment_name": (attachment or {}).get("name", ""),
            "attachment_mime": (attachment or {}).get("mime_type", ""),
            "attachment_size": (attachment or {}).get("size"),
            "reply_to_id": reply_to_id,
            "edited_at": None,
            "read_at": None,
            "delivered_at": None,
            "delivery_status": "sent",
            "created_at": "2026-07-24T00:00:00+00:00",
            "forwarded_from_id": None,
            "is_draft": False,
            "deleted_at": None,
            "deleted_for_everyone_at": None,
            "client_request_id": idempotency_key,
        }
        state["messages"][message_id] = message
        state["conversations"][conv_id]["last_message_id"] = message_id
        state["conversations"][conv_id]["last_message_at"] = message["created_at"]
        return {"ok": True, "message_id": message_id, "conversation_id": conv_id}

    def get_conversation_snapshot(_conn, conversation_id, viewer_id):
        conv = state["conversations"].get(conversation_id)
        if not conv or viewer_id not in (conv["user_id_1"], conv["user_id_2"]):
            return None
        other = conv["user_id_2"] if conv["user_id_1"] == viewer_id else conv["user_id_1"]
        return {
            "id": conversation_id,
            "user_id_1": conv["user_id_1"],
            "user_id_2": conv["user_id_2"],
            "updated_at": conv["last_message_at"],
            "last_message_at": conv["last_message_at"],
            "last_message_id": conv["last_message_id"],
            "archived_at": None,
            "muted_until": None,
            "pinned_at": None,
            "hidden_at": None,
            "last_read_message_id": state["participants"][(conversation_id, viewer_id)]["last_read_message_id"],
            "other_user_id": other,
        }

    def get_message(_conn, message_id):
        return state["messages"].get(message_id)

    def mark_delivered(_conn, conversation_id, user_id, message_id):
        message = state["messages"].get(message_id)
        if not message or message["conversation_id"] != conversation_id or message["recipient_id"] != user_id:
            return None
        message["delivered_at"] = message["delivered_at"] or "2026-07-24T00:00:01+00:00"
        message["delivery_status"] = "delivered" if message["delivery_status"] != "read" else "read"
        return {"id": message_id, "sender_id": message["sender_id"], "recipient_id": user_id, "delivered_at": message["delivered_at"], "delivery_status": message["delivery_status"]}

    def mark_read(_conn, conversation_id, user_id, until_message_id=None):
        for message in state["messages"].values():
            if message["conversation_id"] == conversation_id and message["recipient_id"] == user_id:
                message["delivered_at"] = message["delivered_at"] or "2026-07-24T00:00:01+00:00"
                message["read_at"] = "2026-07-24T00:00:02+00:00"
                message["delivery_status"] = "read"
        if until_message_id is not None:
            state["participants"][(conversation_id, user_id)]["last_read_message_id"] = int(until_message_id)

    def set_typing(_conn, conversation_id, user_id, is_typing):
        state["typing"][(conversation_id, user_id)] = bool(is_typing)

    def clear_stale_typing(_conn, older_than_seconds=15):
        for key in list(state["typing"].keys()):
            if not state["typing"][key]:
                state["typing"].pop(key, None)
        return 0

    presence_events = state["presence_events"]

    def emit_presence(_conn, user_id, online, rooms=None):
        payload = {
            "user_id": user_id,
            "username": state["users"][user_id]["username"],
            "online": online,
            "last_seen": state["users"][user_id]["last_active"],
        }
        presence_events.append(payload)
        for room in rooms or []:
            sockets.socketio.emit("messaging:presence", payload, to=room)

    monkeypatch.setattr(sockets, "_db", _fake_db(state))
    monkeypatch.setattr(sockets, "is_account_active", is_account_active)
    monkeypatch.setattr(sockets, "can_view_field", can_view_field)
    monkeypatch.setattr(sockets, "_user_can_message", user_can_message)
    monkeypatch.setattr(sockets, "_load_conversation", load_conversation)
    monkeypatch.setattr(sockets, "send_message", send_message)
    monkeypatch.setattr(sockets, "get_message", get_message)
    monkeypatch.setattr(sockets, "get_conversation_snapshot", get_conversation_snapshot)
    monkeypatch.setattr(sockets, "mark_delivered", mark_delivered)
    monkeypatch.setattr(sockets, "mark_read", mark_read)
    monkeypatch.setattr(sockets, "set_typing", set_typing)
    monkeypatch.setattr(sockets, "clear_stale_typing", clear_stale_typing)
    monkeypatch.setattr(sockets, "_emit_presence", emit_presence)


def _socket_client(uid, username):
    flask_client = app.test_client()
    with flask_client.session_transaction() as sess:
        sess["user_id"] = uid
        sess["username"] = username
        sess["avatar"] = ""
    client = socketio.test_client(app, flask_test_client=flask_client)
    return flask_client, client


def _event(client, name):
    for item in client.get_received():
        if item["name"] == name:
            return item
    return None


def _drain(client):
    return client.get_received()


def test_anonymous_socket_connection_rejected():
    anon = socketio.test_client(app)
    assert not anon.is_connected()


def test_authenticated_socket_connection_and_join(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, client = _socket_client(1, "testuser")
    assert client.is_connected()
    client.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    joined = _event(client, "messaging:joined")
    assert joined is not None
    client.disconnect()


def test_socket_rejects_disabled_account(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, client = _socket_client(4, "socketdisabled")
    assert not client.is_connected()


def test_room_join_authorization_and_blocking(monkeypatch):
    state = _make_state()
    state["conversations"]["conv-2"] = {"id": "conv-2", "user_id_1": 1, "user_id_2": 2, "last_message_id": None, "last_message_at": None}
    state["participants"][("conv-2", 1)] = {"hidden_at": None, "archived_at": None, "muted_until": None, "pinned_at": None, "last_seen_at": None, "last_read_message_id": None}
    state["participants"][("conv-2", 2)] = {"hidden_at": None, "archived_at": None, "muted_until": None, "pinned_at": None, "last_seen_at": None, "last_read_message_id": None}
    _patch_socket(monkeypatch, state)
    _, client_a = _socket_client(1, "testuser")
    _, client_b = _socket_client(2, "otheruser")
    _, client_c = _socket_client(3, "thirduser")
    client_a.emit("messaging:join", {"conversation_id": "conv-2"}, callback=True)
    client_b.emit("messaging:join", {"conversation_id": "conv-2"}, callback=True)
    assert _event(client_a, "messaging:joined") is not None
    assert _event(client_b, "messaging:joined") is not None
    bad = client_c.emit("messaging:join", {"conversation_id": "conv-2"}, callback=True)
    assert isinstance(bad, dict)
    assert not bad.get("ok")
    assert "conversation" in bad.get("error", "").lower()


def test_raw_room_name_and_forged_sender_are_ignored(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, client = _socket_client(1, "testuser")
    client.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    _drain(client)
    client.emit(
        "messaging:send",
        {"conversation_id": "conv-1", "content": "Forged sender test", "idempotency_key": "socket-forged", "sender_id": 999999},
        callback=True,
    )
    message_event = _event(client, "messaging:new_message")
    assert message_event is not None
    assert message_event["args"][0]["message"]["sender_id"] == 1
    bad = client.emit("messaging:join", {"conversation_id": "conv-1", "room": "raw-room-name"}, callback=True)
    assert isinstance(bad, dict)
    assert not bad.get("ok")


def test_send_idempotency_and_delivery_read_lifecycle(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, sender = _socket_client(1, "testuser")
    _, recipient = _socket_client(2, "otheruser")
    sender.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    recipient.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    _drain(sender)
    _drain(recipient)
    sender.emit("messaging:send", {"conversation_id": "conv-1", "content": "Realtime socket message", "idempotency_key": "socket-idempotency-1"}, callback=True)
    sender_new = _event(sender, "messaging:new_message")
    recipient_new = _event(recipient, "messaging:new_message")
    assert sender_new is not None and recipient_new is not None
    sender.emit("messaging:send", {"conversation_id": "conv-1", "content": "Realtime socket message", "idempotency_key": "socket-idempotency-1"}, callback=True)
    assert len([m for m in state["messages"].values() if m.get("client_request_id") == "socket-idempotency-1"]) == 1
    message_id = sender_new["args"][0]["message"]["id"]
    recipient.emit("messaging:delivered", {"conversation_id": "conv-1", "message_id": message_id}, callback=True)
    recipient.emit("messaging:read", {"conversation_id": "conv-1", "until_message_id": message_id}, callback=True)
    assert state["messages"][message_id]["delivered_at"] is not None
    assert state["messages"][message_id]["read_at"] is not None
    assert state["messages"][message_id]["delivery_status"] == "read"
    sender_receipts = sender.get_received()
    assert any(item["name"] == "messaging:message_delivered" for item in sender_receipts)
    assert any(item["name"] == "messaging:message_read" for item in sender_receipts)


def test_typing_presence_and_disconnect_cleanup(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, sender = _socket_client(1, "testuser")
    _, recipient = _socket_client(2, "otheruser")
    sender.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    recipient.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    _drain(sender)
    _drain(recipient)
    recipient.emit("messaging:typing", {"conversation_id": "conv-1", "is_typing": True}, callback=True)
    typing_event = _event(sender, "messaging:typing")
    assert typing_event is not None and typing_event["args"][0]["is_typing"] is True
    recipient.emit("messaging:typing", {"conversation_id": "conv-1", "is_typing": False}, callback=True)
    assert ("conv-1", 2) not in state["typing"] or state["typing"][("conv-1", 2)] is False
    recipient.disconnect()
    presence_event = _event(sender, "messaging:presence")
    assert presence_event is not None and presence_event["args"][0]["online"] is False
    sender.disconnect()


def test_multiple_connections_and_final_presence_offline(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, client_one = _socket_client(1, "testuser")
    _, client_two = _socket_client(1, "testuser")
    client_one.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    client_two.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    _drain(client_one)
    _drain(client_two)
    client_one.disconnect()
    assert state["users"][1]["online"] is True
    client_two.disconnect()
    assert state["presence_events"] and state["presence_events"][-1]["online"] is False


def test_typing_expiry_cleanup(monkeypatch):
    state = _make_state()
    _patch_socket(monkeypatch, state)
    _, client = _socket_client(1, "testuser")
    client.emit("messaging:join", {"conversation_id": "conv-1"}, callback=True)
    _drain(client)
    client.emit("messaging:typing", {"conversation_id": "conv-1", "is_typing": True}, callback=True)
    assert state["typing"][("conv-1", 1)] is True
    state["typing"][("conv-1", 1)] = False
    sockets.clear_stale_typing(None)
    assert ("conv-1", 1) not in state["typing"]
