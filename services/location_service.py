import logging, json, os
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

VALID_VISIBILITY = ("exact", "city", "distance", "hidden")
VALID_SOURCES = ("browser", "gps", "wifi", "network", "ip", "manual", "mobile_app", "unknown")
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"


def _redact(val):
    if val is None:
        return None
    s = f"{val}"
    if "." in s:
        parts = s.split(".")
        if len(parts[0]) > 2:
            return f"{parts[0][:2]}.**"
    return "**.**"


def validate_coordinates(lat, lng):
    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return False
    if lat < -90 or lat > 90:
        return False
    if lng < -180 or lng > 180:
        return False
    return True


def reverse_geocode(lat, lng, timeout=5):
    try:
        params = urlencode({
            "lat": lat, "lon": lng,
            "format": "json", "addressdetails": 1,
        })
        req = Request(
            f"{NOMINATIM_URL}?{params}",
            headers={"User-Agent": "NamVibe/1.0 (profile-location)"},
        )
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
        if "address" not in data:
            logger.warning("reverse_geocode: no address data for %s,%s",
                           _redact(lat), _redact(lng))
            return {"city": None, "region": None, "country": None, "country_code": None}
        addr = data["address"]
        return {
            "city": (addr.get("city") or addr.get("town") or addr.get("village")
                     or addr.get("hamlet") or addr.get("municipality") or None),
            "region": (addr.get("state") or addr.get("province")
                       or addr.get("region") or None),
            "country": addr.get("country") or None,
            "country_code": addr.get("country_code") or None,
        }
    except Exception as e:
        logger.warning("reverse_geocode failed: %s", e)
        return {"city": None, "region": None, "country": None, "country_code": None}


def upsert_location(conn, user_id, latitude, longitude, accuracy=None,
                    city=None, region=None, country=None, country_code=None,
                    source="browser", visibility="city"):
    if not validate_coordinates(latitude, longitude):
        return None
    if visibility not in VALID_VISIBILITY:
        visibility = "city"
    if source not in VALID_SOURCES:
        source = "unknown"
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO user_locations
                (user_id, latitude, longitude, accuracy_m, city, region,
                 country, country_code, location_source, location_visibility,
                 is_active, last_updated)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, NOW())
            ON CONFLICT (user_id) DO UPDATE SET
                latitude            = EXCLUDED.latitude,
                longitude           = EXCLUDED.longitude,
                accuracy_m          = EXCLUDED.accuracy_m,
                city                = COALESCE(EXCLUDED.city, user_locations.city),
                region              = COALESCE(EXCLUDED.region, user_locations.region),
                country             = COALESCE(EXCLUDED.country, user_locations.country),
                country_code        = COALESCE(EXCLUDED.country_code, user_locations.country_code),
                location_source     = EXCLUDED.location_source,
                location_visibility = EXCLUDED.location_visibility,
                is_active           = TRUE,
                last_updated        = NOW()
            RETURNING id
        """, (user_id, latitude, longitude, accuracy, city, region,
              country, country_code, source, visibility))
        row = cur.fetchone()
        return row[0] if row else None


def get_current_location(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT id, user_id, latitude, longitude, accuracy_m,
                   city, region, country, country_code,
                   location_source, location_visibility,
                   last_updated, created_at
            FROM user_locations
            WHERE user_id = %s AND is_active = TRUE
            ORDER BY last_updated DESC
            LIMIT 1
        """, (user_id,))
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": str(row[0]), "user_id": row[1],
            "latitude": row[2], "longitude": row[3],
            "accuracy_m": row[4],
            "city": row[5], "region": row[6],
            "country": row[7], "country_code": row[8],
            "location_source": row[9],
            "location_visibility": row[10],
            "last_updated": row[11].isoformat() if row[11] else None,
            "created_at": row[12].isoformat() if row[12] else None,
        }


def remove_location(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""
            DELETE FROM user_locations
            WHERE user_id = %s
        """, (user_id,))
        deleted = cur.rowcount > 0
        if deleted:
            cur.execute("""
                UPDATE users SET latitude = NULL, longitude = NULL, location = ''
                WHERE id = %s
            """, (user_id,))
            cur.execute("""
                UPDATE profile_core SET latitude = NULL, longitude = NULL
                WHERE user_id = %s
            """, (user_id,))
        return deleted


def get_visible_location(conn, owner_id, viewer_id, location=None):
    loc = location if location is not None else get_current_location(conn, owner_id)
    if not loc:
        return None
    vis = loc.get("location_visibility", "city")
    if vis == "hidden":
        return None
    is_owner = (viewer_id is not None and viewer_id == owner_id)
    if vis == "exact":
        if is_owner:
            return {
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "city": loc["city"],
                "region": loc["region"],
                "country": loc["country"],
                "accuracy_m": loc["accuracy_m"],
            }
        vis = "city"
    if vis == "city":
        result = {}
        if loc.get("city"):
            result["city"] = loc["city"]
        if loc.get("region"):
            result["region"] = loc["region"]
        if loc.get("country"):
            result["country"] = loc["country"]
        return result if result else None
    if vis == "distance":
        return None
    return None


def haversine_km(lat1, lng1, lat2, lng2):
    import math
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlng / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def is_blocked_pair(conn, user_a_id, user_b_id):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT 1 FROM profile_blocked
            WHERE (blocker_id = %s AND blocked_id = %s)
               OR (blocker_id = %s AND blocked_id = %s)
            LIMIT 1
        """, (user_a_id, user_b_id, user_b_id, user_a_id))
        return cur.fetchone() is not None


def get_distance_between(conn, user_a_id, user_b_id, known_location_b=None):
    if is_blocked_pair(conn, user_a_id, user_b_id):
        return None
    a = get_current_location(conn, user_a_id)
    b = known_location_b if known_location_b is not None else get_current_location(conn, user_b_id)
    if not a or not b:
        return None
    if a["location_visibility"] == "hidden" or b["location_visibility"] == "hidden":
        return None
    return round(haversine_km(a["latitude"], a["longitude"],
                               b["latitude"], b["longitude"]), 1)


def find_nearby_users(conn, user_id, radius_km=50, limit=20):
    loc = get_current_location(conn, user_id)
    if not loc:
        return []
    lat, lng = loc["latitude"], loc["longitude"]
    if loc["location_visibility"] == "hidden":
        return []
    with conn.cursor() as cur:
        cur.execute("""
            WITH nearby AS (
                SELECT u.id, u.username, u.avatar, u.first_name, u.age,
                       u.gender, u.location, u.is_online, u.last_active,
                       ul.latitude, ul.longitude, ul.city, ul.location_visibility,
                       (SELECT ppv.profile_visibility
                        FROM profile_privacy_v2 ppv
                        WHERE ppv.user_id = u.id) AS profile_vis
                FROM users u
                JOIN user_locations ul ON ul.user_id = u.id AND ul.is_active = TRUE
                WHERE u.id != %s
                  AND ul.location_visibility != 'hidden'
                  AND ul.latitude IS NOT NULL
                  AND ul.longitude IS NOT NULL
                  AND (SELECT ppv2.profile_visibility
                       FROM profile_privacy_v2 ppv2
                       WHERE ppv2.user_id = u.id) IN ('public','members')
                  AND NOT EXISTS (
                      SELECT 1 FROM profile_blocked pb
                      WHERE (pb.blocker_id = %s AND pb.blocked_id = u.id)
                         OR (pb.blocker_id = u.id AND pb.blocked_id = %s)
                  )
                ORDER BY (ul.latitude - %s)^2 + (ul.longitude - %s)^2
                LIMIT %s
            )
            SELECT id, username, avatar, first_name, age, gender,
                   location, city, is_online, last_active,
                   latitude, longitude
            FROM nearby
        """, (user_id, user_id, user_id, lat, lng, int(limit * 2)))
        rows = cur.fetchall()
        results = []
        for r in rows:
            distance = round(haversine_km(lat, lng, r[10], r[11]), 1)
            if distance > radius_km:
                continue
            results.append({
                "id": r[0], "username": r[1], "avatar": r[2] or "",
                "first_name": r[3] or "", "age": r[4], "gender": r[5] or "",
                "location": r[6] or "", "city": r[7] or "",
                "is_online": r[8] or False, "last_active": r[9],
                "distance_km": distance,
            })
            if len(results) >= limit:
                break
        return results


def get_nearby_count(conn, user_id, radius_km=50):
    loc = get_current_location(conn, user_id)
    if not loc:
        return 0
    lat, lng = loc["latitude"], loc["longitude"]
    with conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) FROM user_locations ul
            WHERE ul.user_id != %s
              AND ul.is_active = TRUE
              AND ul.location_visibility != 'hidden'
              AND NOT EXISTS (
                  SELECT 1 FROM profile_blocked pb
                  WHERE (pb.blocker_id = %s AND pb.blocked_id = ul.user_id)
                     OR (pb.blocker_id = ul.user_id AND pb.blocked_id = %s)
              )
              AND (latitude - %s)^2 + (longitude - %s)^2 < %s
        """, (user_id, user_id, user_id, lat, lng, (radius_km / 111.0) ** 2))
        row = cur.fetchone()
        return row[0] if row else 0


def update_visibility(conn, user_id, visibility):
    if visibility not in VALID_VISIBILITY:
        return False
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE user_locations
            SET location_visibility = %s, last_updated = NOW()
            WHERE user_id = %s AND is_active = TRUE
        """, (visibility, user_id))
        return cur.rowcount > 0


def get_permission_status(conn, user_id):
    loc = get_current_location(conn, user_id)
    if not loc:
        return {"has_location": False, "visibility": None, "last_updated": None}
    return {
        "has_location": True,
        "visibility": loc["location_visibility"],
        "last_updated": loc["last_updated"],
        "source": loc["location_source"],
        "city": loc["city"],
    }
