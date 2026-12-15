"""Privacy-safe story rail and viewer operations.

Stories are intentionally read in one relationship-aware query. Expiry is
enforced by PostgreSQL using server time; the browser is never the authority.
"""

from __future__ import annotations

from datetime import datetime, timezone

from services.discovery_policy import public_account_sql, feed_avatar_sql, HOME_MEMBER_SQL

STORY_PRIVACIES = {"public", "followers", "friends", "close_friends", "private"}


def _privacy_predicate(viewer_id: int | None) -> tuple[str, tuple]:
    if not viewer_id:
        return "s.privacy = 'public'", ()
    return (
        "(s.privacy = 'public' OR s.user_id = %s "
        "OR (s.privacy = 'followers' AND EXISTS ("
        "  SELECT 1 FROM profile_follows pf WHERE pf.follower_id = %s AND pf.following_id = s.user_id"
        ")) OR (s.privacy = 'friends' AND EXISTS ("
        "  SELECT 1 FROM friends f WHERE (f.user_one = LEAST(%s, s.user_id) AND f.user_two = GREATEST(%s, s.user_id))"
        ")))",
        (viewer_id, viewer_id, viewer_id, viewer_id),
    )


def list_story_rail(conn, viewer_id: int | None, limit: int = 100, *, story_id=None, for_download=False) -> list[dict]:
    """Return every currently active story visible to ``viewer_id``.

    The query excludes internal, hidden, blocked, incomplete and inactive
    accounts. It deliberately keeps multiple active stories per user.
    """
    predicate, args = _privacy_predicate(viewer_id)
    # A public story still respects its author's profile and story audiences.
    modes = ["'public'"]
    if viewer_id:
        modes.extend(["'members'",
            "CASE WHEN EXISTS (SELECT 1 FROM friends f WHERE f.user_one=LEAST(%s,u.id) AND f.user_two=GREATEST(%s,u.id)) THEN 'friends' END",
            "CASE WHEN EXISTS (SELECT 1 FROM matches m WHERE (m.user_id_1=%s AND m.user_id_2=u.id) OR (m.user_id_2=%s AND m.user_id_1=u.id)) THEN 'matches' END"])
    audience = " AND ".join(
        f"COALESCE((SELECT pv.{field} FROM profile_privacy_v2 pv WHERE pv.user_id=u.id),'public') IN ({','.join(modes)})"
        for field in ("profile_visibility", "stories_vis"))
    audience_args = [viewer_id] * 8 if viewer_id else []
    sql = f"""
        SELECT s.id, s.user_id, u.username, u.first_name, {feed_avatar_sql(guest=viewer_id is None)} AS avatar_url,
               u.verified, s.caption, s.media_id,
               CASE WHEN s.media_id IS NULL OR su.moderation_status = 'approved'
                    THEN COALESCE(su.file_url, s.media_url) ELSE '' END AS media_url,
               s.media_type, s.story_type,
               s.privacy, s.background, s.created_at, COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') AS expires_at,
               ceil(extract(epoch FROM COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours')) * 1000)::bigint AS expiry_ms,
               CASE WHEN s.user_id = %s THEN (SELECT count(*) FROM story_views v WHERE v.story_id=s.id AND v.viewer_id<>s.user_id) END AS views,
               CASE WHEN s.user_id = %s THEN (SELECT count(*) FROM story_shares sh WHERE sh.story_id=s.id AND sh.user_id<>s.user_id) END AS shares,
               su.storage_bucket, su.storage_path, su.file_url AS upload_file_url,
               su.moderation_status,
               (s.user_id = %s) AS is_own,
               EXISTS (SELECT 1 FROM story_views sv
                       WHERE sv.story_id = s.id AND sv.viewer_id = %s) AS viewer_seen
        FROM stories s
        JOIN users u ON u.id = s.user_id
        LEFT JOIN social_media_uploads su ON su.id = s.media_id
        WHERE COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') > NOW()
          AND u.username <> '' AND {HOME_MEMBER_SQL}
          AND (s.user_id = %s OR ({public_account_sql('u')}
          AND COALESCE((SELECT pp.discoverable FROM profile_privacy pp WHERE pp.user_id=u.id), TRUE)
          AND COALESCE((SELECT pc.profile_status FROM profile_core pc WHERE pc.user_id=u.id),'active')='active'
          AND {audience}))
          AND (s.media_id IS NULL OR su.moderation_status = 'approved')
          AND NOT EXISTS (
              SELECT 1 FROM profile_blocked pb
              WHERE %s::bigint IS NOT NULL AND ((pb.blocker_id = %s AND pb.blocked_id = u.id)
                 OR (pb.blocker_id = u.id AND pb.blocked_id = %s))
          )
          AND {predicate}
          {"AND s.id = %s" if story_id is not None else ""}
        ORDER BY (s.user_id = %s) DESC, s.created_at ASC, s.id ASC
        LIMIT %s
    """
    # The explicit values make viewer state clear and keep the query fully
    # parameterized; no user-controlled SQL is interpolated.
    params = (viewer_id, viewer_id, viewer_id, viewer_id, viewer_id, *audience_args, viewer_id, viewer_id, viewer_id, *args, *((story_id,) if story_id is not None else ()), viewer_id, limit)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        columns = [col.name for col in cur.description]
        stories = [dict(zip(columns, row)) for row in rows]
    # Non-public Supabase media is served by a short-lived signed URL. The
    # disposable local test route remains in the payload because it performs
    # the same ACL check again at fetch time.
    from services.media_service import local_storage_enabled, resolve_media_url
    from services.profile_storage_service import PROFILE_BUCKET
    for story in stories:
        if story.get("storage_bucket") == PROFILE_BUCKET and not local_storage_enabled():
            story["media_url"] = f"/api/stories/{story['id']}/media"
            if for_download:
                story["private_object"] = story["storage_path"]
        elif story.get("media_id") and story.get("privacy") != "public" and not local_storage_enabled():
            story["media_url"] = resolve_media_url(
                story.get("storage_bucket"), story.get("storage_path"),
                story.get("upload_file_url"), story.get("privacy"), "private")
        for key in ("storage_bucket", "storage_path", "upload_file_url", "moderation_status"):
            story.pop(key, None)
    return stories


def _valid_privacy(value: str | None) -> str:
    return value if value in STORY_PRIVACIES else "public"


def create_text_story(conn, user_id: int, caption: str, privacy: str = "public", background: str = "") -> dict:
    """Create a text story; media stories must use the existing media pipeline."""
    caption = (caption or "").strip()
    if not caption or len(caption) > 500:
        return {"ok": False, "error": "caption_required_or_too_long"}
    privacy = _valid_privacy(privacy)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO stories
               (user_id, username, avatar_url, caption, media_type, story_type,
                privacy, background, expires_at)
               SELECT id, username, COALESCE(avatar, ''), %s, 'text', 'text', %s, %s,
                      NOW() + INTERVAL '24 hours'
               FROM users
               WHERE id = %s AND account_status NOT IN
                 ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted')
               RETURNING id, created_at, expires_at""",
            (caption, privacy, (background or "")[:80], user_id),
        )
        row = cur.fetchone()
    if not row:
        return {"ok": False, "error": "account_not_eligible"}
    return {"ok": True, "story_id": row[0], "created_at": row[1], "expires_at": row[2]}


def create_media_story(conn, user_id: int, upload_id: str, caption: str = "",
                       privacy: str = "public", publish_request_key: str | None = None) -> dict:
    """Consume one validated media upload and create a 24-hour Story."""
    privacy = _valid_privacy(privacy)
    caption = (caption or "").strip()[:500]
    with conn.cursor() as cur:
        if publish_request_key:
            cur.execute("SELECT id, created_at, expires_at FROM stories WHERE user_id=%s AND publish_request_key=%s",
                        (user_id, publish_request_key))
            existing = cur.fetchone()
            if existing:
                return {"ok": True, "story_id": existing[0], "created_at": existing[1],
                        "expires_at": existing[2], "duplicate": True}
        cur.execute("""SELECT id, storage_path, file_url, media_type, mime_type, width, height,
                              moderation_status
                       FROM social_media_uploads
                       WHERE id=%s::uuid AND user_id=%s AND used_at IS NULL FOR UPDATE""",
                    (upload_id, user_id))
        upload = cur.fetchone()
        if not upload:
            return {"ok": False, "error": "invalid_media_upload"}
        media_id, storage_path, file_url, media_type, mime_type, width, height, moderation_status = upload
        if moderation_status != "approved":
            return {"ok": False, "error": "media_not_approved"}
        cur.execute("""INSERT INTO stories
          (user_id, username, avatar_url, caption, media_url, media_type, story_type,
           privacy, expires_at, media_id, publish_request_key)
          SELECT id, username, COALESCE(avatar,''), %s, %s, %s, 'normal', %s,
                 NOW() + INTERVAL '24 hours', %s, %s
          FROM users WHERE id=%s AND account_status NOT IN
            ('suspended','blocked','rejected','deactivated','inactive','deleted')
          RETURNING id, created_at, expires_at""",
                    (caption, file_url, media_type, privacy, media_id,
                     publish_request_key, user_id))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "account_not_eligible"}
        cur.execute("UPDATE social_media_uploads SET used_at=NOW() WHERE id=%s AND used_at IS NULL",
                    (media_id,))
    return {"ok": True, "story_id": row[0], "created_at": row[1],
            "expires_at": row[2], "duplicate": False}


def authorized_story_viewer_ids(conn, story_id: int) -> list[int]:
    """Return user rooms allowed to reconcile a newly persisted Story."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT u.id
            FROM stories s
            JOIN users owner ON owner.id = s.user_id
            JOIN users u ON u.username <> ''
            JOIN profile_core pc ON pc.user_id = u.id AND pc.profile_status = 'active'
            WHERE s.id=%s
              AND owner.account_status NOT IN ('suspended','blocked','rejected','deactivated','inactive','deleted')
              AND u.account_status NOT IN ('suspended','blocked','rejected','deactivated','inactive','deleted')
              AND (
                s.privacy='public' OR s.user_id=u.id
                OR (s.privacy='followers' AND EXISTS (
                  SELECT 1 FROM profile_follows pf
                  WHERE pf.follower_id=u.id AND pf.following_id=s.user_id))
                OR (s.privacy='friends' AND EXISTS (
                  SELECT 1 FROM friends f
                  WHERE f.user_one=LEAST(u.id,s.user_id) AND f.user_two=GREATEST(u.id,s.user_id)))
              )
              AND NOT EXISTS (
                SELECT 1 FROM profile_blocked pb
                WHERE (pb.blocker_id=u.id AND pb.blocked_id=s.user_id)
                   OR (pb.blocker_id=s.user_id AND pb.blocked_id=u.id)
              )
        """, (story_id,))
        return [row[0] for row in cur.fetchall()]


def mark_story_view(conn, story_id: int, viewer_id: int) -> dict:
    """Record one view per viewer/story, after rechecking active visibility."""
    predicate, args = _privacy_predicate(viewer_id)
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT s.id FROM stories s JOIN users u ON u.id = s.user_id
                WHERE s.id = %s
                  AND COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') > NOW()
                  AND (s.user_id = %s OR {public_account_sql('u')})
                  AND NOT EXISTS (SELECT 1 FROM profile_blocked pb WHERE (pb.blocker_id=%s AND pb.blocked_id=s.user_id) OR (pb.blocker_id=s.user_id AND pb.blocked_id=%s))
                  AND (s.media_id IS NULL OR EXISTS (SELECT 1 FROM social_media_uploads su WHERE su.id=s.media_id AND su.moderation_status='approved'))
                  AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted')
                  AND {predicate}""",
            (story_id, viewer_id, viewer_id, viewer_id, *args),
        )
        if not cur.fetchone():
            return {"ok": False, "error": "not_found"}
        cur.execute(
            "INSERT INTO story_views (story_id, viewer_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (story_id, viewer_id),
        )
        return {"ok": True, "new_view": cur.rowcount == 1}
