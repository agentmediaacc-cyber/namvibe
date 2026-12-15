"""Consent-aware following. Following never creates friendship or media access."""
import logging

logger = logging.getLogger("namvibe.follow")
FOLLOW_POLICIES = frozenset({"everyone", "approval", "nobody"})


def _lock_pair(conn, user_a, user_b):
    # A consistent lock order serializes requests, acceptance, and policy edits.
    return conn.execute(
        "SELECT id FROM users WHERE id IN (%s,%s) ORDER BY id FOR UPDATE",
        (user_a, user_b),
    ).fetchall()


def _eligible(conn, follower_id, following_id):
    if not follower_id or not following_id or follower_id == following_id:
        return False, "self"
    from services.authz_service import communication_access as member_access
    from services.profile_service import is_blocked, is_account_active
    from services.privacy_service import can_view_profile
    if (is_blocked(conn, follower_id, following_id)
            or is_blocked(conn, following_id, follower_id)):
        return False, "blocked"
    for user_id in (follower_id, following_id):
        if not member_access(conn, user_id)[0] or not is_account_active(conn, user_id):
            return False, "unavailable"
    if not can_view_profile(conn, following_id, follower_id):
        return False, "unavailable"
    return True, ""


def get_follow_policy(conn, user_id):
    row = conn.execute(
        "SELECT follow_policy FROM profile_privacy_v2 WHERE user_id=%s", (user_id,)
    ).fetchone()
    return row[0] if row else "everyone"


def set_follow_policy(conn, user_id, policy):
    if policy not in FOLLOW_POLICIES:
        raise ValueError("Choose a valid follower setting.")
    conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (user_id,))
    conn.execute(
        "INSERT INTO profile_privacy_v2 (user_id,follow_policy) VALUES (%s,%s) "
        "ON CONFLICT (user_id) DO UPDATE SET follow_policy=EXCLUDED.follow_policy,updated_at=NOW()",
        (user_id, policy),
    )
    if policy == "nobody":
        conn.execute("DELETE FROM profile_follow_requests WHERE following_id=%s", (user_id,))
    return policy


def get_follow_state(conn, follower_id, following_id):
    if not follower_id or follower_id == following_id:
        return "none"
    row = conn.execute(
        "SELECT EXISTS(SELECT 1 FROM profile_follows WHERE follower_id=%s AND following_id=%s),"
        "EXISTS(SELECT 1 FROM profile_follow_requests WHERE follower_id=%s AND following_id=%s)",
        (follower_id, following_id, follower_id, following_id),
    ).fetchone()
    return "following" if row[0] else ("requested" if row[1] else "none")


def _notify(conn, recipient_id, actor_id, title, link):
    # Notification failures must not leave the relationship transaction aborted.
    try:
        from services.notification_service import create_notification
        with conn.transaction():
            create_notification(conn, recipient_id, "follow", title,
                                actor_id=actor_id, link_url=link)
    except Exception:
        logger.warning("Unable to create a follow notification", exc_info=False)


def request_follow(conn, follower_id, following_id):
    if follower_id == following_id:
        return False, "self"
    if len(_lock_pair(conn, follower_id, following_id)) != 2:
        return False, "unavailable"
    allowed, reason = _eligible(conn, follower_id, following_id)
    if not allowed:
        return False, reason
    state = get_follow_state(conn, follower_id, following_id)
    if state == "following":
        return False, "already_following"
    policy = get_follow_policy(conn, following_id)
    if policy == "nobody":
        return False, "not_allowed"
    username = conn.execute("SELECT username FROM users WHERE id=%s", (follower_id,)).fetchone()[0]
    if policy == "approval":
        row = conn.execute(
            "INSERT INTO profile_follow_requests (follower_id,following_id) VALUES (%s,%s) "
            "ON CONFLICT (follower_id,following_id) DO NOTHING RETURNING id",
            (follower_id, following_id),
        ).fetchone()
        if row:
            _notify(conn, following_id, follower_id, f"{username} requested to follow you",
                    "/profile/connections?tab=followers")
        return True, "requested"
    conn.execute(
        "INSERT INTO profile_follows (follower_id,following_id) VALUES (%s,%s) "
        "ON CONFLICT (follower_id,following_id) DO NOTHING",
        (follower_id, following_id),
    )
    conn.execute(
        "DELETE FROM profile_follow_requests WHERE follower_id=%s AND following_id=%s",
        (follower_id, following_id),
    )
    _notify(conn, following_id, follower_id, f"{username} followed you", f"/profile/@{username}")
    return True, "followed"


def unfollow(conn, follower_id, following_id):
    if len(_lock_pair(conn, follower_id, following_id)) != 2:
        return False
    followed = conn.execute(
        "DELETE FROM profile_follows WHERE follower_id=%s AND following_id=%s RETURNING id",
        (follower_id, following_id),
    ).fetchone()
    requested = conn.execute(
        "DELETE FROM profile_follow_requests WHERE follower_id=%s AND following_id=%s RETURNING id",
        (follower_id, following_id),
    ).fetchone()
    return bool(followed or requested)


def resolve_follow_request(conn, owner_id, request_id, accept):
    row = conn.execute(
        "SELECT follower_id,following_id FROM profile_follow_requests WHERE id=%s AND following_id=%s",
        (request_id, owner_id),
    ).fetchone()
    if not row:
        return False, "not_found"
    follower_id, following_id = row
    _lock_pair(conn, follower_id, following_id)
    pending = conn.execute(
        "SELECT id FROM profile_follow_requests WHERE id=%s AND following_id=%s FOR UPDATE",
        (request_id, owner_id),
    ).fetchone()
    if not pending:
        return False, "not_found"
    if accept:
        allowed, reason = _eligible(conn, follower_id, following_id)
        if not allowed or get_follow_policy(conn, following_id) == "nobody":
            return False, reason or "not_allowed"
        conn.execute(
            "INSERT INTO profile_follows (follower_id,following_id) VALUES (%s,%s) "
            "ON CONFLICT (follower_id,following_id) DO NOTHING",
            (follower_id, following_id),
        )
    conn.execute("DELETE FROM profile_follow_requests WHERE id=%s AND following_id=%s",
                 (request_id, owner_id))
    if accept:
        username = conn.execute("SELECT username FROM users WHERE id=%s", (owner_id,)).fetchone()[0]
        _notify(conn, follower_id, owner_id, f"{username} accepted your follow request",
                f"/profile/@{username}")
    return True, "accepted" if accept else "declined"


def remove_follower(conn, owner_id, follower_id):
    if owner_id == follower_id:
        return False
    # Only the owner's incoming edge can be removed by this action.
    return unfollow(conn, follower_id, owner_id)


def get_follow_requests(conn, owner_id, incoming=True, limit=50, offset=0):
    from services.authz_service import basic_sql
    owner_column = "following_id" if incoming else "follower_id"
    member_column = "follower_id" if incoming else "following_id"
    rows = conn.execute(
        f"SELECT r.id,u.id,u.username,COALESCE(NULLIF(pc.display_name,''),u.username),r.created_at "
        f"FROM profile_follow_requests r JOIN users u ON u.id=r.{member_column} "
        "LEFT JOIN profile_core pc ON pc.user_id=u.id "
        "LEFT JOIN profile_moderation pm ON pm.user_id=u.id "
        f"WHERE r.{owner_column}=%s AND (u.account_status='verified' OR {basic_sql('u')} "
        "OR (u.account_status IN ('registered','active') AND NOT EXISTS ("
        "SELECT 1 FROM registration_account ra WHERE ra.user_id=u.id))) "
        "AND (pm.account_status IS NULL OR pm.account_status IN ('active','under_review')) "
        "AND NOT EXISTS(SELECT 1 FROM profile_blocked b WHERE "
        "(b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocker_id=u.id AND b.blocked_id=%s)) "
        "ORDER BY r.created_at DESC LIMIT %s OFFSET %s",
        (owner_id, owner_id, owner_id, min(max(limit, 1), 100), max(offset, 0)),
    ).fetchall()
    return [{"request_id": str(row[0]), "id": row[1], "username": row[2],
             "display_name": row[3], "created_at": row[4]} for row in rows]
