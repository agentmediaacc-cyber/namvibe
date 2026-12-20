"""Real audio & video calling service.

Owns call lifecycle (ringing -> ongoing -> ended / missed / rejected /
cancelled), member/media state, call history, missed calls, recordings,
device preferences and LiveKit room cleanup.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

RING_TIMEOUT_SECONDS = 60
MAX_PARTICIPANTS = 8
VALID_TYPES = {"voice", "video", "group"}


def _utcnow():
    return datetime.now(timezone.utc)


def _rows_to_dicts(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _room_name(call_id):
    return f"call_{call_id}_{secrets.token_hex(4)}"


def _emit(room, event, payload):
    try:
        from extensions import socketio
        socketio.emit(event, payload, room=room)
    except Exception as e:
        logger.debug("Call socket emit %s failed: %s", event, e)


def _notify(conn, user_id, ntype, title, message=None, actor_id=None, link_url=None, call_id=None):
    try:
        from services.notification_service import create_notification
        create_notification(conn, user_id, ntype, title, message=message,
                            actor_id=actor_id, reference_type="call",
                            reference_id=str(call_id) if call_id else None,
                            reference_kind="bigint" if call_id else None,
                            link_url=link_url, dedupe_key=f"call:{call_id}:{ntype}" if call_id else None)
    except Exception as e:
        logger.debug("Call notification failed: %s", e)


def _log_event(conn, call_id, user_id, event_type, payload=None):
    import json
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO call_events (call_id, user_id, event_type, payload) VALUES (%s, %s, %s, %s::jsonb)",
            (call_id, user_id, event_type, json.dumps(payload or {})),
        )


def _user_can_call(conn, caller_id, callee_id):
    """Call permissions: no self-call, no blocked relationships."""
    if caller_id == callee_id:
        return False, "self_call"
    from services.authz_service import communication_access
    from services.profile_service import is_account_active, get_privacy, is_blocked
    from services.read_group import together
    blocked, reverse, sender, recipient, active, available, privacy = together(conn,
        lambda db: is_blocked(db, caller_id, callee_id),
        lambda db: is_blocked(db, callee_id, caller_id),
        lambda db: communication_access(db, caller_id),
        lambda db: communication_access(db, callee_id),
        lambda db: is_account_active(db, caller_id),
        lambda db: is_account_active(db, callee_id),
        lambda db: get_privacy(db, callee_id))
    if blocked or reverse:
        return False, "blocked"
    if not (sender[0] and recipient[0] and active and available) or privacy.get("allow_messages") == "nobody":
        return False, "restricted"
    if 'friends_only' in (sender[1],recipient[1]):
        from services.friend_service import are_friends
        if not are_friends(conn,caller_id,callee_id):
            return False, "friends_only"
    return True, ""


def _member_exists(conn, call_id, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM call_members WHERE call_id = %s AND user_id = %s", (call_id, user_id))
        return cur.fetchone() is not None


def _get_call_row(conn, call_id, *, lock=False):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM calls WHERE id = %s" + (" FOR UPDATE" if lock else ""), (call_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _call_participant_ids(conn, call_id):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM call_members WHERE call_id = %s", (call_id,))
        return [r[0] for r in cur.fetchall()]


def create_call(conn, caller_id, callee_ids, call_type="voice", **kwargs):
    """Create a call from ``caller_id`` to one or more callees."""
    if call_type not in VALID_TYPES:
        return {"ok": False, "error": "invalid_call_type"}
    if not callee_ids:
        return {"ok": False, "error": "no_callee"}
    if not isinstance(callee_ids, (list, tuple, set)) or any(
        type(c) is not int or not 0 < c <= 2147483647 for c in callee_ids
    ):
        return {"ok": False, "error": "invalid_callee"}
    callees = sorted(set(callee_ids))
    if len(callees) > MAX_PARTICIPANTS:
        return {"ok": False, "error": "too_many_participants"}
    if call_type == "group" and len(callees) < 2:
        return {"ok": False, "error": "group_requires_2"}

    for callee_id in callees:
        allowed, reason = _user_can_call(conn, caller_id, callee_id)
        if not allowed:
            return {"ok": False, "error": reason}

    with conn.cursor() as cur:
        # Serialize concurrent submissions from the same account across workers.
        cur.execute("SELECT pg_advisory_xact_lock(71845, %s)", (caller_id,))
        _expire_ringing(conn, caller_id)
        cur.execute(
            "SELECT 1 FROM calls WHERE caller_id = %s AND status = 'ringing'",
            (caller_id,),
        )
        if cur.fetchone():
            return {"ok": False, "error": "already_ringing"}

        room = None
        cur.execute(
            "INSERT INTO calls (caller_id, room_name, call_type, status, started_at, created_at, updated_at) "
            "VALUES (%s, '', %s, 'ringing', NULL, NOW(), NOW()) RETURNING id",
            (caller_id, call_type),
        )
        call_id = cur.fetchone()[0]
        room = _room_name(call_id)
        cur.execute("UPDATE calls SET room_name = %s WHERE id = %s", (room, call_id))

        cur.execute(
            "INSERT INTO call_members (call_id, user_id, role, join_status) VALUES (%s, %s, 'caller', 'joined')",
            (call_id, caller_id),
        )
        for callee_id in callees:
            cur.execute(
                "INSERT INTO call_members (call_id, user_id, role, join_status) VALUES (%s, %s, 'callee', 'pending')",
                (call_id, callee_id),
            )

    _log_event(conn, call_id, caller_id, "call_started", {"call_type": call_type, "callees": callees})
    for callee_id in callees:
        _log_event(conn, call_id, callee_id, "incoming_call", {"call_type": call_type})
        _notify(conn, callee_id, "incoming_call",
                "Incoming video call" if call_type == "video" else "Incoming group call" if call_type == "group" else "Incoming audio call",
                message=None,
                actor_id=caller_id, link_url=f"/calls/incoming/{call_id}", call_id=call_id)

    try:
        send_call_invite_to_chat(conn, caller_id, callees, call_id, call_type)
    except Exception as e:
        logger.debug("Call chat invite failed: %s", e)

    return {"ok": True, "call_id": call_id}


def send_call_invite_to_chat(conn, caller_id, callee_ids, call_id, call_type):
    """Drop a 'call' type message in each 1:1 conversation for the invite."""
    from services.messaging_service import send_message
    payload = f"📞 {call_type} call · /calls/active/{call_id}"
    for callee_id in callee_ids:
        try:
            send_message(conn, caller_id, callee_id, payload,
                         message_type="call",
                         idempotency_key=f"call-invite-{call_id}-{callee_id}")
        except Exception as e:
            logger.debug("Call invite message failed for %s: %s", callee_id, e)


def get_call(conn, call_id, user_id=None):
    call = _get_call_row(conn, call_id)
    if not call:
        return None
    if user_id is not None and not _member_exists(conn, call_id, user_id):
        return None
    with conn.cursor() as cur:
        cur.execute("""
            SELECT cm.*, u.username, u.avatar, u.first_name
            FROM call_members cm
            JOIN users u ON u.id = cm.user_id
            WHERE cm.call_id = %s
            ORDER BY cm.id
        """, (call_id,))
        call["members"] = _rows_to_dicts(cur)
    return call


def accept_call(conn, user_id, call_id):
    call = _get_call_row(conn, call_id, lock=True)
    if not call:
        return {"ok": False, "error": "not_found"}
    if call["status"] not in ("ringing", "ongoing"):
        return {"ok": False, "error": "call_not_active"}
    with conn.cursor() as cur:
        cur.execute("SELECT role, join_status FROM call_members WHERE call_id=%s AND user_id=%s FOR UPDATE",
                    (call_id, user_id))
        member = cur.fetchone()
        if not member or member[0] != "callee":
            return {"ok": False, "error": "not_a_member"}
        if member[1] == "joined":
            return {"ok": True, "call_id": call_id, "already_joined": True}
        if member[1] != "pending":
            return {"ok": False, "error": "call_not_pending"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE call_members SET join_status = 'joined', joined_at = NOW(), updated_at = NOW() "
            "WHERE call_id = %s AND user_id = %s",
            (call_id, user_id),
        )
        cur.execute(
            "UPDATE calls SET status = 'ongoing', started_at = COALESCE(started_at, NOW()), updated_at = NOW() "
            "WHERE id = %s",
            (call_id,),
        )

    _log_event(conn, call_id, user_id, "call_accepted", {})
    _emit(f"user:{call['caller_id']}", "call:state", {"call_id": call_id, "status": "accepted", "by": user_id})
    for uid in _call_participant_ids(conn, call_id):
        _emit(f"user:{uid}", "call:state", {"call_id": call_id, "status": "ongoing"})
    return {"ok": True, "call_id": call_id}


def reject_call(conn, user_id, call_id):
    call = _get_call_row(conn, call_id, lock=True)
    if not call:
        return {"ok": False, "error": "not_found"}
    if call["status"] not in ("ringing", "ongoing"):
        return {"ok": False, "error": "call_not_active"}
    with conn.cursor() as cur:
        cur.execute("SELECT role, join_status FROM call_members WHERE call_id=%s AND user_id=%s FOR UPDATE",
                    (call_id, user_id))
        member = cur.fetchone()
        if not member or member[0] != "callee":
            return {"ok": False, "error": "not_a_member"}
        if member[1] != "pending":
            return {"ok": False, "error": "call_not_pending"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE call_members SET join_status = 'declined', updated_at = NOW() "
            "WHERE call_id = %s AND user_id = %s",
            (call_id, user_id),
        )
        cur.execute(
            "UPDATE calls SET status = 'rejected', ended_at = NOW(), updated_at = NOW() WHERE id = %s",
            (call_id,),
        )

    _log_event(conn, call_id, user_id, "call_rejected", {})
    _emit(f"user:{call['caller_id']}", "call:state", {"call_id": call_id, "status": "rejected", "by": user_id})
    _finalize_history(conn, call_id, "rejected")
    _cleanup_livekit_room(call["room_name"])
    return {"ok": True, "call_id": call_id}


def cancel_call(conn, user_id, call_id):
    """Caller cancels a ringing call."""
    call = _get_call_row(conn, call_id, lock=True)
    if not call:
        return {"ok": False, "error": "not_found"}
    if call["caller_id"] != user_id:
        return {"ok": False, "error": "not_owner"}
    if call["status"] != "ringing":
        return {"ok": False, "error": "call_not_ringing"}

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE calls SET status = 'cancelled', ended_at = NOW(), updated_at = NOW() WHERE id = %s",
            (call_id,),
        )
    _log_event(conn, call_id, user_id, "call_cancelled", {})
    for uid in _call_participant_ids(conn, call_id):
        if uid != user_id:
            _emit(f"user:{uid}", "call:state", {"call_id": call_id, "status": "cancelled"})
    _finalize_history(conn, call_id, "cancelled")
    _cleanup_livekit_room(call["room_name"])
    return {"ok": True, "call_id": call_id}


def end_call(conn, user_id, call_id, *, cleanup=None):
    call = _get_call_row(conn, call_id, lock=True)
    if not call:
        return {"ok": False, "error": "not_found"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    if call["status"] in ("ended", "missed", "rejected", "cancelled", "declined"):
        return {"ok": True, "call_id": call_id}

    status = "cancelled" if call["status"] == "ringing" else "ended"
    duration_ms = 0
    started = call["started_at"]
    if started and status == "ended":
        duration_ms = max(0, int((datetime.now(timezone.utc) - started).total_seconds() * 1000))

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE calls SET status = %s, ended_at = NOW(), duration_ms = %s, updated_at = NOW() "
            "WHERE id = %s",
            (status, duration_ms, call_id),
        )
        cur.execute(
            "UPDATE call_members SET join_status = CASE WHEN join_status = 'joined' THEN 'left' ELSE join_status END, "
            "left_at = NOW(), updated_at = NOW() WHERE call_id = %s AND user_id = %s",
            (call_id, user_id),
        )

    _log_event(conn, call_id, user_id, "call_" + status, {"duration_ms": duration_ms})
    _finalize_history(conn, call_id, status, duration_ms)
    for uid in _call_participant_ids(conn, call_id):
        if uid != user_id:
            _emit(f"user:{uid}", "call:state", {"call_id": call_id, "status": status})
    (cleanup or _cleanup_livekit_room)(call["room_name"])
    return {"ok": True, "call_id": call_id, "duration_ms": duration_ms}


def join_call(conn, user_id, call_id):
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    if call["status"] not in ("ringing", "ongoing"):
        return {"ok": False, "error": "call_not_active"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE call_members SET join_status = 'joined', joined_at = COALESCE(joined_at, NOW()), "
            "updated_at = NOW() WHERE call_id = %s AND user_id = %s",
            (call_id, user_id),
        )
        cur.execute(
            "UPDATE calls SET status = 'ongoing', started_at = COALESCE(started_at, NOW()), updated_at = NOW() "
            "WHERE id = %s",
            (call_id,),
        )
    _log_event(conn, call_id, user_id, "participant_joined", {})
    return {"ok": True, "call_id": call_id}


def leave_call(conn, user_id, call_id):
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE call_members SET join_status = 'left', left_at = NOW(), updated_at = NOW() "
            "WHERE call_id = %s AND user_id = %s",
            (call_id, user_id),
        )
    _log_event(conn, call_id, user_id, "participant_left", {})
    return {"ok": True, "call_id": call_id}


def _update_member_flag(conn, call_id, user_id, flag, value):
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    if call["status"] not in ("ringing", "ongoing"):
        return {"ok": False, "error": "call_not_active"}
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE call_members SET {flag} = %s, updated_at = NOW() WHERE call_id = %s AND user_id = %s",
            (value, call_id, user_id),
        )
    return {"ok": True}


def mute_audio(conn, user_id, call_id, muted=True):
    result = _update_member_flag(conn, call_id, user_id, "audio_muted", bool(muted))
    if result["ok"]:
        _log_event(conn, call_id, user_id, "mute_audio", {"muted": bool(muted)})
    return result


def mute_video(conn, user_id, call_id, muted=True):
    result = _update_member_flag(conn, call_id, user_id, "video_muted", bool(muted))
    if result["ok"]:
        _log_event(conn, call_id, user_id, "mute_video", {"muted": bool(muted)})
    return result


def toggle_camera(conn, user_id, call_id, on=True):
    result = _update_member_flag(conn, call_id, user_id, "video_muted", not bool(on))
    if result["ok"]:
        _log_event(conn, call_id, user_id, "camera_toggle", {"on": bool(on)})
    return result


def toggle_screen_share(conn, user_id, call_id, sharing=True):
    result = _update_member_flag(conn, call_id, user_id, "screen_share", bool(sharing))
    if result["ok"]:
        _log_event(conn, call_id, user_id, "screen_share", {"on": bool(sharing)})
    return result


def record_call(conn, user_id, call_id):
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO call_recordings (call_id, user_id, status, started_at) "
            "VALUES (%s, %s, 'recording', NOW()) RETURNING id",
            (call_id, user_id),
        )
        rec_id = cur.fetchone()[0]
    _log_event(conn, call_id, user_id, "recording_started", {})
    return {"ok": True, "recording_id": rec_id}


def stop_recording(conn, user_id, call_id, recording_id=None, recording_url=""):
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    duration_ms = 0
    with conn.cursor() as cur:
        if recording_id:
            cur.execute("SELECT started_at FROM call_recordings WHERE id = %s AND call_id = %s",
                        (recording_id, call_id))
            row = cur.fetchone()
            if row and row[0]:
                duration_ms = int((datetime.now(timezone.utc) - row[0]).total_seconds() * 1000)
            cur.execute(
                "UPDATE call_recordings SET status = 'completed', stopped_at = NOW(), "
                "duration_ms = %s, recording_url = COALESCE(NULLIF(%s, ''), recording_url) "
                "WHERE id = %s",
                (duration_ms, recording_url, recording_id),
            )
        else:
            cur.execute(
                "UPDATE call_recordings SET status = 'completed', stopped_at = NOW(), duration_ms = %s, "
                "recording_url = COALESCE(NULLIF(%s, ''), recording_url) "
                "WHERE call_id = %s AND status = 'recording'",
                (duration_ms, recording_url, call_id),
            )
    _log_event(conn, call_id, user_id, "recording_stopped", {"duration_ms": duration_ms})
    return {"ok": True}


def call_history(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT ch.*, u.username AS other_username, u.avatar AS other_avatar, u.first_name AS other_first_name
            FROM call_history ch
            LEFT JOIN users u ON u.id = ch.other_user_id
            WHERE ch.user_id = %s
            ORDER BY ch.created_at DESC
            LIMIT %s OFFSET %s
        """, (user_id, limit, offset))
        return _rows_to_dicts(cur)


def recent_call_log(conn, user_id, kind="all", limit=30, offset=0):
    """One chronology, including old missed calls not present in call_history."""
    if kind not in ("all", "voice", "video", "missed"):
        kind = "all"
    filters = {"voice": "AND r.call_type = 'voice'", "video": "AND r.call_type = 'video'",
               "missed": "AND r.status = 'missed' AND r.direction = 'incoming'"}
    with conn.cursor() as cur:
        cur.execute("""
            WITH history AS (
                SELECT DISTINCT ON (h.call_id) h.call_id, h.other_user_id,
                    h.call_type, h.status, h.direction, h.duration_ms,
                    COALESCE(c.created_at,h.started_at,h.created_at) AS occurred_at
                FROM call_history h LEFT JOIN calls c ON c.id=h.call_id
                WHERE h.user_id=%s ORDER BY h.call_id,h.created_at DESC,h.id DESC
            ), rows AS (
                SELECT * FROM history
                UNION ALL
                (SELECT DISTINCT ON (m.call_id) m.call_id, m.caller_id, m.call_type,
                    'missed', 'incoming', 0::bigint, COALESCE(c.created_at,m.attempted_at)
                FROM missed_calls m LEFT JOIN calls c ON c.id=m.call_id
                WHERE m.user_id=%s AND NOT EXISTS
                  (SELECT 1 FROM history h WHERE h.call_id=m.call_id)
                ORDER BY m.call_id,m.attempted_at DESC,m.id DESC)
            )
            SELECT r.*,u.username AS other_username,u.first_name AS other_first_name,u.avatar AS other_avatar
            FROM rows r LEFT JOIN users u ON u.id=r.other_user_id
            WHERE TRUE """ + filters.get(kind, "") + """
            ORDER BY r.occurred_at DESC NULLS LAST,r.call_id DESC LIMIT %s OFFSET %s
            """, (user_id,user_id,limit,offset))
        return _rows_to_dicts(cur)


def call_log_groups(rows, now=None):
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    zone = ZoneInfo("Africa/Windhoek")
    today = (now or datetime.now(zone)).astimezone(zone).date()
    groups = []
    for row in rows:
        row = dict(row)
        stamp = row.get("occurred_at")
        if stamp:
            stamp = stamp.astimezone(zone) if stamp.tzinfo else stamp.replace(tzinfo=zone)
        day = stamp.date() if stamp else None
        label = ("Today" if day == today else "Yesterday" if day == today-timedelta(days=1)
                 else stamp.strftime("%d %b %Y").lstrip("0") if stamp else "Earlier")
        row["time_label"] = stamp.strftime("%H:%M") if stamp else ""
        direction = "Outgoing" if row["direction"] == "outgoing" else "Incoming"
        status = row.get("status")
        row["status_label"] = {
            "ended": direction, "missed": "Missed" if direction == "Incoming" else "No answer",
            "cancelled": "Cancelled", "rejected": "Declined", "declined": "Declined",
        }.get(status, direction)
        row["call_label"] = {"voice":"Audio", "video":"Video", "group":"Group"}.get(row.get("call_type"),"Call")
        seconds = max(0, int(row.get("duration_ms") or 0)//1000)
        row["duration_label"] = (f"{seconds//60}m {seconds%60:02d}s" if seconds>=60 else f"{seconds}s") if status=="ended" else ""
        if not groups or groups[-1]["label"] != label:
            groups.append({"label":label,"rows":[]})
        groups[-1]["rows"].append(row)
    return groups


def missed_calls(conn, user_id, limit=50):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT mc.*, u.username AS caller_username, u.avatar AS caller_avatar, u.first_name AS caller_first_name
            FROM missed_calls mc
            LEFT JOIN users u ON u.id = mc.caller_id
            WHERE mc.user_id = %s
            ORDER BY mc.attempted_at DESC
            LIMIT %s
        """, (user_id, limit))
        return _rows_to_dicts(cur)


def mark_missed_read(conn, user_id, missed_id=None):
    with conn.cursor() as cur:
        if missed_id:
            cur.execute("UPDATE missed_calls SET is_read = TRUE WHERE id = %s AND user_id = %s",
                        (missed_id, user_id))
        else:
            cur.execute("UPDATE missed_calls SET is_read = TRUE WHERE user_id = %s", (user_id,))
    return {"ok": True}


def incoming_calls(conn, user_id):
    """Bounded one-query snapshot for mobile ring checks and cross-tab answers."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT c.id, c.call_type, c.status, cm.join_status, u.first_name, u.username
            FROM call_members cm JOIN calls c ON c.id=cm.call_id
            JOIN users u ON u.id=c.caller_id
            WHERE cm.user_id=%s AND cm.role='callee'
              AND c.status IN ('ringing','ongoing')
              AND (cm.join_status='joined' OR
                   (cm.join_status='pending' AND c.created_at > NOW() - (%s * interval '1 second')))
              AND NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE
                 (b.blocker_id=cm.user_id AND b.blocked_id=c.caller_id) OR
                 (b.blocker_id=c.caller_id AND b.blocked_id=cm.user_id))
            ORDER BY c.created_at DESC LIMIT 10
        """, (user_id, RING_TIMEOUT_SECONDS))
        return _rows_to_dicts(cur)


def active_calls(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT c.*, (SELECT COUNT(*) FROM call_members cm2 WHERE cm2.call_id = c.id AND cm2.join_status = 'joined') AS member_count
            FROM calls c
            JOIN call_members cm ON cm.call_id = c.id AND cm.user_id = %s
            WHERE c.status IN ('ringing', 'ongoing')
            ORDER BY c.created_at DESC
        """, (user_id,))
        calls = _rows_to_dicts(cur)
        for call in calls:
            cur.execute("""
                SELECT cm.*, u.username, u.avatar, u.first_name
                FROM call_members cm
                JOIN users u ON u.id = cm.user_id
                WHERE cm.call_id = %s
            """, (call["id"],))
            call["members"] = _rows_to_dicts(cur)
        return calls


def get_call_token(conn, user_id, call_id):
    """Issue a LiveKit token for a verified member of an active call."""
    call = _get_call_row(conn, call_id)
    if not call:
        return {"ok": False, "error": "not_found"}
    if call["status"] not in ("ringing", "ongoing"):
        return {"ok": False, "error": "call_not_active"}
    if not _member_exists(conn, call_id, user_id):
        return {"ok": False, "error": "not_a_member"}
    from services.livekit_service import create_access_token, is_configured, get_ws_url
    if not is_configured():
        return {"ok": False, "error": "livekit_not_configured"}
    with conn.cursor() as cur:
        cur.execute("SELECT username, first_name FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        identity = row[0] if row else f"user_{user_id}"
        display_name = row[1] or identity if row else identity
    token = create_access_token(
        identity=f"{identity}", name=display_name,
        room_name=call["room_name"],
        room_admin=(user_id == call["caller_id"]),
    )
    if not token:
        return {"ok": False, "error": "token_generation_failed"}
    return {"ok": True, "token": token, "room": call["room_name"],
            "ws_url": get_ws_url(), "call_id": call_id}


def get_call_devices(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, device_type, device_label, device_id, is_default, created_at
            FROM call_devices WHERE user_id = %s
            ORDER BY device_type, is_default DESC, created_at DESC
        """, (user_id,))
        return _rows_to_dicts(cur)


def upsert_call_device(conn, user_id, device_type, device_id, device_label=""):
    if not device_id:
        return {"ok": False, "error": "device_id required"}
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO call_devices (user_id, device_type, device_label, device_id, is_default)
            VALUES (%s, %s, %s, %s, TRUE)
            ON CONFLICT (user_id, device_type, device_id)
            DO UPDATE SET device_label = EXCLUDED.device_label, updated_at = NOW()
            RETURNING id
        """, (user_id, device_type, device_label, device_id))
        row = cur.fetchone()
        return {"ok": True, "device_id": row[0] if row else None}


def _finalize_history(conn, call_id, status, duration_ms=0):
    call = _get_call_row(conn, call_id)
    if not call:
        return
    members = _call_participant_ids(conn, call_id)
    ended = call["ended_at"] or _utcnow()
    for uid in members:
        others = [m for m in members if m != uid]
        other_id = others[0] if others else call["caller_id"]
        direction = "outgoing" if uid == call["caller_id"] else "incoming"
        with conn.cursor() as cur:
            cur.execute("""
                DELETE FROM call_history WHERE user_id = %s AND call_id = %s
            """, (uid, call_id))
            cur.execute("""
                INSERT INTO call_history (user_id, call_id, other_user_id, call_type, status,
                                          direction, started_at, ended_at, duration_ms, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            """, (uid, call_id, other_id, call["call_type"], status, direction,
                  call["started_at"], ended, duration_ms or call["duration_ms"]))


def _cleanup_livekit_room(room_name):
    try:
        from services.livekit_service import delete_room
        if room_name:
            delete_room(room_name)
    except Exception as e:
        logger.debug("LiveKit room cleanup failed: %s", e)


def _delete_orphan_call_room(conn, room_name):
    """Recheck call ownership immediately before external room deletion."""
    if not room_name or not room_name.startswith("call_"):
        return False
    with conn.cursor() as cur:
        cur.execute("SELECT status FROM calls WHERE room_name = %s LIMIT 1", (room_name,))
        row = cur.fetchone()
        if not row or row[0] in ("ringing", "ongoing"):
            return False
    try:
        from services.livekit_service import delete_room
        delete_room(room_name)
        return True
    except Exception as e:
        logger.debug("LiveKit call-room cleanup failed: %s", e)
        return False


def _expire_ringing(conn, caller_id=None, *, clean_rooms=False):
    """Record missed invitations once without blocking redial on the room provider."""
    scope = "AND caller_id = %s" if caller_id is not None else ""
    args = (RING_TIMEOUT_SECONDS,) if caller_id is None else (RING_TIMEOUT_SECONDS, caller_id)
    cleaned = 0
    with conn.cursor() as cur:
        cur.execute(f"""
            SELECT id, room_name, caller_id, call_type FROM calls
            WHERE status = 'ringing' AND created_at <= clock_timestamp() - (%s * interval '1 second')
              {scope} FOR UPDATE SKIP LOCKED
        """, args)
        expired = cur.fetchall()
        for call_id, room_name, caller_id, call_type in expired:
            cur.execute("""
                UPDATE calls SET status = 'missed', ended_at = NOW(), updated_at = NOW() WHERE id = %s
            """, (call_id,))
            cur.execute("""
                SELECT user_id FROM call_members WHERE call_id = %s AND join_status = 'pending'
            """, (call_id,))
            for (uid,) in cur.fetchall():
                cur.execute("""
                    INSERT INTO missed_calls (call_id, user_id, caller_id, call_type)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                """, (call_id, uid, caller_id, call_type))
                _notify(conn, uid, "missed_call",
                        "Missed video call" if call_type == "video" else "Missed group call" if call_type == "group" else "Missed audio call", message=None,
                        actor_id=caller_id, link_url="/calls/history", call_id=call_id)
            _log_event(conn, call_id, caller_id, "call_missed", {})
            _finalize_history(conn, call_id, "missed", 0)
            if clean_rooms:
                _delete_orphan_call_room(conn, room_name)
            cleaned += 1

    return cleaned


def cleanup_expired_rooms(conn):
    """Mark ringing calls that timed out as missed and destroy their rooms,
    plus destroy LiveKit rooms that are no longer attached to active calls."""
    cleaned = _expire_ringing(conn, clean_rooms=True)
    try:
        from services.livekit_service import list_rooms, delete_room
        open_rooms = set(list_rooms())
        with conn.cursor() as cur:
            cur.execute("SELECT room_name FROM calls WHERE status IN ('ringing', 'ongoing')")
            active_rooms = {r[0] for r in cur.fetchall()}
        for room in open_rooms:
            if room not in active_rooms and _delete_orphan_call_room(conn, room):
                cleaned += 1
    except Exception as e:
        logger.debug("LiveKit orphan room cleanup failed: %s", e)
    return cleaned
