"""
NamVibe Matching Service
Deterministic discovery, scoring, and match lifecycle helpers.
"""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from services.profile_service import (
    _normalize_username,
    get_looking_for,
    get_profile_canonical_url,
    is_account_active,
    is_blocked,
    is_profile_visible_to,
)
from services import compatibility_service as compat
from services.discovery_policy import public_account_sql

logger = logging.getLogger("namvibe.matching")

MATCH_ALGORITHM_VERSION = "1.0.0"
PASS_COOLDOWN_DAYS = 7
UNDO_PASS_WINDOW_MINUTES = 30
DEFAULT_LIMIT = 24
MAX_LIMIT = 48

DEMO_USER_PATTERNS = ("test", "demo", "seed", "fake", "system")
PRODUCTION_ENV_VALUES = {"prod", "production", "staging", "live"}


def _env_name() -> str:
    return (os.getenv("APP_ENV") or os.getenv("FLASK_ENV") or "").strip().lower()


def _looks_like_demo_account(username: str) -> bool:
    lowered = (username or "").strip().lower()
    return any(token in lowered for token in DEMO_USER_PATTERNS)


def _safe_user_id(value: Any) -> Optional[int]:
    try:
        return int(value)
    except Exception:
        return None


def _setify(values: Optional[Iterable[Any]]) -> set[str]:
    return {str(v).strip().lower() for v in (values or []) if str(v).strip()}


def _normalize_text(value: Any) -> str:
    return str(value or "").strip().lower()


def _batch_map(rows: Sequence[Mapping[str, Any]], key: str) -> Dict[int, Mapping[str, Any]]:
    return {int(row[key]): row for row in rows if row.get(key) is not None}


def _fetch_map(conn, sql: str, params: Sequence[Any], key_index: int = 0) -> Dict[int, Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        if not cur.description:
            return {}
        cols = [c[0] for c in cur.description]
    mapped: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        data = dict(zip(cols, row))
        mapped[int(row[key_index])] = data
    return mapped


def _fetch_rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        if not cur.description:
            return []
        cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in rows]


def _candidate_ids(conn, user_id: int, limit: int = DEFAULT_LIMIT) -> List[int]:
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT u.id
            FROM users u
            LEFT JOIN profile_moderation pm ON pm.user_id = u.id
            LEFT JOIN profile_privacy pp ON pp.user_id = u.id
            LEFT JOIN profile_privacy_v2 pv ON pv.user_id = u.id
            LEFT JOIN profile_core pc ON pc.user_id = u.id
            WHERE u.id <> %s
              AND COALESCE(pm.account_status, 'active') IN ('active', 'under_review')
              AND COALESCE(pc.profile_status, 'active') = 'active'
              AND COALESCE(pv.profile_visibility, 'public') IN ('public', 'members')
              AND COALESCE(pp.discoverable, TRUE) = TRUE
              AND NOT EXISTS (
                    SELECT 1 FROM profile_blocked pb
                    WHERE (pb.blocker_id = %s AND pb.blocked_id = u.id)
                       OR (pb.blocker_id = u.id AND pb.blocked_id = %s)
              )
              AND NOT EXISTS (
                    SELECT 1 FROM matches m
                    WHERE (m.user_id_1 = LEAST(%s, u.id) AND m.user_id_2 = GREATEST(%s, u.id))
                      AND m.status IN ('pending', 'matched', 'active')
              )
              AND NOT EXISTS (
                    SELECT 1 FROM swipes s
                    WHERE s.swiper_id = %s
                      AND s.swiped_id = u.id
                      AND s.direction IN ('pass', 'skip')
                      AND s.created_at > NOW() - (%s * INTERVAL '1 day')
              )
              AND COALESCE(u.username, '') <> ''
              AND LOWER(u.username) NOT IN ('admin', 'system')
              AND {public_account_sql('u')}
            ORDER BY
              CASE WHEN u.verified THEN 0 ELSE 1 END,
              COALESCE(u.profile_completion, 0) DESC,
              COALESCE(u.last_active, u.created_at) DESC
            LIMIT %s
            """,
            (
                user_id, user_id, user_id, user_id, user_id, user_id,
                PASS_COOLDOWN_DAYS, limit,
            ),
        )
        return [int(row[0]) for row in cur.fetchall()]


def _batch_profile_data(conn, user_ids: Sequence[int]) -> Dict[str, Dict[int, Dict[str, Any]]]:
    user_ids = [int(uid) for uid in dict.fromkeys(user_ids) if uid is not None]
    if not user_ids:
        return {}
    id_tuple = tuple(user_ids)
    return {
        "profiles": _fetch_map(
            conn,
            """
            SELECT id, username, first_name, last_name, avatar, bio, age, gender, location,
                   latitude, longitude, verified, premium, profile_completion, is_online,
                   last_active, created_at
            FROM users
            WHERE id = ANY(%s)
            """,
            (list(user_ids),),
        ),
        "goals": _fetch_rows(
            conn,
            """
            SELECT pg.user_id, r.id, r.slug, r.label, r.icon
            FROM profile_goals pg
            JOIN ref_relationship_goals r ON r.id = pg.goal_id
            WHERE pg.user_id = ANY(%s)
            ORDER BY r.label
            """,
            (list(user_ids),),
        ),
        "interests": _fetch_rows(
            conn,
            """
            SELECT ui.user_id, i.id, i.name, i.category
            FROM user_interests ui
            JOIN interests i ON i.id = ui.interest_id
            WHERE ui.user_id = ANY(%s)
            ORDER BY i.category, i.name
            """,
            (list(user_ids),),
        ),
        "languages": _fetch_rows(
            conn,
            """
            SELECT user_id, language, proficiency
            FROM profile_languages
            WHERE user_id = ANY(%s)
            ORDER BY language
            """,
            (list(user_ids),),
        ),
        "lifestyle": _fetch_map(
            conn,
            "SELECT * FROM profile_lifestyle WHERE user_id = ANY(%s)",
            (list(user_ids),),
        ),
        "looking_for": _fetch_map(
            conn,
            "SELECT * FROM profile_looking_for WHERE user_id = ANY(%s)",
            (list(user_ids),),
        ),
        "personality": _fetch_map(
            conn,
            "SELECT * FROM profile_personality WHERE user_id = ANY(%s)",
            (list(user_ids),),
        ),
        "privacy": _fetch_map(
            conn,
            "SELECT * FROM profile_privacy_v2 WHERE user_id = ANY(%s)",
            (list(user_ids),),
        ),
        "moderation": _fetch_map(
            conn,
            "SELECT * FROM profile_moderation WHERE user_id = ANY(%s)",
            (list(user_ids),),
        ),
        "matches": _fetch_rows(
            conn,
            """
            SELECT id, user_id_1, user_id_2, compatibility, status, matched_via, created_at
            FROM matches
            WHERE user_id_1 = ANY(%s) OR user_id_2 = ANY(%s)
            """,
            (list(user_ids), list(user_ids)),
        ),
        "swipes": _fetch_rows(
            conn,
            """
            SELECT swiper_id, swiped_id, direction, created_at
            FROM swipes
            WHERE swiper_id = ANY(%s) OR swiped_id = ANY(%s)
            """,
            (list(user_ids), list(user_ids)),
        ),
    }


def _group_by(rows: Sequence[Mapping[str, Any]], key: str) -> Dict[int, List[Dict[str, Any]]]:
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for row in rows:
        uid = row.get(key)
        if uid is None:
            continue
        grouped.setdefault(int(uid), []).append(dict(row))
    return grouped


def _pair_exists(matches: Sequence[Mapping[str, Any]], user_a: int, user_b: int) -> Optional[Mapping[str, Any]]:
    a, b = sorted((int(user_a), int(user_b)))
    for row in matches:
        if sorted((int(row["user_id_1"]), int(row["user_id_2"]))) == [a, b]:
            return row
    return None


def _compatibility_score(conn, user_a: int, user_b: int, bundles: Dict[str, Dict[int, Dict[str, Any]]]) -> Dict[str, Any]:
    profiles = bundles["profiles"]
    goals = _group_by(bundles["goals"], "user_id")
    interests = _group_by(bundles["interests"], "user_id")
    languages = _group_by(bundles["languages"], "user_id")
    lifestyle = bundles["lifestyle"]
    looking_for = bundles["looking_for"]
    personality = bundles["personality"]
    privacy = bundles["privacy"]

    profile_a = profiles.get(user_a, {})
    profile_b = profiles.get(user_b, {})
    if not profile_a or not profile_b:
        return {"score": 0, "reasons": ["Profile unavailable"], "components": {}}

    goals_a = goals.get(user_a, [])
    goals_b = goals.get(user_b, [])
    interests_a = interests.get(user_a, [])
    interests_b = interests.get(user_b, [])
    life_a = lifestyle.get(user_a, {}) or {}
    life_b = lifestyle.get(user_b, {}) or {}
    per_a = personality.get(user_a, {}) or {}
    per_b = personality.get(user_b, {}) or {}
    lf_a = looking_for.get(user_a, {}) or {}
    lf_b = looking_for.get(user_b, {}) or {}

    components = {
        "relationship_goals": compat._score_relationship_goals(goals_a, goals_b),
        "shared_interests": compat._score_shared_interests(interests_a, interests_b),
        "lifestyle": compat._score_lifestyle(life_a, life_b),
        "love_language": compat._score_love_language(per_a, per_b),
        "communication_style": compat._score_communication_style(per_a, per_b),
        "personality": compat._score_personality(per_a, per_b),
        "children_prefs": compat._score_children_prefs(life_a, life_b, lf_a, lf_b),
        "age_pref_match": compat._score_age_pref_match(profile_a, profile_b, lf_a, lf_b),
        "location_compat": compat._score_location_compat(profile_a, profile_b, lf_a, lf_b),
    }

    for name, weight in compat.COMPONENT_WEIGHTS.items():
        components[name]["weight"] = weight

    def available_score(name: str, fallback: int = 0) -> int:
        value = components.get(name, {})
        score = value.get("score")
        return int(score) if score is not None else fallback

    shared_goals = {g.get("slug", "") for g in goals_a} & {g.get("slug", "") for g in goals_b}
    shared_interests = {i.get("name", "") for i in interests_a} & {i.get("name", "") for i in interests_b}
    shared_languages = {l.get("language", "") for l in languages.get(user_a, [])} & {l.get("language", "") for l in languages.get(user_b, [])}

    profile_quality = min(
        100,
        int(profile_a.get("profile_completion") or 0) // 2
        + int(profile_b.get("profile_completion") or 0) // 2
        + (10 if profile_a.get("verified") else 0)
        + (10 if profile_b.get("verified") else 0),
    )
    activity_score = 0
    now = datetime.now(timezone.utc)
    for profile in (profile_a, profile_b):
        last_active = profile.get("last_active")
        if last_active:
            candidate_active = last_active
            if candidate_active.tzinfo is None:
                candidate_active = candidate_active.replace(tzinfo=timezone.utc)
            delta_days = max(0, (now - candidate_active).days)
            activity_score += max(0, 100 - min(delta_days * 10, 100))
        else:
            activity_score += 25
    activity_score = round(activity_score / 2)

    score = round(
        0.30 * max(available_score("relationship_goals"), 0)
        + 0.18 * max(available_score("shared_interests"), 0)
        + 0.12 * max(available_score("lifestyle"), 0)
        + 0.10 * max(available_score("age_pref_match"), 0)
        + 0.08 * max(available_score("location_compat"), 0)
        + 0.08 * max(available_score("communication_style"), 0)
        + 0.06 * max(available_score("personality"), 0)
        + 0.04 * max(available_score("love_language"), 0)
        + 0.02 * max(available_score("children_prefs"), 0)
        + 0.01 * profile_quality
        + 0.01 * activity_score
    )

    reasons: List[str] = []
    if shared_interests:
        reasons.append(f"You share {len(shared_interests)} interests")
    if shared_goals:
        reasons.append("You want the same relationship goals")
    if shared_languages:
        reasons.append("You both speak " + ", ".join(sorted(shared_languages)[:2]))
    if available_score("location_compat") >= 80:
        reasons.append("You are geographically compatible")
    if available_score("relationship_goals") >= 70:
        reasons.append("You are both looking for similar commitment")
    if available_score("lifestyle") >= 70:
        reasons.append("Your lifestyle preferences align")
    if activity_score >= 70:
        reasons.append("Active recently")
    if profile_quality >= 80:
        reasons.append("Both profiles are well completed")
    if profile_a.get("verified") or profile_b.get("verified"):
        reasons.append("Verification adds trust")
    if not reasons:
        reasons.append("Strong overall profile compatibility")

    # Keep reasons grounded in the available private/public data without leaks.
    safe_reasons = []
    for reason in reasons:
        if reason and reason not in safe_reasons:
            safe_reasons.append(reason)
    return {
        "score": max(0, min(100, score)),
        "reasons": safe_reasons[:5],
        "components": components,
    }


def _build_recommendation(conn, user_id: int, target_id: int, bundles: Dict[str, Dict[int, Dict[str, Any]]]) -> Dict[str, Any]:
    profile = bundles["profiles"].get(target_id, {})
    if not profile:
        return {}
    compat_data = _compatibility_score(conn, user_id, target_id, bundles)
    canonical_username = _normalize_username(profile.get("username", ""))
    return {
        "user_id": target_id,
        "username": profile.get("username", ""),
        "first_name": profile.get("first_name", "") or "",
        "last_name": profile.get("last_name", "") or "",
        "avatar": profile.get("avatar", "") or "",
        "bio": profile.get("bio", "") or "",
        "age": profile.get("age"),
        "gender": profile.get("gender"),
        "location": profile.get("location", "") or "",
        "verified": bool(profile.get("verified")),
        "premium": bool(profile.get("premium")),
        "profile_completion": int(profile.get("profile_completion") or 0),
        "is_online": bool(profile.get("is_online")),
        "last_active": profile.get("last_active"),
        "compatibility": int(compat_data["score"]),
        "reasons": compat_data["reasons"],
        "profile_url": get_profile_canonical_url(canonical_username),
        "interests": [i.get("name", "") for i in bundles["interests"] if int(i.get("user_id", 0) or 0) == target_id][:12],
        "languages": [i.get("language", "") for i in bundles["languages"] if int(i.get("user_id", 0) or 0) == target_id][:8],
        "goals": [i.get("slug", "") for i in bundles["goals"] if int(i.get("user_id", 0) or 0) == target_id][:8],
    }


def _preference_eligible(profile_a, profile_b, prefs_a, prefs_b):
    """Require reciprocal declared preferences when they are present."""
    def accepts_gender(prefs, profile):
        values = set(prefs.get("preferred_genders") or [])
        return not values or profile.get("gender") in values

    def accepts_age(prefs, profile):
        age = profile.get("age")
        if not age:
            return True
        return (not prefs.get("min_age") or age >= prefs["min_age"]) and \
               (not prefs.get("max_age") or age <= prefs["max_age"])

    return (accepts_gender(prefs_a, profile_b) and accepts_gender(prefs_b, profile_a)
            and accepts_age(prefs_a, profile_b) and accepts_age(prefs_b, profile_a))


def get_recommendations(conn, user_id: int, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    candidate_ids = _candidate_ids(conn, user_id, limit=limit)
    if not candidate_ids:
        return []
    bundles = _batch_profile_data(conn, [user_id] + candidate_ids)
    recommendations = []
    for candidate_id in candidate_ids:
        if not _preference_eligible(
                bundles["profiles"].get(user_id, {}), bundles["profiles"].get(candidate_id, {}),
                bundles["looking_for"].get(user_id, {}) or {},
                bundles["looking_for"].get(candidate_id, {}) or {}):
            continue
        rec = _build_recommendation(conn, user_id, candidate_id, bundles)
        if rec:
            recommendations.append(rec)
    recommendations.sort(key=lambda item: (-item["compatibility"], item["last_active"] is None, item["username"]))
    return recommendations[:limit]


def _match_row(conn, user_a: int, user_b: int) -> Optional[Mapping[str, Any]]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id_1, user_id_2, compatibility, status, matched_via, created_at
            FROM matches
            WHERE (user_id_1 = LEAST(%s, %s) AND user_id_2 = GREATEST(%s, %s))
            LIMIT 1
            """,
            (user_a, user_b, user_a, user_b),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [c[0] for c in cur.description]
        return dict(zip(cols, row))


def _recent_pass(conn, user_a: int, user_b: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM swipes
            WHERE swiper_id = %s
              AND swiped_id = %s
              AND direction IN ('pass', 'skip')
              AND created_at > NOW() - INTERVAL '%s days'
            LIMIT 1
            """,
            (user_a, user_b, PASS_COOLDOWN_DAYS),
        )
        return cur.fetchone() is not None


def like_user(conn, liker_id: int, liked_id: int, direction: str = "like") -> Dict[str, Any]:
    direction = "super_like" if direction == "super_like" else "like"
    if liker_id == liked_id:
        return {"status": "self", "liked": False, "match_created": False}
    if not is_account_active(conn, liked_id) or not is_account_active(conn, liker_id):
        return {"status": "inactive", "liked": False, "match_created": False}
    if is_blocked(conn, liked_id, liker_id) or is_blocked(conn, liker_id, liked_id):
        return {"status": "blocked", "liked": False, "match_created": False}
    if not is_profile_visible_to(conn, liked_id, liker_id):
        return {"status": "private", "liked": False, "match_created": False}

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO swipes (swiper_id, swiped_id, direction)
                VALUES (%s, %s, %s)
                ON CONFLICT (swiper_id, swiped_id)
                DO UPDATE SET direction = EXCLUDED.direction, created_at = NOW()
                RETURNING id
                """,
                (liker_id, liked_id, direction),
            )
            like_row = cur.fetchone()
            cur.execute(
                """
                SELECT 1
                FROM swipes
                WHERE swiper_id = %s AND swiped_id = %s
                  AND direction IN ('like', 'super_like')
                LIMIT 1
                """,
                (liked_id, liker_id),
            )
            reciprocal = cur.fetchone() is not None
            match_row = None
            if reciprocal:
                compat_row = _match_row(conn, liker_id, liked_id)
                if not compat_row:
                    score = _compatibility_score(conn, liker_id, liked_id, _batch_profile_data(conn, [liker_id, liked_id]))
                    cur.execute(
                        """
                        INSERT INTO matches (user_id_1, user_id_2, compatibility, status, matched_via)
                        VALUES (LEAST(%s, %s), GREATEST(%s, %s), %s, 'matched', 'smart')
                        ON CONFLICT DO NOTHING
                        RETURNING id
                        """,
                        (liker_id, liked_id, liker_id, liked_id, score["score"]),
                    )
                    row = cur.fetchone()
                    if row:
                        cols = [c[0] for c in cur.description]
                        match_row = dict(zip(cols, row))
                else:
                    match_row = compat_row
            if reciprocal and match_row:
                try:
                    from services.notification_service import create_notification
                    uname_liker = None
                    uname_liked = None
                    with conn.cursor() as cur2:
                        cur2.execute("SELECT username FROM users WHERE id = %s", (liker_id,))
                        r = cur2.fetchone()
                        uname_liker = r[0] if r else "someone"
                        cur2.execute("SELECT username FROM users WHERE id = %s", (liked_id,))
                        r = cur2.fetchone()
                        uname_liked = r[0] if r else "someone"
                    create_notification(conn, liker_id, "match",
                                        f"You matched with {uname_liked}!",
                                        actor_id=liked_id,
                                        reference_type="match",
                                        reference_id=str(match_row.get("id", "")),
                                        reference_kind="bigint",
                                        link_url=f"/messages/{uname_liked}")
                    create_notification(conn, liked_id, "match",
                                        f"You matched with {uname_liker}!",
                                        actor_id=liker_id,
                                        reference_type="match",
                                        reference_id=str(match_row.get("id", "")),
                                        reference_kind="bigint",
                                        link_url=f"/messages/{uname_liker}")
                except Exception as e:
                    logger.debug("Match notification failed: %s", e)
            return {
                "status": "liked",
                "liked": bool(like_row),
                "match_created": bool(match_row) and reciprocal,
                "match": dict(match_row) if isinstance(match_row, Mapping) else None,
            }


def super_like_user(conn, liker_id: int, liked_id: int) -> Dict[str, Any]:
    return like_user(conn, liker_id, liked_id, direction="super_like")


def pass_user(conn, passer_id: int, target_id: int) -> Dict[str, Any]:
    if passer_id == target_id:
        return {"status": "self", "passed": False}
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO swipes (swiper_id, swiped_id, direction)
            VALUES (%s, %s, 'pass')
            ON CONFLICT (swiper_id, swiped_id)
            DO UPDATE SET direction = EXCLUDED.direction, created_at = NOW()
            RETURNING id
            """,
            (passer_id, target_id),
        )
        row = cur.fetchone()
        return {"status": "passed", "passed": bool(row)}


def undo_pass(conn, passer_id: int, target_id: int) -> Dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM swipes
            WHERE swiper_id = %s
              AND swiped_id = %s
              AND direction = 'pass'
              AND created_at > NOW() - (%s * INTERVAL '1 minute')
            RETURNING id
            """,
            (passer_id, target_id, UNDO_PASS_WINDOW_MINUTES),
        )
        row = cur.fetchone()
        return {"status": "undo_passed" if row else "expired", "undone": bool(row)}


def get_matches(conn, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    rows = _fetch_rows(
        conn,
        """
        SELECT id, user_id_1, user_id_2, compatibility, status, matched_via, created_at
        FROM matches
        WHERE user_id_1 = %s OR user_id_2 = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (user_id, user_id, limit),
    )
    other_ids = []
    for row in rows:
        other_ids.append(row["user_id_2"] if row["user_id_1"] == user_id else row["user_id_1"])
    bundles = _batch_profile_data(conn, other_ids)
    matches = []
    for row, other_id in zip(rows, other_ids):
        profile = bundles["profiles"].get(other_id, {})
        if not profile:
            continue
        matches.append({
            "match_id": row["id"],
            "compatibility": row["compatibility"] or 0,
            "status": row["status"],
            "matched_via": row["matched_via"],
            "created_at": row["created_at"],
            "user_id": other_id,
            "username": profile.get("username", ""),
            "first_name": profile.get("first_name", "") or "",
            "last_name": profile.get("last_name", "") or "",
            "avatar": profile.get("avatar", "") or "",
            "bio": profile.get("bio", "") or "",
            "age": profile.get("age"),
            "gender": profile.get("gender"),
            "location": profile.get("location", "") or "",
            "verified": bool(profile.get("verified")),
            "premium": bool(profile.get("premium")),
            "profile_url": get_profile_canonical_url(profile.get("username", "")),
        })
    return matches


def unmatch(conn, user_id: int, other_id: int) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            """
            DELETE FROM matches
            WHERE (user_id_1 = LEAST(%s, %s) AND user_id_2 = GREATEST(%s, %s))
            RETURNING id
            """,
            (user_id, other_id, user_id, other_id),
        )
        return cur.fetchone() is not None


def get_match_preferences(conn, user_id: int) -> Dict[str, Any]:
    prefs = get_looking_for(conn, user_id) or {}
    if not prefs:
        prefs = {}
    return {
        "min_age": prefs.get("min_age") or "",
        "max_age": prefs.get("max_age") or "",
        "max_distance_km": prefs.get("max_distance_km") or "",
        "preferred_genders": prefs.get("preferred_genders") or [],
        "relationship_types": prefs.get("relationship_types") or [],
        "languages": prefs.get("languages") or [],
        "lifestyle_prefs": prefs.get("lifestyle_prefs") or [],
        "interest_prefs": prefs.get("interest_prefs") or [],
        "personality_traits": prefs.get("personality_traits") or [],
        "preferred_religions": prefs.get("preferred_religions") or [],
        "education_preferences": prefs.get("education_preferences") or [],
        "children_preference": prefs.get("children_preference") or [],
        "preferred_locations": prefs.get("preferred_locations") or [],
        "verified_only": bool(prefs.get("verified_only", False)),
    }


def normalize_preferences_form(form) -> Dict[str, Any]:
    def _csv_list(name: str, max_items: int = 12) -> List[str]:
        values = []
        for raw in form.getlist(name):
            if raw is None:
                continue
            for item in str(raw).split(","):
                item = item.strip()
                if item:
                    values.append(item)
        return values[:max_items]

    prefs = {
        "min_age": form.get("min_age", "").strip(),
        "max_age": form.get("max_age", "").strip(),
        "max_distance_km": form.get("max_distance_km", "").strip(),
        "preferred_genders": _csv_list("preferred_genders"),
        "relationship_types": _csv_list("relationship_types"),
        "languages": _csv_list("languages"),
        "lifestyle_prefs": _csv_list("lifestyle_prefs"),
        "interest_prefs": _csv_list("interest_prefs"),
        "personality_traits": _csv_list("personality_traits"),
        "preferred_religions": _csv_list("preferred_religions"),
        "education_preferences": _csv_list("education_preferences"),
        "children_preference": _csv_list("children_preference"),
        "preferred_locations": _csv_list("preferred_locations"),
    }
    normalized = {}
    for key in ("min_age", "max_age", "max_distance_km"):
        value = prefs[key]
        if value == "":
            normalized[key] = None
        else:
            try:
                normalized[key] = int(value)
            except ValueError:
                raise ValueError(f"{key} must be a whole number")
    for key in prefs:
        if key not in normalized:
            normalized[key] = prefs[key]
    return normalized


def preference_summary(prefs: Mapping[str, Any]) -> List[str]:
    labels = []
    if prefs.get("min_age") or prefs.get("max_age"):
        labels.append("Age range")
    if prefs.get("preferred_genders"):
        labels.append("Gender")
    if prefs.get("max_distance_km"):
        labels.append("Distance")
    if prefs.get("relationship_types"):
        labels.append("Relationship goals")
    if prefs.get("languages"):
        labels.append("Languages")
    if prefs.get("interest_prefs"):
        labels.append("Interests")
    if prefs.get("lifestyle_prefs"):
        labels.append("Lifestyle")
    if prefs.get("verified_only"):
        labels.append("Verified profiles")
    return labels or ["No filters yet"]
