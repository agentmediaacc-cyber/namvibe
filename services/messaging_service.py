from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

from services.profile_service import (
    _normalize_username,
    is_blocked,
    is_account_active,
    get_privacy,
)

MESSAGE_LIMIT = 50
EDIT_WINDOW_MINUTES = 15
DELETE_EVERYONE_WINDOW_MINUTES = 10
ALLOWED_MESSAGE_TYPES = {"text", "image", "video", "file", "voice", "system", "call"}
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
SAFE_ATTACHMENT_MIME = {
    "image/jpeg", "image/png", "image/webp",
    "video/mp4", "video/webm", "video/quicktime",
    "audio/mpeg", "audio/mp4", "audio/wav", "audio/ogg",
    "application/pdf", "text/plain",
}
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://namvibe.com").rstrip("/")


def _rowdict(row: Any, cols: Sequence[str]) -> Dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, Mapping):
        return dict(row)
    return dict(zip(cols, row))


def _safe_text(value: Any, limit: int = 2000) -> str:
    return (str(value).strip() if value is not None else "")[:limit]


def _utcnow():
    return datetime.now(timezone.utc)


def _parse_cursor(cursor: Optional[str]):
    if not cursor:
        return None
    try:
        ts, mid = cursor.rsplit(":", 1)
        return datetime.fromisoformat(ts), mid
    except Exception:
        return None


def _make_cursor(ts, mid):
    if not ts:
        return None
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except Exception:
            return None
    if getattr(ts, "tzinfo", None) is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return f"{ts.isoformat()}:{mid}"


def _canonical_pair(user_a: int, user_b: int) -> Tuple[int, int]:
    return (user_a, user_b) if user_a < user_b else (user_b, user_a)


def _get_match_row(conn, user_a: int, user_b: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id_1, user_id_2, compatibility, status, matched_via, created_at
            FROM matches
            WHERE (user_id_1 = %s AND user_id_2 = %s)
               OR (user_id_1 = %s AND user_id_2 = %s)
            """,
            (user_a, user_b, user_b, user_a),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _get_conversation_row(conn, user_a: int, user_b: int):
    left, right = _canonical_pair(user_a, user_b)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id_1, user_id_2, created_at, updated_at, last_message_at, last_message_id
            FROM conversations
            WHERE user_id_1 = %s AND user_id_2 = %s
            """,
            (left, right),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _ensure_conversation(conn, user_a: int, user_b: int):
    left, right = _canonical_pair(user_a, user_b)
    conv = _get_conversation_row(conn, left, right)
    if conv:
        return conv
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO conversations (user_id_1, user_id_2)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            RETURNING id, user_id_1, user_id_2, created_at, updated_at, last_message_at, last_message_id
            """,
            (left, right),
        )
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            conv = dict(zip(cols, row))
        else:
            conv = _get_conversation_row(conn, left, right)
        if not conv:
            raise RuntimeError("Unable to create conversation")
        for participant in (left, right):
            cur.execute(
                """
                INSERT INTO conversation_participants (conversation_id, user_id)
                VALUES (%s, %s)
                ON CONFLICT (conversation_id, user_id) DO NOTHING
                """,
                (conv["id"], participant),
            )
        return conv


def _user_can_message(conn, sender_id: int, recipient_id: int):
    if sender_id == recipient_id:
        return False, "You cannot message yourself."
    # Short-signup members may only communicate with confirmed friends.
    from services.authz_service import communication_access as member_access
    from services.read_group import together
    sender, recipient = together(conn, lambda db: member_access(db, sender_id),
                                lambda db: member_access(db, recipient_id))
    if not sender[0] or not recipient[0]:
        return False, "Messaging is unavailable."
    # Only batch the independent lookups after the member gate passes.
    sender_active, recipient_active, blocked, reverse_blocked, privacy = together(conn,
        lambda db: is_account_active(db, sender_id),
        lambda db: is_account_active(db, recipient_id),
        lambda db: is_blocked(db, sender_id, recipient_id),
        lambda db: is_blocked(db, recipient_id, sender_id),
        lambda db: get_privacy(db, recipient_id))
    if not sender_active or not recipient_active or blocked or reverse_blocked:
        return False, "Messaging is unavailable."
    policy = privacy.get("allow_messages", "matches")
    if policy == "nobody":
        return False, "This member has disabled messages."
    if 'friends_only' in (sender[1],recipient[1]):
        from services.friend_service import are_friends
        if not are_friends(conn,sender_id,recipient_id):
            return False, "Add this member as a friend to send messages."
        return True, ""
    if policy != "everyone":
        from services.friend_service import are_friends
        matched, friends = together(conn, lambda db: _get_match_row(db, sender_id, recipient_id),
                                    lambda db: are_friends(db, sender_id, recipient_id))
        if not matched and not friends:
            return False, "Only friends and matches can message this user."
    return True, ""


def _conversation_summary_row(conn, conversation_id: str, viewer_id: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.user_id_1, c.user_id_2, c.last_message_at, c.last_message_id, c.updated_at,
                   p.archived_at, p.muted_until, p.pinned_at, p.hidden_at, p.last_read_message_id
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id AND p.user_id = %s
            WHERE c.id = %s
            """,
            (viewer_id, conversation_id),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _iso(value):
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def get_conversation_snapshot(conn, conversation_id: str, viewer_id: int):
    data = _conversation_summary_row(conn, conversation_id, viewer_id)
    if not data:
        return None
    other_id = data.get("user_id_2") if data.get("user_id_1") == viewer_id else data.get("user_id_1")
    return {
        "id": str(data["id"]),
        "user_id_1": data.get("user_id_1"),
        "user_id_2": data.get("user_id_2"),
        "updated_at": _iso(data.get("updated_at")),
        "last_message_at": _iso(data.get("last_message_at")),
        "last_message_id": data.get("last_message_id"),
        "archived_at": _iso(data.get("archived_at")),
        "muted_until": _iso(data.get("muted_until")),
        "pinned_at": _iso(data.get("pinned_at")),
        "hidden_at": _iso(data.get("hidden_at")),
        "last_read_message_id": data.get("last_read_message_id"),
        "other_user_id": other_id,
    }


def list_conversations(conn, user_id: int, query: str = "", limit: int = 20, offset: int = 0):
    query = _safe_text(query, 120)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.id, c.user_id_1, c.user_id_2, c.last_message_at, c.last_message_id, c.updated_at,
                   p.archived_at, p.muted_until, p.pinned_at, p.hidden_at,
                   u.id AS other_id, u.username, u.first_name, u.last_name, u.avatar,
                   u.is_online, u.last_active,
                   COALESCE((
                     SELECT COUNT(*) FROM messages m
                     WHERE m.conversation_id = c.id
                       AND m.recipient_id = %s
                       AND m.read_at IS NULL
                       AND m.deleted_for_everyone_at IS NULL
                       AND m.deleted_at IS NULL
                   ), 0) AS unread_count,
                   COALESCE((
                     SELECT m.content FROM messages m WHERE m.id = c.last_message_id
                   ), '') AS last_message_preview
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id AND p.user_id = %s
            JOIN users u ON u.id = CASE WHEN c.user_id_1 = %s THEN c.user_id_2 ELSE c.user_id_1 END
            WHERE p.hidden_at IS NULL
              AND (
                %s = '' OR
                LOWER(u.username) LIKE '%%' || LOWER(%s) || '%%' OR
                LOWER(COALESCE(u.first_name,'')) LIKE '%%' || LOWER(%s) || '%%' OR
                LOWER(COALESCE(u.last_name,'')) LIKE '%%' || LOWER(%s) || '%%'
              )
            ORDER BY p.pinned_at DESC NULLS LAST, c.last_message_at DESC NULLS LAST, c.updated_at DESC
            LIMIT %s OFFSET %s
            """,
            (user_id, user_id, user_id, query, query, query, query, limit, offset),
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    out = []
    for row in rows:
        data = dict(zip(cols, row))
        other = {
            "id": data.pop("other_id"),
            "username": data.pop("username"),
            "first_name": data.pop("first_name") or "",
            "last_name": data.pop("last_name") or "",
            "avatar": data.pop("avatar") or "",
            "is_online": data.pop("is_online") or False,
            "last_active": data.pop("last_active"),
        }
        data["other_user"] = other
        data["unread_count"] = int(data.get("unread_count") or 0)
        data["last_message_preview"] = (data.get("last_message_preview") or "")[:160]
        out.append(data)
    return out


def list_conversations_page(conn, user_id: int, query: str = "", limit: int = 20, cursor: Optional[str] = None, archived=False, unread=False):
    query = _safe_text(query, 120)
    parsed = _parse_cursor(cursor)
    params = [user_id, user_id, user_id, query, query, query, query, limit + 1]
    extra = " AND p.archived_at IS NOT NULL" if archived else " AND p.archived_at IS NULL"
    if unread:
        extra += """ AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=c.id
            AND m.recipient_id=p.user_id AND m.read_at IS NULL AND m.deleted_for_everyone_at IS NULL AND m.deleted_at IS NULL AND NOT m.is_draft)"""
    if parsed:
        extra += " AND (c.updated_at, c.id) < (%s, %s)"
        params = [user_id, user_id, user_id, query, query, query, query, parsed[0], parsed[1], limit + 1]
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT c.id, c.updated_at, c.user_id_1, c.user_id_2, c.last_message_at, c.last_message_id,
                   p.archived_at, p.muted_until, p.pinned_at, p.hidden_at,
                   u.id AS other_id, u.username, u.first_name, u.last_name, u.avatar,
                   u.is_online, u.last_active,
                   COALESCE((
                     SELECT COUNT(*) FROM messages m
                     WHERE m.conversation_id = c.id
                       AND m.recipient_id = %s
                       AND m.read_at IS NULL
                       AND m.deleted_for_everyone_at IS NULL
                       AND m.deleted_at IS NULL
                   ), 0) AS unread_count,
                   COALESCE((
                     SELECT m.content FROM messages m WHERE m.id = c.last_message_id
                   ), '') AS last_message_preview,
                   COALESCE((SELECT m.message_type FROM messages m WHERE m.id=c.last_message_id), '') AS last_message_type
            FROM conversations c
            JOIN conversation_participants p ON p.conversation_id = c.id AND p.user_id = %s
            JOIN users u ON u.id = CASE WHEN c.user_id_1 = %s THEN c.user_id_2 ELSE c.user_id_1 END
            WHERE p.hidden_at IS NULL
              AND (
                %s = '' OR
                LOWER(u.username) LIKE '%%' || LOWER(%s) || '%%' OR
                LOWER(COALESCE(u.first_name,'')) LIKE '%%' || LOWER(%s) || '%%' OR
                LOWER(COALESCE(u.last_name,'')) LIKE '%%' || LOWER(%s) || '%%'
              )
              {extra}
            ORDER BY p.pinned_at DESC NULLS LAST, c.updated_at DESC, c.id DESC
            LIMIT %s
            """,
            tuple(params),
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    out = []
    next_cursor = None
    for row in rows[:limit]:
        data = dict(zip(cols, row))
        other = {
            "id": data.pop("other_id"),
            "username": data.pop("username"),
            "first_name": data.pop("first_name") or "",
            "last_name": data.pop("last_name") or "",
            "avatar": data.pop("avatar") or "",
            "is_online": data.pop("is_online") or False,
            "last_active": data.pop("last_active"),
        }
        data["other_user"] = other
        data["unread_count"] = int(data.get("unread_count") or 0)
        data["last_message_preview"] = (data.get("last_message_preview") or "")[:160]
        now = datetime.now(timezone.utc)
        zone = ZoneInfo("Africa/Windhoek")
        when = data.get("last_message_at")
        local = when.replace(tzinfo=timezone.utc).astimezone(zone) if when and when.tzinfo is None else when.astimezone(zone) if when else None
        today = now.astimezone(zone).date()
        data["time_label"] = (local.strftime("%H:%M") if local.date() == today else "Yesterday" if local.date() == today - timedelta(days=1) else local.strftime("%d %b")) if local else ""
        muted = data.get("muted_until")
        data["is_muted"] = bool(muted and (muted if muted.tzinfo else muted.replace(tzinfo=timezone.utc)) > now)
        preview = data["last_message_preview"]
        kind = data.get("last_message_type")
        if kind == "call" or (preview.startswith("📞 ") and "/calls/active/" in preview):
            data["last_message_preview"] = "Video call" if "video call" in preview.lower() else "Audio call"
        elif kind in ("voice", "image", "video", "file", "document"):
            data["last_message_preview"] = {"voice":"Voice message","image":"Photo","video":"Video","file":"Attachment","document":"Document"}[kind]
        out.append(data)
    if len(rows) > limit:
        last = out[-1]
        next_cursor = _make_cursor(last.get("updated_at") or last.get("last_message_at"), last["id"])
    return out, next_cursor


def get_conversation(conn, user_id: int, other_username: str):
    other = _normalize_username(other_username)
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM users WHERE username = %s", (other,))
        row = cur.fetchone()
    if not row:
        return None, None, "User not found."
    other_id = row[0]
    allowed, reason = _user_can_message(conn, user_id, other_id)
    if not allowed:
        return None, None, reason
    conv = _ensure_conversation(conn, user_id, other_id)
    return conv, other_id, None


def list_messages(conn, conversation_id: str, viewer_id: int, limit: int = MESSAGE_LIMIT, before: Optional[str] = None, *, include_details=True):
    # Latest-message JSON omits these aggregates, which are only rendered in history.
    extras = "" if not include_details else """,
                   COALESCE((SELECT json_agg(json_build_object('emoji', r.emoji, 'user_id', r.user_id))
                     FROM message_reactions r WHERE r.message_id = m.id), '[]'::json) AS reactions,
                   COALESCE((SELECT json_agg(json_build_object('user_id', rr.user_id, 'read_at', rr.read_at))
                     FROM message_read_receipts rr WHERE rr.message_id = m.id), '[]'::json) AS receipts"""
    if not _conversation_summary_row(conn, conversation_id, viewer_id):
        return []
    params = [conversation_id]
    where = ["m.conversation_id = %s", "m.deleted_for_everyone_at IS NULL"]
    parsed = _parse_cursor(before)
    if parsed:
        where.append("(m.created_at, m.id) < (%s, %s)")
        params.extend([parsed[0], parsed[1]])
    params.append(limit + 1)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT m.id, m.conversation_id, m.sender_id, m.recipient_id, m.content, m.message_type,
                   m.attachment_url, m.attachment_name, m.attachment_mime, m.attachment_size,
                   m.reply_to_id, m.edited_at, m.read_at, m.delivered_at, m.delivery_status, m.created_at,
                   m.forwarded_from_id, m.is_draft, m.deleted_at, m.deleted_for_everyone_at, m.client_request_id{extras}
            FROM messages m
            WHERE {' AND '.join(where)}
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT %s
            """,
            tuple(params),
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    out = []
    for row in rows[:limit][::-1]:
        data = dict(zip(cols, row))
        data["reactions"] = data.get("reactions") or []
        data["receipts"] = data.get("receipts") or []
        out.append(data)
    next_cursor = None
    if len(rows) > limit and out:
        oldest = out[0]
        next_cursor = _make_cursor(oldest.get("created_at"), oldest["id"])
    return out, next_cursor


def _insert_message(conn, conversation_id, sender_id, recipient_id, content, message_type="text",
                    reply_to_id=None, attachment=None, forwarded_from_id=None, is_draft=False,
                    idempotency_key: Optional[str] = None):
    attachment = attachment or {}
    content = _safe_text(content, 4000)
    idempotency_key = _safe_text(idempotency_key, 120) if idempotency_key else ""
    if message_type not in ALLOWED_MESSAGE_TYPES:
        message_type = "text"
    if attachment.get("mime_type") and attachment["mime_type"] not in SAFE_ATTACHMENT_MIME:
        raise ValueError("Unsupported attachment type.")
    if attachment.get("size", 0) and int(attachment["size"]) > MAX_ATTACHMENT_BYTES:
        raise ValueError("Attachment is too large.")
    with conn.cursor() as cur:
        if idempotency_key:
            cur.execute(
                """
                SELECT id, created_at, recipient_id, conversation_id
                FROM messages
                WHERE sender_id = %s AND client_request_id = %s
                LIMIT 1
                """,
                (sender_id, idempotency_key),
            )
            existing = cur.fetchone()
            if existing:
                if existing[2]!=recipient_id or str(existing[3])!=str(conversation_id):
                    raise ValueError("Request identifier already used.")
                return existing[0]
        cur.execute(
            """
            INSERT INTO messages (
              conversation_id, sender_id, recipient_id, content, is_read,
              message_type, attachment_url, attachment_name, attachment_mime,
              attachment_size, reply_to_id, delivered_at, forwarded_from_id, is_draft,
              delivery_status, client_request_id
            )
            VALUES (%s, %s, %s, %s, FALSE, %s, %s, %s, %s, %s, %s, NULL, %s, %s, 'sent', %s)
            ON CONFLICT (sender_id, client_request_id) DO UPDATE
            SET content = EXCLUDED.content
            RETURNING id, created_at
            """,
            (
                conversation_id, sender_id, recipient_id, content, message_type,
                attachment.get("url", ""), attachment.get("name", ""), attachment.get("mime_type", ""),
                attachment.get("size"), reply_to_id, forwarded_from_id, is_draft, idempotency_key or None,
            ),
        )
        row = cur.fetchone()
        if not row:
            raise RuntimeError("Message insert failed")
        message_id = row[0]
        created_at = row[1]
        cur.execute(
            "UPDATE conversations SET last_message_at = %s, last_message_id = %s, updated_at = NOW() WHERE id = %s",
            (created_at, message_id, conversation_id),
        )
    return message_id


def send_message(conn, sender_id: int, recipient_id: int, content: str, reply_to_id: Optional[str] = None,
                 attachment: Optional[Mapping[str, Any]] = None, message_type: str = "text",
                 idempotency_key: Optional[str] = None):
    allowed, reason = _user_can_message(conn, sender_id, recipient_id)
    if not allowed:
        return {"ok": False, "error": reason}
    conv = _ensure_conversation(conn, sender_id, recipient_id)
    if reply_to_id:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM messages WHERE id::text=%s AND conversation_id=%s AND deleted_at IS NULL AND deleted_for_everyone_at IS NULL AND is_draft=FALSE", (str(reply_to_id),conv["id"]))
            target=cur.fetchone()
            if not target:
                return {"ok":False,"error":"Reply target unavailable."}
            reply_to_id=target[0]
    message_id = _insert_message(conn, conv["id"], sender_id, recipient_id, content, message_type=message_type,
                                 reply_to_id=reply_to_id, attachment=attachment, idempotency_key=idempotency_key)
    if message_id and message_type != "call":
        try:
            from services.notification_service import create_notification
            preview = (content[:80] + "…") if content and len(content) > 80 else (content or "")
            if not preview:
                preview = {"voice":"Voice message","image":"Photo","video":"Video","file":"Attachment","document":"Document"}.get(message_type, "New message")
            with conn.cursor() as cur:
                cur.execute("""SELECT u.username FROM users u WHERE u.id=%s
                    AND NOT EXISTS (SELECT 1 FROM conversation_participants cp
                        WHERE cp.conversation_id=%s AND cp.user_id=%s AND cp.muted_until>NOW())""",
                    (sender_id, conv["id"], recipient_id))
                row = cur.fetchone()
            if row:
                uname = row[0]
                create_notification(conn, recipient_id, "message",
                                    f"Message from {uname}", message=preview, actor_id=sender_id,
                                    reference_type="message", reference_id=str(message_id),
                                    reference_kind="bigint", link_url=f"/messages/{uname}",
                                    dedupe_key=f"message:{message_id}")
        except Exception as e:
            logger.debug("Message notification failed: %s", e)
    return {"ok": True, "message_id": message_id, "conversation_id": conv["id"]}


def get_message(conn, message_id: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, conversation_id, sender_id, recipient_id, content, message_type,
                   attachment_url, attachment_name, attachment_mime, attachment_size,
                   reply_to_id, edited_at, read_at, delivered_at, delivery_status,
                   created_at, forwarded_from_id, is_draft, deleted_at, deleted_for_everyone_at, client_request_id
            FROM messages
            WHERE id = %s
            """,
            (message_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        data = dict(zip(cols, row))
        data["conversation_id"] = str(data["conversation_id"])
        return data


def _message_access(conn, message_id: str, user_id: int):
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return False, None
    msg = get_message(conn, mid)
    if not msg:
        return False, None
    if _conversation_summary_row(conn, msg["conversation_id"], user_id) is None:
        return False, None
    return True, msg


def mark_delivered(conn, conversation_id: str, user_id: int, message_id: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE messages
            SET delivered_at = COALESCE(delivered_at, NOW()),
                delivery_status = CASE WHEN delivery_status = 'read' THEN 'read' ELSE 'delivered' END
            WHERE id = %s
              AND conversation_id = %s
              AND recipient_id = %s
              AND deleted_at IS NULL
              AND deleted_for_everyone_at IS NULL
            RETURNING id, sender_id, recipient_id, delivered_at, delivery_status
            """,
            (message_id, conversation_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {"id": row[0], "sender_id": row[1], "recipient_id": row[2], "delivered_at": row[3], "delivery_status": row[4]}


def mark_read(conn, conversation_id: str, user_id: int, until_message_id: Optional[str] = None):
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH seen AS (
                UPDATE messages SET delivered_at=COALESCE(delivered_at,NOW()),
                    delivery_status='read',read_at=COALESCE(read_at,NOW()),is_read=TRUE
                WHERE conversation_id=%s AND recipient_id=%s AND read_at IS NULL
                RETURNING id,recipient_id
            ), cleared AS (
                UPDATE notifications n SET is_read=TRUE FROM seen
                WHERE n.user_id=seen.recipient_id AND n.type='message' AND NOT n.is_read
                  AND n.reference_id_value=seen.id::text
            )
            SELECT id FROM seen
            """,
            (conversation_id, user_id),
        )
        read_ids = [row[0] for row in cur.fetchall()] if cur.description else []
        if read_ids:
            cur.execute(
                """
                INSERT INTO message_read_receipts (message_id, user_id, read_at)
                SELECT unnest(%s::INT[]), %s, NOW()
                ON CONFLICT (message_id, user_id) DO NOTHING
                """,
                (read_ids, user_id),
            )
        last_read = int(until_message_id) if until_message_id is not None else (max(read_ids) if read_ids else None)
        cur.execute(
            """
            UPDATE conversation_participants
            SET last_seen_at = NOW(),
                last_read_message_id = COALESCE(%s, last_read_message_id),
                updated_at = NOW()
            WHERE conversation_id = %s AND user_id = %s
            """,
            (last_read, conversation_id, user_id),
        )


def set_typing(conn, conversation_id: str, user_id: int, is_typing: bool):
    expires = datetime.now(timezone.utc) + timedelta(seconds=10) if is_typing else None
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO message_typing_state (conversation_id, user_id, is_typing, typing_until)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (conversation_id, user_id) DO UPDATE
            SET is_typing = EXCLUDED.is_typing, typing_until = EXCLUDED.typing_until, updated_at = NOW()
            """,
            (conversation_id, user_id, is_typing, expires),
        )


def get_typing_state(conn, conversation_id: str, user_id: int):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, is_typing, typing_until FROM message_typing_state WHERE conversation_id = %s AND user_id != %s",
            (conversation_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            return {"typing": False}
        if row[2] and row[2] < _utcnow():
            return {"typing": False}
        return {"typing": bool(row[1]), "user_id": row[0]}


def save_draft(conn, conversation_id: str, user_id: int, draft_text: str = "", attachment: Optional[Mapping[str, Any]] = None):
    attachment = attachment or {}
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO message_drafts (conversation_id, user_id, draft_text, attachment_url, attachment_name, attachment_mime, attachment_size, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (conversation_id, user_id) DO UPDATE
            SET draft_text = EXCLUDED.draft_text,
                attachment_url = EXCLUDED.attachment_url,
                attachment_name = EXCLUDED.attachment_name,
                attachment_mime = EXCLUDED.attachment_mime,
                attachment_size = EXCLUDED.attachment_size,
                updated_at = NOW()
            RETURNING id
            """,
            (conversation_id, user_id, _safe_text(draft_text, 4000), attachment.get("url", ""), attachment.get("name", ""), attachment.get("mime_type", ""), attachment.get("size")),
        )
        return cur.fetchone() is not None


def get_draft(conn, conversation_id: str, user_id: int):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT draft_text, attachment_url, attachment_name, attachment_mime, attachment_size, updated_at FROM message_drafts WHERE conversation_id = %s AND user_id = %s",
            (conversation_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            return {"draft_text": "", "attachment_url": "", "attachment_name": "", "attachment_mime": "", "attachment_size": None}
        return {"draft_text": row[0] or "", "attachment_url": row[1] or "", "attachment_name": row[2] or "", "attachment_mime": row[3] or "", "attachment_size": row[4], "updated_at": row[5]}


def clear_stale_typing(conn, older_than_seconds: int = 15):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE message_typing_state SET is_typing = FALSE WHERE typing_until IS NOT NULL AND typing_until < NOW() RETURNING id"
        )
        return cur.rowcount


def search_messages(conn, user_id: int, query: str, limit: int = 20):
    query = _safe_text(query, 120)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT m.id, m.conversation_id, m.sender_id, m.content, m.message_type, m.created_at,
                   u.username
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            JOIN users u ON u.id = CASE WHEN c.user_id_1 = %s THEN c.user_id_2 ELSE c.user_id_1 END
            WHERE (c.user_id_1 = %s OR c.user_id_2 = %s)
              AND m.deleted_at IS NULL
              AND m.deleted_for_everyone_at IS NULL
              AND LOWER(m.content) LIKE '%%' || LOWER(%s) || '%%'
            ORDER BY m.created_at DESC
            LIMIT %s
            """,
            (user_id, user_id, user_id, query, limit),
        )
        rows = cur.fetchall()
    return [
        {"id": r[0], "conversation_id": r[1], "sender_id": r[2], "content": r[3], "message_type": r[4], "created_at": r[5], "username": r[6]}
        for r in rows
    ]


def conversation_search(conn, user_id: int, query: str, limit: int = 20):
    return list_conversations_page(conn, user_id, query=query, limit=limit)[0]


def archive_conversation(conn, conversation_id: str, user_id: int, archived: bool = True):
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE conversation_participants
            SET archived_at = CASE WHEN %s THEN NOW() ELSE NULL END, updated_at = NOW()
            WHERE conversation_id = %s AND user_id = %s
            RETURNING id
            """,
            (archived, conversation_id, user_id),
        )
        return cur.fetchone() is not None


def mute_conversation(conn, conversation_id: str, user_id: int, minutes: int = 60):
    until = None if minutes == 0 else _utcnow() + timedelta(minutes=max(1, min(10080, minutes)))
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE conversation_participants
            SET muted_until = %s, updated_at = NOW()
            WHERE conversation_id = %s AND user_id = %s
            RETURNING id
            """,
            (until, conversation_id, user_id),
        )
        return cur.fetchone() is not None


def pin_conversation(conn, conversation_id: str, user_id: int, pinned: bool = True):
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE conversation_participants
            SET pinned_at = CASE WHEN %s THEN NOW() ELSE NULL END, updated_at = NOW()
            WHERE conversation_id = %s AND user_id = %s
            RETURNING id
            """,
            (pinned, conversation_id, user_id),
        )
        return cur.fetchone() is not None


def delete_message_for_me(conn, message_id: str, user_id: int):
    ok, _msg = _message_access(conn, message_id, user_id)
    if not ok:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE messages
            SET deleted_at = NOW()
            WHERE id = %s AND (sender_id = %s OR recipient_id = %s)
            RETURNING id
            """,
            (message_id, user_id, user_id),
        )
        return cur.fetchone() is not None


def delete_message_for_everyone(conn, message_id: str, user_id: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE messages
            SET deleted_for_everyone_at = NOW(), content = '[message deleted]'
            WHERE id = %s AND sender_id = %s AND created_at >= NOW() - (%s * INTERVAL '1 minute')
            RETURNING id
            """,
            (message_id, user_id, DELETE_EVERYONE_WINDOW_MINUTES),
        )
        return cur.fetchone() is not None


def edit_message(conn, message_id: str, user_id: int, content: str):
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE messages
            SET content = %s, edited_at = NOW()
            WHERE id = %s AND sender_id = %s AND created_at >= NOW() - (%s * INTERVAL '1 minute')
            RETURNING id
            """,
            (_safe_text(content, 4000), message_id, user_id, EDIT_WINDOW_MINUTES),
        )
        return cur.fetchone() is not None


def react_message(conn, message_id: str, user_id: int, emoji: str):
    ok, _msg = _message_access(conn, message_id, user_id)
    if not ok:
        return False
    emoji = _safe_text(emoji, 16)
    if not emoji:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO message_reactions (message_id, user_id, emoji)
            VALUES (%s, %s, %s)
            ON CONFLICT (message_id, user_id, emoji) DO UPDATE
            SET updated_at = NOW()
            RETURNING id
            """,
            (message_id, user_id, emoji),
        )
        return cur.fetchone() is not None


def remove_reaction(conn, message_id: str, user_id: int, emoji: str):
    ok, _msg = _message_access(conn, message_id, user_id)
    if not ok:
        return False
    emoji = _safe_text(emoji, 16)
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM message_reactions WHERE message_id = %s AND user_id = %s AND emoji = %s RETURNING id",
            (message_id, user_id, emoji),
        )
        return cur.fetchone() is not None
