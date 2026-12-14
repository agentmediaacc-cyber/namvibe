"""
NamVibe Compatibility Service
Deterministic, versioned compatibility scoring between two users.

Algorithm: v1.0.0
Components and weights:
  - relationship_goals:  20%
  - shared_interests:     15%
  - lifestyle:            15%
  - love_language:        12%
  - communication_style:  10%
  - personality:          10%
  - children_prefs:        8%
  - age_pref_match:        5%
  - location_compat:       5%
"""
import logging
import math
import json
from datetime import datetime

logger = logging.getLogger("namvibe.compatibility")

ALGORITHM_VERSION = "1.0.0"
MIN_FIELDS_FOR_SCORING = 3
CACHE_TTL_HOURS = 24

COMPONENT_WEIGHTS = {
    "relationship_goals":   0.20,
    "shared_interests":     0.15,
    "lifestyle":            0.15,
    "love_language":        0.12,
    "communication_style":  0.10,
    "personality":          0.10,
    "children_prefs":       0.08,
    "age_pref_match":       0.05,
    "location_compat":      0.05,
}


def _jaccard(set_a, set_b):
    if not set_a and not set_b:
        return 0
    intersection = set_a & set_b
    union = set_a | set_b
    return len(intersection) / len(union) * 100 if union else 0


def _haversine_km(lat1, lon1, lat2, lon2):
    if not all([lat1, lon1, lat2, lon2]):
        return None
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon/2)**2
    return R * 2 * math.asin(math.sqrt(a))


def _score_relationship_goals(goals_a, goals_b):
    slugs_a = set(g.get("slug", "") for g in goals_a)
    slugs_b = set(g.get("slug", "") for g in goals_b)
    if not slugs_a and not slugs_b:
        return {"score": None, "detail": "No relationship goals set", "data_available": False}
    if not slugs_a or not slugs_b:
        return {"score": None, "detail": "One user has no goals set", "data_available": False}
    pct = round(_jaccard(slugs_a, slugs_b))
    shared = slugs_a & slugs_b
    detail = f"{len(shared)} shared goals" if shared else "No shared goals"
    return {"score": pct, "detail": detail, "data_available": True}


def _score_shared_interests(interests_a, interests_b):
    names_a = set(i.get("name", "") for i in interests_a)
    names_b = set(i.get("name", "") for i in interests_b)
    if not names_a and not names_b:
        return {"score": None, "detail": "No interests set", "data_available": False}
    if not names_a or not names_b:
        return {"score": None, "detail": "One user has no interests", "data_available": False}
    cats_a = {i.get("name", ""): i.get("category", "") for i in interests_a}
    cats_b = {i.get("name", ""): i.get("category", "") for i in interests_b}
    shared = names_a & names_b
    same_cat_count = sum(1 for n in shared if cats_a.get(n) == cats_b.get(n))
    base_pct = _jaccard(names_a, names_b)
    bonus = min(20, same_cat_count * 5)
    pct = min(100, round(base_pct + bonus))
    detail = f"{len(shared)} shared interests" if shared else "No shared interests"
    return {"score": pct, "detail": detail, "data_available": True}


def _score_lifestyle(lifestyle_a, lifestyle_b):
    if not lifestyle_a and not lifestyle_b:
        return {"score": None, "detail": "No lifestyle data", "data_available": False}
    if not lifestyle_a or not lifestyle_b:
        return {"score": None, "detail": "One user has no lifestyle data", "data_available": False}
    match_fields = ["smoking", "drinking", "pets", "political_views"]
    exact_matches = 0
    compared = 0
    for f in match_fields:
        va = lifestyle_a.get(f)
        vb = lifestyle_b.get(f)
        if va and vb:
            compared += 1
            if va == vb:
                exact_matches += 1
    if compared == 0:
        return {"score": None, "detail": "Insufficient lifestyle data", "data_available": False}
    pct = round(exact_matches / compared * 100)
    return {"score": pct, "detail": f"{exact_matches}/{compared} lifestyle factors match", "data_available": True}


def _score_love_language(personality_a, personality_b):
    ll_a = personality_a.get("love_language") if personality_a else None
    ll_b = personality_b.get("love_language") if personality_b else None
    if not ll_a or not ll_b or ll_a == "prefer_not" or ll_b == "prefer_not":
        return {"score": None, "detail": "Love language not set", "data_available": False}
    if ll_a == ll_b:
        return {"score": 100, "detail": f"Both prefer {ll_a.replace('_', ' ')}", "data_available": True}
    complementary = {
        ("words_of_affirmation", "quality_time"): 70,
        ("acts_of_service", "receiving_gifts"): 70,
        ("quality_time", "physical_touch"): 70,
    }
    pair = tuple(sorted([ll_a, ll_b]))
    if pair in complementary:
        return {"score": complementary[pair], "detail": "Complementary love languages", "data_available": True}
    return {"score": 30, "detail": "Different love languages", "data_available": True}


def _score_communication_style(personality_a, personality_b):
    cs_a = personality_a.get("communication_style") if personality_a else None
    cs_b = personality_b.get("communication_style") if personality_b else None
    if not cs_a or not cs_b or cs_a == "prefer_not" or cs_b == "prefer_not":
        return {"score": None, "detail": "Communication style not set", "data_available": False}
    if cs_a == cs_b:
        return {"score": 85, "detail": f"Both {cs_a} communicators", "data_available": True}
    compatible_pairs = {
        ("direct", "assertive"): 80,
        ("assertive", "direct"): 80,
        ("indirect", "passive"): 75,
    }
    pair = tuple(sorted([cs_a, cs_b]))
    if pair in compatible_pairs:
        return {"score": compatible_pairs[pair], "detail": "Compatible communication styles", "data_available": True}
    return {"score": 40, "detail": "Different communication styles", "data_available": True}


def _score_personality(personality_a, personality_b):
    if not personality_a and not personality_b:
        return {"score": None, "detail": "No personality data", "data_available": False}
    scores = []
    ie_a = personality_a.get("introvert_extrovert") if personality_a else None
    ie_b = personality_b.get("introvert_extrovert") if personality_b else None
    if ie_a is not None and ie_b is not None:
        diff = abs(ie_a - ie_b)
        if diff < 20:
            scores.append(90)
        elif diff < 40:
            scores.append(75)
        else:
            scores.append(60)
    eq_a = personality_a.get("emotional_intelligence") if personality_a else None
    eq_b = personality_b.get("emotional_intelligence") if personality_b else None
    if eq_a is not None and eq_b is not None:
        avg = (eq_a + eq_b) / 2
        scores.append(round(avg))
    adv_a = personality_a.get("adventure_level") if personality_a else None
    adv_b = personality_b.get("adventure_level") if personality_b else None
    if adv_a is not None and adv_b is not None:
        diff = abs(adv_a - adv_b)
        scores.append(max(40, 100 - diff))
    att_a = personality_a.get("attachment_style") if personality_a else None
    att_b = personality_b.get("attachment_style") if personality_b else None
    if att_a and att_b:
        secure_pairs = {("secure", "secure"): 95, ("secure", "anxious"): 60, ("secure", "avoidant"): 55}
        pair = tuple(sorted([att_a, att_b]))
        scores.append(secure_pairs.get(pair, 40))
    if not scores:
        return {"score": None, "detail": "Insufficient personality data", "data_available": False}
    avg = round(sum(scores) / len(scores))
    return {"score": avg, "detail": f"Based on {len(scores)} personality factors", "data_available": True}


def _score_children_prefs(lifestyle_a, lifestyle_b, looking_a, looking_b):
    wc_a = lifestyle_a.get("wants_children") if lifestyle_a else None
    wc_b = lifestyle_b.get("wants_children") if lifestyle_b else None
    if not wc_a and not wc_b:
        return {"score": None, "detail": "Children preferences not set", "data_available": False}
    if not wc_a or not wc_b:
        return {"score": None, "detail": "One user hasn't set preferences", "data_available": False}
    if wc_a == wc_b:
        return {"score": 100, "detail": f"Both want {wc_a}", "data_available": True}
    open_vals = {"open", "maybe", "prefer_not"}
    if wc_a in open_vals and wc_b in open_vals:
        return {"score": 70, "detail": "Both open to children", "data_available": True}
    return {"score": 20, "detail": "Differing children preferences", "data_available": True}


def _score_age_pref_match(profile_a, profile_b, looking_a, looking_b):
    age_a = profile_a.get("age") if profile_a else None
    age_b = profile_b.get("age") if profile_b else None
    min_a = looking_a.get("min_age") if looking_a else None
    max_a = looking_a.get("max_age") if looking_a else None
    min_b = looking_b.get("min_age") if looking_b else None
    max_b = looking_b.get("max_age") if looking_b else None
    if not all([age_a, age_b]) or not any([min_a, max_a, min_b, max_b]):
        return {"score": None, "detail": "Age preferences not set", "data_available": False}
    a_in_b = True
    b_in_a = True
    if min_b and age_a < min_b:
        a_in_b = False
    if max_b and age_a > max_b:
        a_in_b = False
    if min_a and age_b < min_a:
        b_in_a = False
    if max_a and age_b > max_a:
        b_in_a = False
    if a_in_b and b_in_a:
        return {"score": 100, "detail": "Both within each other's age range", "data_available": True}
    if a_in_b or b_in_a:
        return {"score": 60, "detail": "One within other's age range", "data_available": True}
    return {"score": 10, "detail": "Outside each other's age range", "data_available": True}


def _score_location_compat(profile_a, profile_b, looking_a, looking_b):
    lat_a = profile_a.get("latitude") if profile_a else None
    lng_a = profile_a.get("longitude") if profile_a else None
    lat_b = profile_b.get("latitude") if profile_b else None
    lng_b = profile_b.get("longitude") if profile_b else None
    if not all([lat_a, lng_a, lat_b, lng_b]):
        loc_a = (profile_a or {}).get("location", "")
        loc_b = (profile_b or {}).get("location", "")
        if loc_a and loc_b and loc_a.lower() == loc_b.lower():
            return {"score": 90, "detail": "Same location", "data_available": True}
        return {"score": None, "detail": "No location coordinates", "data_available": False}
    dist = _haversine_km(lat_a, lng_a, lat_b, lng_b)
    max_a = (looking_a or {}).get("max_distance_km")
    max_b = (looking_b or {}).get("max_distance_km")
    max_dist = max(max_a or 500, max_b or 500)
    if dist <= max_dist:
        return {"score": 100, "detail": f"{dist:.0f}km apart", "data_available": True}
    if dist <= max_dist * 2:
        return {"score": 60, "detail": f"{dist:.0f}km apart", "data_available": True}
    return {"score": 20, "detail": f"{dist:.0f}km apart", "data_available": True}


def calculate_compatibility(conn, user_a_id, user_b_id, force_recalculate=False,
                            preloaded=None):
    from services.profile_service import (
        is_blocked, get_profile_goals, get_user_interests, get_lifestyle,
        get_personality, get_looking_for, get_full_profile,
    )

    if user_a_id == user_b_id:
        return {"compatible": False, "status": "self", "overall_pct": None, "components": {}}

    with conn.cursor() as cur:
        cur.execute(
            "SELECT EXISTS(SELECT 1 FROM profile_blocked "
            "WHERE (blocker_id=%s AND blocked_id=%s) OR (blocker_id=%s AND blocked_id=%s))",
            (user_a_id, user_b_id, user_b_id, user_a_id))
        if cur.fetchone()[0]:
            return {"compatible": False, "status": "blocked", "overall_pct": None, "components": {}}

    if not force_recalculate:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT overall_pct, component_scores, algorithm_version, calculated_at "
                "FROM profile_compatibility WHERE user_a_id=%s AND user_b_id=%s",
                (user_a_id, user_b_id))
            row = cur.fetchone()
            if row and row[2] == ALGORITHM_VERSION:
                from datetime import timedelta
                if row[3] and (datetime.utcnow() - row[3].replace(tzinfo=None)).total_seconds() < CACHE_TTL_HOURS * 3600:
                    return {
                        "compatible": True, "status": "sufficient",
                        "overall_pct": row[0], "components": row[1],
                        "algorithm_version": ALGORITHM_VERSION,
                        "calculated_at": row[3].isoformat() if row[3] else None,
                        "cached": True,
                    }

    preloaded = preloaded or {}

    from services.read_group import together
    loaders = (("goals",get_profile_goals), ("interests",get_user_interests),
               ("lifestyle",get_lifestyle), ("personality",get_personality),
               ("looking",get_looking_for), ("profile",get_full_profile))
    (goals_a, goals_b, interests_a, interests_b, lifestyle_a, lifestyle_b,
     personality_a, personality_b, looking_a, looking_b, profile_a, profile_b) = together(
        conn, *(lambda db, key=name+suffix, fn=fn, uid=uid:
                preloaded[key] if key in preloaded else fn(db,uid)
                for name,fn in loaders for suffix,uid in (("_a",user_a_id),("_b",user_b_id))))

    components = {
        "relationship_goals": _score_relationship_goals(goals_a, goals_b),
        "shared_interests": _score_shared_interests(interests_a, interests_b),
        "lifestyle": _score_lifestyle(lifestyle_a, lifestyle_b),
        "love_language": _score_love_language(personality_a, personality_b),
        "communication_style": _score_communication_style(personality_a, personality_b),
        "personality": _score_personality(personality_a, personality_b),
        "children_prefs": _score_children_prefs(lifestyle_a, lifestyle_b, looking_a, looking_b),
        "age_pref_match": _score_age_pref_match(profile_a, profile_b, looking_a, looking_b),
        "location_compat": _score_location_compat(profile_a, profile_b, looking_a, looking_b),
    }

    for name, weight in COMPONENT_WEIGHTS.items():
        components[name]["weight"] = weight

    available = {k: v for k, v in components.items() if v.get("data_available")}
    available_count = len(available)

    if available_count < MIN_FIELDS_FOR_SCORING:
        result = {
            "compatible": False, "status": "insufficient_data",
            "overall_pct": None, "components": components,
            "available_components": available_count,
            "total_components": len(COMPONENT_WEIGHTS),
            "algorithm_version": ALGORITHM_VERSION,
            "calculated_at": datetime.utcnow().isoformat(),
            "cached": False,
        }
    else:
        total_weight = sum(components[k]["weight"] for k in available)
        overall_pct = round(
            sum(components[k]["score"] * components[k]["weight"] for k in available)
            / total_weight
        ) if total_weight > 0 else None
        result = {
            "compatible": True, "status": "sufficient",
            "overall_pct": overall_pct, "components": components,
            "available_components": available_count,
            "total_components": len(COMPONENT_WEIGHTS),
            "algorithm_version": ALGORITHM_VERSION,
            "calculated_at": datetime.utcnow().isoformat(),
            "cached": False,
        }

    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO profile_compatibility "
                "(user_a_id, user_b_id, overall_pct, component_scores, algorithm_version) "
                "VALUES (%s, %s, %s, %s::JSONB, %s) "
                "ON CONFLICT (user_a_id, user_b_id) DO UPDATE SET "
                "overall_pct=EXCLUDED.overall_pct, component_scores=EXCLUDED.component_scores, "
                "algorithm_version=EXCLUDED.algorithm_version, calculated_at=NOW()",
                (user_a_id, user_b_id, result["overall_pct"],
                 json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "weight"}
                             for k, v in components.items()}),
                 ALGORITHM_VERSION))
    except Exception as e:
        logger.error("Failed to cache compatibility: %s", e)

    return result


def get_cached_compatibility(conn, user_a_id, user_b_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT overall_pct, component_scores, algorithm_version, calculated_at "
            "FROM profile_compatibility "
            "WHERE user_a_id=%s AND user_b_id=%s AND algorithm_version=%s "
            "AND calculated_at > NOW() - INTERVAL '%s hours'",
            (user_a_id, user_b_id, ALGORITHM_VERSION, CACHE_TTL_HOURS))
        row = cur.fetchone()
        if row:
            return {"overall_pct": row[0], "components": row[1],
                    "algorithm_version": row[2], "calculated_at": row[3]}
    return None


def invalidate_compatibility(conn, user_a_id, user_b_id):
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_compatibility "
            "WHERE (user_a_id=%s AND user_b_id=%s) OR (user_a_id=%s AND user_b_id=%s)",
            (user_a_id, user_b_id, user_b_id, user_a_id))


def get_top_compatible(conn, user_id, limit=20):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pc.user_b_id, pc.overall_pct, pc.calculated_at, "
            "u.username, u.first_name, u.avatar, u.age, u.gender, u.location, "
            "u.verified, u.premium "
            "FROM profile_compatibility pc "
            "JOIN users u ON u.id = pc.user_b_id "
            "LEFT JOIN profile_moderation pm ON pm.user_id = pc.user_b_id "
            "WHERE pc.user_a_id = %s AND pc.overall_pct IS NOT NULL "
            "AND pc.algorithm_version = %s "
            "AND COALESCE(pm.account_status, 'active') IN ('active', 'under_review') "
            "AND NOT EXISTS (SELECT 1 FROM profile_blocked pb "
            "WHERE (pb.blocker_id=%s AND pb.blocked_id=pc.user_b_id) "
            "OR (pb.blocker_id=pc.user_b_id AND pb.blocked_id=%s)) "
            "ORDER BY pc.overall_pct DESC LIMIT %s",
            (user_id, ALGORITHM_VERSION, user_id, user_id, limit))
        return [{"user_id": r[0], "overall_pct": r[1], "calculated_at": r[2],
                 "username": r[3], "first_name": r[4], "avatar": r[5],
                 "age": r[6], "gender": r[7], "location": r[8],
                 "verified": r[9], "premium": r[10]} for r in cur.fetchall()]
