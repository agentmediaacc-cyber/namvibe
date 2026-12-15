import logging
from datetime import datetime, timezone
from services.discovery_policy import public_account_sql, account_status_sql

logger = logging.getLogger(__name__)


def _notify(conn, receiver_id, ntype, title, actor_id=None, link_url=None):
    try:
        from services.notification_service import create_notification
        with conn.transaction():
            create_notification(conn, receiver_id, ntype, title,
                                actor_id=actor_id, link_url=link_url)
    except Exception as e:
        logger.debug("Friend notification failed: %s", e)


def _is_blocked(conn, user_a, user_b):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_blocked "
            "WHERE (blocker_id = %s AND blocked_id = %s) OR (blocker_id = %s AND blocked_id = %s)",
            (user_a, user_b, user_b, user_a)
        )
        return cur.fetchone() is not None


def _get_username(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT username FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return row[0] if row else "someone"


def _are_friends_row(conn, user_a, user_b):
    if user_a == user_b:
        return None
    a, b = (user_a, user_b) if user_a < user_b else (user_b, user_a)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM friends WHERE user_one = %s AND user_two = %s", (a, b))
        return cur.fetchone() is not None


def are_friends(conn, user_a, user_b):
    result = _are_friends_row(conn, user_a, user_b)
    return bool(result)


def send_request(conn, sender_id, receiver_id, message=None):
    if sender_id == receiver_id:
        return {"ok": False, "error": "self"}
    if len(conn.execute("SELECT id FROM users WHERE id IN (%s,%s) ORDER BY id FOR UPDATE", (sender_id, receiver_id)).fetchall()) != 2:
        return {"ok": False, "error": "unavailable"}
    # Keep internal accounts out of public discovery. Two isolated demo
    # profiles can connect privately only after both have opted in by following.
    if not conn.execute(f"""
        SELECT 1 FROM users u JOIN users sender ON sender.id=%s
        WHERE u.id=%s AND {account_status_sql('sender')} AND (
            {public_account_sql('u')} OR (
                {account_status_sql('u')}
                AND sender.username ~ '^nvsocial_[a-z0-9_]+$'
                AND u.username ~ '^nvsocial_[a-z0-9_]+$'
                AND sender.email LIKE '%%@example.test' AND u.email LIKE '%%@example.test'
                AND EXISTS (SELECT FROM profile_follows WHERE follower_id=sender.id AND following_id=u.id)
                AND EXISTS (SELECT FROM profile_follows WHERE follower_id=u.id AND following_id=sender.id)
            ))""", (sender_id, receiver_id)).fetchone():
        return {"ok": False, "error": "unavailable"}
    if _is_blocked(conn, sender_id, receiver_id):
        return {"ok": False, "error": "blocked"}
    if _are_friends_row(conn, sender_id, receiver_id):
        return {"ok": False, "error": "already_friends"}

    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, status FROM friend_requests "
            "WHERE sender_id = %s AND receiver_id = %s AND status = 'pending'",
            (sender_id, receiver_id)
        )
        existing = cur.fetchone()
        if existing:
            return {"ok": False, "error": "request_pending"}

        cur.execute(
            "SELECT id, status FROM friend_requests "
            "WHERE sender_id = %s AND receiver_id = %s AND status = 'pending'",
            (receiver_id, sender_id)
        )
        reverse = cur.fetchone()
        if reverse:
            _create_friendship(conn, sender_id, receiver_id, cur)
            cur.execute(
                "UPDATE friend_requests SET status = 'accepted', responded_at = NOW() WHERE id = %s",
                (reverse[0],)
            )
            uname = _get_username(conn, sender_id)
            _notify(conn, receiver_id, "friend_accept",
                    f"{uname} accepted your friend request",
                    actor_id=sender_id,
                    link_url=f"/profile/@{uname}")
            return {"ok": True, "status": "accepted", "mutual": True}

        cur.execute(
            "SELECT id, status FROM friend_requests "
            "WHERE sender_id = %s AND receiver_id = %s AND status IN ('rejected', 'cancelled')",
            (sender_id, receiver_id)
        )
        prev_rejected = cur.fetchone()
        if prev_rejected:
            cur.execute(
                "UPDATE friend_requests SET status = 'pending', responded_at = NULL, created_at = NOW() WHERE id = %s",
                (prev_rejected[0],)
            )
            req_id = prev_rejected[0]
        else:
            cur.execute(
                "INSERT INTO friend_requests (sender_id, receiver_id, message) VALUES (%s, %s, %s) RETURNING id",
                (sender_id, receiver_id, message)
            )
            req_id = cur.fetchone()[0]

    uname_sender = _get_username(conn, sender_id)
    _notify(conn, receiver_id, "friend_request",
            f"{uname_sender} sent you a friend request",
            actor_id=sender_id,
            link_url="/profile/connections?tab=requests")
    return {"ok": True, "status": "pending", "request_id": req_id}


def _create_friendship(conn, user_a, user_b, cursor=None):
    a, b = (user_a, user_b) if user_a < user_b else (user_b, user_a)
    if cursor:
        cursor.execute(
            "INSERT INTO friends (user_one, user_two) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (a, b)
        )
    else:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO friends (user_one, user_two) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (a, b)
            )


def accept_request(conn, user_id, request_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, sender_id, receiver_id, status FROM friend_requests WHERE id = %s FOR UPDATE",
            (request_id,)
        )
        req = cur.fetchone()
        if not req:
            return {"ok": False, "error": "not_found"}
        req_id, sender_id, receiver_id, status = req
        if receiver_id != user_id:
            return {"ok": False, "error": "not_yours"}
        if status != "pending":
            return {"ok": False, "error": "not_pending"}

        if _are_friends_row(conn, sender_id, user_id):
            cur.execute("UPDATE friend_requests SET status = 'accepted', responded_at = NOW() WHERE id = %s", (request_id,))
            return {"ok": True, "status": "accepted", "already_friends": True}

        _create_friendship(conn, sender_id, user_id, cur)
        cur.execute(
            "UPDATE friend_requests SET status = 'accepted', responded_at = NOW() WHERE id = %s",
            (request_id,)
        )

    uname = _get_username(conn, user_id)
    _notify(conn, sender_id, "friend_accept",
            f"{uname} accepted your friend request",
            actor_id=user_id,
            link_url=f"/profile/@{uname}")
    return {"ok": True, "status": "accepted"}


def reject_request(conn, user_id, request_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, sender_id, receiver_id, status FROM friend_requests WHERE id = %s FOR UPDATE",
            (request_id,)
        )
        req = cur.fetchone()
        if not req:
            return {"ok": False, "error": "not_found"}
        req_id, sender_id, receiver_id, status = req
        if receiver_id != user_id:
            return {"ok": False, "error": "not_yours"}
        if status != "pending":
            return {"ok": False, "error": "not_pending"}
        cur.execute(
            "UPDATE friend_requests SET status = 'rejected', responded_at = NOW() WHERE id = %s",
            (request_id,)
        )

    uname = _get_username(conn, user_id)
    _notify(conn, sender_id, "friend_reject",
            f"{uname} declined your friend request",
            actor_id=user_id)
    return {"ok": True, "status": "rejected"}


def cancel_request(conn, user_id, request_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, sender_id, status FROM friend_requests WHERE id = %s FOR UPDATE",
            (request_id,)
        )
        req = cur.fetchone()
        if not req:
            return {"ok": False, "error": "not_found"}
        _, req_sender_id, status = req
        if req_sender_id != user_id:
            return {"ok": False, "error": "not_yours"}
        if status != "pending":
            return {"ok": False, "error": "not_pending"}
        cur.execute(
            "UPDATE friend_requests SET status = 'cancelled', responded_at = NOW() WHERE id = %s",
            (request_id,)
        )
    return {"ok": True, "status": "cancelled"}


def remove_friend(conn, user_id, friend_id):
    if user_id == friend_id:
        return {"ok": False, "error": "self"}
    if not _are_friends_row(conn, user_id, friend_id):
        return {"ok": False, "error": "not_friends"}
    a, b = (user_id, friend_id) if user_id < friend_id else (friend_id, user_id)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM friends WHERE user_one = %s AND user_two = %s RETURNING id", (a, b))
        if not cur.fetchone():
            return {"ok": False, "error": "not_friends"}
        cur.execute(
            "UPDATE friend_requests SET status = 'cancelled', responded_at = NOW() "
            "WHERE ((sender_id = %s AND receiver_id = %s) OR (sender_id = %s AND receiver_id = %s)) "
            "AND status = 'accepted'",
            (user_id, friend_id, friend_id, user_id)
        )
    uname = _get_username(conn, user_id)
    _notify(conn, friend_id, "friend_removed",
            f"{uname} removed you as a friend",
            actor_id=user_id)
    return {"ok": True, "status": "removed"}


def get_friend_requests(conn, user_id, status="pending", limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT fr.id, fr.sender_id, fr.receiver_id, fr.status, fr.message,
                      fr.created_at, fr.responded_at,
                      u.username AS sender_username, u.first_name AS sender_first_name,
                      u.last_name AS sender_last_name, u.avatar AS sender_avatar
               FROM friend_requests fr
               JOIN users u ON u.id = fr.sender_id
               WHERE fr.receiver_id = %s AND fr.status = %s
               ORDER BY fr.created_at DESC LIMIT %s OFFSET %s""",
            (user_id, status, limit, offset)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_sent_requests(conn, user_id, status="pending", limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT fr.id, fr.sender_id, fr.receiver_id, fr.status, fr.message,
                      fr.created_at, fr.responded_at,
                      u.username AS receiver_username, u.first_name AS receiver_first_name,
                      u.last_name AS receiver_last_name, u.avatar AS receiver_avatar
               FROM friend_requests fr
               JOIN users u ON u.id = fr.receiver_id
               WHERE fr.sender_id = %s AND fr.status = %s
               ORDER BY fr.created_at DESC LIMIT %s OFFSET %s""",
            (user_id, status, limit, offset)
        )
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def get_friends(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, f.created_at
               FROM friends f
               JOIN users u ON u.id = CASE WHEN f.user_one = %s THEN f.user_two ELSE f.user_one END
               WHERE f.user_one = %s OR f.user_two = %s
               ORDER BY f.created_at DESC LIMIT %s OFFSET %s""",
            (user_id, user_id, user_id, limit, offset)
        )
        return [
            {"id": r[0], "username": r[1], "first_name": r[2] or "",
             "last_name": r[3] or "", "avatar": r[4] or "", "friend_since": r[5]}
            for r in cur.fetchall()
        ]


def get_friend_count(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM friends WHERE user_one = %s OR user_two = %s",
            (user_id, user_id)
        )
        return cur.fetchone()[0]


def get_mutual_friends(conn, user_a, user_b, limit=50, offset=0):
    if user_a == user_b:
        return []
    with conn.cursor() as cur:
        cur.execute(
            """SELECT u.id, u.username, u.first_name, u.last_name, u.avatar
               FROM friends fa
               JOIN friends fb ON (fa.user_one = fb.user_one OR fa.user_one = fb.user_two
                                OR fa.user_two = fb.user_one OR fa.user_two = fb.user_two)
               JOIN users u ON u.id = CASE
                 WHEN fa.user_one != %s AND fa.user_one != %s THEN fa.user_one
                 ELSE fa.user_two
               END
               WHERE (fa.user_one = %s OR fa.user_two = %s)
                 AND (fb.user_one = %s OR fb.user_two = %s)
                 AND fa.id != fb.id
                 AND u.id != %s AND u.id != %s
                 AND CASE
                   WHEN fa.user_one != %s AND fa.user_one != %s THEN fa.user_one
                   ELSE fa.user_two
                 END = CASE
                   WHEN fb.user_one != %s AND fb.user_one != %s THEN fb.user_one
                   ELSE fb.user_two
                 END
               GROUP BY u.id, u.username, u.first_name, u.last_name, u.avatar
               ORDER BY u.username LIMIT %s OFFSET %s""",
            (user_a, user_b,
             user_a, user_a, user_b, user_b,
             user_a, user_b,
             user_a, user_b,
             user_a, user_b,
             limit, offset)
        )
        return [
            {"id": r[0], "username": r[1], "first_name": r[2] or "",
             "last_name": r[3] or "", "avatar": r[4] or ""}
            for r in cur.fetchall()
        ]


def get_mutual_friend_count(conn, user_a, user_b):
    if user_a == user_b:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT COUNT(DISTINCT u.id)
                   FROM friends fa
                   JOIN friends fb ON (fa.user_one = fb.user_one OR fa.user_one = fb.user_two
                                    OR fa.user_two = fb.user_one OR fa.user_two = fb.user_two)
                   JOIN users u ON u.id = CASE
                     WHEN fa.user_one NOT IN (%s, %s) THEN fa.user_one
                     ELSE fa.user_two
                   END
                   WHERE (fa.user_one = %s OR fa.user_two = %s)
                     AND (fb.user_one = %s OR fb.user_two = %s)
                     AND fa.id != fb.id
                     AND u.id NOT IN (%s, %s)""",
                (user_a, user_b, user_a, user_a, user_b, user_b, user_a, user_b)
            )
            row = cur.fetchone()
            return row[0] if row else 0
    except Exception as e:
        logger.debug("mutual friend count error: %s", e)
        return 0


def get_friend_status(conn, viewer_id, target_id):
    if viewer_id == target_id:
        return "self"
    if _are_friends_row(conn, viewer_id, target_id):
        return "friends"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM friend_requests "
            "WHERE sender_id = %s AND receiver_id = %s AND status = 'pending'",
            (viewer_id, target_id)
        )
        if cur.fetchone():
            return "request_sent"
        cur.execute(
            "SELECT status FROM friend_requests "
            "WHERE sender_id = %s AND receiver_id = %s AND status = 'pending'",
            (target_id, viewer_id)
        )
        if cur.fetchone():
            return "request_received"
    return "none"


def get_friend_request_id(conn, sender_id, receiver_id, status="pending"):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM friend_requests WHERE sender_id = %s AND receiver_id = %s AND status = %s",
            (sender_id, receiver_id, status)
        )
        row = cur.fetchone()
        return row[0] if row else None


def suggest_friends(conn, user_id, limit=10):
    limit=max(1,min(int(limit),20))
    with conn.cursor() as cur:
        cur.execute(f"""
            WITH mine AS (
              SELECT CASE WHEN user_one=%(uid)s THEN user_two ELSE user_one END AS id
              FROM friends WHERE user_one=%(uid)s OR user_two=%(uid)s
            ), mutual AS (
              SELECT CASE WHEN f.user_one=m.id THEN f.user_two ELSE f.user_one END AS id,
                     COUNT(DISTINCT m.id) AS n
              FROM mine m JOIN friends f ON f.user_one=m.id OR f.user_two=m.id
              WHERE NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE
                (b.blocker_id=%(uid)s AND b.blocked_id=m.id) OR
                (b.blocked_id=%(uid)s AND b.blocker_id=m.id))
              GROUP BY 1
            )
            SELECT u.id,u.username,u.first_name,u.last_name,u.avatar,COALESCE(m.n,0)
            FROM users u LEFT JOIN mutual m ON m.id=u.id
            LEFT JOIN profile_core pc ON pc.user_id=u.id
            WHERE u.id<>%(uid)s AND {public_account_sql('u')}
              AND pc.profile_status='active' AND EXISTS (SELECT 1 FROM profile_privacy_v2 pv WHERE pv.user_id=u.id AND pv.profile_visibility='public')
              AND NOT EXISTS (SELECT 1 FROM mine WHERE id=u.id)
              AND NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE
                (b.blocker_id=%(uid)s AND b.blocked_id=u.id) OR
                (b.blocked_id=%(uid)s AND b.blocker_id=u.id))
              AND NOT EXISTS (SELECT 1 FROM friend_requests r WHERE r.status='pending' AND
                ((r.sender_id=%(uid)s AND r.receiver_id=u.id) OR
                 (r.receiver_id=%(uid)s AND r.sender_id=u.id)))
            ORDER BY COALESCE(m.n,0) DESC,u.id DESC LIMIT %(limit)s
        """,{"uid":user_id,"limit":limit})
        return [dict(id=r[0],username=r[1],first_name=r[2] or "",last_name=r[3] or "",avatar=r[4] or "",mutual_friends=r[5]) for r in cur.fetchall()]
