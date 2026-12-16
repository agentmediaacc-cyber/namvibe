"""Real live streaming service.

Owns the stream lifecycle (scheduled -> live -> ended), participants
(host / cohost / guest / viewer), real-time chat with moderation, wallet
gifts, discovery feeds, recording/replay and per-stream statistics.
"""
import logging
import secrets
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

STREAM_TTL_SECONDS = 12 * 3600   # hard cap on a single live stream
GUEST_REQUEST_EXPIRY = 60        # seconds an invited guest has to approve
VALID_CATEGORIES = {
    "chat", "lifestyle", "gaming", "music", "dance", "fitness",
    "cooking", "travel", "education", "other",
}
MODERATION_REASONS = ("harassment", "spam", "nudity", "violence", "hate_speech", "other")
CHAT_MESSAGE_LIMIT = 500
CHAT_RATE_LIMIT = 20   # messages per minute per viewer
GIFT_RATE_LIMIT = 10   # gifts per minute per viewer


def _utcnow():
    return datetime.now(timezone.utc)


def _rows_to_dicts(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _room_name(stream_id):
    return f"live_{stream_id}_{secrets.token_hex(4)}"


def _emit(room, event, payload):
    try:
        from extensions import socketio
        socketio.emit(event, payload, room=room)
    except Exception as e:
        logger.debug("Live socket emit %s failed: %s", event, e)


def _stream_room(stream_id):
    return f"stream:{stream_id}"


def _notify(conn, user_id, ntype, title, message=None, actor_id=None,
            link_url=None, stream_id=None):
    try:
        from services.notification_service import create_notification
        create_notification(conn, user_id, ntype, title, message=message,
                            actor_id=actor_id, reference_type="live",
                            reference_id=str(stream_id) if stream_id else None,
                            reference_kind="bigint" if stream_id else None,
                            link_url=link_url)
    except Exception as e:
        logger.debug("Live notification failed: %s", e)


def _is_blocked_pair(conn, user_a, user_b):
    if user_a == user_b:
        return True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_blocked "
            "WHERE (blocker_id = %s AND blocked_id = %s) OR (blocker_id = %s AND blocked_id = %s)",
            (user_a, user_b, user_b, user_a),
        )
        return cur.fetchone() is not None


def _stream_row(conn, stream_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM live_streams WHERE id = %s AND deleted_at IS NULL", (stream_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _participant(conn, stream_id, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM live_participants WHERE stream_id = %s AND user_id = %s",
            (stream_id, user_id),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def _is_active_ban(conn, stream_id, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM live_bans WHERE stream_id = %s AND user_id = %s AND is_active = TRUE "
            "AND (is_permanent = TRUE OR banned_until IS NULL OR banned_until > NOW())",
            (stream_id, user_id),
        )
        return cur.fetchone() is not None


def _can_moderate(conn, user_id, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return False
    if stream["user_id"] == user_id:
        return True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM live_moderators WHERE stream_id = %s AND user_id = %s AND is_active = TRUE",
            (stream_id, user_id),
        )
        return cur.fetchone() is not None


def _is_live(stream):
    return stream and stream.get("status") == "live"


def _username(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT username FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return row[0] if row else f"user_{user_id}"


# ---------------------------------------------------------------------------
# Stream lifecycle
# ---------------------------------------------------------------------------

def start_stream(conn, user_id, title, description="", category="chat",
                 allow_requests=True, chat_enabled=True, slow_mode_seconds=0,
                 language="en", mature=False, tags=""):
    title = (title or "").strip()
    if not title:
        return {"ok": False, "error": "title_required"}
    if len(title) > 120:
        return {"ok": False, "error": "title_too_long"}
    if category not in VALID_CATEGORIES:
        category = "other"
    if slow_mode_seconds not in (0, 5, 10, 30, 60):
        slow_mode_seconds = 0

    conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE",(user_id,))
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM live_streams WHERE user_id = %s AND status = 'live' AND deleted_at IS NULL",
            (user_id,),
        )
        if cur.fetchone():
            existing=conn.execute("SELECT id FROM live_streams WHERE user_id=%s AND status='live' AND deleted_at IS NULL",(user_id,)).fetchone()
            return {"ok": False, "error": "already_live","stream_id":existing[0] if existing else None}

        cur.execute(
            "SELECT username, avatar, first_name, last_name FROM users WHERE id = %s",
            (user_id,),
        )
        user_row = cur.fetchone()
        if not user_row:
            return {"ok": False, "error": "user_not_found"}
        username, avatar, first_name, last_name = user_row
        display_name = " ".join(n for n in (first_name, last_name) if n).strip() or username

        cur.execute(
            """INSERT INTO live_streams
               (user_id, user_name, user_handle, user_avatar, title, description, category, status, room_name,
                allow_requests, chat_enabled, slow_mode_seconds, language,
                mature, tags, viewer_count, is_live, started_at, created_at, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'live', '', %s, %s, %s, %s, %s, %s, 0, TRUE, NOW(), NOW(), NOW())
               RETURNING id""",
            (user_id, display_name, username, avatar or "", title, description[:500], category, allow_requests,
             chat_enabled, slow_mode_seconds, language, mature, tags[:200]),
        )
        stream_id = cur.fetchone()[0]
        room = _room_name(stream_id)
        cur.execute(
            "UPDATE live_streams SET room_name = %s WHERE id = %s", (room, stream_id))
        cur.execute(
            """INSERT INTO live_participants (stream_id, user_id, role, status, joined_at)
               VALUES (%s, %s, 'host', 'joined', NOW())""",
            (stream_id, user_id),
        )
        cur.execute(
            """INSERT INTO live_stream_statistics (stream_id) VALUES (%s)
               ON CONFLICT (stream_id) DO NOTHING""",
            (stream_id,),
        )

    _emit(_stream_room(stream_id), "live:stream_started",
          {"stream_id": stream_id, "host_id": user_id, "title": title})
    _notify_followers_live(conn, user_id, stream_id, title)
    return {"ok": True, "stream_id": stream_id, "room_name": room}


def _notify_followers_live(conn, user_id, stream_id, title):
    try:
        from services.notification_service import create_bulk_notifications
        with conn.cursor() as cur:
            cur.execute(
                "SELECT follower_id FROM profile_follows WHERE following_id = %s LIMIT 200",
                (user_id,),
            )
            follower_ids = [r[0] for r in cur.fetchall()]
        if follower_ids:
            create_bulk_notifications(
                conn, follower_ids, "live_started",
                f"is live now: {title}",
                message="Join the stream",
                actor_id=user_id, reference_type="live",
                reference_id=str(stream_id),
                reference_kind="bigint",
                link_url=f"/live/{stream_id}")
    except Exception as e:
        logger.debug("Follower live notification failed: %s", e)


def end_stream(conn, user_id, stream_id, *, after_commit=None):
    conn.execute("SELECT id FROM live_streams WHERE id=%s FOR UPDATE",(stream_id,))
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != user_id:
        return {"ok": False, "error": "not_owner"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}

    duration_ms = 0
    if stream["started_at"]:
        duration_ms = int((_utcnow() - stream["started_at"]).total_seconds() * 1000)

    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_streams SET status = 'ended', is_live = FALSE, ended_at = NOW(),
               updated_at = NOW() WHERE id = %s""",
            (stream_id,),
        )
        cur.execute(
            "UPDATE live_participants SET status = 'left', left_at = NOW(), updated_at = NOW() "
            "WHERE stream_id = %s AND status IN ('joined', 'approved')",
            (stream_id,),
        )

    _finalize_statistics(conn, stream_id, duration_ms)
    def finished():
        _emit(_stream_room(stream_id), "live:stream_ended", {"stream_id": stream_id})
        _cleanup_livekit_room(stream["room_name"])
    if after_commit is None:
        finished()
    else:
        after_commit.append(finished)
    return {"ok": True, "stream_id": stream_id, "duration_ms": duration_ms}


def _finalize_statistics(conn, stream_id, duration_ms=0):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_stream_statistics SET
                 peak_viewers = GREATEST(peak_viewers, %s),
                 avg_watch_seconds = CASE WHEN total_viewers > 0
                    THEN (total_watch_ms / 1000 / GREATEST(total_viewers, 1))::INT ELSE 0 END,
                 updated_at = NOW()
               WHERE stream_id = %s""",
            (stream["peak_viewers"], stream_id),
        )


def join_stream(conn, user_id, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if _is_active_ban(conn, stream_id, user_id):
        return {"ok": False, "error": "banned"}
    if _is_blocked_pair(conn, stream["user_id"], user_id):
        return {"ok": False, "error": "blocked"}

    if user_id == stream["user_id"]:
        return dict(ok=True,stream_id=stream_id)
    conn.execute("SELECT id FROM live_streams WHERE id=%s FOR UPDATE",(stream_id,))
    if not _is_live(_stream_row(conn,stream_id)):
        return dict(ok=False,error="not_live")
    previous = _participant(conn, stream_id, user_id)
    if previous and previous["status"] in ("joined","approved") and not previous["left_at"]:
        return dict(ok=True,stream_id=stream_id)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_participants (stream_id, user_id, role, status, joined_at)
               VALUES (%s, %s, 'viewer', 'joined', NOW())
               ON CONFLICT (stream_id, user_id) DO UPDATE SET
                 status = CASE WHEN live_participants.status = 'left' THEN 'joined'
                               ELSE live_participants.status END,
                 left_at = NULL, joined_at = COALESCE(live_participants.joined_at, NOW()),
                 updated_at = NOW()""",
            (stream_id, user_id),
        )
        cur.execute(
            """UPDATE live_streams SET viewer_count = viewer_count + 1,
               peak_viewers = GREATEST(peak_viewers, viewer_count + 1), updated_at = NOW()
               WHERE id = %s""",
            (stream_id,),
        )
        cur.execute(
            """UPDATE live_stream_statistics SET total_viewers = total_viewers + 1,
               unique_viewers = unique_viewers + %s, updated_at = NOW()
               WHERE stream_id = %s""",
            (int(not previous),stream_id),
        )

    _emit(_stream_room(stream_id), "live:viewer_joined",
          {"stream_id": stream_id, "user_id": user_id})
    return {"ok": True, "stream_id": stream_id}


def leave_stream(conn, user_id, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if user_id == stream["user_id"]:
        return dict(ok=True,stream_id=stream_id)
    conn.execute("SELECT id FROM live_streams WHERE id=%s FOR UPDATE",(stream_id,))
    previous = _participant(conn, stream_id, user_id)
    if not previous or previous["left_at"]:
        return dict(ok=True,stream_id=stream_id)
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_participants SET status = 'left', left_at = NOW(), updated_at = NOW(),
               role = CASE WHEN role='guest' THEN 'viewer' ELSE role END
               WHERE stream_id = %s AND user_id = %s""",
            (stream_id, user_id),
        )
        if stream["status"] == "live":
            cur.execute(
                "UPDATE live_streams SET viewer_count = GREATEST(viewer_count - 1, 0), "
                "updated_at = NOW() WHERE id = %s",
                (stream_id,),
            )
    _emit(_stream_room(stream_id), "live:viewer_left",
          {"stream_id": stream_id, "user_id": user_id})
    return {"ok": True, "stream_id": stream_id}


# ---------------------------------------------------------------------------
# Guests & moderation
# ---------------------------------------------------------------------------

def _pink_guest_allowed(conn, stream_id, user_id):
    """During Pink Friday only the confirmed cast may join the host on stage."""
    with conn.cursor() as cur:
        cur.execute("""SELECT NOT EXISTS (
            SELECT 1 FROM pink_friday f WHERE f.stream_id=%s AND f.phase='live'
            AND NOT EXISTS (SELECT 1 FROM pink_entries e WHERE e.show_id=f.id
                AND e.user_id=%s AND e.confirmed AND e.role IN ('lead','player')))""",
            (stream_id, user_id))
        return cur.fetchone()[0]


def invite_guest(conn, host_id, stream_id, guest_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != host_id:
        return {"ok": False, "error": "not_owner"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if host_id == guest_id:
        return {"ok": False, "error": "self_invite"}
    if _is_blocked_pair(conn, host_id, guest_id):
        return {"ok": False, "error": "blocked"}

    if not _pink_guest_allowed(conn, stream_id, guest_id):
        return {"ok": False, "error": "cast_only"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_participants (stream_id, user_id, role, status, joined_at)
               VALUES (%s, %s, 'guest', 'invited', NOW())
               ON CONFLICT (stream_id, user_id) DO UPDATE SET
                 role = 'guest', status = 'invited', updated_at = NOW()""",
            (stream_id, guest_id),
        )
    _notify(conn, guest_id, "live_guest_invite",
            "You are invited to join a live stream",
            actor_id=host_id, link_url=f"/live/{stream_id}", stream_id=stream_id)
    _emit(f"user:{guest_id}", "live:guest_invited",
          {"stream_id": stream_id, "host_id": host_id})
    return {"ok": True, "stream_id": stream_id}


def approve_guest(conn, host_id, stream_id, user_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != host_id:
        return {"ok": False, "error": "not_owner"}
    if stream["status"] != "live" or _is_active_ban(conn,stream_id,user_id) or _is_blocked_pair(conn,host_id,user_id):
        return {"ok":False,"error":"unavailable"}
    if not _pink_guest_allowed(conn, stream_id, user_id):
        return {"ok": False, "error": "cast_only"}
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_participants SET status = 'approved', joined_at = COALESCE(joined_at, NOW()),
               updated_at = NOW() WHERE stream_id = %s AND user_id = %s
               AND role='guest' AND status='requested' AND left_at IS NULL""",
            (stream_id, user_id),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "not_requested"}
    _notify(conn, user_id, "live_guest_approved",
            "Your live guest request was approved",
            actor_id=host_id, link_url=f"/live/{stream_id}", stream_id=stream_id)
    _emit(f"user:{user_id}", "live:guest_approved", {"stream_id": stream_id})
    return {"ok": True, "stream_id": stream_id}


def remove_guest(conn, host_id, stream_id, user_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != host_id:
        return {"ok": False, "error": "not_owner"}
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_participants SET status = 'removed', left_at = NOW(), updated_at = NOW()
               WHERE stream_id = %s AND user_id = %s""",
            (stream_id, user_id),
        )
    _emit(f"user:{user_id}", "live:guest_removed", {"stream_id": stream_id})
    return {"ok": True, "stream_id": stream_id}


def request_guest(conn, user_id, stream_id):
    """A viewer asks to join the live as a guest."""
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if user_id == stream["user_id"]:
        return {"ok": False, "error": "self_request"}
    if _is_active_ban(conn, stream_id, user_id):
        return {"ok": False, "error": "banned"}
    if _is_blocked_pair(conn, stream["user_id"], user_id):
        return {"ok": False, "error": "blocked"}
    if not stream["allow_requests"]:
        return {"ok": False, "error": "requests_disabled"}
    if not _pink_guest_allowed(conn, stream_id, user_id):
        return {"ok": False, "error": "cast_only"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_participants (stream_id, user_id, role, status, joined_at)
               VALUES (%s, %s, 'guest', 'requested', NOW())
               ON CONFLICT (stream_id, user_id) DO UPDATE SET
                 role = 'guest', status = 'requested', updated_at = NOW()""",
            (stream_id, user_id),
        )
    _emit(_stream_room(stream_id), "live:guest_requested",
          {"stream_id": stream_id, "user_id": user_id})
    _emit(f"user:{stream['user_id']}", "live:guest_requested",
          {"stream_id": stream_id, "user_id": user_id})
    return {"ok": True, "stream_id": stream_id}


def accept_invite(conn, guest_id, stream_id):
    """Guest accepts a host's invitation to join as a speaker."""
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if _is_blocked_pair(conn, stream["user_id"], guest_id):
        return {"ok": False, "error": "blocked"}
    if not _pink_guest_allowed(conn, stream_id, guest_id):
        return {"ok": False, "error": "cast_only"}
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE live_participants SET status = 'approved',
               joined_at = COALESCE(joined_at, NOW()), updated_at = NOW()
               WHERE stream_id = %s AND user_id = %s AND role = 'guest' AND status = 'invited'""",
            (stream_id, guest_id),
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "not_invited"}
    _emit(_stream_room(stream_id), "live:guest_joined",
          {"stream_id": stream_id, "user_id": guest_id})
    _emit(f"user:{stream['user_id']}", "live:guest_approved",
          {"stream_id": stream_id, "user_id": guest_id})
    return {"ok": True, "stream_id": stream_id}


def guest_list(conn, stream_id):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lp.user_id, u.username, u.avatar, u.first_name,
                      lp.role, lp.status, lp.is_muted, lp.is_pinned
               FROM live_participants lp
               JOIN users u ON u.id = lp.user_id
               WHERE lp.stream_id = %s
                 AND lp.role IN ('guest', 'cohost')
                 AND lp.status IN ('invited', 'requested', 'approved', 'joined')
               ORDER BY (lp.status = 'requested') DESC, lp.created_at ASC""",
            (stream_id,),
        )
        return _rows_to_dicts(cur)


def moderator_list(conn, stream_id):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lm.user_id, u.username, u.avatar, u.first_name
               FROM live_moderators lm
               JOIN users u ON u.id = lm.user_id
               WHERE lm.stream_id = %s AND lm.is_active = TRUE
               ORDER BY lm.created_at ASC""",
            (stream_id,),
        )
        return _rows_to_dicts(cur)


def banned_list(conn, stream_id):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lb.user_id, u.username, u.avatar, u.first_name,
                      lb.reason, lb.banned_until, lb.is_permanent, lb.is_active,
                      lb.created_at
               FROM live_bans lb
               JOIN users u ON u.id = lb.user_id
               WHERE lb.stream_id = %s AND lb.is_active = TRUE
               ORDER BY lb.created_at DESC""",
            (stream_id,),
        )
        return _rows_to_dicts(cur)


def promote_moderator(conn, host_id, stream_id, user_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != host_id:
        return {"ok": False, "error": "not_owner"}
    if user_id == host_id:
        return {"ok": False, "error": "self_promote"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_moderators (stream_id, user_id, granted_by, is_active)
               VALUES (%s, %s, %s, TRUE)
               ON CONFLICT (stream_id, user_id) DO UPDATE SET is_active = TRUE, updated_at = NOW()""",
            (stream_id, user_id, host_id),
        )
    _emit(f"user:{user_id}", "live:moderator_promoted", {"stream_id": stream_id})
    return {"ok": True, "stream_id": stream_id}


def remove_moderator(conn, host_id, stream_id, user_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != host_id:
        return {"ok": False, "error": "not_owner"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_moderators SET is_active = FALSE, updated_at = NOW() "
            "WHERE stream_id = %s AND user_id = %s",
            (stream_id, user_id),
        )
    return {"ok": True, "stream_id": stream_id}


def ban_user(conn, moderator_id, stream_id, user_id, reason="", duration_seconds=None):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if not _can_moderate(conn, moderator_id, stream_id):
        return {"ok": False, "error": "not_moderator"}
    if user_id == stream["user_id"]:
        return {"ok": False, "error": "cannot_ban_host"}
    banned_until = None
    if duration_seconds:
        banned_until = _utcnow() + timedelta(seconds=int(duration_seconds))
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_bans (stream_id, user_id, banned_by, reason,
                  banned_until, is_permanent)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (stream_id, user_id) DO UPDATE SET
                 reason = EXCLUDED.reason, banned_by = EXCLUDED.banned_by,
                 banned_until = EXCLUDED.banned_until,
                 is_permanent = EXCLUDED.is_permanent, is_active = TRUE, created_at = NOW()""",
            (stream_id, user_id, moderator_id, reason[:300],
             banned_until, not bool(duration_seconds)),
        )
        cur.execute(
            "UPDATE live_participants SET status = 'banned', left_at = NOW(), updated_at = NOW() "
            "WHERE stream_id = %s AND user_id = %s",
            (stream_id, user_id),
        )
    _emit(f"user:{user_id}", "live:banned", {"stream_id": stream_id})
    return {"ok": True, "stream_id": stream_id}


def unban_user(conn, moderator_id, stream_id, user_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if not _can_moderate(conn, moderator_id, stream_id):
        return {"ok": False, "error": "not_moderator"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_bans SET is_active = FALSE WHERE stream_id = %s AND user_id = %s",
            (stream_id, user_id),
        )
    return {"ok": True, "stream_id": stream_id}


def mute_chat(conn, moderator_id, stream_id, user_id, muted=True):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if not _can_moderate(conn, moderator_id, stream_id):
        return {"ok": False, "error": "not_moderator"}
    if user_id == stream["user_id"]:
        return {"ok": False, "error": "cannot_mute_host"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_participants (stream_id, user_id, role, status, joined_at, is_muted)
               VALUES (%s, %s, 'viewer', 'joined', NOW(), %s)
               ON CONFLICT (stream_id, user_id) DO UPDATE SET is_muted = EXCLUDED.is_muted, updated_at = NOW()""",
            (stream_id, user_id, muted),
        )
    return {"ok": True, "stream_id": stream_id}


# ---------------------------------------------------------------------------
# Live chat
# ---------------------------------------------------------------------------

def send_chat(conn, user_id, stream_id, message, parent_id=None):
    message = (message or "").strip()
    if not message:
        return {"ok": False, "error": "empty_message"}
    if len(message) > CHAT_MESSAGE_LIMIT:
        return {"ok": False, "error": "message_too_long"}
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if not stream["chat_enabled"] and stream["user_id"] != user_id:
        return {"ok": False, "error": "chat_disabled"}
    if _is_active_ban(conn, stream_id, user_id):
        return {"ok": False, "error": "banned"}
    participant = _participant(conn, stream_id, user_id)
    if participant and participant.get("is_muted"):
        return {"ok": False, "error": "muted"}
    if parent_id:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM live_chat WHERE id = %s AND stream_id = %s AND deleted_at IS NULL",
                (parent_id, stream_id),
            )
            if not cur.fetchone():
                return {"ok": False, "error": "parent_not_found"}

    is_mod = _can_moderate(conn, user_id, stream_id)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_chat (stream_id, user_id, message, parent_id, is_moderator)
               VALUES (%s, %s, %s, %s, %s) RETURNING id, created_at""",
            (stream_id, user_id, message, parent_id, is_mod),
        )
        chat_id, created_at = cur.fetchone()
        cur.execute(
            "UPDATE live_stream_statistics SET chat_messages = chat_messages + 1, updated_at = NOW() "
            "WHERE stream_id = %s",
            (stream_id,),
        )

    _emit(_stream_room(stream_id), "live:chat_message", {
        "id": chat_id, "stream_id": stream_id, "user_id": user_id,
        "username": _username(conn, user_id), "message": message,
        "parent_id": parent_id, "is_moderator": is_mod,
        "created_at": created_at.isoformat() if created_at else None,
    })
    return {"ok": True, "chat_id": chat_id}


def pin_message(conn, moderator_id, stream_id, chat_id, pinned=True):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if not _can_moderate(conn, moderator_id, stream_id):
        return {"ok": False, "error": "not_moderator"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_chat SET is_pinned = %s, updated_at = NOW() WHERE id = %s AND stream_id = %s",
            (pinned, chat_id, stream_id),
        )
    _emit(_stream_room(stream_id), "live:chat_pinned",
          {"stream_id": stream_id, "chat_id": chat_id, "pinned": pinned})
    return {"ok": True, "stream_id": stream_id}


def delete_message(conn, moderator_id, stream_id, chat_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if not _can_moderate(conn, moderator_id, stream_id):
        return {"ok": False, "error": "not_moderator"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_chat SET deleted_at = NOW(), updated_at = NOW() WHERE id = %s AND stream_id = %s",
            (chat_id, stream_id),
        )
    _emit(_stream_room(stream_id), "live:chat_deleted",
          {"stream_id": stream_id, "chat_id": chat_id})
    return {"ok": True, "stream_id": stream_id}


def react_chat(conn, user_id, stream_id, chat_id, reaction="❤️"):
    if len(reaction) > 32:
        reaction = "❤️"
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_chat_reactions (stream_id, chat_id, user_id, reaction)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (chat_id, user_id) DO UPDATE SET reaction = EXCLUDED.reaction, created_at = NOW()""",
            (stream_id, chat_id, user_id, reaction),
        )
    return {"ok": True, "stream_id": stream_id}


def get_chat_messages(conn, stream_id, limit=50, before=None):
    params = [stream_id, limit + 1]
    extra = ""
    if before:
        extra = " AND lc.id < %s"
        params = [stream_id, before, limit + 1]
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT lc.id, lc.stream_id, lc.user_id, lc.message, lc.parent_id,
                       lc.is_pinned, lc.is_moderator, lc.created_at,
                       u.username, u.avatar
                FROM live_chat lc
                JOIN users u ON u.id = lc.user_id
                WHERE lc.stream_id = %s AND lc.deleted_at IS NULL {extra}
                ORDER BY lc.id DESC
                LIMIT %s""",
            params,
        )
        messages = _rows_to_dicts(cur)
        messages.reverse()
        has_more = len(messages) > limit
        return messages[-limit:], has_more


def get_pinned_messages(conn, stream_id, limit=5):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lc.id, lc.stream_id, lc.user_id, lc.message, lc.parent_id,
                      lc.is_pinned, lc.is_moderator, lc.created_at,
                      u.username, u.avatar
               FROM live_chat lc
               JOIN users u ON u.id = lc.user_id
               WHERE lc.stream_id = %s AND lc.is_pinned = TRUE AND lc.deleted_at IS NULL
               ORDER BY lc.id DESC LIMIT %s""",
            (stream_id, limit),
        )
        return _rows_to_dicts(cur)


# ---------------------------------------------------------------------------
# Gifts & leaderboard
# ---------------------------------------------------------------------------

LIVE_GIFTS = (
    ("tip", "Tip", "🪙", 1), ("clap", "Applause", "👏", 2),
    ("bloom", "Bloom", "🌺", 3), ("beat", "Beat", "🎵", 5),
    ("spark", "Spark", "✨", 10), ("sun", "Sunshine", "☀️", 20),
)


def live_catalog():
    return [dict(id=k, name=n, icon=i, price=v) for k,n,i,v in LIVE_GIFTS]


def support_snapshot(conn, uid, sid):
    stream = get_stream(conn, sid, uid)
    if not stream or stream["is_banned"]:
        return None
    rows = conn.execute("""
        SELECT p.user_id,u.username,p.role FROM live_participants p
        JOIN users u ON u.id=p.user_id
        WHERE p.stream_id=%s AND p.status IN ('joined','approved') AND p.left_at IS NULL
          AND p.user_id<>%s AND NOT EXISTS (
          SELECT 1 FROM profile_blocked b WHERE
          (b.blocker_id=p.user_id AND b.blocked_id=%s) OR
          (b.blocker_id=%s AND b.blocked_id=p.user_id))
        ORDER BY (p.role='host') DESC, p.joined_at DESC LIMIT 80
    """,(sid,uid,uid,uid)).fetchall()
    earned, sent, count = conn.execute("""
        SELECT coalesce(sum(gift_price) FILTER(WHERE receiver_id=%s),0),
               coalesce(sum(gift_price) FILTER(WHERE sender_id=%s),0),count(*)
        FROM live_gifts WHERE stream_id=%s""",(uid,uid,sid)).fetchone()
    return dict(my_status=stream['my_status'],status=stream['status'],viewers=stream['viewer_count'],likes=stream['like_count'],
                received=earned,sent=sent,count=count,people=[dict(id=a,name=b,role=c) for a,b,c in rows])


def send_gift(conn, sender_id, stream_id, gift_id, message=None, request_id=None,
              recipient=None, amount=None):
    from services.wallet_service import transfer_between_users
    from services.wallet_vault import verified
    gift = next((g for g in live_catalog() if g['id']==gift_id),None)
    if not gift or not request_id:
        return dict(ok=False,error="Invalid gift or confirmation.")
    if gift_id == "tip":
        if type(amount) is not int or not 1 <= amount <= 100:
            return dict(ok=False,error="Choose 1 to 100 whole coins.")
        gift['price']=amount
    elif amount != gift['price'] or type(amount) is not int:
        return dict(ok=False,error="Gift price changed. Reopen the gift menu.")
    if type(recipient) is not int or not 0 < recipient <= 2147483647 or recipient==sender_id:
        return dict(ok=False,error="Choose another participant.")
    conn.execute("SELECT id FROM live_streams WHERE id=%s FOR UPDATE",(stream_id,))
    stream=_stream_row(conn,stream_id)
    if not stream or not _is_live(stream):
        return dict(ok=False,error="This broadcast has ended.")
    if _is_blocked_pair(conn,sender_id,recipient):
        return dict(ok=False,error="Member unavailable.")
    for uid in sorted((sender_id,recipient)):
        row=conn.execute("""SELECT status FROM live_participants WHERE stream_id=%s
            AND user_id=%s AND left_at IS NULL FOR UPDATE""",(stream_id,uid)).fetchone()
        if not row or row[0] not in ('joined','approved') or _is_active_ban(conn,stream_id,uid):
            return dict(ok=False,error="Both members must be in the live room.")
        if not verified(conn,uid):
            return dict(ok=False,error="Both members need eligible, verified wallets.")
    if conn.execute("""SELECT count(*) FROM live_gifts WHERE sender_id=%s
        AND created_at>now()-interval '1 minute'""",(sender_id,)).fetchone()[0]>=GIFT_RATE_LIMIT:
        if not conn.execute("SELECT 1 FROM wallet_movements WHERE sender=%s AND request_id=%s",(sender_id,request_id)).fetchone():
            return dict(ok=False,error="Please wait a minute before sending more gifts.")
    try:
        with conn.transaction():
            result=transfer_between_users(conn,sender_id,recipient,gift["price"],
                    f"Live #{stream_id} · {gift['name']}",request_id=request_id,category="live")
    except ValueError as exc:
        return dict(ok=False,error="Not enough coins." if "Insufficient" in str(exc) else "Transfer declined. Check your wallet.")
    if result["replayed"]:
        return dict(ok=True,replayed=True,reference=result["reference"])
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_gifts (stream_id, sender_id, receiver_id, gift_id,
                  gift_name, gift_icon, gift_price, message)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (stream_id, sender_id, recipient, gift["id"], gift["name"],
             gift["icon"], gift["price"], ""),
        )
        gift_row_id = cur.fetchone()[0]
        cur.execute(
            """UPDATE live_streams SET earnings_coins = earnings_coins + %s,
               gift_count = gift_count + 1, updated_at = NOW() WHERE id = %s""",
            (gift["price"] if recipient == stream["user_id"] else 0, stream_id),
        )
        cur.execute(
            """UPDATE live_stream_statistics SET gifts_received = gifts_received + 1,
               earnings_coins = earnings_coins + %s, updated_at = NOW() WHERE stream_id = %s""",
            (gift["price"] if recipient == stream["user_id"] else 0, stream_id),
        )

    _notify(conn, recipient, "live_gift_received",
            f"received {gift['icon']} {gift['name']}",
            message=f"{gift['price']} Live Points credited", actor_id=sender_id,
            link_url=f"/live/{stream_id}", stream_id=stream_id)
    return dict(ok=True, gift_id=gift_row_id, gift=gift, reference=result["reference"])


def leaderboard(conn, stream_id, limit=10):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lg.sender_id, u.username, u.avatar,
                      COUNT(*) AS gift_count, SUM(lg.gift_price) AS total_coins
               FROM live_gifts lg
               JOIN users u ON u.id = lg.sender_id
               WHERE lg.stream_id = %s
               GROUP BY lg.sender_id, u.username, u.avatar
               ORDER BY total_coins DESC
               LIMIT %s""",
            (stream_id, limit),
        )
        return _rows_to_dicts(cur)


def global_leaderboard(conn, period_days=7, limit=20):
    since = _utcnow() - timedelta(days=period_days)
    with conn.cursor() as cur:
        cur.execute(
            """SELECT lg.receiver_id AS creator_id, u.username, u.avatar,
                      COUNT(*) AS gift_count, SUM(lg.gift_price) AS total_coins
               FROM live_gifts lg
               JOIN users u ON u.id = lg.receiver_id
               WHERE lg.created_at >= %s
               GROUP BY lg.receiver_id, u.username, u.avatar
               ORDER BY total_coins DESC
               LIMIT %s""",
            (since, limit),
        )
        return _rows_to_dicts(cur)


# ---------------------------------------------------------------------------
# Recording & replay
# ---------------------------------------------------------------------------

def record_stream(conn, user_id, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != user_id:
        return {"ok": False, "error": "not_owner"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_recordings (stream_id, user_id, status, started_at)
               VALUES (%s, %s, 'recording', NOW()) RETURNING id""",
            (stream_id, user_id),
        )
        rec_id = cur.fetchone()[0]
    return {"ok": True, "recording_id": rec_id}


def stop_recording(conn, user_id, stream_id, recording_id=None, storage_path="", recording_url=""):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != user_id:
        return {"ok": False, "error": "not_owner"}
    with conn.cursor() as cur:
        if recording_id:
            cur.execute(
                "SELECT started_at FROM live_recordings WHERE id = %s AND stream_id = %s",
                (recording_id, stream_id),
            )
            row = cur.fetchone()
            duration_ms = int((_utcnow() - row[0]).total_seconds() * 1000) if row and row[0] else 0
            cur.execute(
                """UPDATE live_recordings SET status = 'completed', stopped_at = NOW(),
                   duration_ms = %s, storage_path = COALESCE(NULLIF(%s, ''), storage_path),
                   recording_url = COALESCE(NULLIF(%s, ''), recording_url) WHERE id = %s""",
                (duration_ms, storage_path, recording_url, recording_id),
            )
        else:
            cur.execute(
                """UPDATE live_recordings SET status = 'completed', stopped_at = NOW(),
                   storage_path = COALESCE(NULLIF(%s, ''), storage_path),
                   recording_url = COALESCE(NULLIF(%s, ''), recording_url)
                   WHERE stream_id = %s AND status = 'recording'""",
                (storage_path, recording_url, stream_id),
            )
    return {"ok": True, "stream_id": stream_id}


def save_replay(conn, user_id, stream_id, replay_url, recording_id=None):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["user_id"] != user_id:
        return {"ok": False, "error": "not_owner"}
    if not replay_url:
        return {"ok": False, "error": "url_required"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_streams SET replay_url = %s, replay_available = TRUE, updated_at = NOW() "
            "WHERE id = %s",
            (replay_url, stream_id),
        )
        if recording_id:
            cur.execute(
                "UPDATE live_recordings SET recording_url = %s, status = 'completed', "
                "stopped_at = COALESCE(stopped_at, NOW()) WHERE id = %s AND stream_id = %s",
                (replay_url, recording_id, stream_id),
            )
    return {"ok": True, "stream_id": stream_id}


# ---------------------------------------------------------------------------
# Statistics & discovery
# ---------------------------------------------------------------------------

def stream_statistics(conn, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM live_stream_statistics WHERE stream_id = %s", (stream_id,))
        row = cur.fetchone()
        stats = {}
        if row:
            cols = [d[0] for d in cur.description]
            stats = dict(zip(cols, row))
        cur.execute(
            "SELECT COUNT(*) FROM live_chat WHERE stream_id = %s AND deleted_at IS NULL",
            (stream_id,),
        )
        stats["chat_message_count"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM live_gifts WHERE stream_id = %s", (stream_id,))
        stats["gift_count"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM live_participants WHERE stream_id = %s AND role = 'guest'",
            (stream_id,),
        )
        stats["guest_count"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM live_participants WHERE stream_id = %s AND status = 'joined'",
            (stream_id,),
        )
        stats["current_viewers"] = cur.fetchone()[0]
    return stats


def _stream_summary(conn, stream_id):
    """Rich stream row for discovery/listing: joins host info + guest count."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT s.*, u.username, u.avatar, u.first_name, u.is_online,
                      (SELECT COUNT(*) FROM live_participants lp
                       WHERE lp.stream_id = s.id AND lp.status = 'joined') AS member_count
               FROM live_streams s
               JOIN users u ON u.id = s.user_id
               WHERE s.id = %s AND s.deleted_at IS NULL""",
            (stream_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def get_stream(conn, stream_id, user_id=None):
    stream = _stream_summary(conn, stream_id)
    if not stream:
        return None
    if user_id is not None:
        if _is_blocked_pair(conn, stream["user_id"], user_id) and stream["user_id"] != user_id:
            return None
        stream["is_host"] = stream["user_id"] == user_id
        if not stream["is_host"] and not _pink_guest_allowed(conn, stream_id, user_id):
            stream["allow_requests"] = False
        stream["can_moderate"] = _can_moderate(conn, user_id, stream_id)
        stream["is_banned"] = _is_active_ban(conn, stream_id, user_id)
        part = _participant(conn, stream_id, user_id)
        stream["my_role"] = (part or {}).get("role") or "none"
        stream["my_status"] = (part or {}).get("status") or "none"
        stream["is_muted"] = bool(part and part.get("is_muted"))
    return stream


def active_streams(conn, feed="featured", user_id=None, limit=30, offset=0):
    feeds = {
        "featured": "ORDER BY s.peak_viewers DESC, s.viewer_count DESC",
        "trending": "ORDER BY (s.gift_count * 3 + s.viewer_count) DESC, s.created_at DESC",
        "recommended": "ORDER BY s.viewer_count DESC",
        "friends": "ORDER BY s.created_at DESC",
        "nearby": "ORDER BY distance_km ASC NULLS LAST, s.viewer_count DESC",
        "latest": "ORDER BY s.created_at DESC",
    }
    if feed == "nearby" and not user_id:
        feed = "featured"
    order = feeds.get(feed, feeds["featured"])
    extra_join = ""
    where = "s.status = 'live'"
    params = [limit, offset]

    if feed == "friends" and user_id:
        extra_join = (
            "JOIN friends f ON (f.user_one = %s AND f.user_two = s.user_id) "
            "OR (f.user_two = %s AND f.user_one = s.user_id)"
        )
        params = [user_id, user_id, limit, offset]
        where = "s.status = 'live'"
    elif feed == "nearby" and user_id:
        where = (
            "s.status = 'live' AND s.user_id != %s AND EXISTS ("
            "  SELECT 1 FROM user_locations loc "
            "  WHERE loc.user_id = s.user_id AND loc.is_active = TRUE"
            ") AND EXISTS ("
            "  SELECT 1 FROM user_locations ml "
            "  WHERE ml.user_id = %s AND ml.is_active = TRUE"
            ")"
        )
        order = "ORDER BY distance_km ASC NULLS LAST, s.viewer_count DESC"

    distance_select = ""
    if feed == "nearby" and user_id:
        distance_select = (
            ", (SELECT 6371 * acos(LEAST(1, GREATEST(-1, "
            "  cos(radians(ml.latitude)) * cos(radians(loc.latitude)) * "
            "  cos(radians(loc.longitude) - radians(ml.longitude)) + "
            "  sin(radians(ml.latitude)) * sin(radians(loc.longitude))))) "
            "  FROM user_locations ml CROSS JOIN user_locations loc "
            "  WHERE ml.user_id = %s AND loc.user_id = s.user_id) AS distance_km"
        )
        params = [user_id, user_id, user_id, limit, offset]

    sql = f"""
        SELECT s.*, u.username, u.avatar, u.first_name, u.is_online,
               (SELECT COUNT(*) FROM live_participants lp
                WHERE lp.stream_id = s.id AND lp.status = 'joined') AS member_count
               {distance_select}
        FROM live_streams s
        JOIN users u ON u.id = s.user_id
        {extra_join}
        WHERE {where} AND s.deleted_at IS NULL
        {order}
        LIMIT %s OFFSET %s
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return _rows_to_dicts(cur)


def get_stream_token(conn, user_id, stream_id):
    """Issue a LiveKit token for a verified participant of a live stream."""
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if _is_active_ban(conn, stream_id, user_id):
        return {"ok": False, "error": "banned"}
    if _is_blocked_pair(conn, stream["user_id"], user_id) and stream["user_id"] != user_id:
        return {"ok": False, "error": "blocked"}
    from services.livekit_service import create_access_token, is_configured, get_ws_url
    if not is_configured():
        return {"ok": False, "error": "livekit_not_configured"}
    with conn.cursor() as cur:
        cur.execute("SELECT username, first_name FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        identity = row[0] if row else f"user_{user_id}"
        display_name = row[1] or identity if row else identity
    is_host = stream["user_id"] == user_id
    part = _participant(conn, stream_id, user_id)
    role = (part or {}).get("role") or "viewer"
    status = (part or {}).get("status") or "none"
    can_publish = is_host or (
        role in ("cohost", "guest") and status in ("joined", "approved"))
    if can_publish and not is_host and not _pink_guest_allowed(conn, stream_id, user_id):
        can_publish = False
    token = create_access_token(
        identity=f"{identity}", name=display_name,
        room_name=stream["room_name"],
        room_admin=is_host,
        can_publish=can_publish,
    )
    if not token:
        return {"ok": False, "error": "token_generation_failed"}
    return {"ok": True, "token": token, "room": stream["room_name"],
            "ws_url": get_ws_url(), "stream_id": stream_id,
            "can_publish": can_publish, "role": role, "status": status}


def like_stream(conn, user_id, stream_id):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if stream["status"] != "live":
        return {"ok": False, "error": "not_live"}
    if _is_active_ban(conn, stream_id, user_id):
        return {"ok": False, "error": "banned"}
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE live_streams SET like_count = like_count + 1, updated_at = NOW() "
            "WHERE id = %s",
            (stream_id,),
        )
    _emit(_stream_room(stream_id), "live:like",
          {"stream_id": stream_id, "user_id": user_id})
    return {"ok": True, "stream_id": stream_id}


def creator_streams(conn, user_id, viewer_id=None, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT s.*, u.username, u.avatar, u.first_name,
                      (SELECT COUNT(*) FROM live_participants lp
                       WHERE lp.stream_id = s.id AND lp.status = 'joined') AS member_count
               FROM live_streams s
               JOIN users u ON u.id = s.user_id
               WHERE s.user_id = %s AND s.deleted_at IS NULL
               ORDER BY s.created_at DESC
               LIMIT %s OFFSET %s""",
            (user_id, limit, offset),
        )
        return _rows_to_dicts(cur)


def get_replays(conn, user_id, viewer_id=None, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT s.*, u.username, u.avatar, u.first_name
               FROM live_streams s
               JOIN users u ON u.id = s.user_id
               WHERE s.user_id = %s AND s.deleted_at IS NULL
                 AND s.replay_available = TRUE AND s.replay_url IS NOT NULL
               ORDER BY s.ended_at DESC
               LIMIT %s OFFSET %s""",
            (user_id, limit, offset),
        )
        return _rows_to_dicts(cur)


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

def report_stream(conn, reporter_id, stream_id, reported_user_id, reason, description=""):
    stream = _stream_row(conn, stream_id)
    if not stream:
        return {"ok": False, "error": "not_found"}
    if reason not in MODERATION_REASONS:
        return {"ok": False, "error": "invalid_reason"}
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO live_reports (stream_id, reporter_id, reported_user_id, reason, description)
               VALUES (%s, %s, %s, %s, %s) RETURNING id""",
            (stream_id, reporter_id, reported_user_id or stream["user_id"],
             reason, description[:1000]),
        )
        report_id = cur.fetchone()[0]
    return {"ok": True, "report_id": report_id}


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

def cleanup_expired_streams(conn):
    """End streams that exceeded the hard TTL or crashed without end_stream()."""
    expired_at = _utcnow() - timedelta(seconds=STREAM_TTL_SECONDS)
    cleaned = 0
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, user_id, room_name FROM live_streams
               WHERE status = 'live' AND started_at IS NOT NULL AND started_at < %s""",
            (expired_at,),
        )
        stale = cur.fetchall()
        for stream_id, user_id, room_name in stale:
            cur.execute(
                "UPDATE live_streams SET status = 'ended', is_live = FALSE, ended_at = NOW(), "
                "updated_at = NOW() WHERE id = %s",
                (stream_id,),
            )
            cur.execute(
                "UPDATE live_participants SET status = 'left', left_at = NOW(), updated_at = NOW() "
                "WHERE stream_id = %s AND status IN ('joined', 'approved')",
                (stream_id,),
            )
            _delete_orphan_live_room(conn, room_name)
            cleaned += 1
    try:
        from services.livekit_service import list_rooms, delete_room
        open_rooms = set(list_rooms())
        with conn.cursor() as cur:
            cur.execute(
                "SELECT room_name FROM live_streams WHERE status = 'live'")
            active_rooms = {r[0] for r in cur.fetchall()}
        for room in open_rooms:
            if room.startswith("live_") and room not in active_rooms and _delete_orphan_live_room(conn, room):
                cleaned += 1
    except Exception as e:
        logger.debug("LiveKit orphan live room cleanup failed: %s", e)
    return cleaned


def _cleanup_livekit_room(room_name):
    try:
        from services.livekit_service import delete_room
        if room_name:
            delete_room(room_name)
    except Exception as e:
        logger.debug("LiveKit room cleanup failed: %s", e)


def _delete_orphan_live_room(conn, room_name):
    """Recheck stream ownership immediately before external room deletion."""
    if not room_name:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM live_streams WHERE room_name = %s "
            "AND status = 'live' AND deleted_at IS NULL LIMIT 1",
            (room_name,),
        )
        if cur.fetchone():
            return False
    try:
        from services.livekit_service import delete_room
        delete_room(room_name)
        return True
    except Exception as e:
        logger.debug("LiveKit stream-room cleanup failed: %s", e)
        return False
