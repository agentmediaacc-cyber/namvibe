"""
NamVibe Privacy Service
Centralized privacy decision engine for all profile data access.

Visibility modes (from profile_privacy_v2):
  'public'   - anyone (including anonymous)
  'members'  - logged-in users only
  'matches'  - mutual matches only
  'friends'  - accepted friends
  'nobody'   - owner only
"""
import logging

logger = logging.getLogger("namvibe.privacy")

FIELD_PRIVACY_MAP = {
    "profile":            "profile_visibility",
    "online_status":      "online_status_vis",
    "last_seen":          "last_seen_vis",
    "distance":           "distance_vis",
    "location":           "distance_vis",
    "latitude":           "distance_vis",
    "longitude":          "distance_vis",
    "country":            "distance_vis",
    "region":             "distance_vis",
    "city":               "distance_vis",
    "age":                "age_vis",
    "date_of_birth":      "dob_vis",
    "dob":                "dob_vis",
    "photos":             "photos_vis",
    "videos":             "videos_vis",
    "stories":            "stories_vis",
    "voice_intro":        "voice_intro_vis",
    "phone":              "phone_vis",
    "email":              "email_vis",
    "social_links":       "social_links_vis",
    "read_receipts":      "read_receipts_vis",
    "employer":           "employer_vis",
    "occupation":         "employer_vis",
    "school":             "school_vis",
    "education_level":    "school_vis",
    "religion":           "religion_vis",
    "travel_details":     "travel_details_vis",
    "travel":             "travel_details_vis",
    "relationship_timeline": "relationship_tl_vis",
    "timeline":           "relationship_tl_vis",
}


def _evaluate_visibility(conn, mode, target_id, viewer_id):
    if mode == "public":
        return True
    if mode == "nobody" or not viewer_id:
        return False
    if mode not in {"members", "friends", "matches"}:
        return False
    from services.authz_service import member_access
    if not member_access(conn, viewer_id)[0]:
        return False
    if mode == "members":
        return True
    if mode == "friends":
        from services.friend_service import are_friends
        return are_friends(conn, target_id, viewer_id)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM matches WHERE "
            "(user_id_1 = %s AND user_id_2 = %s) OR "
            "(user_id_1 = %s AND user_id_2 = %s) LIMIT 1",
            (viewer_id, target_id, target_id, viewer_id),
        )
        return cur.fetchone() is not None


def _get_privacy_dict(conn, target_id):
    from services.profile_service import get_privacy_v2
    return get_privacy_v2(conn, target_id)


def _get_moderation_status(conn, target_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.account_status, pm.account_status FROM users u "
            "LEFT JOIN profile_moderation pm ON pm.user_id = u.id "
            "WHERE u.id = %s", (target_id,))
        row = cur.fetchone()
    if not row:
        return "deleted"
    if row[0] not in (None, "active", "registered", "verified"):
        return row[0]
    return row[1] or "active"


def _is_any_blocked(conn, user_a, user_b):
    if user_a is None or user_b is None:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS(SELECT 1 FROM profile_blocked "
            "WHERE (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s))",
            (user_a, user_b, user_b, user_a))
        row = cur.fetchone()
        return row[0] if row else False


def get_profile_field_access(conn, target_id, viewer_id, field_names):
    """Resolve profile and field audiences once for a batch of media reads."""
    fields = tuple(dict.fromkeys(field_names))
    if viewer_id is not None and viewer_id == target_id:
        return {field: True for field in fields}
    denied = {field: False for field in fields}
    from services.authz_service import feature_access
    from services.read_group import together
    moderation, blocked, access, priv = together(conn,
        lambda db: _get_moderation_status(db,target_id),
        lambda db: _is_any_blocked(db,target_id,viewer_id),
        lambda db: feature_access(db,target_id),
        lambda db: _get_privacy_dict(db,target_id))
    if moderation not in ("active","under_review") or blocked:
        return denied
    allowed, _, state = access
    # Verified members may expose explicitly public fields during optional profile setup.
    from services.authz_service import basic_social
    if not allowed and not ((basic_social(state) or state.get("state") == "ONBOARDING_REQUIRED")
                            and priv.get("profile_visibility") == "public"):
        return denied
    modes = {"profile_visibility": priv.get("profile_visibility", "public")}
    for field in fields:
        key = FIELD_PRIVACY_MAP.get(field, "profile_visibility")
        modes[key] = priv.get(key, "public")
    decisions = {
        mode: _evaluate_visibility(conn, mode, target_id, viewer_id)
        for mode in set(modes.values())
    }
    if not decisions[modes["profile_visibility"]]:
        return denied
    return {
        field: decisions[modes[FIELD_PRIVACY_MAP.get(field, "profile_visibility")]]
        for field in fields
    }


def can_view_field(conn, target_id, viewer_id, field_name):
    return get_profile_field_access(conn, target_id, viewer_id, [field_name])[field_name]


def can_view_profile(conn, target_id, viewer_id):
    return can_view_field(conn, target_id, viewer_id, "profile")


def get_visible_profile(conn, target_id, viewer_id):
    from services.profile_service import (
        get_full_profile, get_core_profile, get_photos, get_user_interests,
        get_prompts, get_profile_goals, get_user_badges, get_lifestyle,
        get_personality, get_looking_for, get_social_links, get_timeline,
        get_travel, get_wallet_summary, get_verification_records,
        get_follow_counts, is_following, is_liked as is_liked_func,
    )
    if not can_view_profile(conn, target_id, viewer_id):
        return None

    profile = get_full_profile(conn, target_id)
    if not profile:
        return None

    core = get_core_profile(conn, target_id)
    privacy = _get_privacy_dict(conn, target_id)

    for sensitive in ("email",):
        profile.pop(sensitive, None)

    if not can_view_field(conn, target_id, viewer_id, "age"):
        profile.pop("age", None)
    if not can_view_field(conn, target_id, viewer_id, "distance"):
        profile.pop("location", None)
        profile.pop("latitude", None)
        profile.pop("longitude", None)
    if not can_view_field(conn, target_id, viewer_id, "online_status"):
        profile.pop("is_online", None)
    if not can_view_field(conn, target_id, viewer_id, "last_seen"):
        profile.pop("last_active", None)

    if core:
        if not can_view_field(conn, target_id, viewer_id, "dob"):
            core.pop("date_of_birth", None)
        if not can_view_field(conn, target_id, viewer_id, "employer"):
            core.pop("occupation", None)
            core.pop("employer", None)
        if not can_view_field(conn, target_id, viewer_id, "school"):
            core.pop("school", None)
            core.pop("education_level", None)
        if not can_view_field(conn, target_id, viewer_id, "religion"):
            core.pop("religion", None)

    from services.media_service import get_visible_media
    photos = get_visible_media(conn, target_id, viewer_id)
    prompts = get_prompts(conn, target_id)
    interests = get_user_interests(conn, target_id)
    goals = get_profile_goals(conn, target_id)
    badges = get_user_badges(conn, target_id)
    lifestyle = get_lifestyle(conn, target_id) if can_view_field(conn, target_id, viewer_id, "profile") else None
    personality = get_personality(conn, target_id) if can_view_field(conn, target_id, viewer_id, "profile") else None
    looking_for = get_looking_for(conn, target_id) if viewer_id == target_id else None

    social_links = get_social_links(conn, target_id) if can_view_field(conn, target_id, viewer_id, "social_links") else []
    timeline = get_timeline(conn, target_id) if can_view_field(conn, target_id, viewer_id, "timeline") else []
    travel = get_travel(conn, target_id) if can_view_field(conn, target_id, viewer_id, "travel") else None

    wallet = get_wallet_summary(conn, target_id) if viewer_id == target_id else {"available": True}
    verification = get_verification_records(conn, target_id) if viewer_id == target_id else []
    follow_counts = get_follow_counts(conn, target_id)

    is_liked = False
    is_following_val = False
    if viewer_id and viewer_id != target_id:
        is_liked = is_liked_func(conn, viewer_id, target_id)
        is_following_val = is_following(conn, viewer_id, target_id)

    return {
        "profile": profile,
        "core": core,
        "photos": photos,
        "prompts": prompts,
        "interests": interests,
        "goals": goals,
        "badges": badges,
        "lifestyle": lifestyle,
        "personality": personality,
        "looking_for": looking_for,
        "social_links": social_links,
        "timeline": timeline,
        "travel": travel,
        "wallet": wallet,
        "verification": verification,
        "follow_counts": follow_counts,
        "privacy": privacy,
        "is_own": viewer_id == target_id,
        "is_liked": is_liked if viewer_id and viewer_id != target_id else False,
        "is_following": is_following_val if viewer_id and viewer_id != target_id else False,
    }


def record_profile_view_if_allowed(conn, target_id, viewer_id, source="browse"):
    if not viewer_id or viewer_id == target_id:
        return
    if not can_view_profile(conn, target_id, viewer_id):
        return
    from services.profile_service import record_profile_view
    record_profile_view(conn, viewer_id, target_id, source=source)
