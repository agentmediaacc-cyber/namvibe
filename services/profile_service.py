"""
NamVibe Profile Service Layer
Complete CRUD, validation, audit logging, and privacy enforcement.
All functions accept a psycopg connection and return dicts/lists.
"""
import re
import os
import hashlib
import secrets
import logging
import json
from datetime import datetime, timedelta

logger = logging.getLogger("namvibe.profile")

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

VALID_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{3,30}$")
VALID_GENDERS = {"male", "female", "non_binary", "other", "prefer_not"}
VALID_PRONOUNS = {"he_him", "she_her", "they_them", "he_they", "she_they", "other", "prefer_not"}
VALID_ORIENTATIONS = {"straight", "gay", "lesbian", "bisexual", "pansexual", "asexual", "queer", "other", "prefer_not"}
VALID_MARITAL = {"single", "divorced", "widowed", "separated", "complicated", "prefer_not"}
VALID_BODY_TYPES = {"slim", "average", "athletic", "muscular", "curvy", "plus_size", "petite", "other", "prefer_not"}
VALID_EDUCATION = {"high_school", "some_college", "associates", "bachelors", "masters", "doctorate", "trade_school", "other", "prefer_not"}
VALID_MEDIA_TYPES = {
    "profile_photo", "cover_photo", "cover_video", "voice_intro", "video_intro",
    "photo", "video", "voice", "story", "reel", "highlight",
}
VALID_VISIBILITY = {"public", "members", "matches", "friends", "nobody"}
VALID_VERIFICATION_TYPES = {"email", "phone", "identity", "government_id", "face", "selfie", "background"}
VALID_SOCIAL_PLATFORMS = {"instagram", "tiktok", "twitter", "facebook", "youtube", "linkedin", "spotify", "snapchat", "discord", "twitch", "website", "other"}
VALID_TIMELINE_EVENTS = {"first_joined", "first_match", "engagement", "anniversary", "wedding", "children", "milestone", "custom"}
VALID_REASONS = {"impersonation", "inappropriate_content", "harassment", "spam", "underage", "other"}
VALID_REPORT_REASONS = {
    "impersonation", "inappropriate_content", "inappropriate_photos", "harassment",
    "spam", "underage", "scam", "hate_speech", "nudity", "violence", "other",
}
MAX_BIO = 1500
MAX_CAPTION = 500
MAX_LOCATION = 200
MAX_USERNAME = 30
MAX_NAME = 100
MAX_URL = 2048
MAX_FILE_SIZE_MB = 50
ALLOWED_MIME_PREFIXES = {"image/", "video/", "audio/"}
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://namvibe.com").rstrip("/")


def _sanitize(value, max_len=500):
    if not value:
        return ""
    return str(value).strip()[:max_len]


# ---------------------------------------------------------------------------
# Enum normalization (DB CHECK constraints store lowercase slugs)
# ---------------------------------------------------------------------------

_ENUM_VALUES = {
    "smoking": {"no", "occasionally", "regularly", "trying_to_quit", "prefer_not"},
    "drinking": {"no", "occasionally", "socially", "regularly", "prefer_not"},
    "fitness_level": {"sedentary", "light", "moderate", "active", "very_active"},
    "diet": {"no_restrictions", "vegetarian", "vegan", "pescatarian", "keto", "paleo",
             "halal", "kosher", "gluten_free", "dairy_free", "other", "prefer_not"},
    "sleep_habits": {"early_bird", "night_owl", "regular", "irregular", "flexible"},
    "pets": {"none", "dog", "cat", "bird", "fish", "reptile", "rabbit", "hamster",
             "multiple", "other"},
    "wants_children": {"yes", "no", "open", "have_already", "prefer_not"},
    "political_views": {"very_liberal", "liberal", "moderate", "conservative",
                        "very_conservative", "libertarian", "other", "prefer_not"},
    "religious_involvement": {"not_religious", "spiritual", "sometimes", "regularly",
                              "very_involved", "prefer_not"},
    "love_language": {"words_of_affirmation", "acts_of_service", "receiving_gifts",
                      "quality_time", "physical_touch", "prefer_not"},
    "attachment_style": {"secure", "anxious", "avoidant", "disorganized", "prefer_not"},
    "communication_style": {"direct", "indirect", "assertive", "passive",
                            "passive_aggressive", "prefer_not"},
    "conflict_style": {"competing", "collaborating", "compromising", "avoiding",
                       "accommodating", "prefer_not"},
    "humor_style": {"witty", "sarcastic", "goofy", "dark", "dry", "slapstick",
                    "observational", "prefer_not"},
}

_ENUM_MAPS = {
    "smoking": {"never": "no"},
    "drinking": {"never": "no"},
    "fitness_level": {"not_active": "sedentary", "somewhat_active": "light",
                      "athlete": "very_active"},
    "diet": {"anything": "no_restrictions"},
    "wants_children": {"maybe": "open", "already_have": "have_already"},
    "love_language": {"prefer_not_to_say": "prefer_not"},
    "attachment_style": {"anxious_avoidant": "anxious", "fearful_avoidant": "disorganized",
                         "dismissive_avoidant": "avoidant"},
}


def _normalize_enum(value, field):
    """Return the lowercase DB slug for a display label or existing slug, else None."""
    if value is None:
        return None
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    allowed = _ENUM_VALUES.get(field)
    if allowed is None or not key:
        return None
    if key in allowed:
        return key
    return _ENUM_MAPS.get(field, {}).get(key)


def _validate_username(username):
    if not username or not VALID_USERNAME_RE.match(username):
        return False, "Username must be 3-30 alphanumeric characters or underscores."
    return True, ""


def _normalize_username(username):
    return re.sub(r"[^a-zA-Z0-9_]", "", username.lower().strip())


# ---------------------------------------------------------------------------
# Rate limiting (Redis-backed with in-memory fallback)
# ---------------------------------------------------------------------------


def _check_rate(key, limit=30, window=60):
    from services.rate_limit_service import rate_check
    return rate_check(key, limit, window)


# ---------------------------------------------------------------------------
# Audit logging
# ---------------------------------------------------------------------------

def log_security_event(conn, user_id, event_type, ip="", ua="", details=None):
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO profile_security_events (user_id, event_type, ip_address, user_agent, details) "
                "VALUES (%s, %s, %s, %s, %s::JSONB)",
                (user_id, event_type, ip, ua, str(details) if details else None)
            )
    except Exception as e:
        logger.error("log_security_event failed: %s", e)


def log_privacy_audit(conn, user_id, field, old_val, new_val):
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO profile_privacy_audit (user_id, field_changed, old_value, new_value) "
                "VALUES (%s, %s, %s, %s)",
                (user_id, field, str(old_val) if old_val else None, str(new_val) if new_val else None)
            )
    except Exception as e:
        logger.error("log_privacy_audit failed: %s", e)


def log_moderation(conn, user_id, action, performed_by=None, reason=None, details=None):
    try:
        with conn.cursor() as cur:
            details_json = None
            if details is not None:
                try:
                    details_json = json.dumps(details)
                except Exception:
                    details_json = str(details)
            cur.execute(
                "INSERT INTO profile_moderation_log (user_id, action, performed_by, reason, details) "
                "VALUES (%s, %s, %s, %s, %s::JSONB)",
                (user_id, action, performed_by, reason, details_json)
            )
    except Exception as e:
        logger.error("log_moderation failed: %s", e)


# ---------------------------------------------------------------------------
# 1. CORE PROFILE
# ---------------------------------------------------------------------------

def get_full_profile(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, username, email, first_name, last_name, avatar, bio,
                   age, gender, location, latitude, longitude,
                   membership_level, profile_completion, is_online,
                   last_active, verified, premium, created_at, account_type, business_name
            FROM users WHERE id = %s
        """, (user_id,))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0], "username": row[1], "email": row[2],
            "first_name": row[3] or "", "last_name": row[4] or "",
            "avatar": row[5] or "", "bio": row[6] or "",
            "age": row[7], "gender": row[8], "location": row[9] or "",
            "latitude": row[10], "longitude": row[11],
            "membership_level": row[12] or "free",
            "profile_completion": row[13] or 0,
            "is_online": row[14] or False,
            "last_active": row[15], "verified": row[16] or False,
            "premium": row[17] or False, "created_at": row[18],
            "account_type":row[19], "business_name":row[20],
        }


def get_core_profile(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_core WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


def upsert_core_profile(conn, user_id, data):
    allowed = {
        "member_id", "display_name", "preferred_name", "full_name",
        "date_of_birth", "pronouns", "sexual_orientation", "marital_status",
        "height_cm", "weight_kg", "body_type", "ethnicity", "nationality",
        "country", "region", "city", "latitude", "longitude",
        "religion", "cultural_background",
        "occupation", "employer", "education_level", "school",
        "personal_story", "life_motto", "favourite_quote", "unique_qualities",
        "profile_theme", "profile_status",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            updates.append(f"{k} = %s")
            params.append(data[k])
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_core (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


def get_public_profile(conn, user_id, viewer_id=None, relationship=None, _legacy_privacy=None, _display_out=None):
    from services.privacy_service import can_view_profile, get_profile_field_access
    from services.media_service import get_visible_media, get_profile_avatar_url
    from services.read_group import together
    field_access = get_profile_field_access(conn, user_id, viewer_id,
        ["profile", "age", "distance", "online_status", "last_seen", "dob", "employer", "school", "religion",
         "photos", "videos", "voice_intro", "stories", "social_links", "timeline", "travel"])
    if not field_access["profile"]:
        return None
    profile, core, collections, media, legacy = together(conn,
        lambda db:get_full_profile(db,user_id),
        lambda db:get_core_profile(db,user_id),
        lambda db:_get_public_profile_collections(db,user_id),
        lambda db:get_visible_media(db, user_id, viewer_id, _field_access=field_access),
        lambda db: get_privacy(db, user_id) if _legacy_privacy is None and viewer_id != user_id else _legacy_privacy)
    if not profile:
        return None
    profile.pop("email", None)
    profile.pop("latitude", None)
    profile.pop("longitude", None)
    if core:
        for k in ["id", "user_id", "created_at", "updated_at", "latitude", "longitude"]:
            core.pop(k, None)
        profile["core"] = core
    else:
        profile["core"] = {}
    profile["interests"] = collections["interests"]
    profile["_authorized_field_access"] = field_access
    profile["photos"] = media
    # Reuse only a row already approved by the full viewer-aware media policy.
    primary_photo = next((item for item in profile["photos"]
                          if item.get("media_type") == "profile_photo" and item.get("is_primary")), None)
    if primary_photo:
        profile["avatar"] = primary_photo["file_url"]
    elif viewer_id == user_id:
        profile["avatar"] = get_profile_avatar_url(conn, user_id, viewer_id)
    else:
        profile["avatar"] = ""
    if viewer_id != user_id:
        fields = field_access
        if _display_out is not None:
            _display_out.update(legacy)
        for name, field, toggle in [
            ("age", "age", "show_age"), ("location", "distance", "show_location"),
            ("is_online", "online_status", "show_online_status"),
            ("last_active", "last_seen", "show_last_active")]:
            if not fields[field] or not legacy.get(toggle, True):
                profile.pop(name, None)
        for field, keys in {
            "dob": ("date_of_birth",), "employer": ("occupation", "employer"),
            "school": ("school", "education_level"), "religion": ("religion",),
            "distance": ("city", "region", "country", "location"),
        }.items():
            if not fields[field] or (field == "distance" and not legacy.get("show_location", True)):
                for key in keys:
                    profile["core"].pop(key, None)
    profile["prompts"] = collections["prompts"]
    profile["goals"] = collections["goals"]
    profile["badges"] = collections["badges"]
    profile["human_verified"] = collections["human_verified"]
    if viewer_id and viewer_id != user_id:
        if relationship is None:
            profile["is_following"], profile["is_blocked_by_viewer"], profile["viewer_blocked"] = together(conn,
                lambda db: is_following(db, viewer_id, user_id),
                lambda db: is_blocked(db, user_id, viewer_id),
                lambda db: is_blocked(db, viewer_id, user_id))
            if profile["viewer_blocked"] or profile["is_blocked_by_viewer"]:
                return None
        else:
            profile["is_following"] = bool(relationship.get("is_following", False))
            profile["is_blocked_by_viewer"] = bool(relationship.get("is_blocked_by_viewer", False))
            profile["viewer_blocked"] = bool(relationship.get("viewer_blocked", False))
    return profile


def _get_public_profile_collections(conn, user_id):
    """Fetch public collections in one parameterized read."""
    sql = """
        SELECT
          COALESCE((SELECT jsonb_agg(jsonb_build_object(
              'id', i.id, 'name', i.name, 'icon', COALESCE(i.icon, ''),
              'category', i.category) ORDER BY i.name)
            FROM interests i JOIN user_interests ui ON ui.interest_id = i.id
            WHERE ui.user_id = %s), '[]'::jsonb),
          COALESCE((SELECT jsonb_agg(jsonb_build_object(
              'id', p.id, 'prompt_text', p.prompt_text, 'answer', p.answer,
              'sort_order', p.sort_order, 'is_visible', p.is_visible,
              'created_at', p.created_at) ORDER BY p.sort_order ASC)
            FROM profile_prompts p WHERE p.user_id = %s), '[]'::jsonb),
          COALESCE((SELECT jsonb_agg(jsonb_build_object(
              'id', r.id, 'slug', r.slug, 'label', r.label, 'icon', r.icon)
              ORDER BY r.label)
            FROM ref_relationship_goals r JOIN profile_goals pg ON pg.goal_id = r.id
            WHERE pg.user_id = %s), '[]'::jsonb),
          COALESCE((SELECT jsonb_agg(jsonb_build_object(
              'slug', rb.slug, 'label', rb.label, 'description', rb.description,
              'icon', rb.icon, 'tier', rb.tier, 'granted_at', pb.granted_at)
              ORDER BY rb.tier, rb.label)
            FROM profile_badges pb JOIN ref_badges rb ON rb.id = pb.badge_id
            WHERE pb.user_id = %s AND pb.is_active = TRUE), '[]'::jsonb),
          COALESCE((SELECT human_verification_state = 'passed'
            FROM registration_account WHERE user_id = %s), FALSE)
    """
    with conn.cursor() as cur:
        cur.execute(sql, (user_id, user_id, user_id, user_id, user_id))
        interests, prompts, goals, badges, human_verified = cur.fetchone()
    return {
        "interests": interests or [], "prompts": _restore_json_dates(prompts or []),
        "goals": goals or [], "badges": _restore_json_dates(badges or []),
        "human_verified": bool(human_verified),
    }


def _restore_json_dates(value):
    """Restore datetime values lost when PostgreSQL JSONB serializes rows."""
    date_keys = {"created_at", "updated_at", "granted_at", "last_updated"}
    if isinstance(value, list):
        return [_restore_json_dates(item) for item in value]
    if isinstance(value, dict):
        restored = {}
        for key, item in value.items():
            if key in date_keys and isinstance(item, str):
                try:
                    item = datetime.fromisoformat(item.replace("Z", "+00:00"))
                except ValueError:
                    pass
            restored[key] = _restore_json_dates(item)
        return restored
    return value


def get_public_profile_extras(conn, user_id):
    """Fetch public profile extras in one parameterized read."""
    sql = """
        SELECT
          COALESCE((SELECT to_jsonb(x) FROM (
              SELECT * FROM profile_lifestyle WHERE user_id = %s LIMIT 1
          ) x), '{}'::jsonb),
          COALESCE((SELECT to_jsonb(x) FROM (
              SELECT * FROM profile_personality WHERE user_id = %s LIMIT 1
          ) x), '{}'::jsonb),
          COALESCE((SELECT to_jsonb(x) FROM (
              SELECT * FROM profile_looking_for WHERE user_id = %s LIMIT 1
          ) x), '{}'::jsonb),
          COALESCE((SELECT jsonb_agg(to_jsonb(x) ORDER BY x.display_order)
            FROM (SELECT id, platform, url, username, verified, display_order
                  FROM profile_social_links WHERE user_id = %s
                  ORDER BY display_order) x), '[]'::jsonb),
          COALESCE((SELECT jsonb_agg(to_jsonb(x) ORDER BY x.event_date DESC)
            FROM (SELECT id, event_type, event_label, event_date, event_notes, is_visible
                  FROM profile_timeline WHERE user_id = %s
                  ORDER BY event_date DESC) x), '[]'::jsonb),
          COALESCE((SELECT to_jsonb(x) FROM (
              SELECT * FROM profile_travel WHERE user_id = %s LIMIT 1
          ) x), '{}'::jsonb)
    """
    with conn.cursor() as cur:
        cur.execute(sql, (user_id, user_id, user_id, user_id, user_id, user_id))
        lifestyle, personality, looking_for, social_links, timeline, travel = cur.fetchone()
    return {
        "lifestyle": _restore_json_dates(lifestyle or None),
        "personality": _restore_json_dates(personality or None),
        "looking_for": _restore_json_dates(looking_for or None),
        "social_links": _restore_json_dates([dict(item) for item in (social_links or [])]),
        "timeline": [dict(item) for item in (timeline or [])],
        "travel": _restore_json_dates(travel or None),
    }


def get_profile_by_username(conn, username, viewer_id=None):
    normalized = _normalize_username(username)
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM users WHERE LOWER(username) = %s", (normalized,))
        row = cur.fetchone()
        if not row:
            return None
        return get_public_profile(conn, row[0], viewer_id)


def get_profile_by_member_id(conn, member_id, viewer_id=None):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM profile_core WHERE member_id = %s", (member_id,))
        row = cur.fetchone()
        if not row:
            return None
        return get_public_profile(conn, row[0], viewer_id)


def update_profile(conn, user_id, data):
    allowed = {
        "first_name", "last_name", "bio", "age", "gender", "location",
        "latitude", "longitude", "avatar",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            val = data[k]
            if k == "bio":
                val = _sanitize(val, MAX_BIO)
            elif k in ("first_name", "last_name"):
                val = _sanitize(val, MAX_NAME)
            elif k == "location":
                val = _sanitize(val, MAX_LOCATION)
            updates.append(f"{k} = %s")
            params.append(val)
    if not updates:
        return False
    params.append(user_id)
    sql = f"UPDATE users SET {', '.join(updates)} WHERE id = %s RETURNING id"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone() is not None


def check_username_available(conn, username, exclude_user_id=None):
    normalized = _normalize_username(username)
    with conn.cursor() as cur:
        if exclude_user_id:
            cur.execute(
                "SELECT 1 FROM users WHERE LOWER(username) = %s AND id != %s",
                (normalized, exclude_user_id)
            )
        else:
            cur.execute("SELECT 1 FROM users WHERE LOWER(username) = %s", (normalized,))
        return cur.fetchone() is None


# ---------------------------------------------------------------------------
# 2. MEDIA
# ---------------------------------------------------------------------------

def get_photos(conn, user_id, include_hidden=False, media_type=None):
    from services.media_service import apply_media_urls
    where_parts = ["user_id = %s"]
    params = [user_id]
    if not include_hidden:
        where_parts.append("is_visible = TRUE")
        where_parts.append("moderation_status = 'approved'")
        # This read path is used for public profiles. Private/member-scoped
        # media requires an explicit viewer authorization path and must not
        # be exposed merely because it is approved.
        where_parts.append("COALESCE(visibility_level, 'public') = 'public'")
        where_parts.append("COALESCE(media_category, 'public') = 'public'")
    if media_type:
        where_parts.append("media_type = %s")
        params.append(media_type)
    where = " AND ".join(where_parts)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT id, file_url, thumb_url, caption, display_order, is_primary, is_visible, "
            f"moderation_status, visibility_level, mime_type, file_size_bytes, "
            f"media_type, media_category, storage_path, created_at, storage_bucket "
            f"FROM profile_media WHERE {where} ORDER BY display_order ASC, created_at ASC",
            tuple(params)
        )
        return [
            apply_media_urls(
                {"id": r[0], "file_url": r[1] or "", "thumb_url": r[2] or "",
                 "caption": r[3] or "", "display_order": r[4], "is_primary": r[5],
                 "is_visible": r[6], "moderation_status": r[7],
                 "visibility_level": r[8], "mime_type": r[9],
                 "file_size_bytes": r[10], "media_type": r[11],
                 "media_category": r[12], "storage_path": r[13], "created_at": r[14], "storage_bucket": r[15]})
            for r in cur.fetchall()
        ]


def add_media(conn, user_id, file_url, media_type="photo", caption="",
              visibility_level="public", mime_type="", file_size=0,
              media_category="public"):
    if media_type not in VALID_MEDIA_TYPES:
        return None
    if visibility_level not in VALID_VISIBILITY:
        visibility_level = "public"
    if media_type == "profile_photo":
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE profile_media SET is_primary = FALSE "
                "WHERE user_id = %s AND media_type = 'profile_photo'",
                (user_id,)
            )
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_media (user_id, file_url, media_type, media_category, "
            "caption, display_order, is_primary, visibility_level, mime_type, file_size_bytes, "
            "moderation_status) "
            "VALUES (%s, %s, %s, %s, %s, "
            "(SELECT COALESCE(MAX(display_order),0)+1 FROM profile_media WHERE user_id=%s), "
            "%s, %s, %s, %s, 'pending') RETURNING id",
            (user_id, file_url, media_type, media_category,
             _sanitize(caption, MAX_CAPTION), user_id,
             media_type == "profile_photo", visibility_level,
             mime_type, file_size)
        )
        row = cur.fetchone()
        return row[0] if row else None


def delete_media(conn, user_id, media_id):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_media WHERE id = %s AND user_id = %s RETURNING id",
            (media_id, user_id)
        )
        return cur.fetchone() is not None


def set_primary_media(conn, user_id, media_id):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE profile_media SET is_primary = FALSE WHERE user_id = %s",
            (user_id,)
        )
        cur.execute(
            "UPDATE profile_media SET is_primary = TRUE "
            "WHERE id = %s AND user_id = %s RETURNING id",
            (media_id, user_id)
        )
        return cur.fetchone() is not None


def reorder_media(conn, user_id, media_ids):
    media_ids = (media_ids or [])[:50]
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE profile_media SET display_order = %s WHERE id = %s AND user_id = %s",
            [(i, mid, user_id) for i, mid in enumerate(media_ids)]
        )
        return True


def add_photo(conn, user_id, photo_url, caption="", is_primary=False):
    return add_media(conn, user_id, photo_url, media_type="profile_photo",
                     caption=caption)


def delete_photo(conn, user_id, photo_id):
    return delete_media(conn, user_id, photo_id)


def set_primary_photo(conn, user_id, photo_id):
    return set_primary_media(conn, user_id, photo_id)


def reorder_photos(conn, user_id, photo_ids):
    return reorder_media(conn, user_id, photo_ids)


# ---------------------------------------------------------------------------
# 3. ALBUMS
# ---------------------------------------------------------------------------

def get_albums(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, name, description, visibility_level, display_order, created_at "
            "FROM profile_albums WHERE user_id = %s ORDER BY display_order",
            (user_id,)
        )
        return [
            {"id": r[0], "name": r[1], "description": r[2] or "",
             "visibility_level": r[3], "display_order": r[4], "created_at": r[5]}
            for r in cur.fetchall()
        ]


def create_album(conn, user_id, name, description="", visibility="public"):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_albums (user_id, name, description, visibility_level) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (user_id, _sanitize(name, 100), _sanitize(description, 500), visibility)
        )
        row = cur.fetchone()
        return row[0] if row else None


# ---------------------------------------------------------------------------
# 4. PROMPTS
# ---------------------------------------------------------------------------

def get_prompts(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, prompt_text, answer, sort_order, is_visible, created_at "
            "FROM profile_prompts WHERE user_id = %s ORDER BY sort_order ASC",
            (user_id,)
        )
        return [
            {"id": r[0], "prompt_text": r[1], "answer": r[2],
             "sort_order": r[3], "is_visible": r[4], "created_at": r[5]}
            for r in cur.fetchall()
        ]


def upsert_prompt(conn, user_id, prompt_id, prompt_text, answer):
    prompt_text = _sanitize(prompt_text, 200)
    answer = _sanitize(answer, 500)
    if not prompt_text or not answer:
        return None
    with conn.cursor() as cur:
        if prompt_id:
            cur.execute(
                "UPDATE profile_prompts SET prompt_text=%s, answer=%s, updated_at=NOW() "
                "WHERE id=%s AND user_id=%s RETURNING id",
                (prompt_text, answer, prompt_id, user_id)
            )
        else:
            cur.execute(
                "INSERT INTO profile_prompts (user_id, prompt_text, answer, sort_order) "
                "VALUES (%s, %s, %s, (SELECT COALESCE(MAX(sort_order),0)+1 "
                "FROM profile_prompts WHERE user_id=%s)) RETURNING id",
                (user_id, prompt_text, answer, user_id)
            )
        row = cur.fetchone()
        return row[0] if row else None


def delete_prompt(conn, user_id, prompt_id):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_prompts WHERE id = %s AND user_id = %s RETURNING id",
            (prompt_id, user_id)
        )
        return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# 5. INTERESTS
# ---------------------------------------------------------------------------

def get_user_interests(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT i.id, i.name, i.icon, i.category FROM interests i "
            "JOIN user_interests ui ON ui.interest_id = i.id "
            "WHERE ui.user_id = %s ORDER BY i.name",
            (user_id,)
        )
        return [{"id": r[0], "name": r[1], "icon": r[2] or "", "category": r[3]}
                for r in cur.fetchall()]


def get_all_interests(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT id, name, icon, category FROM interests ORDER BY category, name")
        return [{"id": r[0], "name": r[1], "icon": r[2] or "", "category": r[3]}
                for r in cur.fetchall()]


def set_user_interests(conn, user_id, interest_ids):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM user_interests WHERE user_id = %s", (user_id,))
        ids = (interest_ids or [])[:50]
        if ids:
            cur.executemany(
                "INSERT INTO user_interests (user_id, interest_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(user_id, iid) for iid in ids]
            )
    return True


def toggle_interest(conn, user_id, interest_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM user_interests WHERE user_id = %s AND interest_id = %s",
            (user_id, interest_id)
        )
        if cur.fetchone():
            cur.execute(
                "DELETE FROM user_interests WHERE user_id = %s AND interest_id = %s",
                (user_id, interest_id)
            )
            return False
        else:
            cur.execute(
                "INSERT INTO user_interests (user_id, interest_id) VALUES (%s, %s)",
                (user_id, interest_id)
            )
            return True


# ---------------------------------------------------------------------------
# 6. RELATIONSHIP GOALS
# ---------------------------------------------------------------------------

def get_profile_goals(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.id, r.slug, r.label, r.icon FROM ref_relationship_goals r "
            "JOIN profile_goals pg ON pg.goal_id = r.id "
            "WHERE pg.user_id = %s ORDER BY r.label",
            (user_id,)
        )
        return [{"id": r[0], "slug": r[1], "label": r[2], "icon": r[3]}
                for r in cur.fetchall()]


def set_profile_goals(conn, user_id, goal_ids):
    with conn.cursor() as cur:
        cur.execute("DELETE FROM profile_goals WHERE user_id = %s", (user_id,))
        ids = (goal_ids or [])[:12]
        if ids:
            cur.executemany(
                "INSERT INTO profile_goals (user_id, goal_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [(user_id, gid) for gid in ids]
            )
    return True


def get_all_goals(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT id, slug, label, icon FROM ref_relationship_goals ORDER BY label")
        return [{"id": r[0], "slug": r[1], "label": r[2], "icon": r[3]}
                for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# 7. LIFESTYLE
# ---------------------------------------------------------------------------

def get_lifestyle(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_lifestyle WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


def upsert_lifestyle(conn, user_id, data):
    allowed = {
        "smoking", "drinking", "fitness_level", "diet", "sleep_habits",
        "pets", "has_children", "wants_children", "political_views",
        "religious_involvement", "weekend_activities",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            val = data[k]
            if k in _ENUM_VALUES:
                val = _normalize_enum(val, k)
            updates.append(f"{k} = %s")
            params.append(val)
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_lifestyle (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


# ---------------------------------------------------------------------------
# 8. LOOKING-FOR
# ---------------------------------------------------------------------------

def get_looking_for(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_looking_for WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


_LOOKING_FOR_ARRAY_FIELDS = {
    "preferred_religions", "education_preferences", "languages",
    "relationship_types", "children_preference", "lifestyle_prefs",
    "interest_prefs", "personality_traits", "preferred_genders",
    "preferred_locations",
}


def upsert_looking_for(conn, user_id, data):
    allowed = {
        "min_age", "max_age", "max_distance_km", "min_height_cm", "max_height_cm",
        "preferred_religions", "education_preferences", "languages",
        "relationship_types", "children_preference", "lifestyle_prefs",
        "interest_prefs", "personality_traits", "preferred_genders",
        "preferred_locations",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            val = data[k]
            if k in _LOOKING_FOR_ARRAY_FIELDS:
                if isinstance(val, str):
                    val = [v.strip() for v in val.split(",") if v.strip()]
                if not val:
                    val = None
            updates.append(f"{k} = %s")
            params.append(val)
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_looking_for (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


# ---------------------------------------------------------------------------
# 9. PERSONALITY
# ---------------------------------------------------------------------------

def get_personality(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_personality WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


def upsert_personality(conn, user_id, data):
    allowed = {
        "mbti", "love_language", "attachment_style", "communication_style",
        "conflict_style", "introvert_extrovert", "emotional_intelligence",
        "adventure_level", "humor_style", "lifestyle_preferences",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            val = data[k]
            if k in _ENUM_VALUES:
                val = _normalize_enum(val, k)
            elif k in ("introvert_extrovert", "emotional_intelligence", "adventure_level"):
                try:
                    val = max(0, min(100, int(val)))
                except (TypeError, ValueError):
                    val = None
            updates.append(f"{k} = %s")
            params.append(val)
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_personality (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


# ---------------------------------------------------------------------------
# 10. PRIVACY
# ---------------------------------------------------------------------------

def get_privacy(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_privacy WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return {
        "show_age": True, "show_location": True, "show_online_status": True,
        "show_last_active": True, "show_profile_views": True,
        "show_premium_badge": True, "show_verified_badge": True,
        "searchable": True, "discoverable": True, "allow_messages": "matches",
    }


def get_privacy_v2(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_privacy_v2 WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    defaults = {}
    for field in [
        "profile_visibility", "online_status_vis", "last_seen_vis",
        "distance_vis", "age_vis", "dob_vis", "photos_vis", "videos_vis",
        "stories_vis", "voice_intro_vis", "phone_vis", "email_vis",
        "social_links_vis", "read_receipts_vis", "employer_vis",
        "school_vis", "religion_vis", "travel_details_vis", "relationship_tl_vis",
    ]:
        defaults[field] = "public" if field in ("profile_visibility", "age_vis", "photos_vis", "stories_vis") else "members"
    defaults["dob_vis"] = "nobody"
    defaults["phone_vis"] = "nobody"
    defaults["email_vis"] = "nobody"
    return defaults


def update_privacy(conn, user_id, data):
    allowed = {
        "show_age", "show_location", "show_online_status", "show_last_active",
        "show_profile_views", "show_premium_badge", "show_verified_badge",
        "searchable", "discoverable", "allow_messages",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            updates.append(f"{k} = %s")
            params.append(data[k])
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_privacy (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


def update_privacy_v2(conn, user_id, data):
    allowed = {
        "profile_visibility", "online_status_vis", "last_seen_vis",
        "distance_vis", "age_vis", "dob_vis", "photos_vis", "videos_vis",
        "stories_vis", "voice_intro_vis", "phone_vis", "email_vis",
        "social_links_vis", "read_receipts_vis", "employer_vis",
        "school_vis", "religion_vis", "travel_details_vis", "relationship_tl_vis",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            val = data[k]
            if val not in VALID_VISIBILITY:
                val = "members"
            updates.append(f"{k} = %s")
            params.append(val)
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_privacy_v2 (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


# ---------------------------------------------------------------------------
# 11. BLOCKING / REPORTING
# ---------------------------------------------------------------------------

def is_blocked(conn, blocker_id, blocked_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_blocked WHERE blocker_id = %s AND blocked_id = %s",
            (blocker_id, blocked_id)
        )
        return cur.fetchone() is not None


def block_user(conn, blocker_id, blocked_id, reason=""):
    if blocker_id == blocked_id:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_blocked (blocker_id, blocked_id, reason) "
            "VALUES (%s, %s, %s) ON CONFLICT (blocker_id, blocked_id) DO NOTHING",
            (blocker_id, blocked_id, _sanitize(reason, 500))
        )
        cur.execute(
            "DELETE FROM profile_blocked WHERE blocker_id = %s AND blocked_id = %s",
            (blocked_id, blocker_id)
        )
    log_moderation(conn, blocker_id, "block_user",
                   details={"blocked_id": blocked_id, "reason": reason})
    return True


def unblock_user(conn, blocker_id, blocked_id):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_blocked WHERE blocker_id = %s AND blocked_id = %s RETURNING id",
            (blocker_id, blocked_id)
        )
        return cur.fetchone() is not None


def get_blocked_users(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pb.blocked_id, u.username, u.avatar, pb.created_at "
            "FROM profile_blocked pb JOIN users u ON u.id = pb.blocked_id "
            "WHERE pb.blocker_id = %s ORDER BY pb.created_at DESC",
            (user_id,)
        )
        return [
            {"id": r[0], "username": r[1], "avatar": r[2] or "", "blocked_at": r[3]}
            for r in cur.fetchall()
        ]


def report_user(conn, reporter_id, reported_id, reason, details=""):
    if reporter_id == reported_id:
        return None
    if reason not in VALID_REPORT_REASONS:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_reports (reporter_id, reported_id, reason, details) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (reporter_id, reported_id, reason, _sanitize(details, 1000))
        )
        row = cur.fetchone()
        cur.execute(
            "UPDATE profile_moderation SET report_count = report_count + 1 "
            "WHERE user_id = %s",
            (reported_id,)
        )
        return row[0] if row else None


# ---------------------------------------------------------------------------
# 12a. MODERATION / SUPPORT HANDOFF
#
# Reports are persisted by report_user above. The moderator inbox itself is a
# separate scoped feature (moderator role + admin dashboard). These service
# helpers are the real, DB-backed handoff point permissioned callers will use:
# they only ever touch profile_reports/profile_moderation_log rows.
# ---------------------------------------------------------------------------

REPORT_STATUSES = ("pending", "open", "resolved", "dismissed")


def list_open_reports(conn, limit=100):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.id, r.reporter_id, r.reported_id, r.reason, r.details, "
            "r.status, r.created_at, "
            "rep.username AS reporter_username, "
            "rep2.username AS reported_username "
            "FROM profile_reports r "
            "LEFT JOIN users rep ON rep.id = r.reporter_id "
            "LEFT JOIN users rep2 ON rep2.id = r.reported_id "
            "WHERE r.status IN ('pending', 'open') "
            "ORDER BY r.created_at DESC LIMIT %s",
            (limit,)
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def update_report_status(conn, report_id, status, moderator_id):
    if status not in REPORT_STATUSES:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "SELECT reported_id FROM profile_reports WHERE id = %s",
            (report_id,)
        )
        row = cur.fetchone()
        if not row:
            return False
        reported_id = row[0]
        cur.execute(
            "UPDATE profile_reports SET status = %s, reviewed_at = NOW() "
            "WHERE id = %s RETURNING id",
            (status, report_id)
        )
        if not cur.fetchone():
            return False
        cur.execute(
            "INSERT INTO profile_moderation_log (user_id, action, performed_by, reason) "
            "VALUES (%s, %s, %s, %s)",
            (reported_id, "report_" + status, moderator_id, f"report {report_id}")
        )
        return True


# ---------------------------------------------------------------------------
# 12. SOCIAL ACTIONS (like, follow, wave)
# ---------------------------------------------------------------------------

def like_profile(conn, liker_id, liked_id):
    if liker_id == liked_id:
        return False, "self"
    if is_blocked(conn, liked_id, liker_id):
        return False, "blocked"
    is_liking = True
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_likes WHERE liker_id = %s AND liked_id = %s",
            (liker_id, liked_id)
        )
        if cur.fetchone():
            cur.execute(
                "DELETE FROM profile_likes WHERE liker_id = %s AND liked_id = %s",
                (liker_id, liked_id)
            )
            return False, "unliked"
        else:
            cur.execute(
                "INSERT INTO profile_likes (liker_id, liked_id) VALUES (%s, %s)",
                (liker_id, liked_id)
            )
    try:
        from services.notification_service import create_notification
        with conn.cursor() as c2:
            c2.execute("SELECT username FROM users WHERE id = %s", (liker_id,))
            row = c2.fetchone()
            uname = row[0] if row else "someone"
        create_notification(conn, liked_id, "like",
                            f"{uname} liked your profile",
                            actor_id=liker_id,
                            link_url=f"/profile/@{uname}")
    except Exception as e:
        logger.debug("Like notification failed: %s", e)
    return True, "liked"


def is_liked(conn, liker_id, liked_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_likes WHERE liker_id = %s AND liked_id = %s",
            (liker_id, liked_id)
        )
        return cur.fetchone() is not None


def follow_user(conn, follower_id, following_id):
    from services.follow_service import request_follow
    return request_follow(conn, follower_id, following_id)


def unfollow_user(conn, follower_id, following_id):
    from services.follow_service import unfollow
    return unfollow(conn, follower_id, following_id)


def is_following(conn, follower_id, following_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_follows WHERE follower_id = %s AND following_id = %s",
            (follower_id, following_id)
        )
        return cur.fetchone() is not None


def get_follow_counts(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM profile_follows WHERE following_id = %s), "
            "(SELECT COUNT(*) FROM profile_follows WHERE follower_id = %s)",
            (user_id, user_id),
        )
        followers, following = cur.fetchone()
    return {"followers": followers, "following": following}


def get_followers(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, pf.created_at "
            "FROM profile_follows pf JOIN users u ON u.id = pf.follower_id "
            "WHERE pf.following_id = %s ORDER BY pf.created_at DESC LIMIT %s OFFSET %s",
            (user_id, limit, offset)
        )
        return [
            {"id": r[0], "username": r[1], "first_name": r[2] or "",
             "last_name": r[3] or "", "avatar": r[4] or "", "followed_at": r[5]}
            for r in cur.fetchall()
        ]


def get_following(conn, user_id, limit=50, offset=0):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, pf.created_at "
            "FROM profile_follows pf JOIN users u ON u.id = pf.following_id "
            "WHERE pf.follower_id = %s ORDER BY pf.created_at DESC LIMIT %s OFFSET %s",
            (user_id, limit, offset)
        )
        return [
            {"id": r[0], "username": r[1], "first_name": r[2] or "",
             "last_name": r[3] or "", "avatar": r[4] or "", "followed_at": r[5]}
            for r in cur.fetchall()
        ]


def wave_user(conn, sender_id, receiver_id):
    if sender_id == receiver_id:
        return False, "self"
    if is_blocked(conn, receiver_id, sender_id):
        return False, "blocked"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_waves WHERE sender_id = %s AND receiver_id = %s",
            (sender_id, receiver_id)
        )
        if cur.fetchone():
            return False, "already_waved"
        cur.execute(
            "INSERT INTO profile_waves (sender_id, receiver_id) VALUES (%s, %s)",
            (sender_id, receiver_id)
        )
    try:
        from services.notification_service import create_notification
        with conn.cursor() as c2:
            c2.execute("SELECT username FROM users WHERE id = %s", (sender_id,))
            row = c2.fetchone()
            uname = row[0] if row else "someone"
        create_notification(conn, receiver_id, "wave",
                            f"{uname} waved at you!",
                            actor_id=sender_id,
                            link_url=f"/profile/@{uname}")
    except Exception as e:
        logger.debug("Wave notification failed: %s", e)
    return True, "waved"


# ---------------------------------------------------------------------------
# 13. ANALYTICS
# ---------------------------------------------------------------------------

def record_profile_view(conn, viewer_id, viewed_id, source="browse", duration=0):
    if viewer_id and viewer_id == viewed_id:
        return None
    from services.privacy_service import _is_any_blocked
    if _is_any_blocked(conn, viewed_id, viewer_id):
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_views (viewer_id, viewed_id, view_duration, source) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (viewer_id, viewed_id, duration, source)
        )
        row = cur.fetchone()
        return row[0] if row else None


def get_profile_viewers(conn, user_id, limit=20):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pv.viewer_id, u.username, u.avatar, pv.created_at "
            "FROM profile_views pv JOIN users u ON u.id = pv.viewer_id "
            "WHERE pv.viewed_id = %s ORDER BY pv.created_at DESC LIMIT %s",
            (user_id, limit)
        )
        return [
            {"id": r[0], "username": r[1], "avatar": r[2] or "", "viewed_at": r[3]}
            for r in cur.fetchall()
        ]


def get_view_count(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM profile_views WHERE viewed_id = %s", (user_id,))
        return cur.fetchone()[0]


def get_view_stats(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DATE(created_at) as day, COUNT(*) as cnt "
            "FROM profile_views WHERE viewed_id = %s "
            "AND created_at > NOW() - INTERVAL '30 days' "
            "GROUP BY day ORDER BY day",
            (user_id,)
        )
        return [{"date": str(r[0]), "count": r[1]} for r in cur.fetchall()]


def get_analytics_summary(conn, user_id):
    stats = {}
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM profile_views WHERE viewed_id = %s", (user_id,))
        stats["total_views"] = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM profile_likes WHERE liked_id = %s", (user_id,))
        stats["likes_received"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM profile_follows WHERE following_id = %s", (user_id,))
        stats["followers"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(DISTINCT viewer_id) FROM profile_views "
            "WHERE viewed_id = %s AND created_at > NOW() - INTERVAL '7 days'", (user_id,))
        stats["weekly_viewers"] = cur.fetchone()[0]
        cur.execute(
            "SELECT COUNT(*) FROM profile_views "
            "WHERE viewed_id = %s AND created_at > NOW() - INTERVAL '30 days'", (user_id,))
        stats["monthly_views"] = cur.fetchone()[0]
    stats["profile_strength"] = calculate_completion(conn, user_id)
    return stats


# ---------------------------------------------------------------------------
# 14. SESSIONS / SECURITY
# ---------------------------------------------------------------------------

def get_active_sessions(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, ip_address, user_agent, location, is_active, last_activity, created_at "
            "FROM profile_sessions WHERE user_id = %s ORDER BY last_activity DESC",
            (user_id,)
        )
        return [
            {"id": r[0], "ip_address": r[1] or "", "user_agent": r[2] or "",
             "location": r[3] or "", "is_active": r[4], "last_activity": r[5], "created_at": r[6]}
            for r in cur.fetchall()
        ]


def revoke_session(conn, user_id, session_id):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE profile_sessions SET is_active = FALSE "
            "WHERE id = %s AND user_id = %s RETURNING id",
            (session_id, user_id)
        )
        return cur.fetchone() is not None


def revoke_all_sessions(conn, user_id, except_token=None):
    with conn.cursor() as cur:
        if except_token:
            cur.execute(
                "UPDATE profile_sessions SET is_active = FALSE "
                "WHERE user_id = %s AND session_token != %s",
                (user_id, except_token)
            )
        else:
            cur.execute(
                "UPDATE profile_sessions SET is_active = FALSE WHERE user_id = %s",
                (user_id,)
            )
    return True


def get_devices(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, device_name, device_type, os, browser, is_trusted, last_seen_at, created_at "
            "FROM profile_devices WHERE user_id = %s ORDER BY last_seen_at DESC",
            (user_id,)
        )
        return [
            {"id": str(r[0]), "device_name": r[1] or "", "device_type": r[2] or "",
             "os": r[3] or "", "browser": r[4] or "", "is_trusted": r[5],
             "last_seen_at": r[6], "created_at": r[7]}
            for r in cur.fetchall()
        ]


def get_login_history(conn, user_id, limit=20):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, ip_address, user_agent, location, login_method, success, created_at "
            "FROM profile_login_history WHERE user_id = %s "
            "ORDER BY created_at DESC LIMIT %s",
            (user_id, limit)
        )
        return [
            {"id": str(r[0]), "ip_address": r[1] or "", "user_agent": r[2] or "",
             "location": r[3] or "", "login_method": r[4] or "",
             "success": r[5], "created_at": r[6]}
            for r in cur.fetchall()
        ]


def get_security_events(conn, user_id, limit=20):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, event_type, ip_address, created_at "
            "FROM profile_security_events WHERE user_id = %s "
            "ORDER BY created_at DESC LIMIT %s",
            (user_id, limit)
        )
        return [
            {"id": str(r[0]), "event_type": r[1], "ip_address": r[2] or "",
             "created_at": r[3]}
            for r in cur.fetchall()
        ]


# ---------------------------------------------------------------------------
# 15. ONBOARDING
# ---------------------------------------------------------------------------

def get_onboarding(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_onboarding WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


def update_onboarding(conn, user_id, data):
    allowed = {
        "step", "photo_uploaded", "bio_added", "interests_selected",
        "prompts_completed", "location_set", "completed",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            updates.append(f"{k} = %s")
            params.append(data[k])
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_onboarding (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


def create_onboarding(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_onboarding (user_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (user_id,)
        )
    return True


# ---------------------------------------------------------------------------
# 16. COMPLETION CALCULATION
# ---------------------------------------------------------------------------

def _completion_counts(conn, user_id):
    """One round-trip fetch of every count used by the completion score /
    breakdown to avoid ~15 sequential queries per profile page load."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM profile_media WHERE user_id = %s AND is_visible = TRUE),
              (SELECT COUNT(*) FROM profile_media WHERE user_id = %s AND is_visible = TRUE AND media_type = 'photo'),
              (SELECT COUNT(*) FROM profile_photos WHERE user_id = %s AND is_primary = TRUE),
              (SELECT COUNT(*) FROM profile_prompts WHERE user_id = %s AND is_visible = TRUE),
              (SELECT COUNT(*) FROM user_interests WHERE user_id = %s),
              (SELECT COUNT(*) FROM profile_goals WHERE user_id = %s),
              (SELECT COUNT(*) FROM profile_lifestyle WHERE user_id = %s),
              (SELECT COUNT(*) FROM profile_looking_for WHERE user_id = %s),
              (SELECT COUNT(*) FROM profile_personality WHERE user_id = %s)
            """,
            (user_id, user_id, user_id, user_id, user_id, user_id, user_id, user_id, user_id),
        )
        return cur.fetchone()


def _completion_score(profile, core, counts):
    media_count, photo_count, primary_count, prompt_count, interest_count, \
        goal_count, lifestyle_count, looking_for_count, personality_count = counts
    score = 0
    if profile.get("first_name"):
        score += 12
    if profile.get("bio") and len(profile["bio"]) > 10:
        score += 15
    if profile.get("age"):
        score += 8
    if profile.get("gender"):
        score += 8
    if profile.get("avatar"):
        score += 7
    if core:
        if core.get("pronouns"):
            score += 3
        if core.get("occupation"):
            score += 5
        if core.get("education_level"):
            score += 5
    if media_count >= 1:
        score += 5
    if media_count >= 3:
        score += 3
    if prompt_count >= 1:
        score += 5
    if prompt_count >= 3:
        score += 3
    if interest_count >= 3:
        score += 5
    if interest_count >= 5:
        score += 3
    if goal_count >= 1:
        score += 3
    if primary_count >= 1:
        score += 3
    if lifestyle_count >= 1:
        score += 3
    if looking_for_count >= 1:
        score += 3
    if personality_count >= 1:
        score += 3
    return min(score, 100)


def calculate_completion(conn, user_id, persist=True):
    profile = get_full_profile(conn, user_id)
    if not profile:
        return 0
    core = get_core_profile(conn, user_id)
    final = _completion_score(profile, core, _completion_counts(conn, user_id))
    if persist:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET profile_completion = %s WHERE id = %s",
                (final, user_id)
            )
    return final


# ---------------------------------------------------------------------------
# 17. SOCIAL LINKS
# ---------------------------------------------------------------------------

def get_social_links(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, platform, url, username, verified, display_order "
            "FROM profile_social_links WHERE user_id = %s "
            "ORDER BY display_order",
            (user_id,)
        )
        return [
            {"id": str(r[0]), "platform": r[1], "url": r[2],
             "username": r[3] or "", "verified": r[4], "display_order": r[5]}
            for r in cur.fetchall()
        ]


def add_social_link(conn, user_id, platform, url, username=""):
    if platform not in VALID_SOCIAL_PLATFORMS:
        return None
    url = _sanitize(url, MAX_URL)
    if not url:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_social_links (user_id, platform, url, username) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (user_id, platform) DO UPDATE SET url=%s, username=%s "
            "RETURNING id",
            (user_id, platform, url, username, url, username)
        )
        row = cur.fetchone()
        return str(row[0]) if row else None


def remove_social_link(conn, user_id, link_id):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_social_links WHERE id = %s AND user_id = %s RETURNING id",
            (link_id, user_id)
        )
        return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# 18. TIMELINE / TRAVEL
# ---------------------------------------------------------------------------

def get_timeline(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, event_type, event_label, event_date, event_notes, is_visible "
            "FROM profile_timeline WHERE user_id = %s ORDER BY event_date DESC",
            (user_id,)
        )
        return [
            {"id": str(r[0]), "event_type": r[1], "event_label": r[2] or "",
             "event_date": str(r[3]) if r[3] else None, "event_notes": r[4] or "",
             "is_visible": r[5]}
            for r in cur.fetchall()
        ]


def add_timeline_event(conn, user_id, event_type, label="", date=None, notes="", visible=True):
    if event_type not in VALID_TIMELINE_EVENTS:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_timeline (user_id, event_type, event_label, event_date, event_notes, is_visible) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (user_id, event_type, _sanitize(label, 200), date,
             _sanitize(notes, 1000), visible)
        )
        row = cur.fetchone()
        return str(row[0]) if row else None


def get_travel(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_travel WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            cols = [d[0] for d in cur.description]
            return dict(zip(cols, row))
    return None


def upsert_travel(conn, user_id, data):
    allowed = {
        "visited_countries", "dream_destinations", "current_location",
        "current_travel", "travel_plans", "travel_partner_wanted",
    }
    updates = []
    params = []
    for k in allowed:
        if k in data:
            updates.append(f"{k} = %s")
            params.append(data[k])
    if not updates:
        return False
    updates.append("updated_at = NOW()")
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO profile_travel (user_id, {', '.join(k for k in allowed if k in data)}, updated_at) "
            f"VALUES (%s, {', '.join(['%s'] * len([k for k in allowed if k in data]))}, NOW()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {', '.join(updates)}",
            [user_id] + params + params
        )
    return True


# ---------------------------------------------------------------------------
# 19. BADGES
# ---------------------------------------------------------------------------

def get_user_badges(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT rb.slug, rb.label, rb.description, rb.icon, rb.tier, pb.granted_at "
            "FROM profile_badges pb JOIN ref_badges rb ON rb.id = pb.badge_id "
            "WHERE pb.user_id = %s AND pb.is_active = TRUE ORDER BY rb.tier, rb.label",
            (user_id,)
        )
        return [
            {"slug": r[0], "label": r[1], "description": r[2],
             "icon": r[3], "tier": r[4], "granted_at": r[5]}
            for r in cur.fetchall()
        ]


# ---------------------------------------------------------------------------
# 20. VERIFICATION
# ---------------------------------------------------------------------------

def get_verification_records(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, verification_type, status, provider, created_at, reviewed_at "
            "FROM profile_verification WHERE user_id = %s "
            "ORDER BY created_at DESC",
            (user_id,)
        )
        return [
            {"id": str(r[0]), "verification_type": r[1], "status": r[2],
             "provider": r[3] or "", "created_at": r[4], "reviewed_at": r[5]}
            for r in cur.fetchall()
        ]


# ---------------------------------------------------------------------------
# 21. WALLET SUMMARY
# ---------------------------------------------------------------------------

def get_wallet_summary(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT coins, diamonds FROM wallet WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            return {"coins": row[0] or 0, "diamonds": row[1] or 0, "available": True}
    return {"coins": 0, "diamonds": 0, "available": False}


# ---------------------------------------------------------------------------
# 22. MODERATION (admin-only)
# ---------------------------------------------------------------------------

def get_moderation_status(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT account_status, verification_status, risk_score, report_count, "
            "appeal_status, kyc_status, warning_count, ban_count "
            "FROM profile_moderation WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if row:
            return {
                "account_status": row[0], "verification_status": row[1],
                "risk_score": row[2], "report_count": row[3],
                "appeal_status": row[4], "kyc_status": row[5],
                "warning_count": row[6], "ban_count": row[7],
            }
    return {
        "account_status": "active", "verification_status": "unverified",
        "risk_score": 0, "report_count": 0, "appeal_status": "none",
        "kyc_status": "not_started", "warning_count": 0, "ban_count": 0,
    }


# ---------------------------------------------------------------------------
# 23. QR TOKENS
# ---------------------------------------------------------------------------

def generate_qr_token(conn, user_id, token_type="login"):
    token = secrets.token_urlsafe(32)
    expires = datetime.utcnow() + timedelta(hours=24)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_qr_tokens (user_id, token, token_type, expires_at) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (user_id, token, token_type, expires)
        )
        row = cur.fetchone()
        return {"token": token, "id": row[0] if row else None, "expires_at": expires}


def verify_qr_token(conn, token):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, token_type, is_used, expires_at "
            "FROM profile_qr_tokens WHERE token = %s",
            (token,)
        )
        row = cur.fetchone()
        if not row:
            return None
        if row[3]:
            return None
        if row[4] and row[4] < datetime.utcnow():
            return None
        cur.execute(
            "UPDATE profile_qr_tokens SET is_used = TRUE WHERE id = %s", (row[0],))
        return {"user_id": row[1], "token_type": row[2]}


# ---------------------------------------------------------------------------
# 24. QR CODE GENERATION (public profile URL)
# ---------------------------------------------------------------------------

def get_profile_canonical_url(username):
    """Return the canonical public profile URL for a given username.

    This is a convenience fallback. Prefer computing the URL via
    Flask's ``url_for('profile_bp.profile_public', username=..., _external=True)``
    in route handlers so the domain matches the running environment.
    """
    return f"{PUBLIC_BASE_URL}/profile/@{_normalize_username(username)}"


def generate_profile_qr_svg(url, scale=8):
    """Generate an inline SVG QR code for the given URL."""
    import segno
    qr = segno.make(url, error="M")
    return qr.svg_inline(scale=scale, dark="#1a1a2e", light="#ffffff")


def generate_profile_qr_png_bytes(url, scale=10):
    """Generate PNG bytes for a QR code encoding the given URL."""
    import segno
    from io import BytesIO
    qr = segno.make(url, error="M")
    buf = BytesIO()
    qr.save(buf, kind="png", scale=scale, dark="#1a1a2e", light="#ffffff")
    return buf.getvalue()


def generate_profile_qr_svg_str(url, scale=8):
    """Return raw SVG string (not inline) for download."""
    import segno
    from io import BytesIO
    qr = segno.make(url, error="M")
    buf = BytesIO()
    qr.save(buf, kind="svg", scale=scale, dark="#1a1a2e", light="#ffffff")
    return buf.getvalue()


def can_share_qr(conn, user_id):
    """Check whether the user profile is eligible for QR sharing.

    A profile is eligible when the account is active and visibility is public.
    Returns (eligible, reason) where reason is None or a string like
    'suspended' / 'private'.
    """
    if not is_account_active(conn, user_id):
        return False, "suspended"
    privacy = get_privacy_v2(conn, user_id)
    visibility = privacy.get("profile_visibility", "public")
    if visibility != "public":
        return False, "private"
    return True, None


# ---------------------------------------------------------------------------
# 25. ACCOUNT STATUS CHECK

# ---------------------------------------------------------------------------

def is_account_active(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT account_status FROM profile_moderation WHERE user_id = %s",
            (user_id,))
        row = cur.fetchone()
        if not row:
            return True
        return row[0] in ("active", "under_review")


def is_profile_visible_to(conn, target_id, viewer_id):
    """Compatibility entry point for the canonical profile privacy policy."""
    from services.privacy_service import can_view_profile
    return can_view_profile(conn, target_id, viewer_id)


def completion_breakdown(conn, user_id):
    """Real, per-category profile-completion breakdown.

    Each category resolves against actual persisted data for the given user
    (never hardcoded values). The overall total mirrors
    calculate_completion() so the UI shows one consistent number.
    """
    profile = get_full_profile(conn, user_id)
    if not profile:
        return {"overall": 0, "done": 0, "total": 0, "missing": []}
    core = get_core_profile(conn, user_id) or {}
    media_count, photo_count, _primary, prompt_count, interest_count, \
        goal_count, lifestyle_count, looking_for_count, personality_count = \
        _completion_counts(conn, user_id)

    categories = [
        {
            "key": "photo", "label": "Add a profile photo",
            "url": "/profile/media", "done": bool(profile.get("avatar")) or bool(photo_count),
        },
        {
            "key": "basics", "label": "Add your age and gender",
            "url": "/profile/edit", "done": bool(profile.get("age")) and bool(profile.get("gender")),
        },
        {
            "key": "about", "label": "Write a short bio",
            "url": "/profile/edit", "done": bool(profile.get("bio")) and len(profile.get("bio", "")) > 10,
        },
        {
            "key": "goals", "label": "Set your relationship goals",
            "url": "/profile/edit", "done": goal_count > 0,
        },
        {
            "key": "interests", "label": "Add at least 3 interests",
            "url": "/profile/edit", "done": interest_count >= 3,
        },
        {
            "key": "lifestyle", "label": "Share your lifestyle",
            "url": "/profile/edit", "done": lifestyle_count > 0,
        },
        {
            "key": "looking_for", "label": "Describe what you are looking for",
            "url": "/profile/edit", "done": looking_for_count > 0,
        },
        {
            "key": "personality", "label": "Add personality details",
            "url": "/profile/edit", "done": personality_count > 0,
        },
        {
            "key": "media", "label": "Upload at least one photo",
            "url": "/profile/media", "done": media_count > 0,
        },
        {
            "key": "icebreakers", "label": "Answer an icebreaker prompt",
            "url": "/profile/edit", "done": prompt_count > 0,
        },
    ]
    done = sum(1 for c in categories if c["done"])
    missing = [c for c in categories if not c["done"]]
    overall = _completion_score(
        profile, core,
        (media_count, photo_count, _primary, prompt_count, interest_count,
         goal_count, lifestyle_count, looking_for_count, personality_count),
    )
    return {
        "overall": overall,
        "done": done,
        "total": len(categories),
        "missing": missing,
    }
