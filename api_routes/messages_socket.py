from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from typing import Any, Dict, Optional

from flask import session, request
from flask_socketio import disconnect, emit, join_room, leave_room

from app import _db, _get_redis
from extensions import socketio
from services.messaging_service import (
    clear_stale_typing,
    get_conversation_snapshot,
    get_message,
    mark_delivered,
    mark_read,
    send_message,
    set_typing,
    _user_can_message,
)
from services.profile_service import is_account_active
from services.privacy_service import can_view_field

logger = logging.getLogger("namvibe.messages.socket")

_STATE_LOCK = threading.Lock()
_SID_ROOMS: dict[str, set[str]] = defaultdict(set)
_SID_USER: dict[str, int] = {}
_LOCAL_ONLINE: dict[int, set[str]] = defaultdict(set)
_LOCAL_RATES: dict[str, list[float]] = defaultdict(list)


def _redis():
    try:
        return _get_redis()
    except Exception:
        return None


def _conversation_room(conversation_id: str) -> str:
    return f"messaging:conversation:{conversation_id}"


def _rate_check(user_id: int, action: str, limit: int, window: int) -> bool:
    r = _redis()
    key = f"namvibe:messages:rate:{user_id}:{action}"
    if r:
        try:
            count = r.incr(key)
            if count == 1:
                r.expire(key, window)
            return count <= limit
        except Exception:
            pass
    now = time.time()
    bucket_key = f"{user_id}:{action}"
    with _STATE_LOCK:
        bucket = [ts for ts in _LOCAL_RATES[bucket_key] if now - ts < window]
        if len(bucket) >= limit:
            _LOCAL_RATES[bucket_key] = bucket
            return False
        bucket.append(now)
        _LOCAL_RATES[bucket_key] = bucket
        return True


def _presence_count(user_id: int) -> int:
    r = _redis()
    if r:
        try:
            return int(r.scard(f"namvibe:messages:online:{user_id}") or 0)
        except Exception:
            pass
    with _STATE_LOCK:
        return len(_LOCAL_ONLINE.get(user_id, set()))


def _presence_add(user_id: int, sid: str) -> bool:
    r = _redis()
    if r:
        try:
            key = f"namvibe:messages:online:{user_id}"
            r.sadd(key, sid)
            r.expire(key, 150)
            return _presence_count(user_id) == 1
        except Exception:
            pass
    with _STATE_LOCK:
        prev = len(_LOCAL_ONLINE.get(user_id, set()))
        _LOCAL_ONLINE[user_id].add(sid)
        return prev == 0


def _presence_remove(user_id: int, sid: str) -> bool:
    r = _redis()
    if r:
        try:
            r.srem(f"namvibe:messages:online:{user_id}", sid)
            return _presence_count(user_id) == 0
        except Exception:
            pass
    with _STATE_LOCK:
        sockets = _LOCAL_ONLINE.get(user_id, set())
        sockets.discard(sid)
        if not sockets and user_id in _LOCAL_ONLINE:
            _LOCAL_ONLINE.pop(user_id, None)
        return len(_LOCAL_ONLINE.get(user_id, set())) == 0


def _load_conversation(conn, user_id: int, conversation_id: str):
    snap = get_conversation_snapshot(conn, conversation_id, user_id)
    if not snap:
        return None, "Conversation unavailable."
    if not is_account_active(conn, user_id):
        return None, "Account unavailable."
    other_id = snap["other_user_id"]
    allowed, reason = _user_can_message(conn, user_id, other_id)
    if not allowed:
        return None, reason or "Conversation unavailable."
    return snap, None


def _serialize_message(conn, message_id: int) -> Optional[Dict[str, Any]]:
    msg = get_message(conn, message_id)
    if not msg:
        return None

    def _stamp(value):
        if value is None:
            return None
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    return {
        "id": msg["id"],
        "conversation_id": str(msg["conversation_id"]),
        "sender_id": msg["sender_id"],
        "recipient_id": msg["recipient_id"],
        "content": msg["content"] or "",
        "message_type": msg["message_type"] or "text",
        "attachment_url": msg["attachment_url"] or "",
        "attachment_name": msg["attachment_name"] or "",
        "attachment_mime": msg["attachment_mime"] or "",
        "attachment_size": msg["attachment_size"],
        "reply_to_id": msg["reply_to_id"],
        "edited_at": _stamp(msg.get("edited_at")),
        "read_at": _stamp(msg.get("read_at")),
        "delivered_at": _stamp(msg.get("delivered_at")),
        "delivery_status": msg.get("delivery_status") or "sent",
        "created_at": _stamp(msg.get("created_at")),
        "client_request_id": msg.get("client_request_id"),
        "forwarded_from_id": msg.get("forwarded_from_id"),
        "is_draft": bool(msg.get("is_draft")),
        "deleted_at": _stamp(msg.get("deleted_at")),
        "deleted_for_everyone_at": _stamp(msg.get("deleted_for_everyone_at")),
    }


def _user_rooms(user_id: int) -> list[str]:
    with _STATE_LOCK:
        rooms = []
        for sid, sid_user in _SID_USER.items():
            if sid_user == user_id:
                rooms.extend(_SID_ROOMS.get(sid, set()))
        return list(dict.fromkeys(rooms))


def _emit_presence(conn, user_id: int, online: bool, rooms: Optional[list[str]] = None):
    with conn.cursor() as cur:
        cur.execute("SELECT username, last_active FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            return
        username, last_active = row
    last_seen = last_active.isoformat() if hasattr(last_active, "isoformat") else last_active
    payload = {"user_id": user_id, "username": username, "online": online, "last_seen": last_seen}
    for room in rooms or _user_rooms(user_id):
        socketio.emit("messaging:presence", payload, to=room)


@socketio.on("connect")
def on_connect(auth=None):
    uid = session.get("user_id")
    if not uid:
        return False
    with _db() as conn:
        if not is_account_active(conn, uid):
            return False
    # This handler supersedes the older default-namespace connect handler.
    # Subscribe to the authenticated account, never an id supplied by a client.
    join_room(f"user:{uid}")
    sid = request.sid
    with _STATE_LOCK:
        _SID_USER[sid] = uid
        _SID_ROOMS.setdefault(sid, set())
    first = _presence_add(uid, sid)
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET is_online = TRUE, last_active = NOW() WHERE id = %s", (uid,))
    emit("messaging:connected", {"ok": True, "user_id": uid})
    return True


@socketio.on("disconnect")
def on_disconnect():
    sid = request.sid
    uid = None
    rooms = []
    with _STATE_LOCK:
        uid = _SID_USER.pop(sid, None)
        rooms = list(_SID_ROOMS.pop(sid, set()))
    for room in rooms:
        try:
            leave_room(room)
        except Exception:
            pass
    if uid is None:
        return
    final = _presence_remove(uid, sid)
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET is_online = %s, last_active = NOW() WHERE id = %s", (not final, uid))
        if final:
            _emit_presence(conn, uid, False, rooms=rooms)


@socketio.on("messaging:join")
def messaging_join(payload=None):
    payload = payload or {}
    uid = session.get("user_id")
    conversation_id = str((payload.get("conversation_id") or "").strip())
    if not uid or not conversation_id or len(conversation_id) > 80:
        return {"ok": False, "error": "Invalid conversation."}
    requested_room = (payload.get("room") or "").strip()
    room = _conversation_room(conversation_id)
    if requested_room and requested_room != room:
        return {"ok": False, "error": "Invalid room."}
    # The HTTP and socket text handlers share this limiter. Connect while
    # opening the room so a cold Redis handshake never blocks the first send.
    from services.rate_limit_service import _get_redis as rate_redis
    rate_redis()
    with _db() as conn:
        snap, reason = _load_conversation(conn, uid, conversation_id)
        if not snap:
            return {"ok": False, "error": reason or "Conversation unavailable."}
        join_room(room)
        with _STATE_LOCK:
            _SID_ROOMS.setdefault(request.sid, set()).add(room)
        other_id = snap["other_user_id"]
        presence = {
            "conversation_id": conversation_id,
            "room": room,
            "other_user_id": other_id,
            "joined": True,
            "typing": False,
        }
        if can_view_field(conn, other_id, uid, "online_status"):
            presence["presence"] = {"user_id": other_id, "online": _presence_count(other_id) > 0}
            if can_view_field(conn, other_id, uid, "last_seen"):
                with conn.cursor() as cur:
                    cur.execute("SELECT last_active FROM users WHERE id = %s", (other_id,))
                    row = cur.fetchone()
                presence["presence"]["last_seen"] = row[0].isoformat() if row and row[0] else None
        own_presence = None
        if can_view_field(conn, uid, other_id, "online_status"):
            own_presence = {"user_id": uid, "online": True}
            if can_view_field(conn, uid, other_id, "last_seen"):
                with conn.cursor() as cur:
                    cur.execute("SELECT last_active FROM users WHERE id = %s", (uid,))
                    row = cur.fetchone()
                own_presence["last_seen"] = row[0].isoformat() if row and row[0] else None
    # Release the connection before the client starts its catch-up and first send.
    emit("messaging:joined", presence)
    if own_presence:
        socketio.emit("messaging:presence", own_presence, to=room)
    return {"ok": True, **presence}


@socketio.on("messaging:leave")
def messaging_leave(payload=None):
    payload = payload or {}
    conversation_id = str((payload.get("conversation_id") or "").strip())
    room = _conversation_room(conversation_id) if conversation_id else ""
    if room:
        try:
            leave_room(room)
        except Exception:
            pass
        with _STATE_LOCK:
            _SID_ROOMS.get(request.sid, set()).discard(room)
    return {"ok": True}


@socketio.on("messaging:thread_seen")
def messaging_thread_seen(payload=None):
    from services.thread_text import read_through

    uid = session.get("user_id")
    if not uid or not isinstance(payload, dict):
        return {"ok": False}
    cid = str(payload.get("conversation_id"))
    room = _conversation_room(cid)
    with _STATE_LOCK:
        if room not in _SID_ROOMS.get(request.sid, ()):
            return {"ok": False}
    if not _rate_check(uid, "read", 60, 60):
        return {"ok": False}
    with _db() as conn:
        target = read_through(conn, uid, payload)
    if not target:
        return {"ok": False}
    socketio.emit("messaging:message_read", {"conversation_id": cid, "until_message_id": target}, to=room)
    return {"ok": True}


@socketio.on("messaging:thread_text")
def messaging_thread_text(payload=None):
    from api_routes.messages_routes import send_thread_text
    from api_routes.profile_routes import _rate_check as http_rate_check

    uid = session.get("user_id")
    if not uid or not isinstance(payload, dict):
        return {"ok": False, "error": "Authentication required."}
    room = _conversation_room(str(payload.get("conversation_id")))
    with _STATE_LOCK:
        if room not in _SID_ROOMS.get(request.sid, ()):
            return {"retry_http": True}
    if not http_rate_check("messages_send", 20, 60):
        return {"ok": False, "error": "Rate limit reached."}
    return send_thread_text(uid, payload)


@socketio.on("messaging:send")
def messaging_send(payload=None):
    payload = payload or {}
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "Authentication required."}
    if not _rate_check(uid, "send", 20, 60):
        return {"ok": False, "error": "Rate limit reached."}
    conversation_id = str((payload.get("conversation_id") or "").strip())
    content = (payload.get("content") or "").strip()
    idempotency_key = str((payload.get("idempotency_key") or "").strip())
    reply_to_id = payload.get("reply_to_id")
    if not conversation_id or not content:
        return {"ok": False, "error": "Message required."}
    if len(content) > 4000:
        return {"ok": False, "error": "Message too long."}
    if reply_to_id not in (None, "", 0):
        try:
            reply_to_id = int(reply_to_id)
        except Exception:
            return {"ok": False, "error": "Invalid reply target."}
    with _db() as conn:
        snap, reason = _load_conversation(conn, uid, conversation_id)
        if not snap:
            return {"ok": False, "error": reason or "Conversation unavailable."}
        if reply_to_id:
            parent = get_message(conn, int(reply_to_id))
            if not parent or str(parent["conversation_id"]) != conversation_id:
                return {"ok": False, "error": "Invalid reply target."}
        result = send_message(
            conn,
            uid,
            snap["other_user_id"],
            content,
            reply_to_id=reply_to_id,
            idempotency_key=idempotency_key or None,
        )
        if not result.get("ok"):
            return result
        message = _serialize_message(conn, result["message_id"])
        conversation = get_conversation_snapshot(conn, conversation_id, uid)
    if not message:
        return {"ok": False, "error": "Message unavailable."}
    room = _conversation_room(conversation_id)
    socketio.emit("messaging:new_message", {"conversation": conversation, "message": message}, to=room)
    socketio.emit("messaging:conversation_updated", {"conversation": conversation}, to=room)
    return {"ok": True, "message": message, "conversation": conversation}


@socketio.on("messaging:delivered")
def messaging_delivered(payload=None):
    payload = payload or {}
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "Authentication required."}
    if not _rate_check(uid, "delivered", 60, 60):
        return {"ok": False, "error": "Rate limit reached."}
    try:
        message_id = int(payload.get("message_id"))
    except Exception:
        return {"ok": False, "error": "Invalid message."}
    conversation_id = str((payload.get("conversation_id") or "").strip())
    with _db() as conn:
        snap, reason = _load_conversation(conn, uid, conversation_id)
        if not snap:
            return {"ok": False, "error": reason or "Conversation unavailable."}
        if snap["other_user_id"] == uid:
            return {"ok": False, "error": "Invalid recipient."}
        result = mark_delivered(conn, conversation_id, uid, message_id)
        if not result:
            return {"ok": True, "ignored": True}
        conversation = get_conversation_snapshot(conn, conversation_id, uid)
    delivered_at = result["delivered_at"].isoformat() if hasattr(result["delivered_at"], "isoformat") else str(result["delivered_at"]) if result["delivered_at"] else None
    socketio.emit("messaging:message_delivered", {"conversation_id": conversation_id, "message_id": message_id, "delivered_at": delivered_at}, to=_conversation_room(conversation_id))
    socketio.emit("messaging:conversation_updated", {"conversation": conversation}, to=_conversation_room(conversation_id))
    return {"ok": True}


@socketio.on("messaging:read")
def messaging_read(payload=None):
    payload = payload or {}
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "Authentication required."}
    if not _rate_check(uid, "read", 60, 60):
        return {"ok": False, "error": "Rate limit reached."}
    conversation_id = str((payload.get("conversation_id") or "").strip())
    until_message_id = payload.get("until_message_id") or payload.get("message_id")
    try:
        if until_message_id is not None:
            until_message_id = int(until_message_id)
    except Exception:
        return {"ok": False, "error": "Invalid message."}
    with _db() as conn:
        snap, reason = _load_conversation(conn, uid, conversation_id)
        if not snap:
            return {"ok": False, "error": reason or "Conversation unavailable."}
        mark_read(conn, conversation_id, uid, until_message_id=until_message_id)
        conversation = get_conversation_snapshot(conn, conversation_id, uid)
    socketio.emit("messaging:message_read", {"conversation_id": conversation_id, "until_message_id": until_message_id}, to=_conversation_room(conversation_id))
    socketio.emit("messaging:conversation_updated", {"conversation": conversation}, to=_conversation_room(conversation_id))
    return {"ok": True}


@socketio.on("messaging:typing")
def messaging_typing(payload=None):
    payload = payload or {}
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "Authentication required."}
    if not _rate_check(uid, "typing", 30, 30):
        return {"ok": False, "error": "Rate limit reached."}
    conversation_id = str((payload.get("conversation_id") or "").strip())
    is_typing = bool(payload.get("is_typing"))
    with _db() as conn:
        snap, reason = _load_conversation(conn, uid, conversation_id)
        if not snap:
            return {"ok": False, "error": reason or "Conversation unavailable."}
        set_typing(conn, conversation_id, uid, is_typing)
        clear_stale_typing(conn)
        other_id = snap["other_user_id"]
    socketio.emit(
        "messaging:typing",
        {"conversation_id": conversation_id, "user_id": uid, "is_typing": is_typing},
        to=_conversation_room(conversation_id),
    )
    return {"ok": True}


@socketio.on("presence:ping")
def presence_ping():
    """Heartbeat that renews the presence lease for the connected sid.

    Lets the Redis presence set expire stale sids (abrupt disconnect)
    without wrongly dropping still-connected idle users.
    """
    uid = session.get("user_id")
    if not uid:
        return {"ok": False}
    _presence_add(uid, request.sid)
    return {"ok": True}
