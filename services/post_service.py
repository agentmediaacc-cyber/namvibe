"""Post service for social feed."""
import logging
import re
import json
from datetime import datetime, timezone
from urllib.parse import urlparse
from services.discovery_policy import public_account_sql, feed_avatar_sql, HOME_MEMBER_SQL

logger = logging.getLogger(__name__)

_HASHTAG_RE = re.compile(r'#(\w+)')
_MENTION_RE = re.compile(r'@(\w+)')


def _notify(conn, receiver_id, ntype, title, actor_id=None, link_url=None,
            reference_type=None, reference_id=None, dedupe_key=None):
    try:
        from services.notification_service import create_notification
        create_notification(conn, receiver_id, ntype, title,
                            actor_id=actor_id, link_url=link_url,
                            reference_type=reference_type,
                            reference_id=reference_id,
                            reference_kind="bigint" if reference_id is not None else None,
                            dedupe_key=dedupe_key)
    except Exception as e:
        logger.debug("Post notification failed: %s", e)


def _rows_to_dicts(cur):
    rows = cur.fetchall()
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in rows]


def _get_username(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT username FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return row[0] if row else "unknown"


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


def _can_view_post(conn, viewer_id, post_owner_id, visibility):
    if viewer_id == post_owner_id:
        return True
    if visibility == 'public':
        return not _is_blocked(conn, post_owner_id, viewer_id)
    if visibility == 'followers':
        return _is_following(conn, viewer_id, post_owner_id) and not _is_blocked(conn, post_owner_id, viewer_id)
    if visibility == 'friends':
        return _is_friend(conn, viewer_id, post_owner_id) and not _is_blocked(conn, post_owner_id, viewer_id)
    if visibility == 'private':
        return False
    return False


def extract_hashtags(text):
    if not text:
        return []
    return list(set(_HASHTAG_RE.findall(text.lower())))


def extract_mentions(text):
    if not text:
        return []
    return list(set(_MENTION_RE.findall(text)))


def _linkify_hashtags(text):
    if not text:
        return text
    return _HASHTAG_RE.sub(r'<a href="/posts/hashtag/\1" class="post__hashtag">#\1</a>', text)


def _linkify_mentions(text):
    if not text:
        return text
    return _MENTION_RE.sub(r'<a href="/profile/@\1" class="post__mention">@\1</a>', text)


def _render_content(text):
    """Render plain captions, profile links, hashtags and credited photo links."""
    if not text:
        return ''
    from html import escape
    tokens = re.compile(r'(?P<photo>https://www\.namvibe\.com/posts/[0-9]+\?photo=[0-9]+)(?![\w/&=%#])|(?P<hashtag>#\w+)|(?P<mention>@\w+)')
    pieces = []
    start = 0
    for match in tokens.finditer(text):
        pieces.append(escape(text[start:match.start()]))
        token = escape(match.group())
        if match.lastgroup == 'photo':
            pieces.append(f'<a class="post__photo-credit" href="{token}">View original photo on NamVibe</a>')
        elif match.lastgroup == 'hashtag':
            pieces.append(f'<a href="/posts/hashtag/{token[1:]}" class="post__hashtag">{token}</a>')
        else:
            pieces.append(f'<a href="/profile/@{token[1:]}" class="post__mention">{token}</a>')
        start = match.end()
    pieces.append(escape(text[start:]))
    return ''.join(pieces).replace('\n', '<br>')


def generate_link_preview(url):
    try:
        parsed = urlparse(url)
        if not parsed.scheme:
            url = 'https://' + url
            parsed = urlparse(url)
        domain = parsed.netloc
        return {
            "url": url,
            "domain": domain,
            "title": None,
            "description": None,
            "image": None,
        }
    except Exception as e:
        logger.debug("Link preview failed: %s", e)
        return None


def _create_hashtags(conn, post_id, tags):
    for tag in tags:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO hashtags (tag, first_post_id) VALUES (%s, %s) "
                "ON CONFLICT (tag) DO UPDATE SET usage_count = hashtags.usage_count + 1 "
                "RETURNING id",
                (tag, post_id)
            )
            ht_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO post_hashtags (post_id, hashtag_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (post_id, ht_id)
            )


def _create_mentions(conn, post_id, mentioned_by, usernames, comment_id=None):
    for username in usernames:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(%s)", (username,))
            row = cur.fetchone()
            if row:
                uid = row[0]
                cur.execute(
                    "INSERT INTO post_mentions (post_id, user_id, mentioned_by, comment_id) "
                    "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (post_id, uid, mentioned_by, comment_id)
                )
                _notify(conn, uid, 'mention',
                        f'You were mentioned in a post',
                        actor_id=mentioned_by,
                        link_url=f'/posts/{post_id}')


def create_post(conn, user_id, content, visibility='public',
                allow_comments=True, allow_sharing=True,
                location_name=None, location_lat=None, location_lng=None,
                is_nsfw=False, media_items=None, poll_data=None,
                publish_request_key=None):
    if not content and not media_items and not poll_data:
        return {"ok": False, "error": "empty_post"}
    content_html = _render_content(content)
    hashtags = extract_hashtags(content)
    mentions = extract_mentions(content)

    if publish_request_key:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM posts WHERE user_id=%s AND publish_request_key=%s AND deleted_at IS NULL",
                        (user_id, publish_request_key))
            existing = cur.fetchone()
            if existing:
                return {"ok": True, "post_id": existing[0], "duplicate": True}

    upload_rows = _validate_social_uploads(conn, user_id, media_items or [])
    if upload_rows is None:
        return {"ok": False, "error": "invalid_media_upload"}

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO posts (user_id, content, content_html, visibility,
                               allow_comments, allow_sharing,
                               location_name, location_lat, location_lng,
                               is_nsfw, publish_request_key, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
            ON CONFLICT (user_id, publish_request_key)
              WHERE publish_request_key IS NOT NULL DO NOTHING
            RETURNING id
        """, (user_id, content, content_html, visibility,
              allow_comments, allow_sharing,
              location_name, location_lat, location_lng,
              is_nsfw, publish_request_key))
        inserted = cur.fetchone()
        if not inserted and publish_request_key:
            cur.execute("SELECT id FROM posts WHERE user_id=%s AND publish_request_key=%s",
                        (user_id, publish_request_key))
            existing = cur.fetchone()
            if existing:
                return {"ok": True, "post_id": existing[0], "duplicate": True}
        if not inserted:
            return {"ok": False, "error": "publish_conflict"}
        post_id = inserted[0]

    if media_items:
        _add_media(conn, post_id, user_id, media_items, upload_rows)
    if hashtags:
        _create_hashtags(conn, post_id, hashtags)
    if mentions:
        _create_mentions(conn, post_id, user_id, mentions)
    if poll_data:
        _create_poll(conn, post_id, poll_data)

    for follower_id in _get_follower_ids(conn, user_id):
        _notify(conn, follower_id, 'new_post',
                'New post from someone you follow',
                actor_id=user_id, link_url=f'/posts/{post_id}')

    _invalidate_guest_feed_cache()
    return {"ok": True, "post_id": post_id, "duplicate": False}


def _invalidate_guest_feed_cache():
    """Best-effort invalidation without coupling service import order to app."""
    try:
        from app import _invalidate_guest_feed_snapshot
        _invalidate_guest_feed_snapshot()
    except Exception:
        # Isolated service tests may not initialize the Flask app. The short
        # TTL remains the fallback in that case.
        pass


def _validate_social_uploads(conn, user_id, media_items):
    if not media_items:
        return []
    if len(media_items) > 10:
        return None
    if all(not item.get("upload_id") for item in media_items):
        # Browser callers must never be able to turn a path into a post.
        # Internal reel publishing has its own service and does not enter
        # this path; social posts require one-time validated upload tokens.
        return None
    upload_ids = [item.get("upload_id") for item in media_items]
    if any(not value for value in upload_ids) or len(set(upload_ids)) != len(upload_ids):
        return None
    with conn.cursor() as cur:
        cur.execute("""SELECT id, storage_path, file_url, media_type, mime_type, file_size, width, height,
                              moderation_status
                       FROM social_media_uploads
                       WHERE user_id=%s AND id = ANY(%s::uuid[]) AND used_at IS NULL
                       ORDER BY created_at""", (user_id, upload_ids))
        rows = cur.fetchall()
    by_id = {str(row[0]): row for row in rows}
    if len(by_id) != len(upload_ids):
        return None
    if any(row[8] != "approved" for row in by_id.values()):
        return None
    if any(item.get("media_type") and item.get("media_type") != row[3]
           for item, row in ((item, by_id[str(item["upload_id"])]) for item in media_items)):
        return None
    return [by_id[str(item["upload_id"])] for item in media_items]


def _add_media(conn, post_id, user_id, media_items, upload_rows=None):
    for i, item in enumerate(media_items):
        row = upload_rows[i] if upload_rows else None
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO post_media (post_id, user_id, media_type,
                                        storage_path, thumbnail_path,
                                        width, height, file_size, mime_type,
                                        sort_order)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (post_id, user_id, item.get('media_type', row[3] if row else 'image'),
                  row[1] if row else item['storage_path'], item.get('thumbnail_path'),
                  row[6] if row else item.get('width'), row[7] if row else item.get('height'),
                  row[5] if row else item.get('file_size'), row[4] if row else item.get('mime_type'), i))
        if row:
            with conn.cursor() as cur:
                cur.execute("UPDATE social_media_uploads SET used_at=NOW() WHERE id=%s AND used_at IS NULL",
                            (row[0],))


def _create_poll(conn, post_id, poll_data):
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO post_polls (post_id, question, expires_at, is_multiple_choice)
            VALUES (%s, %s, %s, %s) RETURNING id
        """, (post_id, poll_data['question'], poll_data.get('expires_at'),
              poll_data.get('is_multiple_choice', False)))
        poll_id = cur.fetchone()[0]
        for i, opt in enumerate(poll_data.get('options', [])):
            cur.execute("""
                INSERT INTO poll_options (poll_id, option_text, sort_order)
                VALUES (%s, %s, %s)
            """, (poll_id, opt, i))


def _get_follower_ids(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT follower_id FROM profile_follows WHERE following_id = %s",
            (user_id,)
        )
        return [row[0] for row in cur.fetchall()]


def edit_post(conn, user_id, post_id, content=None, visibility=None,
              allow_comments=None, allow_sharing=None, is_nsfw=None):
    if visibility is not None and visibility not in ('public','followers','friends','private'):
        return {"ok": False, "error": "invalid_visibility"}
    if any(v is not None and not isinstance(v,bool) for v in (allow_comments,allow_sharing,is_nsfw)):
        return {"ok": False, "error": "invalid_setting"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL FOR UPDATE", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}

        fields = []
        params = []
        if content is not None:
            fields.append("content = %s, content_html = %s")
            params.extend([content, _render_content(content)])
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
            sql = "UPDATE posts SET " + ", ".join(fields) + " WHERE id = %s"
            params.append(post_id)
            cur.execute(sql, params)

            if content is not None:
                new_tags = extract_hashtags(content)
                cur.execute("DELETE FROM post_hashtags WHERE post_id = %s", (post_id,))
                _create_hashtags(conn, post_id, new_tags)
                new_mentions = extract_mentions(content)
                _create_mentions(conn, post_id, user_id, new_mentions)

    _invalidate_guest_feed_cache()
    return {"ok": True}


def delete_post(conn, user_id, post_id, hard=False):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}

        if hard:
            cur.execute("DELETE FROM posts WHERE id = %s", (post_id,))
        else:
            cur.execute("UPDATE posts SET deleted_at = NOW() WHERE id = %s", (post_id,))

    _invalidate_guest_feed_cache()
    return {"ok": True}


def archive_post(conn, user_id, post_id):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE posts SET is_archived = TRUE, updated_at = NOW() WHERE id = %s", (post_id,))
    _invalidate_guest_feed_cache()
    return {"ok": True}


def restore_post(conn, user_id, post_id):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND is_archived = TRUE AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE posts SET is_archived = FALSE, updated_at = NOW() WHERE id = %s", (post_id,))
    _invalidate_guest_feed_cache()
    return {"ok": True}


def save_post(conn, user_id, post_id):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        if not cur.fetchone():
            return {"ok": False, "error": "not_found"}
        cur.execute(
            "INSERT INTO saved_posts (user_id, post_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (user_id, post_id)
        )
        cur.execute("UPDATE posts SET save_count = save_count + 1 WHERE id = %s", (post_id,))
    return {"ok": True}


def unsave_post(conn, user_id, post_id):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM saved_posts WHERE user_id = %s AND post_id = %s", (user_id, post_id))
        cur.execute("UPDATE posts SET save_count = GREATEST(save_count - 1, 0) WHERE id = %s", (post_id,))
    return {"ok": True}


def share_post(conn, user_id, post_id, shared_to='feed', idempotency_key=None):
    if shared_to not in ('feed','story','link'):
        return {"ok": False, "error": "invalid_share_target"}
    if not get_post(conn, post_id, user_id):
        return {"ok": False, "error": "not_found"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL AND allow_sharing = TRUE AND visibility = 'public' AND moderation_status = 'approved' AND NOT is_archived AND NOT is_draft AND NOT is_scheduled FOR UPDATE", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        cur.execute(
            """INSERT INTO shared_posts
                       (post_id, user_id, shared_to, idempotency_key)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (post_id, user_id, shared_to, idempotency_key)
                     WHERE idempotency_key IS NOT NULL DO NOTHING
                   RETURNING id""",
            (post_id, user_id, shared_to, idempotency_key),
        )
        inserted = cur.fetchone()
        if not inserted and idempotency_key:
            cur.execute(
                """SELECT id FROM shared_posts
                   WHERE post_id = %s AND user_id = %s AND shared_to = %s
                     AND idempotency_key = %s""",
                (post_id, user_id, shared_to, idempotency_key),
            )
            existing = cur.fetchone()
            if existing:
                return {"ok": True, "share_id": existing[0], "duplicate": True}
        if not inserted:
            return {"ok": False, "error": "share_conflict"}
        cur.execute("UPDATE posts SET share_count = share_count + 1 WHERE id = %s", (post_id,))
        owner_id = row[0]
        if owner_id != user_id:
            _notify(conn, owner_id, 'share',
                    f'Someone shared your post',
                    actor_id=user_id, link_url=f'/posts/{post_id}',
                    reference_type='post', reference_id=post_id,
                    dedupe_key=f'share:{inserted[0]}')
    return {"ok": True, "share_id": inserted[0], "duplicate": False}


def report_post(conn, user_id, post_id, reason, description=None):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        if not cur.fetchone():
            return {"ok": False, "error": "not_found"}
        cur.execute("""
            INSERT INTO post_reports (post_id, reporter_id, reason, description)
            VALUES (%s, %s, %s, %s)
        """, (post_id, user_id, reason, description))
    return {"ok": True}


def like_post(conn, user_id, post_id):
    changed = False
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, allow_comments FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO post_likes (post_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (post_id, user_id)
        )
        if cur.rowcount > 0:
            changed = True
            cur.execute("UPDATE posts SET like_count = like_count + 1 WHERE id = %s", (post_id,))
            if owner_id != user_id:
                _notify(conn, owner_id, 'like',
                        f'Someone liked your post',
                        actor_id=user_id, link_url=f'/posts/{post_id}')
    return {"ok": True, "changed": changed}


def unlike_post(conn, user_id, post_id):
    changed = False
    with conn.cursor() as cur:
        cur.execute("DELETE FROM post_likes WHERE post_id = %s AND user_id = %s", (post_id, user_id))
        if cur.rowcount > 0:
            changed = True
            cur.execute("UPDATE posts SET like_count = GREATEST(like_count - 1, 0) WHERE id = %s", (post_id,))
    return {"ok": True, "changed": changed}


def react_post(conn, user_id, post_id, reaction):
    valid = {'like', 'love', 'laugh', 'wow', 'sad', 'angry'}
    if reaction not in valid:
        return {"ok": False, "error": "invalid_reaction"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO post_reactions (post_id, user_id, reaction) VALUES (%s, %s, %s) "
            "ON CONFLICT (post_id, user_id) DO UPDATE SET reaction = EXCLUDED.reaction",
            (post_id, user_id, reaction)
        )
        if owner_id != user_id:
            _notify(conn, owner_id, 'reaction',
                    f'Something reacted to your post',
                    actor_id=user_id, link_url=f'/posts/{post_id}')
    return {"ok": True}


def remove_reaction(conn, user_id, post_id):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM post_reactions WHERE post_id = %s AND user_id = %s", (post_id, user_id))
    return {"ok": True}


def add_comment(conn, user_id, post_id, content, parent_id=None, idempotency_key=None):
    if not content or not content.strip():
        return {"ok": False, "error": "empty_comment"}
    with conn.cursor() as cur:
        cur.execute("""
            SELECT user_id, allow_comments FROM posts
            WHERE id = %s AND deleted_at IS NULL
        """, (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id, allow_comments = row
        if not allow_comments:
            return {"ok": False, "error": "comments_disabled"}

        if parent_id:
            cur.execute("SELECT user_id FROM post_comments WHERE id = %s AND post_id = %s AND deleted_at IS NULL",
                       (parent_id, post_id))
            parent = cur.fetchone()
            if not parent:
                return {"ok": False, "error": "parent_not_found"}

        content_html = _render_content(content)
        cur.execute("""
            INSERT INTO post_comments
                (post_id, user_id, parent_id, content, content_html, idempotency_key)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (post_id, user_id, idempotency_key)
              WHERE idempotency_key IS NOT NULL DO NOTHING
            RETURNING id
        """, (post_id, user_id, parent_id, content, content_html, idempotency_key))
        inserted = cur.fetchone()
        if not inserted and idempotency_key:
            cur.execute(
                """SELECT id FROM post_comments
                   WHERE post_id = %s AND user_id = %s AND idempotency_key = %s""",
                (post_id, user_id, idempotency_key),
            )
            existing = cur.fetchone()
            if existing:
                return {"ok": True, "comment_id": existing[0], "duplicate": True}
        if not inserted:
            return {"ok": False, "error": "comment_conflict"}
        comment_id = inserted[0]

        if parent_id:
            cur.execute("UPDATE post_comments SET reply_count = reply_count + 1 WHERE id = %s", (parent_id,))
        cur.execute("UPDATE posts SET comment_count = comment_count + 1 WHERE id = %s", (post_id,))

        mentions = extract_mentions(content)
        if mentions:
            _create_mentions(conn, post_id, user_id, mentions, comment_id=comment_id)

        if owner_id != user_id:
            ntype = 'reply' if parent_id else 'comment'
            _notify(conn, owner_id, ntype,
                    f'Someone commented on your post',
                    actor_id=user_id, link_url=f'/posts/{post_id}',
                    reference_type='post', reference_id=post_id,
                    dedupe_key=f'comment:{comment_id}')

        if parent_id and parent[0] not in (user_id, owner_id):
            _notify(conn, parent[0], 'reply', 'Someone replied to your comment',
                    actor_id=user_id, link_url=f'/posts/{post_id}#comment-{comment_id}',
                    reference_type='post', reference_id=post_id,
                    dedupe_key=f'comment-reply:{comment_id}')

    return {"ok": True, "comment_id": comment_id, "duplicate": False}


def edit_comment(conn, user_id, comment_id, content):
    if not content or not content.strip():
        return {"ok": False, "error": "empty_comment"}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM post_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        content_html = _render_content(content)
        cur.execute("""
            UPDATE post_comments SET content = %s, content_html = %s,
                    is_edited = TRUE, updated_at = NOW()
            WHERE id = %s
        """, (content, content_html, comment_id))
    return {"ok": True}


def delete_comment(conn, user_id, comment_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT user_id, post_id, parent_id FROM post_comments
            WHERE id = %s AND deleted_at IS NULL
        """, (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        if row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        post_id, parent_id = row[1], row[2]

        cur.execute("UPDATE post_comments SET deleted_at = NOW() WHERE id = %s", (comment_id,))
        cur.execute("UPDATE posts SET comment_count = GREATEST(comment_count - 1, 0) WHERE id = %s", (post_id,))
        if parent_id:
            cur.execute("UPDATE post_comments SET reply_count = GREATEST(reply_count - 1, 0) WHERE id = %s", (parent_id,))
    return {"ok": True}


def reply_comment(conn, user_id, comment_id, content):
    with conn.cursor() as cur:
        cur.execute("SELECT post_id, user_id FROM post_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        return add_comment(conn, user_id, row[0], content, parent_id=comment_id)


def pin_comment(conn, user_id, post_id, comment_id):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM posts WHERE id = %s AND deleted_at IS NULL", (post_id,))
        row = cur.fetchone()
        if not row or row[0] != user_id:
            return {"ok": False, "error": "not_owner"}
        cur.execute("UPDATE post_comments SET is_pinned = FALSE WHERE post_id = %s", (post_id,))
        cur.execute("UPDATE post_comments SET is_pinned = TRUE WHERE id = %s AND post_id = %s", (comment_id, post_id))
    return {"ok": True}


def _enrich_posts(conn, posts, viewer_id=None):
    """Batch-enrich feed posts with one round trip for all related data."""
    if not posts:
        return posts
    ids = [p['id'] for p in posts]
    by_id = {p['id']: p for p in posts}

    # Aggregate each one-to-many source before joining it back to the bounded
    # post-id set. Directly joining media, polls, likes, and comments would
    # multiply rows and change counts.
    enrichment_sql = """
        WITH requested AS (
            SELECT unnest(%s::int[]) AS post_id
        ),
        media AS (
            SELECT pm.post_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'post_id', pm.post_id,
                           'id', pm.id,
                           'media_type', pm.media_type,
                           'storage_path', COALESCE(NULLIF(su.file_url, ''), pm.storage_path),
                           'media_url', COALESCE(NULLIF(su.file_url, ''), pm.storage_path),
                           'thumbnail_path', pm.thumbnail_path,
                           'width', pm.width,
                           'height', pm.height,
                           'sort_order', pm.sort_order
                       ) ORDER BY pm.sort_order
                   ) AS media
            FROM post_media pm
            LEFT JOIN social_media_uploads su ON su.storage_path = pm.storage_path
            JOIN requested r ON r.post_id = pm.post_id
            GROUP BY pm.post_id
        ),
        poll_options AS (
            SELECT pp.post_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'post_id', pp.post_id,
                           'id', po.id,
                           'poll_id', po.poll_id,
                           'option_text', po.option_text,
                           'vote_count', po.vote_count,
                           'sort_order', po.sort_order
                       ) ORDER BY po.sort_order
                   ) AS poll_options
            FROM poll_options po
            JOIN post_polls pp ON pp.id = po.poll_id
            JOIN requested r ON r.post_id = pp.post_id
            GROUP BY pp.post_id
        ),
        like_counts AS (
            SELECT pl.post_id, COUNT(*) AS like_count
            FROM post_likes pl
            JOIN requested r ON r.post_id = pl.post_id
            GROUP BY pl.post_id
        ),
        comment_counts AS (
            SELECT pc.post_id, COUNT(*) AS comment_count
            FROM post_comments pc
            JOIN requested r ON r.post_id = pc.post_id
            WHERE pc.deleted_at IS NULL
            GROUP BY pc.post_id
        ),
        viewer_votes AS (
            SELECT pv.post_id,
                   jsonb_agg(pv.poll_option_id ORDER BY pv.poll_option_id) AS viewer_votes
            FROM poll_votes pv
            JOIN requested r ON r.post_id = pv.post_id
            WHERE pv.user_id = %s
            GROUP BY pv.post_id
        )
        SELECT r.post_id,
               COALESCE(m.media, '[]'::jsonb) AS media,
               COALESCE(po.poll_options, '[]'::jsonb) AS poll_options,
               COALESCE(lc.like_count, 0) AS like_count,
               COALESCE(cc.comment_count, 0) AS comment_count,
               COALESCE(vv.viewer_votes, '[]'::jsonb) AS viewer_votes
        FROM requested r
        LEFT JOIN media m ON m.post_id = r.post_id
        LEFT JOIN poll_options po ON po.post_id = r.post_id
        LEFT JOIN like_counts lc ON lc.post_id = r.post_id
        LEFT JOIN comment_counts cc ON cc.post_id = r.post_id
        LEFT JOIN viewer_votes vv ON vv.post_id = r.post_id
    """

    enriched = {}
    with conn.cursor() as cur:
        cur.execute(enrichment_sql, (ids, viewer_id))
        columns = [column[0] for column in cur.description]
        for row in cur.fetchall():
            item = dict(zip(columns, row))
            enriched[item['post_id']] = item

    has_viewer_row_fields = bool(posts) and all(
        k in posts[0] for k in ('viewer_reaction', 'viewer_liked', 'viewer_saved')
    )

    for pid in ids:
        post = by_id[pid]
        item = enriched[pid]
        post['media'] = item['media'] or []
        _resolve_media_urls(post['media'])
        post['poll_options'] = item['poll_options'] or []
        post['like_count'] = int(item['like_count'] or 0)
        post['comment_count'] = int(item['comment_count'] or 0)
        if post['poll_options']:
            post['viewer_votes'] = item['viewer_votes'] or []
        if has_viewer_row_fields:
            post['viewer_reaction'] = post.get('viewer_reaction')
            post['viewer_liked'] = bool(post.get('viewer_liked'))
            post['viewer_saved'] = bool(post.get('viewer_saved'))
        else:
            post['viewer_reaction'] = post.get('viewer_reaction')
            post['viewer_liked'] = bool(post.get('viewer_liked'))
            post['viewer_saved'] = bool(post.get('viewer_saved'))
    return posts


def _resolve_media_urls(media_items):
    """Attach safe delivery URLs while retaining storage keys for audits."""
    try:
        from services.media_service import STORAGE_BUCKET, get_public_url
        for media in media_items:
            path = media.get('storage_path', '')
            key = media.get('storage_key') or path
            match = re.fullmatch(r'profiles/([0-9]+)/posts/([a-zA-Z0-9_.-]+)', key)
            if match:
                media['media_url'] = '/posts/attachment/' + '/'.join(match.groups())
                media['storage_path'] = media['media_url']
                continue
            if path.startswith(('/api/social/media/file?', 'http://', 'https://')):
                media['media_url'] = path
                continue
            media['media_url'] = get_public_url(STORAGE_BUCKET, path) or path
    except Exception:
        for media in media_items:
            media['media_url'] = media.get('storage_path', '')


def _get_post_row(conn, post_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT p.*, u.username, u.avatar, u.first_name
            FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.id = %s AND p.deleted_at IS NULL
        """, (post_id,))
        return _rows_to_dicts(cur)


def _enrich_post(conn, post, viewer_id=None):
    post_id = post['id']
    with conn.cursor() as cur:
        cur.execute("""
            SELECT pm.id, pm.media_type, COALESCE(su.file_url, pm.storage_path) AS storage_path,
                   su.storage_bucket, su.storage_path AS storage_key, su.file_url,
                   pm.thumbnail_path,
                   pm.width, pm.height, pm.sort_order
            FROM post_media pm LEFT JOIN social_media_uploads su ON su.storage_path = pm.storage_path
            WHERE pm.post_id = %s ORDER BY pm.sort_order
        """, (post_id,))
        post['media'] = _rows_to_dicts(cur)
        _resolve_media_urls(post['media'])

        cur.execute("""
            SELECT pr.reaction FROM post_reactions pr
            WHERE pr.post_id = %s AND pr.user_id = %s
        """, (post_id, viewer_id))
        row = cur.fetchone()
        post['viewer_reaction'] = row[0] if row else None

        cur.execute("SELECT 1 FROM post_likes WHERE post_id = %s AND user_id = %s", (post_id, viewer_id))
        post['viewer_liked'] = cur.fetchone() is not None

        cur.execute("SELECT 1 FROM saved_posts WHERE post_id = %s AND user_id = %s", (post_id, viewer_id))
        post['viewer_saved'] = cur.fetchone() is not None

        cur.execute("""
            SELECT id, poll_id, option_text, vote_count, sort_order
            FROM poll_options WHERE poll_id IN (
                SELECT id FROM post_polls WHERE post_id = %s
            ) ORDER BY sort_order
        """, (post_id,))
        post['poll_options'] = _rows_to_dicts(cur)

        if post['poll_options']:
            cur.execute("""
                SELECT poll_option_id FROM poll_votes
                WHERE user_id = %s AND post_id = %s
            """, (viewer_id, post_id))
            post['viewer_votes'] = [r[0] for r in cur.fetchall()]

        cur.execute("""
            SELECT COUNT(*) FROM post_likes WHERE post_id = %s
        """, (post_id,))
        post['like_count'] = cur.fetchone()[0]

        cur.execute("""
            SELECT COUNT(*) FROM post_comments WHERE post_id = %s AND deleted_at IS NULL
        """, (post_id,))
        post['comment_count'] = cur.fetchone()[0]

    return post


def get_post(conn, post_id, viewer_id=None):
    rows = _get_post_row(conn, post_id)
    if not rows:
        return None
    post = rows[0]
    if not _can_view_post(conn, viewer_id, post['user_id'], post['visibility']):
        return None
    return _enrich_post(conn, post, viewer_id)


def get_comments(conn, post_id, viewer_id=None, limit=50, offset=0):
    row=conn.execute("SELECT user_id,visibility FROM posts WHERE id=%s AND deleted_at IS NULL AND moderation_status='approved' AND NOT is_archived AND NOT is_draft AND NOT is_scheduled",(post_id,)).fetchone()
    if not row or not _can_view_post(conn,viewer_id,row[0],row[1]):return []

    with conn.cursor() as cur:
        cur.execute("""
            SELECT c.*, u.username, u.avatar, u.first_name, EXISTS(SELECT 1 FROM post_comment_media m WHERE m.comment_id=c.id) AS has_media
            FROM post_comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.post_id = %s AND c.parent_id IS NULL AND c.deleted_at IS NULL
            ORDER BY c.is_pinned DESC, c.created_at ASC
            LIMIT %s OFFSET %s
        """, (post_id, limit, offset))
        comments = _rows_to_dicts(cur)
        for c in comments:
            cur.execute("""
                SELECT c2.*, u2.username, u2.avatar, u2.first_name, EXISTS(SELECT 1 FROM post_comment_media m WHERE m.comment_id=c2.id) AS has_media
                FROM post_comments c2
                JOIN users u2 ON u2.id = c2.user_id
                WHERE c2.parent_id = %s AND c2.deleted_at IS NULL
                ORDER BY c2.created_at ASC LIMIT 50
            """, (c['id'],))
            c['replies'] = _rows_to_dicts(cur)
            for reply in c['replies']:
                if viewer_id:
                    cur.execute('SELECT 1 FROM comment_likes WHERE comment_id=%s AND user_id=%s',(reply['id'],viewer_id))
                    reply['viewer_liked']=cur.fetchone() is not None
            if viewer_id:
                cur.execute("SELECT 1 FROM comment_likes WHERE comment_id = %s AND user_id = %s", (c['id'], viewer_id))
                c['viewer_liked'] = cur.fetchone() is not None
    return comments


def like_comment(conn, user_id, comment_id):
    row=conn.execute("SELECT p.user_id,p.visibility FROM posts p JOIN post_comments c ON c.post_id=p.id WHERE c.id=%s AND c.deleted_at IS NULL AND p.deleted_at IS NULL AND p.moderation_status='approved' AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled",(comment_id,)).fetchone()
    if not row or not _can_view_post(conn,user_id,row[0],row[1]):return {"ok":False,"error":"not_found"}

    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM post_comments WHERE id = %s AND deleted_at IS NULL", (comment_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        owner_id = row[0]
        cur.execute(
            "INSERT INTO comment_likes (comment_id, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (comment_id, user_id)
        )
        if cur.rowcount > 0:
            cur.execute("UPDATE post_comments SET like_count = like_count + 1 WHERE id = %s", (comment_id,))
            if owner_id != user_id:
                _notify(conn, owner_id, 'like',
                        'Someone liked your comment',
                        actor_id=user_id, link_url='/posts/'+str(conn.execute('SELECT post_id FROM post_comments WHERE id=%s',(comment_id,)).fetchone()[0]))
    return {"ok": True}


def unlike_comment(conn, user_id, comment_id):
    row=conn.execute("SELECT p.user_id,p.visibility FROM posts p JOIN post_comments c ON c.post_id=p.id WHERE c.id=%s AND c.deleted_at IS NULL AND p.deleted_at IS NULL AND p.moderation_status='approved' AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled",(comment_id,)).fetchone()
    if not row or not _can_view_post(conn,user_id,row[0],row[1]):return {"ok":False,"error":"not_found"}

    with conn.cursor() as cur:
        cur.execute("DELETE FROM comment_likes WHERE comment_id = %s AND user_id = %s", (comment_id, user_id))
        if cur.rowcount > 0:
            cur.execute("UPDATE post_comments SET like_count = GREATEST(like_count - 1, 0) WHERE id = %s", (comment_id,))
    return {"ok": True}


def _feed_query(conn, viewer_id, where_clause, params, limit=20, offset=0, *, ascending=False, personalize=False):
    cur = _feed_cursor(conn, viewer_id, where_clause, params, limit, offset, ascending=ascending, personalize=personalize)
    return read_feed_posts(cur)


def guest_posts_cursor(conn, limit=6, offset=0, *, exclude_blocked_for=None):
    visibility, params = _collection_visibility_clause(None)
    if exclude_blocked_for is not None:
        visibility += """ AND NOT EXISTS (SELECT 1 FROM profile_blocked b
            WHERE (b.blocker_id=%s AND b.blocked_id=p.user_id)
            OR (b.blocker_id=p.user_id AND b.blocked_id=%s))"""
        params.extend([exclude_blocked_for,exclude_blocked_for])
    return _feed_cursor(conn, None, f"({visibility}) AND {HOME_MEMBER_SQL}", params, limit, offset)


def _feed_cursor(conn, viewer_id, where_clause, params, limit, offset, *, ascending=False, personalize=False):
    order = "ASC" if ascending else "DESC"
    affinity = ""
    affinity_params = []
    if personalize and viewer_id is not None:
        affinity = """, (CASE WHEN EXISTS(SELECT 1 FROM friends f
            WHERE f.user_one=LEAST(%s,p.user_id) AND f.user_two=GREATEST(%s,p.user_id)) THEN 4 ELSE 0 END
            + CASE WHEN EXISTS(SELECT 1 FROM profile_follows f WHERE f.follower_id=%s AND f.following_id=p.user_id) THEN 3 ELSE 0 END
            + CASE WHEN EXISTS(SELECT 1 FROM post_likes l JOIN posts prior ON prior.id=l.post_id
                WHERE l.user_id=%s AND prior.user_id=p.user_id AND l.created_at>NOW()-interval '30 days') THEN 2 ELSE 0 END
            ) AS home_affinity"""
        affinity_params = [viewer_id]*4
    # Keep the bounded primary feed selection intact, then aggregate each
    # one-to-many source independently before joining it back to those posts.
    # This preserves privacy/order/count semantics while removing the second
    # client/network round trip used by the former _enrich_posts() call.
    sql = f"""
        WITH feed_posts AS (
            SELECT p.*, u.username, {feed_avatar_sql(guest=viewer_id is None)} AS avatar, u.first_name,
                   (SELECT reaction FROM post_reactions WHERE post_id = p.id AND user_id = %s) AS viewer_reaction,
                   (SELECT 1 FROM post_likes WHERE post_id = p.id AND user_id = %s) AS viewer_liked,
                   (SELECT 1 FROM saved_posts WHERE post_id = p.id AND user_id = %s) AS viewer_saved{affinity}
            FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.deleted_at IS NULL AND p.is_draft = FALSE AND p.is_archived = FALSE
              AND p.is_scheduled = FALSE AND p.moderation_status = 'approved'
              AND {where_clause}
            ORDER BY p.created_at {order}, p.id {order}
            LIMIT %s OFFSET %s
        ),
        requested AS (
            SELECT id AS post_id FROM feed_posts
        ),
        media AS (
            SELECT pm.post_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'post_id', pm.post_id,
                           'id', pm.id,
                           'media_type', pm.media_type,
                           'storage_path', pm.storage_path,
                           'thumbnail_path', pm.thumbnail_path,
                           'width', pm.width,
                           'height', pm.height,
                           'sort_order', pm.sort_order
                       ) ORDER BY pm.sort_order
                   ) AS media
            FROM post_media pm
            JOIN requested r ON r.post_id = pm.post_id
            GROUP BY pm.post_id
        ),
        poll_options AS (
            SELECT pp.post_id,
                   jsonb_agg(
                       jsonb_build_object(
                           'post_id', pp.post_id,
                           'id', po.id,
                           'poll_id', po.poll_id,
                           'option_text', po.option_text,
                           'vote_count', po.vote_count,
                           'sort_order', po.sort_order
                       ) ORDER BY po.sort_order
                   ) AS poll_options
            FROM poll_options po
            JOIN post_polls pp ON pp.id = po.poll_id
            JOIN requested r ON r.post_id = pp.post_id
            GROUP BY pp.post_id
        ),
        like_counts AS (
            SELECT pl.post_id, COUNT(*) AS like_count
            FROM post_likes pl
            JOIN requested r ON r.post_id = pl.post_id
            GROUP BY pl.post_id
        ),
        comment_counts AS (
            SELECT pc.post_id, COUNT(*) AS comment_count
            FROM post_comments pc
            JOIN requested r ON r.post_id = pc.post_id
            WHERE pc.deleted_at IS NULL
            GROUP BY pc.post_id
        ),
        viewer_votes AS (
            SELECT pv.post_id,
                   jsonb_agg(pv.poll_option_id ORDER BY pv.poll_option_id) AS viewer_votes
            FROM poll_votes pv
            JOIN requested r ON r.post_id = pv.post_id
            WHERE pv.user_id = %s
            GROUP BY pv.post_id
        )
        SELECT fp.*,
               COALESCE(m.media, '[]'::jsonb) AS media,
               COALESCE(po.poll_options, '[]'::jsonb) AS poll_options,
               COALESCE(lc.like_count, 0) AS like_count,
               COALESCE(cc.comment_count, 0) AS comment_count,
               COALESCE(vv.viewer_votes, '[]'::jsonb) AS viewer_votes
        FROM feed_posts fp
        LEFT JOIN media m ON m.post_id = fp.id
        LEFT JOIN poll_options po ON po.post_id = fp.id
        LEFT JOIN like_counts lc ON lc.post_id = fp.id
        LEFT JOIN comment_counts cc ON cc.post_id = fp.id
        LEFT JOIN viewer_votes vv ON vv.post_id = fp.id
        ORDER BY fp.created_at {order}, fp.id {order}
    """
    all_params = [viewer_id, viewer_id, viewer_id] + affinity_params + params + [limit, offset, viewer_id]
    cur = conn.cursor()
    try:
        cur.execute(sql, all_params)
        return cur
    except Exception:
        cur.close()
        raise


def read_feed_posts(cur):
    with cur:
        posts = _rows_to_dicts(cur)
    for post in posts:
        post['media'] = post.pop('media', None) or []
        _resolve_media_urls(post['media'])
        post['poll_options'] = post.pop('poll_options', None) or []
        post['like_count'] = int(post.pop('like_count', 0) or 0)
        post['comment_count'] = int(post.pop('comment_count', 0) or 0)
        if post['poll_options']:
            post['viewer_votes'] = post.pop('viewer_votes', None) or []
        else:
            post.pop('viewer_votes', None)
        post['viewer_reaction'] = post.get('viewer_reaction')
        post['viewer_liked'] = bool(post.get('viewer_liked'))
        post['viewer_saved'] = bool(post.get('viewer_saved'))
    return posts


def _collection_visibility_clause(viewer_id, *, searchable=False):
    """Return one SQL predicate for viewer-aware post collections.

    Collection queries must make the same decision as ``get_post`` without
    checking permissions once per row.  Missing optional profile rows retain
    the existing public/active defaults used by the profile services.
    """
    owner_profile_ok = f"""
        {public_account_sql('u')}
        AND COALESCE((SELECT pc.profile_status FROM profile_core pc
                      WHERE pc.user_id = p.user_id), 'active') = 'active'
        AND COALESCE((SELECT pm.account_status FROM profile_moderation pm
                      WHERE pm.user_id = p.user_id), 'active') IN ('active', 'under_review')
        AND COALESCE((SELECT pp.discoverable FROM profile_privacy pp
                      WHERE pp.user_id = p.user_id), TRUE) = TRUE
    """
    if searchable:
        owner_profile_ok += """
        AND COALESCE((SELECT pp.searchable FROM profile_privacy pp
                      WHERE pp.user_id = p.user_id), TRUE) = TRUE
        """

    if viewer_id is None:
        return f"""
            p.visibility = 'public'
            AND {owner_profile_ok}
            AND COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv
                          WHERE pv.user_id = p.user_id), 'public') = 'public'
        """, []

    # A viewer may see an eligible public profile, or a profile whose
    # visibility explicitly allows members/friends/matches.  Post-level
    # followers/friends visibility is checked with the same relationship
    # tables used by the direct-post permission path.
    # Placeholder order: owner, two block directions, two friend-profile
    # follow directions, two match directions, post-follow, two friend-post
    # endpoints.
    relation_params = [viewer_id] * 9
    return f"""
        (
            u.id = %s
            OR (
                {owner_profile_ok}
                AND NOT EXISTS (
                    SELECT 1 FROM profile_blocked pb
                    WHERE (pb.blocker_id = %s AND pb.blocked_id = p.user_id)
                       OR (pb.blocker_id = p.user_id AND pb.blocked_id = %s)
                )
                AND (
                    (
                        COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv
                                  WHERE pv.user_id = p.user_id), 'public') IN ('public', 'members')
                    )
                    OR (
                        COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv
                                  WHERE pv.user_id = p.user_id), 'public') = 'friends'
                        AND EXISTS (
                            SELECT 1 FROM profile_follows pf
                            WHERE (pf.follower_id = %s AND pf.following_id = p.user_id)
                               OR (pf.follower_id = p.user_id AND pf.following_id = %s)
                        )
                    )
                    OR (
                        COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv
                                  WHERE pv.user_id = p.user_id), 'public') = 'matches'
                        AND EXISTS (
                            SELECT 1 FROM matches m
                            WHERE (m.user_id_1 = %s AND m.user_id_2 = p.user_id)
                               OR (m.user_id_1 = p.user_id AND m.user_id_2 = %s)
                        )
                    )
                )
                AND (
                    p.visibility = 'public'
                    OR (p.visibility = 'followers' AND EXISTS (
                        SELECT 1 FROM profile_follows pf
                        WHERE pf.follower_id = %s AND pf.following_id = p.user_id
                    ))
                    OR (p.visibility = 'friends' AND EXISTS (
                        SELECT 1 FROM friends f
                        WHERE (f.user_one = LEAST(%s, p.user_id)
                               AND f.user_two = GREATEST(%s, p.user_id))
                    ))
                )
            )
        )
    """, [viewer_id] + relation_params


def home_stream_page(conn, viewer_id, mode, cursor, newer=False, *, offset=0):
    where, params = _collection_visibility_clause(viewer_id)
    where += " AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h WHERE h.user_id=%s AND h.post_id=p.id)"
    params += [viewer_id]
    if mode not in ("following","friends"):
        where += " AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h JOIN posts hp ON hp.id=h.post_id WHERE h.user_id=%s AND h.reason='not_interested' AND h.created_at>now()-interval '7 days' AND hp.user_id=p.user_id)"
        params += [viewer_id]
    if mode == "following":
        where = "(" + where + ") AND (p.user_id = %s OR p.user_id IN (SELECT following_id FROM profile_follows WHERE follower_id = %s))"
        params += [viewer_id, viewer_id]
    if mode == "friends":
        where += " AND EXISTS (SELECT 1 FROM friends f WHERE f.user_one=LEAST(%s,p.user_id) AND f.user_two=GREATEST(%s,p.user_id))"
        params += [viewer_id, viewer_id]
    if cursor:
        comparison = ">" if newer else "<"
        where = f"({where}) AND (p.created_at, p.id) {comparison} (%s, %s)"
        params += list(cursor)
    where = f"({where}) AND {HOME_MEMBER_SQL}"
    return _feed_query(conn, viewer_id, where, params, limit=7, offset=offset, ascending=newer, personalize=mode not in ("friends", "following"))


def following_feed(conn, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    return _feed_query(conn, viewer_id,
                       "(p.user_id IN (SELECT following_id FROM profile_follows WHERE follower_id = %s) OR p.user_id = %s) AND " + visibility,
                       [viewer_id, viewer_id] + visibility_params, limit, offset)


def friends_feed(conn, viewer_id, limit=20, offset=0):
    where, params = _collection_visibility_clause(viewer_id)
    where += " AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h WHERE h.user_id=%s AND h.post_id=p.id)"
    params += [viewer_id]
    where += " AND EXISTS (SELECT 1 FROM friends f WHERE f.user_one=LEAST(%s,p.user_id) AND f.user_two=GREATEST(%s,p.user_id))"
    return _feed_query(conn, viewer_id, where, params+[viewer_id,viewer_id], limit, offset)


def discover_posts(conn, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    return _feed_query(conn, viewer_id,
                       visibility,
                       visibility_params, limit, offset)


def creator_feed(conn, creator_id, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    return _feed_query(conn, viewer_id,
                       "p.user_id = %s AND " + visibility,
                       [creator_id] + visibility_params, limit, offset)


def trending_feed(conn, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    return _feed_query(conn, viewer_id,
                       visibility,
                       visibility_params, limit, offset)


def recommended_feed(conn, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    return _feed_query(conn, viewer_id,
                       visibility,
                       visibility_params, limit, offset)


def nearby_feed(conn, viewer_id, lat, lng, radius_km=50, limit=20, offset=0):
    with conn.cursor() as cur:
        cur.execute("SELECT latitude, longitude FROM users WHERE id = %s", (viewer_id,))
        row = cur.fetchone()
        if not row or not row[0] or not row[1]:
            return discover_posts(conn, viewer_id, limit, offset)
        user_lat, user_lng = row

    where = ("p.visibility IN ('public', 'followers') "
             "AND p.location_lat IS NOT NULL AND p.location_lng IS NOT NULL "
             "AND earth_distance(ll_to_earth(%s, %s), ll_to_earth(p.location_lat, p.location_lng)) < %s")
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    where = visibility + " AND " + where
    params = visibility_params + [user_lat, user_lng, radius_km * 1000]
    return _feed_query(conn, viewer_id, where, params, limit, offset)


def search_posts(conn, query, viewer_id=None, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id, searchable=True)
    where = """(
        (p.content ILIKE %s OR p.id IN (
            SELECT post_id FROM post_hashtags
            WHERE hashtag_id IN (SELECT id FROM hashtags WHERE tag ILIKE %s)
        ))
        AND {visibility}
    )
    """.format(visibility=visibility)
    params = [f'%{query}%', f'%{query}%'] + visibility_params
    return _feed_query(conn, viewer_id, where, params, limit, offset)


def increment_views(conn, post_id, viewer_id=None):
    with conn.cursor() as cur:
        cur.execute("UPDATE posts SET view_count = view_count + 1 WHERE id = %s", (post_id,))
        cur.execute(
            "INSERT INTO post_views (post_id, viewer_id) VALUES (%s, %s)",
            (post_id, viewer_id)
        )


def increment_impressions(conn, post_id):
    with conn.cursor() as cur:
        cur.execute("UPDATE posts SET impression_count = impression_count + 1 WHERE id = %s", (post_id,))


def create_poll(conn, user_id, question, options, expires_at=None, is_multiple_choice=False):
    if len(options) < 2:
        return {"ok": False, "error": "need_two_options"}
    if len(options) > 10:
        return {"ok": False, "error": "too_many_options"}
    result = create_post(conn, user_id, question, poll_data={
        'question': question, 'options': options,
        'expires_at': expires_at, 'is_multiple_choice': is_multiple_choice
    })
    return result


def vote_poll(conn, user_id, post_id, option_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT pp.id, pp.is_multiple_choice, pp.expires_at, p.user_id
            FROM post_polls pp JOIN posts p ON p.id = pp.post_id
            WHERE pp.post_id = %s AND p.deleted_at IS NULL
        """, (post_id,))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "poll_not_found"}
        poll_id, is_multiple, expires_at, owner_id = row

        if expires_at and expires_at < datetime.now(timezone.utc):
            return {"ok": False, "error": "poll_expired"}

        cur.execute(
            "SELECT id, poll_option_id FROM poll_votes WHERE user_id = %s AND post_id = %s",
            (user_id, post_id)
        )
        existing = cur.fetchall()
        if existing and not is_multiple:
            return {"ok": False, "error": "already_voted"}

        cur.execute("SELECT id FROM poll_options WHERE id = %s AND poll_id = %s", (option_id, poll_id))
        if not cur.fetchone():
            return {"ok": False, "error": "option_not_found"}

        cur.execute("""
            INSERT INTO poll_votes (poll_option_id, user_id, post_id)
            VALUES (%s, %s, %s)
        """, (option_id, user_id, post_id))
        cur.execute("UPDATE poll_options SET vote_count = vote_count + 1 WHERE id = %s", (option_id,))

        _notify(conn, owner_id, 'poll_vote',
                'Someone voted in your poll',
                actor_id=user_id, link_url=f'/posts/{post_id}')
    return {"ok": True}


def schedule_post(conn, user_id, content, scheduled_at, visibility='public',
                  allow_comments=True, allow_sharing=True, is_nsfw=False):
    if not scheduled_at:
        return {"ok": False, "error": "scheduled_at_required"}
    result = create_post(conn, user_id, content, visibility,
                         allow_comments, allow_sharing, is_nsfw=is_nsfw)
    if not result['ok']:
        return result
    post_id = result['post_id']
    with conn.cursor() as cur:
        cur.execute("UPDATE posts SET is_scheduled = TRUE, scheduled_at = %s WHERE id = %s",
                    (scheduled_at, post_id))
        cur.execute("""
            INSERT INTO scheduled_posts (user_id, post_id, scheduled_at)
            VALUES (%s, %s, %s)
        """, (user_id, post_id, scheduled_at))
    return {"ok": True, "post_id": post_id}


def publish_scheduled_posts(conn):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT sp.id, sp.post_id, sp.user_id FROM scheduled_posts sp
            JOIN posts p ON p.id = sp.post_id
            WHERE sp.status = 'pending' AND sp.scheduled_at <= NOW()
            FOR UPDATE SKIP LOCKED
        """)
        rows = cur.fetchall()
        for sp_id, post_id, user_id in rows:
            try:
                cur.execute("UPDATE posts SET is_scheduled = FALSE, scheduled_at = NULL WHERE id = %s", (post_id,))
                cur.execute("UPDATE scheduled_posts SET status = 'published' WHERE id = %s", (sp_id,))
            except Exception as e:
                cur.execute("UPDATE scheduled_posts SET status = 'failed', error_message = %s WHERE id = %s",
                           (str(e), sp_id))
    return True


def draft_post(conn, user_id, content, visibility='public'):
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO draft_posts (user_id, content, visibility)
            VALUES (%s, %s, %s) RETURNING id
        """, (user_id, content, visibility))
        draft_id = cur.fetchone()[0]
    return {"ok": True, "draft_id": draft_id}


def publish_draft(conn, user_id, draft_id, visibility=None, media_items=None, poll_data=None):
    with conn.cursor() as cur:
        cur.execute("SELECT content, visibility FROM draft_posts WHERE id = %s AND user_id = %s",
                   (draft_id, user_id))
        row = cur.fetchone()
        if not row:
            return {"ok": False, "error": "not_found"}
        content, draft_vis = row
        result = create_post(conn, user_id, content,
                             visibility=visibility or draft_vis,
                             media_items=media_items, poll_data=poll_data)
        if result['ok']:
            cur.execute("DELETE FROM draft_posts WHERE id = %s", (draft_id,))
    return result


def user_posts(conn, target_id, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    where = "p.user_id = %s AND " + visibility
    params = [target_id] + visibility_params
    return _feed_query(conn, viewer_id, where, params, limit, offset)


def saved_feed(conn, viewer_id, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id)
    with conn.cursor() as cur:
        cur.execute("""
            SELECT p.*, u.username, u.avatar, u.first_name
            FROM saved_posts sp
            JOIN posts p ON p.id = sp.post_id
            JOIN users u ON u.id = p.user_id
            WHERE sp.user_id = %s AND p.deleted_at IS NULL
              AND p.is_draft = FALSE AND p.is_archived = FALSE
              AND p.moderation_status = 'approved'
              AND {visibility}
            ORDER BY sp.created_at DESC
            LIMIT %s OFFSET %s
        """.format(visibility=visibility),
                    [viewer_id] + visibility_params + [limit, offset])
        posts = _rows_to_dicts(cur)
        for post in posts:
            _enrich_post(conn, post, viewer_id)
    return posts


def search_hashtag(conn, viewer_id, tag, limit=20, offset=0):
    visibility, visibility_params = _collection_visibility_clause(viewer_id, searchable=True)
    where = ("p.id IN (SELECT ph.post_id FROM post_hashtags ph "
             "JOIN hashtags h ON h.id = ph.hashtag_id WHERE h.tag = %s)")
    return _feed_query(conn, viewer_id, where + " AND " + visibility,
                       [tag] + visibility_params, limit, offset)
