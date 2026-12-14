"""Reel (TikTok / Instagram Reels) service."""
import logging
import re
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_HASHTAG_RE = re.compile(r'#(\w+)')
_MENTION_RE = re.compile(r'@(\w+)')


def _notify(conn, receiver_id, ntype, title, actor_id=None, link_url=None):
    try:
        from services.notification_service import create_notification
        create_notification(conn, receiver_id, ntype, title,
                            actor_id=actor_id, link_url=link_url)
    except Exception as e:
        logger.debug("Reel notification failed: %s", e)


def _rows_to_dicts(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _media_delivery_url(reel, storage_path):
    """Resolve a canonical storage key without treating it as a URL."""
    if not storage_path:
        return ""
    try:
        from services.media_service import STORAGE_BUCKET, get_public_url, get_signed_url
        if reel.get("visibility") == "public":
            return get_public_url(STORAGE_BUCKET, storage_path) or storage_path
        return get_signed_url(STORAGE_BUCKET, storage_path) or ""
    except Exception:
        return storage_path if reel.get("visibility") == "public" else ""


def extract_hashtags(text):
    if not text:
        return []
    return list(set(_HASHTAG_RE.findall(text.lower())))


def extract_mentions(text):
    if not text:
        return []
    return list(set(_MENTION_RE.findall(text)))


def _render_caption(text):
    if not text:
        return ''
    html = _HASHTAG_RE.sub(r'<a href="/reels/hashtag/\1" class="reel__hashtag">#\1</a>', text)
    html = _MENTION_RE.sub(r'<a href="/profile/@\1" class="reel__mention">@\1</a>', html)
    return html.replace('\n', '<br>')


def _is_blocked(conn, user_a, user_b):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_blocked "
            "WHERE (blocker_id = %s AND blocked_id = %s) OR (blocker_id = %s AND blocked_id = %s)",
            (user_a, user_b, user_b, user_a)
        )
        return cur.fetchone() is not None


def _is_friend(conn, user_a, user_b):
    if user_a == user_b:
        return True
    a, b = (user_a, user_b) if user_a < user_b else (user_b, user_a)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM friends WHERE user_one = %s AND user_two = %s", (a, b))
        return cur.fetchone() is not None


def _is_following(conn, follower_id, followed_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_follows WHERE follower_id = %s AND following_id = %s",
            (follower_id, followed_id)
        )
        return cur.fetchone() is not None


def _can_view_reel(conn, viewer_id, owner_id, visibility):
    if viewer_id == owner_id:
        return True
    if visibility == 'public':
        return not _is_blocked(conn, owner_id, viewer_id)
    if visibility == 'followers':
        return _is_following(conn, viewer_id, owner_id) and not _is_blocked(conn, owner_id, viewer_id)
    if visibility == 'friends':
        return _is_friend(conn, viewer_id, owner_id) and not _is_blocked(conn, owner_id, viewer_id)
    if visibility == 'private':
        return False
    return False


def _can_read_reel(conn, reel_id, viewer_id):
    """Allow normal reads only for approved, active, privacy-eligible reels."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT user_id, visibility, moderation_status, is_archived,
                   is_draft, deleted_at
            FROM reels
            WHERE id = %s
            """,
            (reel_id,),
        )
        row = cur.fetchone()
    if not row:
        return False
    owner_id, visibility, moderation_status, is_archived, is_draft, deleted_at = row
    if moderation_status != "approved" or is_archived or is_draft or deleted_at is not None:
        return False
    return _can_view_reel(conn, viewer_id, owner_id, visibility)


def _can_manage_reel(conn, reel_id, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, moderation_status FROM reels WHERE id = %s",
            (reel_id,),
        )
        row = cur.fetchone()
    return bool(row and row[0] == user_id and row[1] == "approved")


def _create_hashtags(conn, reel_id, tags):
    for tag in tags:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO hashtags (tag, first_post_id) VALUES (%s, NULL) "
                "ON CONFLICT (tag) DO UPDATE SET usage_count = hashtags.usage_count + 1 "
                "RETURNING id",
                (tag,)
            )
            ht_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO reel_hashtags (reel_id, hashtag_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (reel_id, ht_id)
            )


def _create_mentions(conn, reel_id, mentioned_by, usernames, comment_id=None):
    for username in usernames:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(%s)", (username,))
            row = cur.fetchone()
            if row:
                uid = row[0]
                cur.execute(
                    "INSERT INTO reel_mentions (reel_id, user_id, mentioned_by, comment_id) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (reel_id, uid, mentioned_by, comment_id)
                )
                _notify(conn, uid, 'mention',
                        'You were mentioned in a reel',
                        actor_id=mentioned_by, link_url=f'/reels/{reel_id}')


def create_reel(conn, user_id, caption=None, visibility='public',
                allow_comments=True, allow_sharing=True,
                location_name=None, location_lat=None, location_lng=None,
                is_nsfw=False, media_items=None, music_id=None, duration_ms=0):
    if not caption and not media_items:
        return {"ok": False, "error": "empty_reel"}
    caption_html = _render_caption(caption)
    hashtags = extract_hashtags(caption)
    mentions = extract_mentions(caption)

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO reels (user_id, caption, caption_html, visibility,
                               allow_comments, allow_sharing,
                               location_name, location_lat, location_lng,
                               is_nsfw, music_id, duration_ms, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
            RETURNING id
        """, (user_id, caption, caption_html, visibility,
              allow_comments, allow_sharing,
              location_name, location_lat, location_lng,
              is_nsfw, music_id, duration_ms))
        reel_id = cur.fetchone()[0]

    if media_items:
        _add_media(conn, reel_id, user_id, media_items)
    if hashtags:
        _create_hashtags(conn, reel_id, hashtags)
    if mentions:
        _create_mentions(conn, reel_id, user_id, mentions)
    if music_id:
        with conn.cursor() as cur:
            cur.execute("UPDATE reel_music SET usage_count = usage_count + 1 WHERE id = %s", (music_id,))

    return {"ok": True, "reel_id": reel_id}


def _add_media(conn, reel_id, user_id, media_items):
    for i, item in enumerate(media_items):
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO reel_media (reel_id, user_id, media_type,
                                        storage_path, thumbnail_path,
                                        width, height, file_size, mime_type,
                                        duration_ms, sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (reel_id, user_id, item.get('media_type', 'video'),
                  item['storage_path'], item.get('thumbnail_path'),
                  item.get('width'), item.get('height'),
                  item.get('file_size'), item.get('mime_type'),
                  item.get('duration_ms', 0), i))


def edit_reel(conn, user_id, reel_id, caption=None, visibility=None,
              allow_comments=None, allow_sharing=None, is_nsfw=None):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}

        fields = []
        params = []
        if caption is not None:
            fields.append("caption = %s, caption_html = %s")
            params.extend([caption, _render_caption(caption)])
        if visibility is not None:
            fields.append("visibility = %s")
            params.append(visibility)
        if allow_comments is not None:
            fields.append("allow_comments = %s")
            params.append(allow_comments)
        if allow_sharing is not None:
            fields.append("allow_sharing = %s")
            params.append(allow_sharing)
        if is_nsfw is not None:
            fields.append("is_nsfw = %s")
            params.append(is_nsfw)

        if fields:
            fields.append("updated_at = NOW()")
            sql = "UPDATE reels SET " + ", ".join(fields) + " WHERE id = %s"
            params.append(reel_id)
            cur.execute(sql, params)

            if caption is not None:
                new_tags = extract_hashtags(caption)
                cur.execute("DELETE FROM reel_hashtags WHERE reel_id = %s", (reel_id,))
                _create_hashtags(conn, reel_id, new_tags)
                new_mentions = extract_mentions(caption)
                _create_mentions(conn, reel_id, user_id, new_mentions)

    return {"ok": True}


def delete_reel(conn, user_id, reel_id, hard=False):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        if hard:
            cur.execute("DELETE FROM reels WHERE id = %s", (reel_id,))
        else:
            cur.execute("UPDATE reels SET deleted_at = NOW() WHERE id = %s", (reel_id,))
    return {"ok": True}


def restore_reel(conn, user_id, reel_id):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NOT NULL",
            (reel_id,)
        )
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE reels SET deleted_at = NULL WHERE id = %s", (reel_id,))
    return {"ok": True}


def archive_reel(conn, user_id, reel_id):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE reels SET is_archived = TRUE, updated_at = NOW() WHERE id = %s", (reel_id,))
    return {"ok": True}


def unarchive_reel(conn, user_id, reel_id):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id FROM reels WHERE id = %s AND is_archived = TRUE AND deleted_at IS NULL",
            (reel_id,)
        )
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE reels SET is_archived = FALSE, updated_at = NOW() WHERE id = %s", (reel_id,))
    return {"ok": True}


def _enrich_reel(conn, reel, viewer_id=None):
    reel_id = reel['id']
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, media_type, storage_path, thumbnail_path,
                   width, height, duration_ms, sort_order
            FROM reel_media WHERE reel_id = %s ORDER BY sort_order
        """, (reel_id,))
        reel['media'] = _rows_to_dicts(cur)
        for media in reel['media']:
            media['media_url'] = _media_delivery_url(reel, media.get('storage_path'))

        cur.execute("SELECT reaction FROM reel_reactions WHERE reel_id = %s AND user_id = %s",
                    (reel_id, viewer_id))
        row = cur.fetchone()
        reel['viewer_reaction'] = row[0] if row else None

        cur.execute("SELECT 1 FROM reel_likes WHERE reel_id = %s AND user_id = %s", (reel_id, viewer_id))
        reel['viewer_liked'] = cur.fetchone() is not None

        cur.execute("SELECT 1 FROM saved_reels WHERE reel_id = %s AND user_id = %s", (reel_id, viewer_id))
        reel['viewer_saved'] = cur.fetchone() is not None

        cur.execute("""
            SELECT rm.title, rm.artist, rm.audio_path, rm.duration_ms
            FROM reel_music rm WHERE rm.id = %s
        """, (reel.get('music_id'),))
        row = cur.fetchone()
        if row:
            reel['music'] = {
                "title": row[0], "artist": row[1] or "",
                "audio_path": row[2], "duration_ms": row[3],
            }

    return reel


def get_reel(conn, reel_id, viewer_id=None):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT r.*, u.username, u.avatar, u.first_name
            FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE r.id = %s
        """, (reel_id,))
        rows = _rows_to_dicts(cur)
    if not rows:
        return None
    reel = rows[0]
    if not _can_read_reel(conn, reel_id, viewer_id):
        return None
    return _enrich_reel(conn, reel, viewer_id)


def _enrich_reels(conn, reels, viewer_id=None):
    if not reels:
        return reels
    reel_ids = [r["id"] for r in reels]
    reel_by_id = {r["id"]: r for r in reels}
    media_by_reel = {}
    with conn.cursor() as cur:
        cur.execute("""
            SELECT reel_id, id, media_type, storage_path, thumbnail_path,
                   width, height, duration_ms, sort_order
            FROM reel_media
            WHERE reel_id = ANY(%s)
            ORDER BY sort_order
        """, (reel_ids,))
        for row in cur.fetchall():
            media = {
                "id": row[1], "media_type": row[2], "storage_path": row[3],
                "thumbnail_path": row[4], "width": row[5], "height": row[6],
                "duration_ms": row[7], "sort_order": row[8],
            }
            media["media_url"] = _media_delivery_url(reel_by_id[row[0]], row[3])
            media_by_reel.setdefault(row[0], []).append(media)

        music_ids = [r["music_id"] for r in reels if r.get("music_id")]
        music_by_id = {}
        if music_ids:
            cur.execute("""
                SELECT id, title, artist, audio_path, duration_ms
                FROM reel_music WHERE id = ANY(%s::int[])
            """, (music_ids,))
            for rid, title, artist, audio_path, duration_ms in cur.fetchall():
                music_by_id[rid] = {
                    "title": title, "artist": artist or "",
                    "audio_path": audio_path, "duration_ms": duration_ms,
                }
    for reel in reels:
        reel["media"] = media_by_reel.get(reel["id"], [])
        if reel.get("music_id") in music_by_id:
            reel["music"] = music_by_id[reel["music_id"]]
    return reels


def _feed_query(conn, viewer_id, where_clause, params, limit=20, offset=0):
    sql = f"""
        SELECT r.*, u.username, u.avatar, u.first_name,
               (SELECT reaction FROM reel_reactions WHERE reel_id = r.id AND user_id = %s) AS viewer_reaction,
               (SELECT 1 FROM reel_likes WHERE reel_id = r.id AND user_id = %s) AS viewer_liked,
               (SELECT 1 FROM saved_reels WHERE reel_id = r.id AND user_id = %s) AS viewer_saved
        FROM reels r
        JOIN users u ON u.id = r.user_id
        WHERE r.deleted_at IS NULL AND r.is_draft = FALSE AND r.is_archived = FALSE
          AND r.moderation_status = 'approved'
          AND {where_clause}
        ORDER BY r.created_at DESC
        LIMIT %s OFFSET %s
    """
    all_params = [viewer_id, viewer_id, viewer_id] + params + [limit, offset]
    with conn.cursor() as cur:
        cur.execute(sql, all_params)
        reels = _rows_to_dicts(cur)
    return _enrich_reels(conn, reels, viewer_id)


def get_feed(conn, viewer_id, limit=20, offset=0):
    return _feed_query(conn, viewer_id,
                       "(r.visibility = 'public' OR r.user_id = %s)",
                       [viewer_id], limit, offset)


def get_following_feed(conn, viewer_id, limit=20, offset=0):
    return _feed_query(conn, viewer_id,
                       "(r.user_id IN (SELECT following_id FROM profile_follows WHERE follower_id = %s) OR r.user_id = %s)",
                       [viewer_id, viewer_id], limit, offset)


def get_discover_feed(conn, viewer_id, limit=20, offset=0):
    return _feed_query(conn, viewer_id,
                       "r.visibility = 'public'",
                       [], limit, offset)


def get_nearby_feed(conn, viewer_id, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute("SELECT latitude, longitude FROM users WHERE id = %s", (viewer_id,))
        row = cur.fetchone()
        if not row or not row[0] or not row[1]:
            return get_feed(conn, viewer_id, limit, offset)
    where = ("r.visibility IN ('public','followers') "
             "AND r.location_lat IS NOT NULL AND r.location_lng IS NOT NULL "
             "AND earth_distance(ll_to_earth(%s, %s), ll_to_earth(r.location_lat, r.location_lng)) < %s")
    params = [row[0], row[1], 50 * 1000]
    return _feed_query(conn, viewer_id, where, params, limit, offset)


def get_trending_feed(conn, viewer_id, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT r.*, u.username, u.avatar, u.first_name,
                   (SELECT reaction FROM reel_reactions WHERE reel_id = r.id AND user_id = %s) AS viewer_reaction,
                   (SELECT 1 FROM reel_likes WHERE reel_id = r.id AND user_id = %s) AS viewer_liked,
                   (SELECT 1 FROM saved_reels WHERE reel_id = r.id AND user_id = %s) AS viewer_saved
            FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE r.deleted_at IS NULL AND r.is_draft = FALSE AND r.is_archived = FALSE
              AND r.moderation_status = 'approved' AND r.visibility = 'public'
            ORDER BY r.trending_score DESC, r.created_at DESC
            LIMIT %s OFFSET %s
        """, (viewer_id, viewer_id, viewer_id, limit, offset))
        reels = _rows_to_dicts(cur)
    return _enrich_reels(conn, reels, viewer_id)


def recommend_reels(conn, viewer_id, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT r.*, u.username, u.avatar, u.first_name,
                   (SELECT reaction FROM reel_reactions WHERE reel_id = r.id AND user_id = %s) AS viewer_reaction,
                   (SELECT 1 FROM reel_likes WHERE reel_id = r.id AND user_id = %s) AS viewer_liked,
                   (SELECT 1 FROM saved_reels WHERE reel_id = r.id AND user_id = %s) AS viewer_saved
            FROM reels r
            JOIN users u ON u.id = r.user_id
            LEFT JOIN reel_views rv ON rv.reel_id = r.id AND rv.viewer_id = %s
            WHERE r.deleted_at IS NULL AND r.is_draft = FALSE AND r.is_archived = FALSE
              AND r.moderation_status = 'approved' AND r.visibility = 'public'
              AND rv.id IS NULL
            ORDER BY (r.trending_score * 2 + r.view_count * 0.5 + r.like_count) DESC, r.created_at DESC
            LIMIT %s OFFSET %s
        """, (viewer_id, viewer_id, viewer_id, viewer_id, limit, offset))
        reels = _rows_to_dicts(cur)
    return _enrich_reels(conn, reels, viewer_id)


def user_reels(conn, target_id, viewer_id, limit=20, offset=0):
    return _feed_query(conn, viewer_id, "r.user_id = %s", [target_id], limit, offset)


def increment_view(conn, reel_id, viewer_id=None):
    if not _can_read_reel(conn, reel_id, viewer_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT view_count FROM reels WHERE id = %s", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        cur.execute("UPDATE reels SET view_count = view_count + 1 WHERE id = %s", (reel_id,))
        cur.execute("""
            INSERT INTO reel_views (reel_id, viewer_id)
            VALUES (%s, %s)
            ON CONFLICT (reel_id, viewer_id) DO NOTHING
        """, (reel_id, viewer_id))
        if viewer_id and cur.rowcount > 0:
            cur.execute("UPDATE reels SET unique_viewer_count = unique_viewer_count + 1 WHERE id = %s", (reel_id,))
    return {"ok": True}


def watch_progress(conn, reel_id, viewer_id, watch_time_ms, duration_ms=0):
    if not viewer_id or not _can_read_reel(conn, reel_id, viewer_id):
        return {"ok": False, "error": "not_found"}
    completion_pct = 0.0
    if duration_ms > 0:
        completion_pct = min(100.0, (watch_time_ms / duration_ms) * 100)
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO reel_watch_history (user_id, reel_id, watch_time_ms, completion_pct)
            VALUES (%s, %s, %s, %s)
        """, (viewer_id, reel_id, watch_time_ms, completion_pct))
        cur.execute("""
            UPDATE reels SET total_watch_time_ms = total_watch_time_ms + %s, avg_watch_time_ms = %s
            WHERE id = %s
        """, (watch_time_ms, watch_time_ms, reel_id))
        cur.execute("""
            UPDATE reel_views SET watch_time_ms = watch_time_ms + %s
            WHERE reel_id = %s AND viewer_id = %s
        """, (watch_time_ms, reel_id, viewer_id))
    return {"ok": True}


def track_completion(conn, reel_id, viewer_id):
    if not viewer_id or not _can_read_reel(conn, reel_id, viewer_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE reels SET completion_count = completion_count + 1 WHERE id = %s
        """, (reel_id,))
        cur.execute("""
            UPDATE reel_views SET is_completed = TRUE
            WHERE reel_id = %s AND viewer_id = %s
        """, (reel_id, viewer_id))
    return {"ok": True}


def track_rewatch(conn, reel_id, viewer_id):
    if not viewer_id or not _can_read_reel(conn, reel_id, viewer_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE reels SET rewatch_count = rewatch_count + 1 WHERE id = %s
        """, (reel_id,))
        cur.execute("""
            UPDATE reel_views SET is_rewatch = TRUE
            WHERE reel_id = %s AND viewer_id = %s
        """, (reel_id, viewer_id))
    return {"ok": True}


def track_watch_time(conn, reel_id, viewer_id, watch_time_ms):
    return watch_progress(conn, reel_id, viewer_id, watch_time_ms)


def save_reel(conn, user_id, reel_id):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        if not cur.fetchone():
            return {"ok": False, "error": "not_found"}
        cur.execute(
            "INSERT INTO saved_reels (user_id, reel_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (user_id, reel_id)
        )
        if cur.rowcount > 0:
            cur.execute("UPDATE reels SET save_count = save_count + 1 WHERE id = %s", (reel_id,))
    return {"ok": True}


def unsave_reel(conn, user_id, reel_id):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("DELETE FROM saved_reels WHERE user_id = %s AND reel_id = %s", (user_id, reel_id))
        if cur.rowcount > 0:
            cur.execute("UPDATE reels SET save_count = GREATEST(save_count - 1, 0) WHERE id = %s", (reel_id,))
    return {"ok": True}


def share_reel(conn, user_id, reel_id, shared_to='feed'):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("""
            SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL AND allow_sharing = TRUE
        """, (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO shared_reels (reel_id, user_id, shared_to) VALUES (%s, %s, %s)",
            (reel_id, user_id, shared_to)
        )
        cur.execute("UPDATE reels SET share_count = share_count + 1 WHERE id = %s", (reel_id,))
        if owner_id != user_id:
            _notify(conn, owner_id, 'share',
                    'Someone shared your reel',
                    actor_id=user_id, link_url=f'/reels/{reel_id}')
    return {"ok": True}


def report_reel(conn, user_id, reel_id, reason, description=None):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        if not cur.fetchone():
            return {"ok": False, "error": "not_found"}
        cur.execute("""
            INSERT INTO reel_reports (reel_id, reporter_id, reason, description)
            VALUES (%s, %s, %s, %s)
        """, (reel_id, user_id, reason, description))
    return {"ok": True}


def like_reel(conn, user_id, reel_id):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO reel_likes (reel_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (reel_id, user_id)
        )
        if cur.rowcount > 0:
            cur.execute("UPDATE reels SET like_count = like_count + 1 WHERE id = %s", (reel_id,))
            if owner_id != user_id:
                _notify(conn, owner_id, 'like',
                        'Someone liked your reel',
                        actor_id=user_id, link_url=f'/reels/{reel_id}')
    return {"ok": True}


def unlike_reel(conn, user_id, reel_id):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("DELETE FROM reel_likes WHERE reel_id = %s AND user_id = %s", (reel_id, user_id))
        if cur.rowcount > 0:
            cur.execute("UPDATE reels SET like_count = GREATEST(like_count - 1, 0) WHERE id = %s", (reel_id,))
    return {"ok": True}


def react_reel(conn, user_id, reel_id, reaction):
    valid = {'like', 'love', 'laugh', 'wow', 'sad', 'angry'}
    if reaction not in valid:
        return {"ok": False, "error": "invalid_reaction"}
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM reels WHERE id = %s AND deleted_at IS NULL", (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute("""
            INSERT INTO reel_reactions (reel_id, user_id, reaction)
            VALUES (%s, %s, %s)
            ON CONFLICT (reel_id, user_id) DO UPDATE SET reaction = EXCLUDED.reaction
        """, (reel_id, user_id, reaction))
        if owner_id != user_id:
            _notify(conn, owner_id, 'reaction',
                    'Something reacted to your reel',
                    actor_id=user_id, link_url=f'/reels/{reel_id}')
    return {"ok": True}


def remove_reaction(conn, user_id, reel_id):
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("DELETE FROM reel_reactions WHERE reel_id = %s AND user_id = %s", (reel_id, user_id))
    return {"ok": True}


def add_comment(conn, user_id, reel_id, content, parent_id=None):
    if not content or not content.strip():
        return {"ok": False, "error": "empty_comment"}
    if not _can_read_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("""
            SELECT user_id, allow_comments FROM reels
            WHERE id = %s AND deleted_at IS NULL
        """, (reel_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id, allow_comments = row
        if not allow_comments:
            return {"ok": False, "error": "comments_disabled"}

        if parent_id:
            cur.execute(
                "SELECT id FROM reel_comments WHERE id = %s AND reel_id = %s AND deleted_at IS NULL",
                (parent_id, reel_id)
            )
            if not cur.fetchone():
                return {"ok": False, "error": "parent_not_found"}

        content_html = _render_caption(content)
        cur.execute("""
            INSERT INTO reel_comments (reel_id, user_id, parent_id, content, content_html)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
        """, (reel_id, user_id, parent_id, content, content_html))
        comment_id = cur.fetchone()[0]

        if parent_id:
            cur.execute("UPDATE reel_comments SET reply_count = reply_count + 1 WHERE id = %s", (parent_id,))
        cur.execute("UPDATE reels SET comment_count = comment_count + 1 WHERE id = %s", (reel_id,))

        mentions = extract_mentions(content)
        if mentions:
            _create_mentions(conn, reel_id, user_id, mentions, comment_id=comment_id)

        if owner_id != user_id:
            ntype = 'reply' if parent_id else 'comment'
            _notify(conn, owner_id, ntype,
                    'Someone commented on your reel',
                    actor_id=user_id, link_url=f'/reels/{reel_id}')

    return {"ok": True, "comment_id": comment_id}


def edit_comment(conn, user_id, comment_id, content):
    if not content or not content.strip():
        return {"ok": False, "error": "empty_comment"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, reel_id FROM reel_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        if not _can_read_reel(conn, row[1], user_id):
            return {"ok": False, "error": "not_found"}
        content_html = _render_caption(content)
        cur.execute("""
            UPDATE reel_comments SET content = %s, content_html = %s,
                    is_edited = TRUE, updated_at = NOW()
            WHERE id = %s
        """, (content, content_html, comment_id))
    return {"ok": True}


def delete_comment(conn, user_id, comment_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT user_id, reel_id, parent_id FROM reel_comments
            WHERE id = %s AND deleted_at IS NULL
        """, (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        reel_id, parent_id = row[1], row[2]
        if not _can_read_reel(conn, reel_id, user_id):
            return {"ok": False, "error": "not_found"}
        cur.execute("UPDATE reel_comments SET deleted_at = NOW() WHERE id = %s", (comment_id,))
        cur.execute("UPDATE reels SET comment_count = GREATEST(comment_count - 1, 0) WHERE id = %s", (reel_id,))
        if parent_id:
            cur.execute(
                "UPDATE reel_comments SET reply_count = GREATEST(reply_count - 1, 0) WHERE id = %s",
                (parent_id,)
            )
    return {"ok": True}


def reply_comment(conn, user_id, comment_id, content):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT reel_id, user_id FROM reel_comments WHERE id = %s AND deleted_at IS NULL",
            (comment_id,)
        )
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        return add_comment(conn, user_id, row[0], content, parent_id=comment_id)


def pin_comment(conn, user_id, reel_id, comment_id):
    if not _can_manage_reel(conn, reel_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("UPDATE reel_comments SET is_pinned = FALSE WHERE reel_id = %s", (reel_id,))
        cur.execute("UPDATE reel_comments SET is_pinned = TRUE WHERE id = %s AND reel_id = %s",
                    (comment_id, reel_id))
    return {"ok": True}


def get_comments(conn, reel_id, viewer_id=None, limit=50, offset=0):
    if not _can_read_reel(conn, reel_id, viewer_id):
        return []
    with conn.cursor() as cur:
        cur.execute("""
            SELECT c.*, u.username, u.avatar, u.first_name
            FROM reel_comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.reel_id = %s AND c.parent_id IS NULL AND c.deleted_at IS NULL
            ORDER BY c.is_pinned DESC, c.created_at ASC
            LIMIT %s OFFSET %s
        """, (reel_id, limit, offset))
        comments = _rows_to_dicts(cur)
        for c in comments:
            cur.execute("""
                SELECT c2.*, u2.username, u2.avatar, u2.first_name
                FROM reel_comments c2
                JOIN users u2 ON u2.id = c2.user_id
                WHERE c2.parent_id = %s AND c2.deleted_at IS NULL
                ORDER BY c2.created_at ASC LIMIT 5
            """, (c['id'],))
            c['replies'] = _rows_to_dicts(cur)
    return comments


def like_comment(conn, user_id, comment_id):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, reel_id FROM reel_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if not _can_read_reel(conn, row[1], user_id):
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO reel_comment_likes (comment_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (comment_id, user_id)
        )
        if cur.rowcount > 0:
            cur.execute("UPDATE reel_comments SET like_count = like_count + 1 WHERE id = %s", (comment_id,))
            if owner_id != user_id:
                _notify(conn, owner_id, 'like', 'Someone liked your comment',
                        actor_id=user_id)
    return {"ok": True}


def unlike_comment(conn, user_id, comment_id):
    with conn.cursor() as cur:
        cur.execute("SELECT reel_id FROM reel_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
    if not row or not _can_read_reel(conn, row[0], user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("DELETE FROM reel_comment_likes WHERE comment_id = %s AND user_id = %s",
                    (comment_id, user_id))
        if cur.rowcount > 0:
            cur.execute("UPDATE reel_comments SET like_count = GREATEST(like_count - 1, 0) WHERE id = %s",
                        (comment_id,))
    return {"ok": True}


def saved_reels_feed(conn, viewer_id, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT r.*, u.username, u.avatar, u.first_name
            FROM saved_reels sr
            JOIN reels r ON r.id = sr.reel_id
            JOIN users u ON u.id = r.user_id
            WHERE sr.user_id = %s AND r.deleted_at IS NULL
              AND r.is_draft = FALSE AND r.is_archived = FALSE
              AND r.moderation_status = 'approved'
            ORDER BY sr.created_at DESC
            LIMIT %s OFFSET %s
        """, (viewer_id, limit, offset))
        reels = [reel for reel in _rows_to_dicts(cur)
                 if _can_read_reel(conn, reel["id"], viewer_id)]
        for reel in reels:
            _enrich_reel(conn, reel, viewer_id)
    return reels


def get_analytics(conn, user_id, reel_id=None):
    with conn.cursor() as cur:
        if reel_id:
            if not _can_read_reel(conn, reel_id, user_id):
                return None
            cur.execute("SELECT user_id FROM reels WHERE id = %s", (reel_id,))
            row = cur.fetchone()
            if not row or row[0] != user_id:
                return None
            cur.execute("""
                SELECT id, view_count, unique_viewer_count, like_count, comment_count,
                       share_count, save_count, completion_count, rewatch_count,
                       total_watch_time_ms, avg_watch_time_ms, created_at
                FROM reels WHERE id = %s
            """, (reel_id,))
            row = cur.fetchone()
            if not row:
                return None
            return {
                "reel_id": reel_id,
                "views": row[1], "unique_viewers": row[2],
                "likes": row[3], "comments": row[4],
                "shares": row[5], "saves": row[6],
                "completions": row[7], "rewatches": row[8],
                "total_watch_time_ms": row[9], "avg_watch_time_ms": row[10],
                "created_at": row[11],
                "completion_rate": round((row[7] / row[1] * 100), 2) if row[1] else 0,
            }
        cur.execute("""
            SELECT COUNT(*), COALESCE(SUM(view_count), 0), COALESCE(SUM(unique_viewer_count), 0),
                   COALESCE(SUM(like_count), 0), COALESCE(SUM(comment_count), 0),
                   COALESCE(SUM(share_count), 0), COALESCE(SUM(save_count), 0)
            FROM reels
            WHERE user_id = %s AND deleted_at IS NULL
              AND is_archived = FALSE AND is_draft = FALSE
              AND moderation_status = 'approved'
        """, (user_id,))
        row = cur.fetchone()
        return {
            "reel_count": row[0], "views": row[1] or 0,
            "unique_viewers": row[2] or 0, "likes": row[3] or 0,
            "comments": row[4] or 0, "shares": row[5] or 0,
            "saves": row[6] or 0,
        }


def search_reels(conn, query, viewer_id=None, limit=20, offset=0):
    from services.post_service import _collection_visibility_clause
    visibility, vp = _collection_visibility_clause(viewer_id, searchable=True)
    import re
    visibility = re.sub(r"\bp\.", "r.", visibility)
    where = "(r.caption ILIKE %s OR r.id IN (SELECT reel_id FROM reel_hashtags WHERE hashtag_id IN (SELECT id FROM hashtags WHERE tag ILIKE %s))) AND (" + visibility + ")"
    return _feed_query(conn, viewer_id, where, [f'%{query}%', f'%{query}%'] + vp, min(20,max(1,limit)), max(0,offset))


def search_hashtag(conn, viewer_id, tag, limit=20, offset=0):
    where = ("r.id IN (SELECT rh.reel_id FROM reel_hashtags rh "
             "JOIN hashtags h ON h.id = rh.hashtag_id WHERE h.tag = %s)")
    return _feed_query(conn, viewer_id, where, [tag], limit, offset)
