import logging
import re
from datetime import datetime, timezone
from uuid import UUID

logger = logging.getLogger(__name__)

BIGINT_MAX = 9223372036854775807
REFERENCE_KINDS = {"uuid", "bigint"}

# Entity types are deliberately explicit: the same generic notification field
# points at tables whose primary keys are either UUID or integer-backed.
REFERENCE_KIND_BY_TYPE = {
    "profile_photo": "uuid",
    "profile_media": "uuid",
    "message": "bigint",
    "match": "bigint",
    "live": "bigint",
    "wallet": "bigint",
    "gift": "bigint",
    "subscription": "bigint",
    "call": "bigint",
    "user": "bigint",
    "post": "bigint",
    "comment": "bigint",
    "share": "bigint",
}


def normalize_reference(reference_id, reference_kind=None, reference_type=None):
    """Validate and normalize a polymorphic notification reference.

    The producer must identify the entity kind; values are never classified by
    looking like a UUID.  ``reference_type`` supplies the repository's
    established entity contract when an explicit kind is not needed at each
    call site.
    """
    if reference_id is None:
        if reference_kind is not None:
            raise ValueError("reference_kind requires reference_id")
        return {"value": None, "kind": None, "legacy_uuid": None}

    kind = reference_kind or REFERENCE_KIND_BY_TYPE.get(reference_type)
    if kind not in REFERENCE_KINDS:
        raise ValueError("reference_kind is required and must be uuid or bigint")
    expected_kind = REFERENCE_KIND_BY_TYPE.get(reference_type)
    if expected_kind and kind != expected_kind:
        raise ValueError(f"reference_type {reference_type} requires kind {expected_kind}")

    if kind == "uuid":
        try:
            parsed = reference_id if isinstance(reference_id, UUID) else UUID(str(reference_id))
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError("reference_id is not a valid UUID") from exc
        canonical = str(parsed)
        return {"value": canonical, "kind": kind, "legacy_uuid": parsed}

    if isinstance(reference_id, bool):
        raise ValueError("reference_id is not a valid bigint")
    if isinstance(reference_id, int):
        parsed = reference_id
    elif isinstance(reference_id, str) and re.fullmatch(r"[0-9]+", reference_id):
        parsed = int(reference_id, 10)
    else:
        raise ValueError("reference_id is not a valid bigint")
    if parsed <= 0 or parsed > BIGINT_MAX:
        raise ValueError("reference_id is outside the supported bigint range")
    return {"value": str(parsed), "kind": kind, "legacy_uuid": None}

VALID_TYPES = {
    "follow", "like", "match", "unmatch", "message", "reaction",
    "comment", "reply", "mention", "share", "new_post", "poll_vote",
    "reel_featured", "trending", "milestone",
    "wave", "view", "friend_request", "friend_accept",
    "friend_reject", "friend_removed", "block_confirmation",
    "report_confirmation", "password_changed", "login_detected",
    "system", "gift_received", "gift_sent", "subscription_activated",
    "subscription_expired", "refund_completed",
    "incoming_call", "missed_call", "call_accepted",
    "call_rejected", "call_ended",
    "live_started", "live_ended", "live_milestone",
    "live_guest_invite", "live_guest_approved", "live_gift_received",
}


def create_notification(conn, user_id, ntype, title, message=None,
                        actor_id=None, reference_type=None, reference_id=None,
                        link_url=None, reference_kind=None, dedupe_key=None):
    if ntype not in VALID_TYPES:
        logger.warning("Unknown notification type: %s", ntype)
        ntype = "system"
    reference = normalize_reference(reference_id, reference_kind, reference_type)
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO notifications
                (user_id, type, title, message, actor_id,
                 reference_type, reference_id, reference_id_value,
                 reference_id_kind, link_url, dedupe_key, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (user_id, dedupe_key)
              WHERE dedupe_key IS NOT NULL DO NOTHING
            RETURNING id
        """, (user_id, ntype, title, message, actor_id,
              reference_type, reference["legacy_uuid"], reference["value"],
              reference["kind"], link_url, dedupe_key))
        row = cur.fetchone()
        notif_id = row[0] if row else None
        if notif_id and actor_id:
            _emit_notification(user_id, notif_id)
        return notif_id


def create_bulk_notifications(conn, user_ids, ntype, title, message=None,
                               actor_id=None, reference_type=None,
                               reference_id=None, link_url=None,
                               reference_kind=None):
    ids = []
    for uid in user_ids:
        nid = create_notification(conn, uid, ntype, title, message,
                                   actor_id, reference_type, reference_id, link_url,
                                   reference_kind)
        if nid:
            ids.append(nid)
    return ids


def call_reference_sql(alias="n"):
    """A legacy UUID or arbitrary string must never be cast to a call ID."""
    ref = f"coalesce({alias}.reference_id_value, {alias}.reference_id_legacy)"
    return f"CASE WHEN {alias}.reference_type='call' AND {ref} ~ '^[0-9]{{1,18}}$' THEN ({ref})::bigint END"


def notification_visibility(alias="n"):
    """Keep real missed calls and pending invitations, not transient call events.
    This is a read filter: historic notifications are preserved in storage.
    """
    ref=call_reference_sql(alias)
    return f"""(
        {alias}.type NOT IN ('call_accepted','call_rejected','call_ended')
        AND ({alias}.type <> 'incoming_call' OR EXISTS (
            SELECT 1 FROM calls ac JOIN call_members cm ON cm.call_id=ac.id
            WHERE ac.id=({ref}) AND cm.user_id={alias}.user_id
              AND cm.role='callee' AND cm.join_status='pending'
              AND ac.status IN ('ringing','ongoing')
              AND ac.created_at > NOW() - interval '60 seconds'
              AND NOT EXISTS (SELECT 1 FROM profile_blocked b
                 WHERE (b.blocker_id=cm.user_id AND b.blocked_id=ac.caller_id)
                    OR (b.blocker_id=ac.caller_id AND b.blocked_id=cm.user_id))
        ))
        AND NOT ({alias}.type='message' AND COALESCE({alias}.message,'') ~ '^📞 (voice|video|group) call · /calls/active/[0-9]{{1,18}}$'
            AND EXISTS (SELECT 1 FROM calls c JOIN call_members cm ON cm.call_id=c.id
                        WHERE c.id=(substring({alias}.message from '/calls/active/([0-9]{{1,18}})$'))::bigint
                        AND cm.user_id={alias}.user_id AND c.caller_id={alias}.actor_id))
    )"""


def present_call_notification(row):
    if row.get("type") not in ("incoming_call","missed_call"):
        return row
    label={"voice":"audio","video":"video","group":"group"}.get(row.get("call_type"))
    prefix="Incoming" if row["type"]=="incoming_call" else "Missed"
    if label:
        row["title"]=f"{prefix} {label} call"
    elif not (row.get("title") or "").startswith(prefix):
        row["title"]=f"{prefix} call"
    row["message"]=None
    if row["type"]=="missed_call":
        row["link_url"]="/calls/history?filter=missed"
    return row


def get_user_notifications(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT n.id, n.user_id, n.type, n.title, n.message,
                   n.is_read, n.link_url, n.created_at,
                   n.actor_id, n.reference_type,
                   COALESCE(n.reference_id_value, n.reference_id::text,
                            n.reference_id_legacy),
                   u.username AS actor_username, u.avatar AS actor_avatar
            FROM notifications n
            LEFT JOIN users u ON u.id = n.actor_id
            WHERE n.user_id = %s AND """ + notification_visibility("n") + """
            ORDER BY n.created_at DESC
            LIMIT %s OFFSET %s
        """, (user_id, limit, offset))
        rows = cur.fetchall()
        cols = ["id", "user_id", "type", "title", "message",
                "is_read", "link_url", "created_at",
                "actor_id", "reference_type", "reference_id",
                "actor_username", "actor_avatar"]
        notices = [dict(zip(cols, r)) for r in rows]
        for notice in notices:
            message = notice.get("message") or ""
            for kind, label in (("voice", "Audio"), ("video", "Video"), ("group", "Group")):
                prefix = f"📞 {kind} call · /calls/active/"
                if notice.get("type") == "message" and message.startswith(prefix) and message[len(prefix):].isdigit():
                    notice["message"] = f"{label} call invitation"
                    break
        return notices


def get_unread_count(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) FROM notifications n
            WHERE n.user_id = %s AND n.is_read = FALSE AND """ + notification_visibility("n"),
            (user_id,))
        row = cur.fetchone()
        return row[0] if row else 0


def mark_as_read(conn, notif_id, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE notifications SET is_read = TRUE
            WHERE id = %s AND user_id = %s
            RETURNING id
        """, (notif_id, user_id))
        return cur.fetchone() is not None


def mark_all_read(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE notifications SET is_read = TRUE
            WHERE user_id = %s AND is_read = FALSE
        """, (user_id,))
        return cur.rowcount


def delete_notification(conn, notif_id, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            DELETE FROM notifications
            WHERE id = %s AND user_id = %s
            RETURNING id
        """, (notif_id, user_id))
        return cur.fetchone() is not None


def has_unread(conn, user_id):
    return get_unread_count(conn, user_id) > 0


def _emit_notification(user_id, notif_id):
    try:
        from extensions import socketio
        socketio.emit("notification:new", {"id": notif_id},
                       room=f"user:{user_id}")
    except Exception as e:
        logger.debug("Socket emit failed for notification %s: %s", notif_id, e)


_ACTIVITY_TYPES = {
    "social": ["like", "reaction", "share", "poll_vote"],
    "comments": ["comment", "reply", "mention"],
    "connections": ["friend_request", "friend_accept", "friend_reject", "friend_removed",
                    "follow", "match", "unmatch", "wave"],
    "messages": ["message"],
    "calls": ["incoming_call", "missed_call", "call_accepted", "call_rejected", "call_ended"],
}


def activity_page(conn, uid, category, query, limit, offset, before):
    """Read the badge and one filtered page from the same database snapshot."""
    params = {"uid": uid, "size": limit + 1, "offset": offset}
    conditions = ["n.user_id = %(uid)s", notification_visibility("n")]
    if category == "unread":
        conditions.append("NOT n.is_read")
    elif category in _ACTIVITY_TYPES:
        conditions.append("n.type = ANY(%(types)s)")
        params["types"] = _ACTIVITY_TYPES[category]
    if query:
        conditions.append("strpos(lower(concat_ws(' ',n.title,n.message,u.username)),lower(%(q)s))>0")
        params["q"] = query
    if before:
        conditions.append("""(n.created_at,n.id) < (SELECT created_at,id FROM notifications
                            WHERE user_id=%(uid)s AND id=%(before)s)""")
        params["before"] = before
    sql = """
        SELECT (SELECT count(*) FROM notifications n0 WHERE n0.user_id=%(uid)s AND NOT n0.is_read AND """ + notification_visibility("n0") + """),
               coalesce(json_agg(page ORDER BY page.created_at DESC,page.id DESC),'[]'::json)
        FROM (
            SELECT n.id,n.user_id,n.type,n.title,n.message,n.is_read,n.link_url,n.created_at,
                   n.actor_id,n.reference_type,
                   coalesce(n.reference_id_value,n.reference_id::text,n.reference_id_legacy) AS reference_id,
                   u.username AS actor_username,u.avatar AS actor_avatar,u.first_name AS actor_first_name,
                   call_ref.call_type
              FROM notifications n LEFT JOIN users u ON u.id=n.actor_id
              LEFT JOIN calls call_ref ON call_ref.id=(""" + call_reference_sql("n") + """)
             WHERE """ + " AND ".join(conditions) + """
             ORDER BY n.created_at DESC,n.id DESC LIMIT %(size)s OFFSET %(offset)s
        ) page
    """
    unread, rows = conn.execute(sql, params).fetchone()
    return {"notifications": [present_call_notification(row) for row in rows[:limit]], "unread": unread, "has_more": len(rows)>limit}
