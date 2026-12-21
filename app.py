import os
import secrets
import logging
import atexit
import sys
import hmac
import time
from urllib.parse import urlparse, urljoin
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from pathlib import Path
load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")

# macOS Homebrew Python ships without system CA roots, so aiohttp (and any
# HTTPS client) fails TLS verification. Route create_default_context through
# certifi's bundle BEFORE any third-party package (aiohttp caches its default
# SSL context at import time) can build a context.
import ssl  # noqa: E402
import certifi  # noqa: E402
if not getattr(ssl, "_NAMVIBE_CERTIFI_PATCHED", False):
    _orig_default_context = ssl.create_default_context
    def _certifi_default_context(*args, **kwargs):
        kwargs.setdefault("cafile", certifi.where())
        return _orig_default_context(*args, **kwargs)
    ssl.create_default_context = _certifi_default_context
    ssl._NAMVIBE_CERTIFI_PATCHED = True

import psycopg
import psycopg_pool
import redis
from redis.retry import Retry
from redis.backoff import NoBackoff
from scripts.run_migrations import validate_runtime_migration_state
from extensions import socketio
from services.discovery_policy import public_account_sql, feed_avatar_sql, HOME_MEMBER_SQL
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, abort, flash, has_request_context, g, send_file
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("namvibe")

_secret_key = os.getenv("SECRET_KEY", "")
_local_dev = os.getenv("FLASK_ENV", "production") == "development"
if not _secret_key:
    if _local_dev:
        _secret_key = secrets.token_hex(32)
        logger.warning("SECRET_KEY not set. Generated ephemeral key for development. Sessions will not persist across restarts.")
    else:
        print("FATAL: SECRET_KEY environment variable is required in production.", file=sys.stderr)
        sys.exit(1)

app = Flask(__name__)

# Share only compiled Jinja instructions across workers. Templates still
# render per request, with the original session, authorization and headers.
def _enable_template_bytecode():
    from jinja2 import FileSystemBytecodeCache
    directory = Path(app.instance_path) / "jinja-bytecode-v1"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        if (not directory.is_symlink() and directory.is_dir() and
                info.st_uid == os.getuid() and not (info.st_mode & 0o077)
                and os.access(directory, os.W_OK)):
            app.jinja_env.bytecode_cache = FileSystemBytecodeCache(str(directory))
    except OSError:
        app.logger.warning("Compiled template storage unavailable")


_enable_template_bytecode()
app.secret_key = _secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
# M1: Secure cookie only behind HTTPS. Production should set
# SESSION_COOKIE_SECURE=1 (behind the TLS-terminating proxy / direct TLS).
# Local development and the HTTP test server keep the cookie non-secure.
app.config["SESSION_COOKIE_SECURE"] = (os.getenv("SESSION_COOKIE_SECURE") or "").lower() in ("1", "true", "yes", "on")
# M7: bound request bodies before any route runs. The shared social uploader
# accepts the existing 50 MB video limit, while each media route applies its
# stricter image/video limit after reading at most limit + 1 bytes.
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_CONTENT_LENGTH", str(64 * 1024 * 1024)))
# Explicit test-environment flags. Nothing test-only is enabled implicitly;
# the verification-token helper endpoint is only registered in the URL map
# when ENABLE_TEST_ENDPOINTS is set or the app is explicitly in testing mode.
app.config["TESTING"] = os.getenv("APP_ENV") == "test" or os.getenv("FLASK_ENV") == "test"
app.config["ALLOW_TEST_VERIFICATION_ENDPOINT"] = (
    app.config["TESTING"]
    or (os.getenv("ENABLE_TEST_ENDPOINTS") or "").lower() in ("1", "true", "yes", "on")
)
# M2: set TRUSTED_PROXIES to a comma-separated list of proxy addresses that are
# allowed to send X-Forwarded-For. The client IP helper below only trusts
# forwarded headers from those peers; otherwise it returns request.remote_addr.
TRUSTED_PROXIES = [p.strip() for p in (os.getenv("TRUSTED_PROXIES") or "").split(",") if p.strip()]

DATABASE_URL = os.getenv("DATABASE_URL", "")
REDIS_URL = os.getenv("REDIS_URL", "")
REDIS_SSL_CERT_REQS = (os.getenv("REDIS_SSL_CERT_REQS", "") or "").strip().lower()
if REDIS_SSL_CERT_REQS and REDIS_SSL_CERT_REQS not in ("none", "optional", "required"):
    REDIS_SSL_CERT_REQS = ""
if REDIS_SSL_CERT_REQS and REDIS_URL and "ssl_cert_reqs" not in REDIS_URL:
    REDIS_URL = REDIS_URL + ("&" if "?" in REDIS_URL else "?") + "ssl_cert_reqs=" + REDIS_SSL_CERT_REQS
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_BUCKET = os.getenv("SUPABASE_BUCKET", "profiles")
LIVEKIT_URL = os.getenv("LIVEKIT_URL", "")
APP_NAME = os.getenv("APP_NAME", "NamVibe")
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "5000"))

_pool = None

socketio.init_app(
    app,
    async_mode="threading",
    cors_allowed_origins=[],
    manage_session=False,
    message_queue=None if "pytest" in sys.modules else (REDIS_URL or None),
    logger=False,
    engineio_logger=False,
)

def _sql_command(sql):
    if not sql:
        return "UNKNOWN"
    text = sql.lstrip()
    while True:
        if text.startswith("--"):
            nl = text.find("\n")
            if nl == -1:
                return "UNKNOWN"
            text = text[nl + 1:].lstrip()
            continue
        if text.startswith("/*"):
            end = text.find("*/")
            if end == -1:
                return "UNKNOWN"
            text = text[end + 2:].lstrip()
            continue
        break
    return text.split(None, 1)[0].upper() if text else "UNKNOWN"

def _get_pool():
    global _pool
    if _pool is None:
        min_size = int(os.getenv("DB_POOL_MIN", "2"))
        max_size = max(min_size, min(int(os.getenv("DB_POOL_MAX", "10")), 5))
        timeout = int(os.getenv("DB_POOL_TIMEOUT", "10"))
        _pool = psycopg_pool.ConnectionPool(
            DATABASE_URL,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            kwargs={"connect_timeout": 6, "keepalives": 1, "keepalives_idle": 25,
                    "keepalives_interval": 8, "keepalives_count": 3},
            max_idle=90,
            max_lifetime=900,
            # Broken connections are discarded by the pool on return. Avoid a remote ping on every checkout.
            open=True,
        )
    return _pool


def _close_pool():
    global _pool
    if _pool is not None:
        try:
            _pool.close()
        finally:
            _pool = None


atexit.register(_close_pool)

@contextmanager
def _db():
    with _get_pool().connection() as conn:
        if os.getenv("NAMVIBE_ROW_CONTEXT") == "1" and has_request_context() and session.get("user_id"):
            # Transaction-local, so pooled connections cannot retain the previous viewer.
            conn.execute("SELECT set_config('namvibe.viewer', %s, true)", (str(session["user_id"]),))
        yield conn

def _feed_read(operation):
    """Retry a disconnected read once. Never wrap writes or user actions here."""
    for attempt in range(2):
        try:
            with _db() as conn:
                previous = conn.autocommit
                if not getattr(getattr(conn, "info", None), "transaction_status", 0):
                    conn.autocommit = True
                try:
                    return operation(conn)
                finally:
                    if not conn.closed:
                        if not getattr(getattr(conn, "info", None), "transaction_status", 0):
                            conn.autocommit = previous
        except psycopg.OperationalError as exc:
            if attempt or isinstance(exc, psycopg_pool.PoolTimeout) or (
                    exc.sqlstate and not exc.sqlstate.startswith("08")):
                raise
            logger.warning("Reconnecting for homepage read")


def _query(sql, params=None):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cmd = _sql_command(sql)
            has_description = cur.description is not None
            logger.debug(
                "DB query executed: func=_query cmd=%s path=%s has_description=%s",
                cmd,
                request.path if has_request_context() else "",
                has_description,
            )
            if cur.description is None:
                raise RuntimeError("_query() requires a row-producing statement")
            return cur.fetchall()

def _query_one(sql, params=None):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cmd = _sql_command(sql)
            has_description = cur.description is not None
            logger.debug(
                "DB query executed: func=_query_one cmd=%s path=%s has_description=%s",
                cmd,
                request.path if has_request_context() else "",
                has_description,
            )
            if cur.description is None:
                raise RuntimeError("_query_one() requires a row-producing statement")
            return cur.fetchone()

def _execute(sql, params=None):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cmd = _sql_command(sql)
            has_description = cur.description is not None
            logger.debug(
                "DB mutation executed: func=_execute cmd=%s path=%s has_description=%s",
                cmd,
                request.path if has_request_context() else "",
                has_description,
            )
            return cur.rowcount

def _query_on(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()

def _query_one_on(conn, sql, params=None):
    rows = _query_on(conn, sql, params)
    return rows[0] if rows else None

def _group_rows(rows, key_idx):
    grouped = {}
    for r in rows:
        grouped.setdefault(r[key_idx], []).append(r)
    return grouped

PUBLIC_MEGA_SQL = """
SELECT json_build_object(
  'total_members', (SELECT COUNT(*) FROM users u WHERE u.email NOT LIKE '%%@namvibe.local' AND u.username != '' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')),
  'online_count', (SELECT COUNT(*) FROM users u WHERE u.is_online = TRUE AND u.last_active >= NOW() - INTERVAL '15 minutes' AND u.email NOT LIKE '%%@namvibe.local' AND u.username != '' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')),
  'nearby_count', (SELECT COUNT(*) FROM users u WHERE u.latitude IS NOT NULL AND u.email NOT LIKE '%%@namvibe.local' AND u.username != '' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')),
  'events', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT id, title, description, date_time, location, attendee_count FROM events WHERE date_time >= NOW() ORDER BY date_time ASC LIMIT 10) t),
  'communities', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT id, name, description, member_count, category FROM communities ORDER BY member_count DESC LIMIT 12) t),
  'homepage_sections', (SELECT COALESCE(json_object_agg(s.slug, json_build_object('slug', s.slug, 'title', s.title, 'subtitle', s.subtitle, 'icon', s.icon, 'sort_order', s.sort_order)), '{}'::json) FROM (SELECT slug, title, subtitle, icon, sort_order FROM homepage_sections WHERE is_active = TRUE ORDER BY sort_order ASC) s),
  'success_stories', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT id, couple_names, story_text, date_together FROM success_stories ORDER BY created_at DESC LIMIT 10) t),
  'articles', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT id, title, excerpt, read_time, author_name FROM articles ORDER BY created_at DESC LIMIT 10) t),
  'ice_breakers', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM ice_breakers ORDER BY RANDOM() LIMIT 12) t),
  'relationship_advice', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM articles WHERE category IN ('relationships','dating','psychology') ORDER BY created_at DESC LIMIT 10) t),
  'safety_items', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM safety_items WHERE is_active = TRUE ORDER BY priority ASC LIMIT 10) t),
  'premium_benefits', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM premium_benefits WHERE is_active = TRUE ORDER BY sort_order ASC LIMIT 20) t),
  'nav_links', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM nav_links WHERE is_active = TRUE ORDER BY sort_order ASC) t),
  'featured_members', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, u.age, u.gender, u.location, u.verified, u.premium, u.membership_level, u.bio, u.is_online FROM users u WHERE u.id != COALESCE(%(viewer_id)s, -1) AND u.username != '' AND u.email NOT LIKE '%%@namvibe.local' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$') AND NOT (COALESCE(%(viewer_id)s, -1) > 0 AND EXISTS (SELECT 1 FROM profile_blocked pb WHERE (pb.blocker_id = COALESCE(%(viewer_id)s, -1) AND pb.blocked_id = u.id) OR (pb.blocker_id = u.id AND pb.blocked_id = COALESCE(%(viewer_id)s, -1)))) ORDER BY u.created_at DESC LIMIT 12) t),
  'spotlights', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (
    SELECT sp.id, sp.title, sp.reason,
           u.id AS user_id, u.username, u.first_name, u.last_name, u.avatar,
           u.age, u.location, u.is_online, u.verified, u.premium
    FROM spotlight_profiles sp
    JOIN users u ON u.id = sp.user_id
    LEFT JOIN profile_core pc ON pc.user_id = u.id
    WHERE sp.is_active = TRUE
      AND sp.starts_at <= NOW()
      AND sp.ends_at >= NOW()
      AND u.username != ''
      AND u.email NOT LIKE '%%@namvibe.local'
      AND u.account_status NOT IN ('suspended', 'blocked', 'rejected')
      AND u.account_status NOT IN ('deactivated', 'inactive', 'deleted')
      AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')
      AND (pc.user_id IS NULL OR pc.profile_status = 'active')
      AND NOT (COALESCE(%(viewer_id)s, -1) > 0 AND EXISTS (
        SELECT 1 FROM profile_blocked pb
        WHERE (pb.blocker_id = COALESCE(%(viewer_id)s, -1) AND pb.blocked_id = u.id)
           OR (pb.blocker_id = u.id AND pb.blocked_id = COALESCE(%(viewer_id)s, -1))
      ))
    ORDER BY sp.ends_at ASC, sp.created_at DESC
    LIMIT 3
  ) t),
  'nearby_users', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, u.age, u.gender, u.location, u.is_online, u.verified, u.premium FROM users u WHERE u.id != COALESCE(%(viewer_id)s, -1) AND u.username != '' AND u.email NOT LIKE '%%@namvibe.local' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$') AND NOT (COALESCE(%(viewer_id)s, -1) > 0 AND EXISTS (SELECT 1 FROM profile_blocked pb WHERE (pb.blocker_id = COALESCE(%(viewer_id)s, -1) AND pb.blocked_id = u.id) OR (pb.blocker_id = u.id AND pb.blocked_id = COALESCE(%(viewer_id)s, -1)))) ORDER BY u.created_at DESC LIMIT 20) t),
  'active_members', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (
    SELECT u.id AS user_id, u.username, u.first_name, u.last_name, u.avatar, u.is_online
    FROM users u
    WHERE u.is_online = TRUE
      AND u.last_active >= NOW() - INTERVAL '15 minutes'
      AND u.id != COALESCE(%(viewer_id)s, -1)
      AND u.username != ''
      AND u.email NOT LIKE '%%@namvibe.local'
      AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted')
      AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')
      AND NOT (COALESCE(%(viewer_id)s, -1) > 0 AND EXISTS (
        SELECT 1 FROM profile_blocked pb
        WHERE (pb.blocker_id = COALESCE(%(viewer_id)s, -1) AND pb.blocked_id = u.id)
           OR (pb.blocker_id = u.id AND pb.blocked_id = COALESCE(%(viewer_id)s, -1))
      ))
    ORDER BY u.last_active DESC
    LIMIT 6
  ) t),
  'swipe_candidates', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, u.bio, u.age, u.gender, u.location, u.verified, u.premium FROM users u WHERE u.id != COALESCE(%(viewer_id)s, -1) AND u.username != '' AND u.email NOT LIKE '%%@namvibe.local' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$') ORDER BY RANDOM() LIMIT 20) t),
  'ai_match', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, u.bio, u.age, u.gender, u.location, u.verified, u.premium FROM users u WHERE u.id != COALESCE(%(viewer_id)s, -1) AND u.username != '' AND u.email NOT LIKE '%%@namvibe.local' AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted') AND NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$') ORDER BY RANDOM() LIMIT 1) t),
  'footer_links', (SELECT COALESCE(json_object_agg(fl.section, fl.links), '{}'::json) FROM (SELECT section, COALESCE(json_agg(json_build_object('label', label, 'url', url, 'sort_order', sort_order, 'icon', icon)), '[]'::json) as links FROM footer_links WHERE is_active = TRUE GROUP BY section ORDER BY section) fl)
) as data
"""
# Disposable discovery fixtures use a deliberately narrow namespace. Keep
# every public homepage subquery aligned with that exact namespace so fixture
# members never leak into real-user recommendations or counts.
PUBLIC_MEGA_SQL = PUBLIC_MEGA_SQL.replace(
    "NOT (u.username ~ '^nvhome_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')",
    public_account_sql("u"),
)

from services.notification_service import notification_visibility

USER_MEGA_SQL = """
SELECT json_build_object(
  'notifications', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT n.* FROM notifications n WHERE n.user_id = %s AND """ + notification_visibility('n') + """ ORDER BY n.created_at DESC LIMIT 20) t),
  'friend_suggestions', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT fs.id, fs.suggested_id, fs.reason, fs.mutual_friends, u.username, u.first_name, u.last_name, u.avatar FROM friend_suggestions fs JOIN users u ON u.id = fs.suggested_id WHERE fs.user_id = %s ORDER BY fs.mutual_friends DESC LIMIT 10) t),
  'ai_recommendations', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM ai_recommendations WHERE user_id = %s ORDER BY score DESC LIMIT 10) t),
  'user_achievements', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT a.id, a.name, a.description, a.icon, ua.earned_at FROM user_achievements ua JOIN achievements a ON a.id = ua.achievement_id WHERE ua.user_id = %s ORDER BY ua.earned_at DESC LIMIT 20) t),
  'daily_rewards', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM daily_rewards WHERE user_id = %s AND reward_date = CURRENT_DATE) t),
  'verification', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM user_verification WHERE user_id = %s) t),
  'wallet', (SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT * FROM wallet WHERE user_id = %s) t),
  'unread_messages', (SELECT COUNT(*) FROM messages WHERE recipient_id = %s AND read_at IS NULL AND deleted_at IS NULL AND deleted_for_everyone_at IS NULL),
  'unread_notifications', (SELECT COUNT(*) FROM notifications n WHERE n.user_id = %s AND n.is_read = FALSE AND """ + notification_visibility('n') + """ )
) as data
"""
USER_MEGA_SQL = USER_MEGA_SQL.replace(
    "WHERE fs.user_id = %s",
    f"WHERE fs.user_id = %s AND {public_account_sql('u')}",
)

def _home_date_label(value):
    """Render a cache-safe short date label for homepage events.

    The homepage mega query ships event datetime values through JSON, so
    they arrive as ISO strings even on a cold cache (json.dumps(default=str)
    keeps them strings in the Redis blob). Never assume a Python datetime.
    """
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d %b")
    try:
        parsed = datetime.fromisoformat(str(value).rstrip("Z"))
        return parsed.strftime("%d %b")
    except (TypeError, ValueError):
        try:
            return str(value)[:10]
        except Exception:
            return ""


def _load_homepage_data(conn, uid=None):
    data = {}
    try:
        with conn.cursor() as cur:
            cur.execute(PUBLIC_MEGA_SQL, {"viewer_id": uid})
            row = cur.fetchone()
            if row and row[0]:
                data = row[0]
    except Exception as e:
        logger.error("Public mega query failed: %s", e)
        data = {}

    for ev in data.get("events") or []:
        if isinstance(ev, dict):
            ev["date_label"] = _home_date_label(ev.get("date_time"))

    defaults = {
        "total_members": 0, "online_count": 0, "nearby_count": 0,
        "events": [], "success_stories": [], "articles": [],
        "ice_breakers": [], "relationship_advice": [],
        "safety_items": [],
        "premium_benefits": [], "nav_links": [], "footer_links": {},
        "featured_members": [], "nearby_users": [], "swipe_candidates": [],
        "communities": [], "homepage_sections": {},
        "spotlights": [], "active_members": [],
         "sponsored_ads": [],
         "stories": [],
    }
    for k, v in defaults.items():
        data.setdefault(k, v)

    # Apply the same profile-visibility gate to every member list returned by
    # the public mega query.  The SQL intentionally stays broad for one-shot
    # loading, while this single batched check prevents hidden profiles from
    # leaking through featured/nearby recommendations.
    candidate_lists = ("featured_members", "nearby_users", "active_members", "swipe_candidates")
    candidate_ids = {
        member.get("id") or member.get("user_id")
        for key in candidate_lists
        for member in (data.get(key) or [])
        if isinstance(member, dict) and (member.get("id") or member.get("user_id"))
    }
    if candidate_ids:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id FROM profile_core WHERE user_id = ANY(%s) AND profile_status <> 'active'",
                    (list(candidate_ids),),
                )
                hidden_ids = {row[0] for row in cur.fetchall()}
            for key in candidate_lists:
                data[key] = [
                    member for member in (data.get(key) or [])
                    if (member.get("id") or member.get("user_id")) not in hidden_ids
                ]
        except Exception as e:
            logger.error("Homepage profile visibility filter failed: %s", e)
            for key in candidate_lists:
                data[key] = []

    if isinstance(data.get("ai_match"), list):
        data["ai_match"] = data["ai_match"][0] if data["ai_match"] else None
    for k in ["daily_rewards", "verification", "wallet"]:
        if isinstance(data.get(k), list):
            data[k] = data[k][0] if data[k] else None

    distance = None
    try:
        from flask import request as _req
        distance = _req.args.get("distance", type=int)
        if distance is not None and distance <= 0:
            distance = None
    except Exception:
        pass

    if uid:
        try:
            with _db() as user_conn:
                with user_conn.cursor() as cur:
                    cur.execute(USER_MEGA_SQL, (uid, uid, uid, uid, uid, uid, uid, uid, uid))
                    row = cur.fetchone()
                    if row and row[0]:
                        data.update(row[0])
        except Exception as e:
            logger.error("User mega query failed: %s", e)

        if distance:
            try:
                with _db() as loc_conn:
                    with loc_conn.cursor() as cur:
                        cur.execute("SELECT latitude, longitude FROM users WHERE id = %s", (uid,))
                        loc = cur.fetchone()
                        if loc and loc[0] is not None and loc[1] is not None:
                            cur.execute(
                                """
                                SELECT u.id, u.username, u.first_name, u.last_name, u.avatar, u.age,
                                       u.gender, u.location, u.is_online, u.verified, u.premium
                                FROM users u
                                WHERE u.id != %s AND u.username != ''
                                  AND u.email NOT LIKE '%%@namvibe.local'
                                  AND u.account_status NOT IN ('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted')
                                  AND NOT (u.username ~ '^nvhome_[abc]_[a-f0-9]{8}$' AND u.email ~ '@example[.]test$')
                                  AND u.latitude IS NOT NULL AND u.longitude IS NOT NULL
                                  AND 6371 * 2 * asin(sqrt(
                                        power(sin(radians(u.latitude - %s) / 2), 2)
                                        + cos(radians(%s)) * cos(radians(u.latitude))
                                        * power(sin(radians(u.longitude - %s) / 2), 2))) <= %s
                                ORDER BY 6371 * 2 * asin(sqrt(
                                        power(sin(radians(u.latitude - %s) / 2), 2)
                                        + cos(radians(%s)) * cos(radians(u.latitude))
                                        * power(sin(radians(u.longitude - %s) / 2), 2)))
                                LIMIT 20
                                """,
                                (uid, loc[0], loc[0], loc[1], distance, loc[0], loc[0], loc[1]),
                            )
                            cols = [c[0] for c in cur.description]
                            data["nearby_users"] = [dict(zip(cols, r)) for r in cur.fetchall()]
            except Exception as e:
                logger.error("Nearby distance query failed: %s", e)

    for k in ["notifications", "friend_suggestions", "ai_recommendations",
              "user_achievements", "daily_rewards", "verification", "wallet"]:
        data.setdefault(k, [] if k not in ("daily_rewards", "verification", "wallet") else None)
    data.setdefault("unread_messages", 0)
    data.setdefault("unread_notifications", 0)

    for k in ["daily_rewards", "verification", "wallet", "ai_match"]:
        v = data.get(k)
        if isinstance(v, list):
            data[k] = v[0] if v else None

    return data

_redis = None
_redis_retry_at = 0

def _get_redis():
    global _redis, _redis_retry_at
    if _redis is False and time.monotonic() >= _redis_retry_at:
        _redis = None
    if _redis is None and REDIS_URL:
        try:
            _redis = redis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=0.8, socket_timeout=0.8, retry=Retry(NoBackoff(), 0))
            _redis.ping()
        except Exception as e:
            logger.warning("Redis unavailable: %s", e)
            _redis = False
            _redis_retry_at = time.monotonic() + 60
    return _redis if _redis else None

def _cache_get(key):
    global _redis, _redis_retry_at
    r = _get_redis()
    if r:
        try: return r.get(f"namvibe:{key}")
        except (redis.exceptions.RedisError, OSError):
            _redis = False
            _redis_retry_at = time.monotonic() + 60
    return None

def _cache_set(key, value, ttl=300):
    global _redis, _redis_retry_at
    r = _get_redis()
    if r:
        try: r.setex(f"namvibe:{key}", ttl, value)
        except (redis.exceptions.RedisError, OSError):
            _redis = False
            _redis_retry_at = time.monotonic() + 60

def _cache_invalidate(prefix):
    r = _get_redis()
    if r:
        try:
            for k in r.scan_iter(f"namvibe:{prefix}*"):
                r.delete(k)
        except: pass

# ---------------------------------------------------------------------------
# Greeting helper
# ---------------------------------------------------------------------------
def _get_greeting():
    hour = datetime.now().hour
    if hour < 12: return "Good Morning"
    if hour < 17: return "Good Afternoon"
    return "Good Evening"

# ---------------------------------------------------------------------------
# DB loaders — all 30 homepage sections
# ---------------------------------------------------------------------------
def load_stories(limit=20):
    return _query(
        f"SELECT s.* FROM stories s JOIN users u ON u.id = s.user_id "
        f"WHERE COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') > NOW() "
        f"AND {public_account_sql('u')} "
        "ORDER BY s.created_at ASC, s.id ASC LIMIT %s", (limit,)
    )

def load_reels(limit=20):
    return _query(
        """
        SELECT r.*
        FROM reels r
        JOIN users u ON u.id = r.user_id
        WHERE r.visibility = 'public'
          AND r.moderation_status = 'approved'
          AND r.is_archived = FALSE
          AND r.is_draft = FALSE
          AND r.deleted_at IS NULL
        ORDER BY r.created_at DESC
        LIMIT %s
        """,
        (limit,),
    )

def load_live_streams(limit=20):
    return _query('SELECT * FROM live_streams WHERE is_live = TRUE ORDER BY viewer_count DESC LIMIT %s', (limit,))

def load_events(limit=10):
    return _query("SELECT * FROM events WHERE publication_state = 'published' AND date_time >= NOW() ORDER BY date_time ASC LIMIT %s", (limit,))

def load_ice_breakers(limit=12):
    return _query('SELECT * FROM ice_breakers ORDER BY RANDOM() LIMIT %s', (limit,))

def load_articles(category=None, limit=10):
    if category:
        return _query('SELECT * FROM articles WHERE category = %s ORDER BY created_at DESC LIMIT %s', (category, limit))
    return _query('SELECT * FROM articles ORDER BY created_at DESC LIMIT %s', (limit,))

def load_relationship_advice(limit=10):
    return _query("SELECT * FROM articles WHERE category IN ('relationships','dating','psychology') ORDER BY created_at DESC LIMIT %s", (limit,))

def load_success_stories(limit=10):
    return _query('SELECT * FROM success_stories ORDER BY created_at DESC LIMIT %s', (limit,))

def load_communities(limit=20):
    return _feed_read(lambda db: db.execute('SELECT * FROM communities ORDER BY member_count DESC LIMIT %s', (limit,)).fetchall())

def load_voice_rooms(limit=20):
    return _query('SELECT * FROM voice_rooms WHERE is_active = TRUE ORDER BY participant_count DESC LIMIT %s', (limit,))

def load_gifts(limit=20):
    return _query('SELECT * FROM gifts ORDER BY popularity DESC LIMIT %s', (limit,))

def load_games(limit=20):
    return _query('SELECT * FROM games ORDER BY player_count DESC LIMIT %s', (limit,))

def load_polls(limit=10):
    return _query('SELECT * FROM polls WHERE is_active = TRUE ORDER BY created_at DESC LIMIT %s', (limit,))

def load_challenges(limit=10):
    return _query('SELECT * FROM challenges WHERE is_active = TRUE ORDER BY created_at DESC LIMIT %s', (limit,))

def load_trending_topics(limit=15):
    return _query('SELECT * FROM trending_topics ORDER BY trend_score DESC LIMIT %s', (limit,))

def load_notifications(user_id, limit=20):
    if not user_id: return []
    with _db() as conn:
        from services.notification_service import get_user_notifications
        return get_user_notifications(conn, user_id, limit=limit)

def load_safety_items(limit=10):
    return _query('SELECT * FROM safety_items WHERE is_active = TRUE ORDER BY priority ASC LIMIT %s', (limit,))

def load_recommendation_tabs():
    return _query('SELECT * FROM recommendation_tabs WHERE is_active = TRUE ORDER BY sort_order ASC')

def load_footer_links():
    rows = _query('SELECT * FROM footer_links WHERE is_active = TRUE ORDER BY section, sort_order')
    grouped = {}
    for r in rows:
        section = r[1]
        grouped.setdefault(section, []).append(r)
    return grouped

def load_premium_benefits(limit=20):
    return _query('SELECT * FROM premium_benefits WHERE is_active = TRUE ORDER BY sort_order ASC LIMIT %s', (limit,))

def load_nav_links():
    return _query('SELECT * FROM nav_links WHERE is_active = TRUE ORDER BY sort_order ASC')

def load_coming_soon_features():
    return _query('SELECT * FROM coming_soon_features WHERE is_active = TRUE ORDER BY created_at DESC')

# --- NEW section loaders ---

def load_featured_members(limit=12):
    return _query(
        f"SELECT id, username, first_name, last_name, avatar, age, gender, location, verified, premium, membership_level "
        f"FROM users WHERE username != '' AND {public_account_sql('users')} "
        "ORDER BY created_at DESC LIMIT %s", (limit,))

def load_nearby_users(lat=None, lng=None, limit=20):
    if lat and lng:
        return _query(
            f"SELECT id, username, first_name, last_name, avatar, age, gender, location, is_online, verified, premium FROM users WHERE latitude IS NOT NULL AND longitude IS NOT NULL AND {public_account_sql('users')} ORDER BY (latitude-%s)^2 + (longitude-%s)^2 LIMIT %s",
            (lat, lng, limit)
        )
    return _query(f"SELECT id, username, first_name, last_name, avatar, age, gender, location, is_online, verified, premium FROM users WHERE {public_account_sql('users')} ORDER BY created_at DESC LIMIT %s", (limit,))

def load_swipe_candidates(user_id=None, limit=20):
    return _query(f"SELECT id, username, first_name, last_name, avatar, bio, age, gender, location, verified, premium FROM users WHERE {public_account_sql('users')} ORDER BY RANDOM() LIMIT %s", (limit,))

def load_ai_match(user_id=None):
    row = _query_one(f"SELECT id, username, first_name, last_name, avatar, bio, age, gender, location, verified, premium FROM users WHERE {public_account_sql('users')} ORDER BY RANDOM() LIMIT 1")
    return row

def load_connecting_you():
    return _query('SELECT * FROM connecting_you_program WHERE is_active = TRUE ORDER BY sort_order ASC')

def load_music_tracks(limit=20):
    return _query('SELECT * FROM music_tracks ORDER BY created_at DESC LIMIT %s', (limit,))

def load_marketplace(limit=20):
    return _query('SELECT * FROM marketplace_items WHERE is_active = TRUE ORDER BY created_at DESC LIMIT %s', (limit,))

def load_products(limit=20):
    return _query('SELECT * FROM products WHERE is_active = TRUE ORDER BY created_at DESC LIMIT %s', (limit,))

def load_ai_recommendations(user_id, limit=10):
    if not user_id: return []
    return _query('SELECT * FROM ai_recommendations WHERE user_id = %s ORDER BY score DESC LIMIT %s', (user_id, limit))

def load_friend_suggestions(user_id, limit=10):
    if not user_id: return []
    return _query('SELECT * FROM friend_suggestions WHERE user_id = %s ORDER BY mutual_friends DESC LIMIT %s', (user_id, limit))

def load_user_achievements(user_id, limit=20):
    if not user_id: return []
    return _query('SELECT a.*, ua.earned_at FROM user_achievements ua JOIN achievements a ON a.id = ua.achievement_id WHERE ua.user_id = %s ORDER BY ua.earned_at DESC LIMIT %s', (user_id, limit))

def load_daily_rewards(user_id):
    if not user_id: return []
    return _query('SELECT * FROM daily_rewards WHERE user_id = %s AND reward_date = CURRENT_DATE', (user_id,))

def load_user_verification(user_id):
    if not user_id: return None
    return _query_one('SELECT * FROM user_verification WHERE user_id = %s', (user_id,))

def load_unread_messages(user_id):
    if not user_id: return 0
    row = _query_one(
        """
        SELECT COUNT(*) FROM messages
        WHERE recipient_id = %s
          AND read_at IS NULL
          AND deleted_at IS NULL
          AND deleted_for_everyone_at IS NULL
        """,
        (user_id,),
    )
    return row[0] if row else 0

def load_unread_notifications(user_id):
    if not user_id: return 0
    with _db() as conn:
        from services.notification_service import get_unread_count
        return get_unread_count(conn, user_id)

def load_user_wallet(user_id):
    if not user_id: return None
    return _query_one('SELECT * FROM wallet WHERE user_id = %s', (user_id,))

# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------
def get_online_count():
    row = _query_one(f"SELECT COUNT(*) FROM users WHERE is_online = TRUE AND last_active >= NOW() - INTERVAL '15 minutes' AND {public_account_sql('users')}")
    return row[0] if row else 0

def get_nearby_count():
    row = _query_one(f"SELECT COUNT(*) FROM users WHERE latitude IS NOT NULL AND {public_account_sql('users')}")
    return row[0] if row else 0

def get_total_members():
    row = _query_one(f"SELECT COUNT(*) FROM users WHERE {public_account_sql('users')}")
    return row[0] if row else 0

# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------
def generate_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]

app.jinja_env.globals["csrf_token"] = generate_csrf_token

# Phase 11B: machine-to-machine provider callback webhook.  It has no browser
# session, so CSRF is undefined here; its sole authentication is the provider
# HMAC signature (strictly stronger than CSRF for server-to-server traffic).
# Phase 12 adds the WhatsApp provider callback with the same profile.
_CSRF_BYPASS_PATHS = {
    "/api/human-verification/callback",
    "/api/whatsapp-verification/callback",
}


@app.before_request
def check_owner_session():
    uid = session.get("user_id")
    if not uid or not (request.path == "/admin" or request.path.startswith("/admin/")):
        return
    from services.owner_credentials import credential_tag
    row = _query_one("""SELECT u.password_hash FROM users u JOIN staff_accounts s ON s.user_id=u.id
        WHERE u.id=%s AND s.is_platform_owner AND EXISTS (
          SELECT 1 FROM admin_audit_log a WHERE a.actor_user_id=u.id AND a.action='owner.credentials_updated'
        )""", (uid,))
    if row and not hmac.compare_digest(session.get("login_tag", ""), credential_tag(app.secret_key, row[0])):
        session.clear()
        return redirect("/auth/login?next=/admin", 303)


@app.before_request
def protect_post():
    # L3: constant-time comparison so a timing side-channel cannot recover
    # the CSRF token via repeated length/comparison guesses.
    if request.path in _CSRF_BYPASS_PATHS:
        return None
    # Profile media direct uploads bypass the general 16 MB JSON/form cap;
    # the media route applies the documented per-type limits after CSRF.
    if request.path.startswith("/businesses/manage/catalog/") and request.path.endswith("/photos"):
        request.max_content_length = 9 * 1024 * 1024
    if request.path == "/profile/verification":
        request.max_content_length = 9 * 1024 * 1024
    if request.path == "/profile/media/upload":
        request.max_content_length = 51 * 1024 * 1024
    if request.method in ("POST", "DELETE", "PUT"):
        token = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token")
        expected = session.get("_csrf_token") or ""
        if not token or not isinstance(token, str) or not expected:
            abort(403)
        first = token.encode("utf-8")
        second = expected.encode("utf-8")
        if len(first) != len(second) or not hmac.compare_digest(first, second):
            abort(403)


# ---------------------------------------------------------------------------
# Central account-status enforcement (H2)
# ---------------------------------------------------------------------------
# Paths that are member-only zones. Guests are unaffected (they have no
# session user_id); authenticated members whose ``users.account_status`` does
# not grant network access are blocked here before any route logic runs.
_MEMBER_ZONE_PREFIXES = (
    "/messages",
    "/matches",
    "/api/matching",
    "/api/messages/",
    "/api/posts/",
    "/api/photos/",
    "/api/home/posts",
    "/api/reels/",
    "/api/comments/",
    "/api/reel-comments/",
    "/api/calls/",
    "/api/live/",
    "/profile/action/",
    "/profile/media",
)
_MEMBER_ZONE_EXACT = ("/live/studio", "/live/analytics", "/api/matching")
_ONBOARDING_SETUP_PATHS = ("/profile/onboarding", "/profile/check-username")
_ONBOARDING_GATED_PREFIXES = ("/matches", "/messages", "/api/matching", "/api/messages/")
# Live watch is guest-visible; the broadcast/studio/management paths are not.
_MEMBER_LIVE_EXTRA_PREFIXES = ("/api/live/start",)
_MEMBER_LIVE_EXTRA_SUFFIX = "/broadcast"


def _is_member_zone(path):
    if path == "/profile":
        return True
    if path in _MEMBER_ZONE_EXACT:
        return True
    if path in _MEMBER_LIVE_EXTRA_PREFIXES:
        return True
    if path.endswith(_MEMBER_LIVE_EXTRA_SUFFIX):
        return True
    for prefix in _MEMBER_ZONE_PREFIXES:
        if path.startswith(prefix):
            return True
    return False


def _is_onboarding_gated_zone(path):
    return path == "/profile" or any(path.startswith(prefix) for prefix in _ONBOARDING_GATED_PREFIXES)


def _member_access_for(uid):
    cached = getattr(g, "_member_access", None)
    if cached is not None and cached[0] == uid:
        return cached[1]
    from services.authz_service import feature_access
    result = _feed_read(lambda conn: feature_access(conn, uid))
    g._member_access = (uid, result)
    return result


@app.before_request
def enforce_member_access():
    """Gate protected zones on the authoritative users.account_status."""
    uid = session.get("user_id")
    if not uid:
        return None
    if not _is_member_zone(request.path):
        return None
    allowed, reason, state = _member_access_for(uid)
    # The signed-in member can manage their own profile during setup and review.
    if request.endpoint == "profile_bp.profile_view" and state.get("state") != "RESTRICTED":
        return None
    from services.authz_service import basic_social
    if basic_social(state):
        if request.endpoint in {
            "profile_bp.action_follow", "profile_bp.action_unfollow",
            "profile_bp.action_follow_request", "profile_bp.action_remove_follower",
            "api_call_create", "api_call_active", "api_call_get", "api_call_token",
            "api_call_accept", "api_call_reject", "api_call_cancel", "api_call_end",
            "api_call_join", "api_call_leave", "api_call_mute_audio", "api_call_mute_video",
            "api_call_camera", "api_call_history", "api_call_history_delete", "api_call_missed", "api_call_devices",
            "api_call_webrtc_config",
        } or request.blueprint == 'call_push':
            return None
        if request.blueprint == "messages_bp" and not request.path.startswith("/messages/groups"):
            return None
    onboarding_required = state.get("state") == "ONBOARDING_REQUIRED"
    if onboarding_required and request.blueprint == "messages_bp" and not request.path.startswith("/messages/groups"):
        return None
    if not allowed and onboarding_required and not _is_onboarding_gated_zone(request.path):
        # Onboarding is a scoped feature gate: the setup flow and other
        # account-management surfaces must remain usable so the member can
        # complete it. Profile, matching, and messaging are gated below.
        return None
    if not allowed and not onboarding_required:
        if request.path.startswith("/api/") or (request.accept_mimetypes.best == "application/json"):
            return jsonify({"error": "Account restricted"}), 403
        return redirect(state.get("next_path") or url_for("registration_bp.registration_status"))
    if allowed:
        return None
    if not _is_onboarding_gated_zone(request.path) or request.path in _ONBOARDING_SETUP_PATHS:
        return None
    if state.get("state") == "ONBOARDING_REQUIRED":
        next_url = safe_next(request.url)
        target = url_for("profile_bp.profile_onboarding", next=next_url)
        if request.path.startswith("/api/") or request.is_json or (request.accept_mimetypes.best == "application/json"):
            return jsonify({"error": "Onboarding required", "next": target}), 403
        return redirect(target)
    if request.path.startswith("/api/") or request.is_json or (request.accept_mimetypes.best == "application/json"):
        return jsonify({"error": reason or "Account restricted"}), 403
    return redirect(state.get("next_path") or url_for("registration_bp.registration_status"))


@app.after_request
def _set_security_headers(resp):
    # M3: never leak the current page's URL to third-party origins on
    # navigation; same-origin referrers are enough for our flows.
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    # The local landmark engine is a high-sensitivity browser surface. Keep
    # its network boundary at same-origin even though the vendored MediaPipe
    # bundle contains optional utilization telemetry code. The page still
    # permits local WASM compilation and camera preview, but cannot establish
    # third-party fetch/XHR/WebSocket/EventSource/beacon connections.
    if request.path in ("/auth/verify/human", "/auth/register/photo"):
        resp.headers.setdefault(
            "Content-Security-Policy",
            "; ".join([
                "default-src 'self'",
                "script-src 'self' 'wasm-unsafe-eval'",
                "connect-src 'self'",
                "worker-src 'self' blob:",
                "media-src 'self' blob:",
                "img-src 'self' data: blob:",
                "style-src 'self'",
                "font-src 'self' data:",
                "object-src 'none'",
                "base-uri 'self'",
                "form-action 'self'",
                "frame-ancestors 'self'",
            ]),
        )
        resp.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(), geolocation=()",
        )
    if request.path == "/" or request.path.startswith(("/api/stories","/api/photos/")) or session.get("user_id"):
        resp.headers["Cache-Control"] = "private, no-store" if not request.path.startswith("/static/") else resp.headers.get("Cache-Control", "no-cache")
        resp.vary.add("Cookie")
    if (request.endpoint == "static" and request.args.get("v")
            and request.path.startswith(("/static/js/", "/static/css/"))
            and resp.status_code in (200, 304)):
        if not request.path.startswith(("/static/css/nvpack-", "/static/js/nvpack-")):
            resp.headers["Cache-Control"] = "public, max-age=86400"
    if (request.endpoint == "guest_home_feed" and not session.get("user_id")
            and resp.status_code == 200 and not resp.direct_passthrough
            and not resp.headers.get("Content-Encoding")
            and request.accept_encodings["gzip"] > 0):
        import gzip
        raw = resp.get_data()
        if len(raw) >= 1024:
            resp.set_data(gzip.compress(raw, compresslevel=3))
            resp.headers["Content-Encoding"] = "gzip"
            resp.vary.add("Accept-Encoding")
    return resp

# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------
def is_logged_in():
    return "user_id" in session

def current_user():
    if is_logged_in():
        uid = session["user_id"]
        row = _query_one('SELECT id, username, first_name, last_name, avatar, membership_level, profile_completion, premium, verified FROM users WHERE id = %s', (uid,))
        if row:
            return {
                "id": row[0], "username": row[1], "first_name": row[2] or "",
                "last_name": row[3] or "", "avatar": row[4] or "",
                "membership_level": row[5] or "free", "profile_completion": row[6] or 0,
                "premium": row[7] or False, "verified": row[8] or False,
            }
        return {"id": uid, "username": session.get("username", ""), "first_name": "", "last_name": "", "avatar": "", "membership_level": "free", "profile_completion": 0, "premium": False, "verified": False}
    return None


def get_client_ip():
    """Best-effort real client IP (M2).

    X-Forwarded-For is only honoured when it arrives from a peer we have
    explicitly configured in TRUSTED_PROXIES. Otherwise the socket remote_addr
    is used, which is the correct value when gunicorn terminates the
    connection directly (the default deployment).
    """
    forwarded = request.headers.get("X-Forwarded-For", "")
    peer = (request.remote_addr or "").strip()
    if forwarded and peer in TRUSTED_PROXIES:
        first = forwarded.split(",")[0].strip()
        try:
            import ipaddress
            ip = ipaddress.ip_address(first.split("/")[0])
            return str(ip)
        except ValueError:
            return peer
    return peer


# ---------------------------------------------------------------------------
# Socket event handlers
# ---------------------------------------------------------------------------
from flask_socketio import emit as _sio_emit, join_room, leave_room  # noqa: E402

@socketio.on("connect")
def _sio_connect():
    uid = session.get("user_id")
    if uid:
        join_room(f"user:{uid}")
        # Story-created events carry only an id; every client reconciles via
        # its authenticated, privacy-filtered /api/stories response.
        join_room("stories:public")


@socketio.on("disconnect")
def _sio_disconnect():
    pass


@socketio.on("stories:join")
def _sio_stories_join():
    """Authorize the lightweight story reconciliation room explicitly."""
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "not_authenticated"}
    join_room("stories:public")
    return {"ok": True}


@socketio.on("posts:join")
def _sio_posts_join(data):
    """Join only a post room the authenticated viewer can currently read."""
    uid = session.get("user_id")
    post_id = (data or {}).get("post_id")
    if not uid or not post_id:
        return {"ok": False, "error": "not_authorized"}
    try:
        post_id = int(post_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "invalid_post"}
    from services.post_service import get_post
    with _db() as conn:
        if not get_post(conn, post_id, uid):
            return {"ok": False, "error": "not_authorized"}
    join_room(f"post:{post_id}")
    return {"ok": True, "post_id": post_id}


@socketio.on("notifications:join")
def _sio_notifications_join():
    """Authorize the current user's private notification room."""
    uid = session.get("user_id")
    if not uid:
        return {"ok": False, "error": "not_authenticated"}
    join_room(f"user:{uid}")
    return {"ok": True}


@socketio.on("messaging:join")
def _sio_messaging_join(data):
    uid = session.get("user_id")
    if uid:
        join_room(f"user:{uid}")
    conv = (data or {}).get("conversation_id")
    if conv:
        join_room(f"conv:{conv}")
    _sio_emit("messaging:joined", {"ok": True})


@socketio.on("messaging:leave")
def _sio_messaging_leave(data):
    conv = (data or {}).get("conversation_id")
    if conv:
        leave_room(f"conv:{conv}")


@socketio.on("call:join")
def _sio_call_join(data):
    uid = session.get("user_id")
    if uid:
        join_room(f"user:{uid}")
    cid = (data or {}).get("call_id")
    if cid:
        join_room(f"call:{cid}")


@socketio.on("live:join")
def _sio_live_join(data):
    uid = session.get("user_id")
    if uid:
        join_room(f"user:{uid}")
    stream_id = (data or {}).get("stream_id")
    if uid and type(stream_id) is int:
        with _db() as conn:
            stream = _live_service().get_stream(conn, stream_id, uid)
            if stream and stream["status"]=="live" and not stream["is_banned"]:
                join_room(f"stream:{stream_id}")


@socketio.on("live:leave")
def _sio_live_leave(data):
    stream_id = (data or {}).get("stream_id")
    if stream_id:
        leave_room(f"stream:{stream_id}")

app.jinja_env.globals["is_logged_in"] = is_logged_in
app.jinja_env.globals["current_user"] = current_user
app.jinja_env.globals["app_name"] = APP_NAME
app.jinja_env.globals["supabase_url"] = SUPABASE_URL
app.jinja_env.globals["supabase_anon_key"] = SUPABASE_ANON_KEY
app.jinja_env.globals["supabase_bucket"] = SUPABASE_BUCKET

# ---------------------------------------------------------------------------
# Jinja filters for data formatting
# ---------------------------------------------------------------------------
from datetime import timezone as _tz

def _safe_datetime(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(value, fmt)
            except (ValueError, TypeError):
                continue
    return None

@app.template_filter("time_ago")
def time_ago_filter(value):
    """Bare relative-time label. Online/offline framing is handled by the
    caller so 'Last active Active ...' duplication can never occur.
    Returns e.g. 'just now', '3 minutes ago', '2 hours ago', 'yesterday',
    '5 days ago', or 'on 04 July 2026'."""
    dt = _safe_datetime(value)
    if dt is None:
        return ""
    now = datetime.now(_tz.utc) if dt.tzinfo else datetime.utcnow()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz.utc)
    diff = now - dt
    seconds = int(diff.total_seconds())
    if seconds < 0:
        seconds = 0
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        m = seconds // 60
        return f"{m} minute{'s' if m != 1 else ''} ago"
    if seconds < 86400:
        h = seconds // 3600
        return f"{h} hour{'s' if h != 1 else ''} ago"
    if seconds < 172800:
        return "yesterday"
    days = seconds // 86400
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''} ago"
    return f"on {dt.strftime('%d %B %Y')}"

@app.template_filter("format_date")
def format_date_filter(value):
    dt = _safe_datetime(value)
    if dt is None:
        return ""
    return dt.strftime("%d %B %Y")

@app.template_filter("compact_number")
def compact_number_filter(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return "0"
    if n < 0:
        return "0"
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        v = n / 1000
        return f"{v:.1f}K".rstrip("0").rstrip(".")
    v = n / 1_000_000
    return f"{v:.1f}M".rstrip("0").rstrip(".")

@app.template_filter("height_display")
def height_display_filter(value):
    if value is None:
        return ""
    try:
        cm = int(value)
    except (TypeError, ValueError):
        return str(value)
    inches_total = cm / 2.54
    feet = int(inches_total // 12)
    inches = int(inches_total % 12)
    return f"{cm} cm \u00b7 {feet}\u2032{inches}\u2033"

@app.template_filter("age_display")
def age_display_filter(value):
    dt = _safe_datetime(value)
    if dt is None:
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return ""
    today = datetime.utcnow()
    age = today.year - dt.year - ((today.month, today.day) < (dt.month, dt.day))
    return str(age) if age > 0 else ""


def safe_next(url):
    if not url:
        return url_for("homepage")
    parsed = urlparse(url)
    if parsed.netloc and parsed.netloc != request.host:
        return url_for("homepage")
    if parsed.path.startswith("//"):
        return url_for("homepage")
    return url


def _active_admin_context(user_id):
    """Resolve current durable staff authority before choosing a destination."""
    try:
        from services import staff_authz_service
        with _db() as conn:
            context = staff_authz_service.get_staff_context(conn, user_id)
        if context and "admin.access" in context.get("capabilities", set()):
            return context
    except Exception:
        logger.exception("Unable to resolve staff destination for user %s", user_id)
    return None


def post_login_destination(user_id, next_url=""):
    """Route staff to administration without weakening member onboarding."""
    candidate = safe_next(next_url)
    staff_context = _active_admin_context(user_id)
    if staff_context:
        parsed = urlparse(candidate)
        if parsed.path == "/admin" or parsed.path.startswith("/admin/"):
            return candidate
        return url_for("staff_admin_bp.admin_home")
    if next_url:
        return candidate
    return "/"

def require_auth():
    if not is_logged_in():
        return redirect(url_for("login", next=request.url))
    return None

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
# Official first-party distribution. These fixed paths serve only the signed
# installer, never arbitrary files or anything from the signing-key directory.
_ANDROID_VERSION = "1.0.3"
_ANDROID_APK = Path(__file__).resolve().parent / "downloads" / "android" / f"NamVibe-{_ANDROID_VERSION}.apk"


@app.get("/download/android")
def android_download_page():
    if not _ANDROID_APK.is_file():
        abort(503)
    return render_template("android_download.html", apk_version=_ANDROID_VERSION,
                           apk_size_kb=round(_ANDROID_APK.stat().st_size / 1024)), 200, {"Cache-Control": "no-cache, must-revalidate"}


@app.get("/download/namvibe.apk")
def android_download_apk():
    if not _ANDROID_APK.is_file():
        abort(503)
    response = send_file(_ANDROID_APK, mimetype="application/vnd.android.package-archive",
                         as_attachment=True, download_name=_ANDROID_APK.name,
                         conditional=True, max_age=0)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok"}), 200


@app.route("/api/stories", methods=["GET", "POST"])
def api_stories():
    """Viewer-filtered Story rail and explicit text/media publishing."""
    user_id = session.get("user_id")
    if request.method == "GET" and not user_id:
        from services.story_service import list_story_rail
        return jsonify(stories=_feed_read(lambda db: list_story_rail(db, None)))
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    allowed, reason, state = _member_access_for(user_id)
    if not allowed or state.get("state") != "ACTIVE":
        return jsonify({"error": reason or "Onboarding required", "next": state.get("next_path")}), 403
    from services.story_service import create_text_story, list_story_rail
    result = None
    if request.method == "GET":
        return jsonify({"stories": _feed_read(lambda db: list_story_rail(db, user_id, limit=100))})
    with _db() as conn:
        if request.is_json:
            payload = request.get_json(silent=True) or {}
            result = create_text_story(
                conn, user_id, payload.get("caption", ""),
                payload.get("privacy", "public"), payload.get("background", ""),
            )
        else:
            from services.story_service import create_media_story
            result = create_media_story(
                conn, user_id, request.form.get("upload_id", ""),
                request.form.get("caption", ""), request.form.get("privacy", "public"),
                request.form.get("publish_request_key") or None,
            )
        if not result.get("ok"):
            if not request.is_json:
                from services.media_service import delete_unconsumed_uploads
                delete_unconsumed_uploads(conn, user_id, [request.form.get("upload_id")])
            return jsonify(result), 400
    # The connection context commits before this point. Deliver only to user
    # rooms selected by the persisted Story ACL; the payload has no metadata.
    if result.get("duplicate") and not request.is_json:
        with _db() as cleanup_conn:
            from services.media_service import delete_unconsumed_uploads
            delete_unconsumed_uploads(cleanup_conn, user_id, [request.form.get("upload_id")])
    if not result.get("duplicate"):
        try:
            from services.story_service import authorized_story_viewer_ids
            with _db() as recipient_conn:
                recipients = authorized_story_viewer_ids(recipient_conn, result["story_id"])
            for recipient_id in recipients:
                socketio.emit("story_created", {"story_id": result["story_id"]}, room=f"user:{recipient_id}")
        except Exception:
            logger.exception("Story realtime reconciliation failed story=%s", result["story_id"])
    return jsonify(result), 201


@app.get("/api/stories/<int:story_id>/media")
def story_media(story_id):
    from services.story_service import list_story_rail
    from services.profile_storage_service import sign_playback_object, StorageUnavailable
    uid = session.get("user_id")
    if uid and not _member_access_for(uid)[0]:
        return "", 403
    rows = _feed_read(lambda db: list_story_rail(db, uid, limit=1, story_id=story_id, for_download=True))
    if not rows or not rows[0].get("private_object"):
        return "", 404
    if request.args.get("display") == "lite" and rows[0].get("media_type") == "video":
        from services.mobile_video import playback
        clip = playback(rows[0]["private_object"])
        if clip is not None:
            return clip
    if (request.args.get("display") == "mobile" and rows[0].get("privacy") == "public"
            and rows[0].get("media_type") == "image"):
        from services.public_previews import compact_photo
        photo = compact_photo(rows[0]["private_object"])
        if photo:
            response = app.response_class(photo, mimetype="image/webp")
            response.headers["Cache-Control"] = "private, no-store"
            return response
    try:
        response = redirect(sign_playback_object(rows[0]["private_object"]))
    except StorageUnavailable:
        return "", 503
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/api/stories/<int:story_id>/share")
def record_story_share(story_id):
    from services.story_service import list_story_rail
    uid = session.get("user_id")
    if not uid or not _member_access_for(uid)[0]:
        return "", 403
    with _db() as conn:
        visible = list_story_rail(conn, uid, limit=1, story_id=story_id)
        if not visible or visible[0]["privacy"] == "private":
            return "", 404
        conn.execute("INSERT INTO story_shares(story_id,user_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (story_id, uid))
    return "", 204


@app.get("/api/stories/<int:story_id>")
def linked_story(story_id):
    from services.story_service import list_story_rail
    uid = session.get("user_id")
    if uid and not _member_access_for(uid)[0]:
        return "", 403
    with _db() as conn:
        rows = list_story_rail(conn, uid, limit=1, story_id=story_id)
    return jsonify(rows[0]) if rows else ("", 404)


@app.route("/api/stories/<int:story_id>/view", methods=["POST"])
def api_story_view(story_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.story_service import mark_story_view
    with _db() as conn:
        result = mark_story_view(conn, story_id, user_id)
        return jsonify(result), (200 if result.get("ok") else 404)

def _post_cursor(post):
    return f"{post['created_at'].isoformat()}|{post['id']}"


@app.post("/api/home/posts/<int:post_id>/preference")
def home_post_preference(post_id):
    uid=session.get("user_id")
    if not uid:
        abort(401)
    action=(request.get_json(silent=True) or {}).get("action")
    if action not in ("hide","not_interested","undo"):
        abort(400)
    from services.post_service import _can_view_post
    with _db() as conn:
        if action=="undo":
            conn.execute("DELETE FROM home_feed_preferences WHERE user_id=%s AND post_id=%s",(uid,post_id))
        else:
            row=conn.execute("SELECT user_id,visibility FROM posts WHERE id=%s AND deleted_at IS NULL AND moderation_status='approved' AND NOT is_archived AND NOT is_draft AND NOT is_scheduled",(post_id,)).fetchone()
            if not row or row[0]==uid or not _can_view_post(conn,uid,row[0],row[1]):
                abort(404)
            conn.execute("INSERT INTO home_feed_preferences(user_id,post_id,reason) VALUES(%s,%s,%s) ON CONFLICT(user_id,post_id) DO UPDATE SET reason=EXCLUDED.reason",(uid,post_id,action))
    return jsonify(ok=True)


@app.route("/home/feed-preferences", methods=["GET", "POST"])
def home_feed_preferences():
    uid = session.get("user_id")
    if not uid:
        return redirect(url_for("login"))
    if request.method == "POST":
        post_id = request.form.get("post_id", type=int)
        if not post_id or not 0 < post_id <= 9223372036854775807:
            abort(400)
        with _db() as conn:
            conn.execute("DELETE FROM home_feed_preferences WHERE user_id=%s AND post_id=%s", (uid, post_id))
        flash("Feed preference removed. Eligible posts can appear again.", "success")
        return redirect(url_for("home_feed_preferences"))
    rows = _feed_read(lambda conn: conn.execute("""SELECT post_id, reason, created_at
        FROM home_feed_preferences WHERE user_id=%s ORDER BY created_at DESC LIMIT 100""", (uid,)).fetchall())
    return render_template("home_feed_preferences.html", preferences=rows)


@app.get("/api/home/vibes")
def home_vibes_data():
    from services import home_vibes, namibia_regions
    uid = session.get("user_id")
    access = _member_access_for(uid) if uid else None
    permitted = bool(access and access[0])
    action = ((access[2].get("next_path") or "/profile/setup") if access and not permitted else "/auth/login?next=/")
    def read(conn):
        follows=namibia_regions.followed(conn,uid) if permitted else set()
        return dict(regions=[dict(slug=r["slug"],name=r["name"]) for r in namibia_regions.REGIONS.values() if r["slug"] in follows],
                    action_url=action, action_label=("Finish account setup" if uid and not permitted else "Join to vote"),
                    poll=home_vibes.poll_data(conn, uid if permitted else None),
                    trending=home_vibes.trending(conn, uid),
                    people=home_vibes.suggestions(conn, uid) if permitted else [])
    response = jsonify(_feed_read(read))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.post("/api/home/vibes/vote")
def home_vibes_vote():
    from services import home_vibes
    uid = session.get("user_id")
    if not uid or not _member_access_for(uid)[0]:
        abort(403)
    try:
        with _db() as conn:
            result = home_vibes.vote(conn, uid, request.get_json(silent=True))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    response = jsonify(poll=result)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/api/home/posts")
def home_stream():
    uid = session.get("user_id")
    if not uid:
        abort(401)
    allowed, _, state = _member_access_for(uid)
    if not allowed and state.get("state") != "ONBOARDING_REQUIRED":
        return jsonify(error="Complete account setup to personalize your feed"), 403
    cursor = None
    raw = request.args.get("cursor")
    if raw:
        try:
            stamp, post_id = raw.split("|")
            cursor = datetime.fromisoformat(stamp), int(post_id)
            if not 0 < cursor[1] <= 9223372036854775807:
                raise ValueError
        except ValueError:
            abort(400)
    newer = bool(cursor and request.args.get("direction") == "newer")
    from services.post_service import home_stream_page
    rows = _feed_read(lambda conn: home_stream_page(conn, uid, request.args.get("feed"), cursor, newer))
    batch = rows[:6]
    if newer:
        batch.reverse()
    from services.home_vibes import rank_home_posts
    newest = _post_cursor(batch[0]) if batch else None
    oldest = _post_cursor(batch[-1]) if batch else None
    display = rank_home_posts(batch, request.args.get("feed"))
    return jsonify(html=render_template("home_feed_batch.html", posts=display),
                   newest=newest,
                   oldest=oldest,
                   more=len(rows) > 6)


def _group_home_posts(posts):
    grouped = []
    recent = {}
    for post in posts:
        key = (post["user_id"], post["content"], post["visibility"], post.get("location_name"), post.get("content_html"), post["post_type"])
        first = recent.get(key)
        plain = post["content"] and not post["media"] and not post["poll_options"]
        if plain and first and abs((first["created_at"] - post["created_at"]).total_seconds()) <= 10:
            first.setdefault("other_copies", []).append(post["id"])
        else:
            grouped.append(post)
            if plain:
                recent[key] = post
    return grouped


def _guest_feed_html(offset):
    from api_routes.guest_editions import homepage_editions_cursor, read_homepage_editions
    from services.advertising_service import eligible_ads_cursor, read_eligible_ads
    from services.post_service import guest_posts_cursor, read_feed_posts
    def read_guest(conn):
        # _feed_read uses autocommit. PostgreSQL groups these reads until
        # the pipeline sync. Keep the timeout local to that implicit transaction.
        with conn.pipeline():
            conn.execute("SELECT set_config('statement_timeout','4000ms',true)")
            edition_cursor = homepage_editions_cursor(conn)
            ad_cursor = eligible_ads_cursor(conn, "guest_home", limit=3)
            post_cursor = guest_posts_cursor(conn, limit=6, offset=offset)
        # Fetch only after pipeline exit, so all reads share one sync.
        posts = read_feed_posts(post_cursor)
        editions, cover = read_homepage_editions(edition_cursor)
        ads = read_eligible_ads(ad_cursor)
        return editions, cover, ads, posts
    editions, cover, ads, posts = _feed_read(read_guest)
    return render_template("guest_editions.html", editions=editions, lead_cover=cover,
        posts=_group_home_posts(posts), guest_post_offset=offset+len(posts), guest_campaign_first=(offset == 0),
        guest_has_more=len(posts)==6 or len(editions)==30, data={"advertisements":ads})


@app.get("/api/home/guest-feed")
def guest_home_feed():
    offset=max(0,min(request.args.get("post_offset",0,type=int) or 0,100))
    try:
        response=app.make_response(_guest_feed_html(offset))
        response.headers["Cache-Control"]="no-store"
        return response
    except Exception:
        logger.exception("Guest homepage feed unavailable")
        return "Feed temporarily unavailable",503


def _guest_homepage():
    offset=max(0,min(request.args.get("post_offset",0,type=int) or 0,100))
    # Deliver the first batch in the document. Never cache personalized HTML.
    # If the initial read fails, the browser can retry without reloading the page.
    try:
        feed = _guest_feed_html(offset)
    except Exception:
        logger.exception("Guest homepage feed unavailable")
        feed = None
    shell = render_template("home.html", logged_in=False, data={}, stream_guest=True,
                            retry_guest_feed=feed is None)
    if feed is not None:
        return shell.replace("<!--guest-feed-slot-->", feed, 1)
    if request.args.get("full") == "1":
        return shell.replace("<!--guest-feed-slot-->", '<p>Feed temporarily unavailable. <a href="/">Try again</a></p>', 1)
    return shell.replace("<!--guest-feed-slot-->",f'<section id="guest-feed-async" data-offset="{offset}" aria-busy="true"><p role="status">Loading latest posts…</p><noscript><a href="/?full=1&amp;post_offset={offset}">View latest posts</a></noscript></section>',1)


@app.route("/")
def homepage():
    logged_in = is_logged_in()
    if not logged_in:
        return _guest_homepage()
    uid = session["user_id"]
    greeting = _get_greeting()
    now = datetime.now()
    # Fetch account header and onboarding state together.
    from services.read_group import together
    from services.authz_service import feature_access

    def header(conn):
        return conn.execute("""SELECT u.id,u.username,u.first_name,u.last_name,u.avatar,
        u.membership_level,u.profile_completion,u.premium,u.verified,
        COALESCE(o.completed,FALSE)
        FROM users u LEFT JOIN profile_onboarding o ON o.user_id=u.id WHERE u.id=%s""",(uid,)).fetchone()

    row, access = _feed_read(lambda db: together(db, header, lambda c: feature_access(c, uid)))
    g._member_access = (uid, access)
    if not row:
        session.clear()
        return redirect(url_for("login"))
    user = dict(zip(("id","username","first_name","last_name","avatar","membership_level",
                     "profile_completion","premium","verified","setup_completed"),row))
    user["setup_pending"] = not user.pop("setup_completed")
    for key, default in (("first_name",""),("last_name",""),("avatar",""),("membership_level","free"),("profile_completion",0),("premium",False),("verified",False)):
        user[key] = user[key] or default

    stories_allowed = access[0] and access[2].get("state") == "ACTIVE"
    # The social homepage only renders people, stories and unread counts.
    # Keep visibility checks live and avoid the legacy 30-section query/cache.
    data = {"greeting": greeting, "featured_members": [], "nearby_users": [],
            "stories": [], "advertisements": [], "unread_messages": 0,
            "unread_notifications": 0}
    if uid:
        try:
            def read_social(conn):
                from services.story_service import list_story_rail
                with conn.pipeline():
                    summary = conn.execute("""SELECT json_build_object(
                        'unread_messages', (SELECT COUNT(*) FROM messages WHERE recipient_id=%s AND read_at IS NULL AND deleted_at IS NULL AND deleted_for_everyone_at IS NULL),
                        'unread_notifications', (SELECT COUNT(*) FROM notifications n WHERE n.user_id=%s AND n.is_read=FALSE AND """ + notification_visibility('n') + """),
                        'nearby_users', (SELECT COALESCE(json_agg(t),'[]'::json) FROM (
                            SELECT u.id,u.username,u.first_name,u.last_name,""" + feed_avatar_sql() + """ AS avatar,u.location,u.is_online,u.verified
                            FROM users u LEFT JOIN profile_core pc ON pc.user_id=u.id
                            WHERE u.id<>%s AND u.username<>'' AND NOT EXISTS (SELECT 1 FROM profile_privacy pp WHERE pp.user_id=u.id AND pp.discoverable=false)
                            AND COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv WHERE pv.user_id=u.id),'public') IN ('public','members')
                            AND u.account_status NOT IN ('suspended','blocked','rejected','deactivated','inactive','deleted')
                            AND (pc.user_id IS NULL OR pc.profile_status='active')
                            AND NOT EXISTS (SELECT 1 FROM profile_blocked pb WHERE (pb.blocker_id=%s AND pb.blocked_id=u.id) OR (pb.blocker_id=u.id AND pb.blocked_id=%s))
                            AND """ + public_account_sql("u") + " AND " + HOME_MEMBER_SQL + """
                            ORDER BY u.created_at DESC LIMIT 20) t))""", (uid,uid,uid,uid,uid))
                    from api_routes.guest_editions import homepage_editions_cursor
                    official = homepage_editions_cursor(conn)
                    from services.advertising_service import eligible_ads_cursor, read_eligible_ads
                    campaign_cursor = eligible_ads_cursor(conn, "home_feed", limit=3)
                    stories = list_story_rail(conn, uid, limit=100) if stories_allowed else []
                return summary.fetchone(), stories, official.fetchall(), read_eligible_ads(campaign_cursor)
            row, data["stories"], data["official"], data["advertisements"] = _feed_read(read_social)
            if row and row[0]:
                data.update(row[0])
        except Exception:
            logger.exception("Homepage social data unavailable")
    posts = []
    editions = []
    lead_cover = None
    feed_mode = request.args.get("feed") if request.args.get("feed") in ("following","friends") else "discover"
    network = []
    if feed_mode in ("friends", "following"):
        from services.connection_directory import people as connected_people
        try:
            access, _, account = _member_access_for(uid)
            from services.authz_service import basic_social
            if access or basic_social(account) or account.get("state") == "ONBOARDING_REQUIRED":
                network = _feed_read(lambda db: connected_people(db, uid, feed_mode))
            else:
                network = None
        except Exception:
            logger.exception("Homepage connections unavailable")
            network = None
    post_offset = max(0,min(request.args.get("post_offset",0,type=int) or 0,100))
    # Include the first authorized page so the browser need not wait for all
    # deferred scripts and another cross-network request to display a post.
    defer_posts = False
    has_more = False
    allowed, _, state = _member_access_for(uid)
    preview_only = not allowed and state.get("state") != "ONBOARDING_REQUIRED"
    try:
        if allowed or state.get("state") == "ONBOARDING_REQUIRED":
            from services.post_service import home_stream_page
            rows = _feed_read(lambda conn: home_stream_page(
                conn, uid, feed_mode, None, offset=post_offset))
            posts, has_more = rows[:6], len(rows) > 6
        elif feed_mode == "discover" and state.get("state") != "RESTRICTED":
            from services.post_service import guest_posts_cursor, read_feed_posts
            rows = _feed_read(lambda conn: read_feed_posts(guest_posts_cursor(
                conn,limit=7,offset=post_offset,exclude_blocked_for=uid)))
            posts, has_more = rows[:6], len(rows)>6
    except Exception:
        logger.exception("Initial member feed unavailable")
        defer_posts = not preview_only and post_offset == 0

    newest = _post_cursor(posts[0]) if posts else ""
    oldest = _post_cursor(posts[-1]) if posts else ""
    page_count = len(posts)
    from services.home_vibes import rank_home_posts
    posts = _group_home_posts(rank_home_posts(posts, feed_mode) if not preview_only else posts)
    return render_template(
        "home.html",
        editions=editions, lead_cover=lead_cover, guest_has_more=(page_count == 6 or len(editions) == 30), guest_post_offset=post_offset+page_count, guest_campaign_first=(post_offset == 0),
        logged_in=logged_in,
        user=user,
        data=data,
        posts=posts,
        feed_mode=feed_mode, network=network, preview_only=preview_only,
        story_setup=None if stories_allowed else (state.get("next_path") or "/profile/setup"),
        newest=newest, oldest=oldest, post_offset=post_offset,
        defer_posts=defer_posts, posts_has_more=has_more, next_post_offset=post_offset + page_count,
        now=now,
        greeting=greeting,
    )


@app.route("/auth/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    next_url = request.form.get("next", "")
    client_ip = get_client_ip()

    if not email or not password:
        flash("Email and password are required.", "error")
        return render_template("login.html")

    from services.password_service import verify_password, hash_password, is_bcrypt_hash
    from services.rate_limit_service import (
        increment_login_attempts, reset_login_attempts,
        is_login_locked, apply_login_lock,
    )

    locked, remaining, attempts = is_login_locked(email)
    if locked:
        flash(f"Account temporarily locked. Try again in {max(1, (remaining + 59) // 60)} min.", "error")
        logger.warning("Login lock active")
        return render_template("login.html")

    ip_locked, ip_remaining, _ = is_login_locked(f"ip:{client_ip}")
    if ip_locked:
        flash("Too many login attempts from this IP. Try again later.", "error")
        return render_template("login.html")

    try:
        row = _query_one(
            "SELECT id, username, password_hash FROM users WHERE email = %s",
            (email,)
        )
        if not row:
            # Older registrations may have retained mixed case. Never guess between matches.
            matches = _query(
                "SELECT id, username, password_hash FROM users WHERE lower(btrim(email)) = %s LIMIT 2",
                (email,),
            )
            row = matches[0] if len(matches) == 1 else None
        if not row or not verify_password(password, row[2]):
            new_attempts = increment_login_attempts(email)
            increment_login_attempts(f"ip:{client_ip}")
            apply_login_lock(email, new_attempts)
            flash("Invalid email or password.", "error")
            logger.info("Login failed (attempt %d)", new_attempts)
            return render_template("login.html")

        reset_login_attempts(email)
        reset_login_attempts(f"ip:{client_ip}")

        if not is_bcrypt_hash(row[2]):
            try:
                new_hash = hash_password(password)
                _execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s",
                    (new_hash, row[0])
                )
                row = (row[0], row[1], new_hash)
                logger.info("Upgraded password hash for user id=%d", row[0])
            except Exception as e:
                logger.error("Password hash upgrade failed for %s: %s", email, e)

        user = row
        # L7: rotate the session cookie at login so a session id captured
        # before authentication cannot be reused after the credential check.
        session.clear()
        session["user_id"] = user[0]
        session["username"] = user[1]
        from services.owner_credentials import credential_tag
        session["login_tag"] = credential_tag(app.secret_key, user[2])
        session.permanent = True
        generate_csrf_token()

        try:
            from services.rate_limit_service import rate_check
            rate_check(f"login_success:{user[0]}", 1, 1)
        except Exception:
            pass

        return redirect(post_login_destination(user[0], next_url))
    except Exception as e:
        logger.error("Login failed: %s", e)
        flash("Login failed. Please try again.", "error")
        return render_template("login.html")


@app.route("/auth/logout", methods=["POST"])
def logout():
    from services.call_push import revoke
    revoke(request.cookies.get("nv_call_device"))
    if session.get("vault"):
        from services.wallet_vault import digest
        with _db() as db:
            db.execute("UPDATE wallet_vault SET token_hash=NULL WHERE user_id=%s AND token_hash=%s",
                       (session.get("user_id"), digest(session["vault"])))
    session.clear()
    return redirect(url_for("homepage"))


@app.route("/coming-soon/<feature>")
def coming_soon(feature):
    destinations = {name: "/" + name for name in (
        "dating", "reels", "live", "events", "communities", "spotlight",
        "profile", "messages", "safety", "help",
    )}
    if feature in destinations:
        return redirect(destinations[feature])
    abort(404)


def _regional_access():
    uid=session.get("user_id")
    if not uid:
        return None, False, None
    allowed, _, state=_member_access_for(uid)
    return uid, allowed, state.get("next_path") or "/profile/setup"


@app.get("/namibia")
def namibia_index():
    from services import namibia_regions as nr
    uid, permitted, _ = _regional_access()
    def read(conn):
        return nr.followed(conn,uid) if permitted else set(), nr.upcoming(conn)
    follows, events = _feed_read(read)
    return render_template("namibia/index.html",regions=nr.REGIONS.values(),followed=follows,events=events,all_regions=nr.REGIONS)


@app.get("/namibia/<slug>")
def namibia_detail(slug):
    from services import namibia_regions as nr
    region=nr.region(slug)
    if not region: abort(404)
    uid, permitted, setup = _regional_access()
    offset=request.args.get("offset",0,type=int)
    if not 0<=offset<=1200: abort(400)
    def read(conn):
        return nr.regional_posts(conn,slug,uid,offset),nr.upcoming(conn,slug),nr.followed(conn,uid) if permitted else set(),nr.my_events(conn,uid,slug) if permitted else []
    posts,events,follows,mine=_feed_read(read)
    return render_template("namibia/detail.html",region=region,all_regions=nr.REGIONS,posts=posts[:12],
        more=len(posts)>12 and offset<1200,offset=offset,events=events,can_act=permitted,is_following=slug in follows,mine=mine,
        setup_url=setup or url_for("login",next=request.path))


@app.post("/namibia/<slug>/follow")
def namibia_follow(slug):
    from services import namibia_regions as nr
    uid, permitted, _ = _regional_access()
    if not permitted: abort(403)
    try:
        with _db() as conn: nr.set_follow(conn,uid,slug,request.form.get("action"))
    except ValueError:
        abort(400)
    return redirect(url_for("namibia_detail",slug=slug),303)


@app.route("/namibia/<slug>/events/new",methods=["GET","POST"])
def namibia_event_new(slug):
    from services import namibia_regions as nr
    region=nr.region(slug)
    if not region: abort(404)
    uid, permitted, setup = _regional_access()
    if not permitted:
        if request.method=="POST": abort(403)
        return redirect(setup or url_for("login",next=request.path))
    error=None
    if request.method=="POST":
        try:
            with _db() as conn: nr.submit_event(conn,uid,slug,request.form)
            flash("Event submitted for review.","success")
            return redirect(url_for("namibia_detail",slug=slug),303)
        except ValueError as exc:
            error=str(exc)
    return render_template("namibia/submit.html",region=region,error=error,form=request.form)


@app.post("/namibia/<slug>/events/<int:eid>/withdraw")
def namibia_event_withdraw(slug,eid):
    from services import namibia_regions as nr
    uid, permitted, _ = _regional_access()
    if not permitted: abort(403)
    if not nr.region(slug): abort(404)
    with _db() as conn:
        if not nr.withdraw_event(conn,uid,slug,eid): abort(404)
    flash("Event withdrawn.","success")
    return redirect(url_for("namibia_detail",slug=slug),303)


@app.get("/admin/regional-events")
def admin_regional_events():
    from services import namibia_regions as nr,staff_authz_service
    with _db() as conn:
        context,status=staff_authz_service.require_capability(conn,session.get("user_id"),"engagement.manage")
        if status: abort(status)
        queue=nr.review_queue(conn)
    return render_template("namibia/admin.html",queue=queue)


@app.post("/admin/regional-events/<int:eid>")
def admin_regional_event_review(eid):
    from services import namibia_regions as nr,staff_authz_service
    try:
        with _db() as conn:
            context,status=staff_authz_service.require_capability(conn,session.get("user_id"),"engagement.manage")
            if status: abort(status)
            nr.review_event(conn,context,eid,request.form.get("decision"),request.form.get("reason"),request.remote_addr)
        flash("Event review saved.","success")
    except ValueError as exc:
        flash(str(exc),"error")
    return redirect(url_for("admin_regional_events"),303)


@app.route("/events")
def events_page():
    data = load_events()
    return render_template("events.html", events=data)

@app.route("/communities")
def communities_page():
    selected = request.args.get("id", type=int)
    if selected is None:
        data = load_communities()
    else:
        with _db() as conn:
            data = conn.execute("SELECT id,name,description,member_count,category FROM communities WHERE id=%s", (selected,)).fetchall()
        if not data:
            abort(404)
    return render_template("communities.html", communities=data)

@app.route("/live")
def live_page():
    user_id = session.get("user_id")
    from services.live_stream_service import active_streams, global_leaderboard
    from services.read_group import together
    names = ["featured", "trending", "latest"]
    if user_id:
        names.extend(["friends", "nearby"])
    with _db() as conn:
        values = together(conn, *(lambda db, name=name: active_streams(
            db, feed=name, user_id=user_id, limit=20) for name in names),
            lambda db: global_leaderboard(db, period_days=7, limit=10))
    feeds = {"friends": [], "nearby": [], **dict(zip(names, values[:-1]))}
    shown=set()
    for group in ("featured","friends","trending","nearby","latest"):
        feeds[group]=[s for s in feeds[group] if s["id"] not in shown]
        shown.update(s["id"] for s in feeds[group])
    leaderboard = values[-1]
    return render_template("live/browse.html", feeds=feeds, leaderboard=leaderboard)


@app.route("/api/notify-me", methods=["POST"])
def notify_me():
    # Older cached forms must never show a false subscription confirmation.
    return jsonify(error="Email alerts for upcoming features are unavailable."), 410


# ---------------------------------------------------------------------------
# Notification API routes
# ---------------------------------------------------------------------------

@app.route("/api/notifications", methods=["GET"])
def api_notifications():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.notification_service import activity_page
    limit = max(1, min(request.args.get("limit", 50, type=int), 100))
    offset = max(0, request.args.get("offset", 0, type=int))
    category = request.args.get("category", "all")
    query = request.args.get("q", "").strip()[:100]
    before = request.args.get("before", type=int)
    page = _feed_read(lambda conn: activity_page(conn, user_id, category, query, limit, offset, before))
    response = jsonify(page)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/api/notifications/<int:notif_id>/read", methods=["POST"])
def api_notification_read(notif_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        from services.notification_service import mark_as_read
        ok = mark_as_read(conn, notif_id, user_id)
    return jsonify({"ok": ok})


@app.route("/api/notifications/read-all", methods=["POST"])
def api_notification_read_all():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        from services.notification_service import mark_all_read
        count = mark_all_read(conn, user_id)
    return jsonify({"ok": True, "count": count})


@app.route("/api/notifications/<int:notif_id>", methods=["DELETE"])
def api_notification_delete(notif_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        from services.notification_service import delete_notification
        ok = delete_notification(conn, notif_id, user_id)
    return jsonify({"ok": ok})


# ---------------------------------------------------------------------------
# Wallet API routes
# ---------------------------------------------------------------------------

def _wallet_reply(**fields):
    response = jsonify(fields)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/wallet")
def wallet_page():
    if not session.get("user_id"):
        return redirect(url_for("login", next="/wallet"))
    from services.wallet_service import get_gift_catalog
    response = app.make_response(render_template("wallet.html", gifts=get_gift_catalog()))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/api/wallet")
def api_wallet():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required."), 401
    from services.wallet_service import wallet_snapshot, get_plans
    with _db() as conn:
        snapshot = wallet_snapshot(conn, uid)
    return _wallet_reply(**snapshot, plans=get_plans(), checkout_enabled=False)


@app.get("/api/wallet/history")
def api_wallet_history():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required."), 401
    limit = max(1,min(50,request.args.get("limit", 30, type=int)))
    offset = max(0,min(1000000,request.args.get("offset", 0, type=int)))
    before = request.args.get("before",type=int)
    if before is not None and not 0 < before <= 2147483647:
        return jsonify(error="Invalid history position."),400
    from services.wallet_service import get_transaction_history
    with _db() as conn:
        rows = get_transaction_history(conn,uid,limit+1,offset,before=before)
    return _wallet_reply(transactions=rows[:limit],more=len(rows)>limit)


@app.get("/api/wallet/gifts")
def api_wallet_gifts():
    if not session.get("user_id"):
        return jsonify(error="Sign in required."), 401
    from services.wallet_service import get_gift_catalog
    return _wallet_reply(gifts=get_gift_catalog())


@app.get("/api/wallet/people")
def wallet_people():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required."),401
    term = request.args.get("q","").strip().lstrip("@")[:60]
    if len(term)<2:
        return _wallet_reply(people=[])
    with _db() as conn:
        rows = _find_people(conn,uid,term,8)
    return _wallet_reply(people=[dict(id=r[0],username=r[1]) for r in rows])


@app.post("/api/wallet/gift")
def api_wallet_send_gift():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required."),401
    body = request.get_json(silent=True)
    if not isinstance(body,dict):
        return jsonify(error="Invalid gift."),400
    target = body.get("receiver_id")
    name = body.get("username")
    message = body.get("message","")
    from services.wallet_service import purchase_gift, get_gift_by_id
    gift = get_gift_by_id(body.get("gift_id"))
    if (type(target) is not int or not 0<target<=2147483647 or target==uid or
            not isinstance(name,str) or not 1<=len(name)<=60 or
            not isinstance(message,str) or len(message)>200 or chr(0) in message+name or not gift):
        return jsonify(error="Choose another member and a valid gift. Messages can have up to 200 characters."),400
    if body.get("price") != gift["price"]:
        return jsonify(error="Gift price changed. Refresh your wallet and review the price."),409
    import uuid
    try:
        key = uuid.UUID(str(body.get("request_id")))
    except ValueError:
        return jsonify(error="A gift confirmation is required."),400
    try:
        with _db() as conn:
            from services.authz_service import resolve_user_state
            if resolve_user_state(conn,uid)["state"]=="RESTRICTED":
                return jsonify(error="This account cannot send gifts."),403
            matches = _find_people(conn,uid,name,1)
            if not matches or matches[0][:2] != (target,name):
                return jsonify(error="This member is unavailable. Search again."),404
            from services.wallet_vault import verified
            if not verified(conn,target):
                return jsonify(error="Recipient must verify their identity first."),403
            result = purchase_gift(conn,uid,target,gift["id"],message.strip(),request_id=key)
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    return _wallet_reply(ok=True,result=result)


@app.post("/api/wallet/subscribe")
def api_wallet_subscribe():
    if not session.get("user_id"):
        return jsonify(error="Sign in required."),401
    # A browser plan selection is never evidence of a settled payment.
    return jsonify(error="Premium checkout is unavailable. No payment was taken."),403


@app.post("/api/wallet/cancel")
def api_wallet_cancel():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required."),401
    from services.wallet_service import cancel_subscription
    try:
        with _db() as conn:
            result = cancel_subscription(conn,uid,manual_only=True)
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    return _wallet_reply(ok=True,result=result)



@app.route("/api/wallet/refund", methods=["POST"])
def api_wallet_refund():
    # Refund execution remains closed until the Phase 16C dual-control
    # workflow exists. This is deliberately independent of Owner authority.
    if not session.get("user_id"):
        return jsonify({"error": "Not authenticated"}), 401
    return jsonify({"error": "Finance administration is not enabled."}), 403


# ---------------------------------------------------------------------------
# Post API routes
# ---------------------------------------------------------------------------

@app.route("/api/social/media-upload", methods=["POST"])
def api_social_media_upload():
    """Validate/store one final editor Blob and issue a one-time token."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    media = request.files.get("media")
    if not media or not media.filename:
        return jsonify({"error": "media_file_required"}), 400
    from services.media_service import (
        MAX_FILE_SIZES, STORAGE_BUCKET, generate_storage_path,
        upload_to_storage, upload_local_file, validate_media_file, validate_media_bytes,
        image_dimensions, local_storage_enabled, local_storage_root,
    )
    content_type = (media.mimetype or "").lower()
    if content_type == "image/gif" and request.form.get("destination") != "post":
        return jsonify(error="GIF uploads are supported for posts only."),400
    category = "video" if content_type.startswith("video/") else "image"
    file_data = media.stream.read(MAX_FILE_SIZES[category] + 1)
    valid, error = validate_media_file(media.filename, content_type, len(file_data))
    if not valid:
        return jsonify({"error": error}), 400
    valid, error = validate_media_bytes(file_data, content_type)
    if not valid:
        return jsonify({"error": error}), 400
    width, height = image_dimensions(file_data, content_type)
    if category == "image" and not width:
        return jsonify({"error": "invalid_image"}), 400
    try:
        rotation = int(request.form.get("rotation_degrees", "0"))
        zoom = float(request.form.get("zoom", "1"))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_transform_metadata"}), 400
    aspect = (request.form.get("aspect_ratio") or "original").strip()
    if aspect not in {"original", "1:1", "4:5", "16:9", "9:16"}:
        return jsonify({"error": "invalid_aspect_ratio"}), 400
    if rotation % 90 or rotation < 0:
        return jsonify({"error": "invalid_rotation"}), 400
    rotation %= 360
    if rotation not in (0, 90, 180, 270) or not (1 <= zoom <= 2.5):
        return jsonify({"error": "invalid_transform_metadata"}), 400
    if category == "image" and aspect != "original":
        expected = {"1:1": 1, "4:5": .8, "16:9": 16 / 9, "9:16": 9 / 16}[aspect]
        if rotation in (90, 270):
            expected = 1 / expected
        actual = width / height
        if abs(actual - expected) > .03:
            # A transformed upload must describe the bytes that were sent;
            # silently accepting the original would make preview persistence
            # impossible to verify.
            return jsonify({"error": "transformed_aspect_mismatch"}), 400
    original_filename = (request.form.get("original_filename") or media.filename)[:255]
    storage_path = generate_storage_path(user_id, "video" if category == "video" else "photo", media.filename)
    from services.profile_storage_service import PROFILE_BUCKET, upload_private_object, StorageUnavailable
    destination = request.form.get("destination")
    if destination == "post":
        storage_path = generate_storage_path(user_id, "post", media.filename)
    protected_upload = destination in ("post", "story")
    bucket = PROFILE_BUCKET if protected_upload else STORAGE_BUCKET
    if local_storage_enabled():
        uploaded, upload_result = upload_local_file(user_id, storage_path, file_data, content_type)
    elif protected_upload:
        try:
            upload_private_object(user_id, storage_path, file_data, content_type)
        except StorageUnavailable:
            return jsonify({"error": "storage_upload_failed"}), 502
        uploaded, upload_result = True, ""
    else:
        uploaded, upload_result = upload_to_storage(STORAGE_BUCKET, storage_path, file_data, content_type)
    if not uploaded:
        return jsonify({"error": "storage_upload_failed"}), 502
    try:
        with _db() as conn:
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO social_media_uploads
                    (user_id, storage_path, storage_bucket, file_url, media_type,
                     mime_type, file_size, width, height, original_filename,
                     aspect_ratio, rotation_degrees, zoom, moderation_status)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING id""",
                            (user_id, storage_path, bucket,
                             upload_result if not local_storage_enabled() else upload_result,
                             category, content_type, len(file_data), width, height,
                             original_filename, aspect, rotation, zoom, "approved"))
                upload_id = cur.fetchone()[0]
    except Exception:
        from services.media_service import delete_from_storage
        if local_storage_enabled():
            try:
                local_path = (local_storage_root() / storage_path).resolve()
                if local_storage_root() in local_path.parents and local_path.is_file():
                    local_path.unlink()
            except OSError:
                logger.warning("Failed to clean local media after metadata error path=%s", storage_path)
        else:
            delete_from_storage(bucket, storage_path)
        logger.exception("Social media upload metadata insert failed user=%s", user_id)
        return jsonify({"error": "upload_metadata_failed"}), 500
    if protected_upload and category == "video" and not local_storage_enabled():
        from services.mobile_video import prepare
        prepare(storage_path, file_data)
    return jsonify({"ok": True, "upload_id": str(upload_id),
                    "media_type": category, "mime_type": content_type,
                    "width": width, "height": height,
                    "file_size": len(file_data),
                    "url": upload_result if local_storage_enabled() else upload_result}), 201


@app.route("/api/social/media-upload/<uuid:upload_id>", methods=["DELETE"])
def api_social_media_upload_delete(upload_id):
    """Remove an owned, unconsumed upload after a cancelled/failed publish."""
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import delete_unconsumed_uploads
    with _db() as conn:
        removed = delete_unconsumed_uploads(conn, user_id, [upload_id])
    return jsonify({"ok": True, "removed": removed})


@app.route("/api/social/media/file")
def api_social_media_file():
    """Serve disposable test media only after rechecking the owning content's ACL."""
    from services.media_service import local_storage_enabled, local_storage_root
    if not local_storage_enabled():
        return jsonify({"error": "not_found"}), 404
    path_value = request.args.get("path", "")
    with _db() as conn:
        with conn.cursor() as cur:
            viewer_id = session.get("user_id") or -1
            cur.execute("""
                SELECT su.mime_type
                FROM social_media_uploads su
                WHERE su.storage_path=%s
                  AND su.moderation_status = 'approved'
                  AND (
                    su.user_id=%s
                    OR EXISTS (
                      SELECT 1 FROM stories s
                      WHERE s.media_id=su.id
                        AND COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') > NOW()
                        AND (
                          s.privacy='public' OR s.user_id=%s
                          OR (s.privacy='followers' AND EXISTS (
                            SELECT 1 FROM profile_follows pf
                            WHERE pf.follower_id=%s AND pf.following_id=s.user_id))
                          OR (s.privacy='friends' AND EXISTS (
                            SELECT 1 FROM friends f
                            WHERE f.user_one=LEAST(%s,s.user_id) AND f.user_two=GREATEST(%s,s.user_id)))
                        )
                        AND NOT EXISTS (
                          SELECT 1 FROM profile_blocked pb
                          WHERE (pb.blocker_id=%s AND pb.blocked_id=s.user_id)
                             OR (pb.blocker_id=s.user_id AND pb.blocked_id=%s)
                        )
                    )
                    OR EXISTS (
                      SELECT 1 FROM post_media pm JOIN posts p ON p.id=pm.post_id
                      WHERE pm.storage_path=su.storage_path AND p.deleted_at IS NULL
                        AND (p.user_id=%s OR p.visibility='public'
                          OR (p.visibility='followers' AND EXISTS (
                            SELECT 1 FROM profile_follows pf
                            WHERE pf.follower_id=%s AND pf.following_id=p.user_id))
                          OR (p.visibility='friends' AND EXISTS (
                            SELECT 1 FROM friends f
                            WHERE f.user_one=LEAST(%s,p.user_id) AND f.user_two=GREATEST(%s,p.user_id))))
                        AND NOT EXISTS (
                          SELECT 1 FROM profile_blocked pb
                          WHERE (pb.blocker_id=%s AND pb.blocked_id=p.user_id)
                             OR (pb.blocker_id=p.user_id AND pb.blocked_id=%s)
                        )
                    )
                  )""",
                (path_value, viewer_id, viewer_id, viewer_id, viewer_id, viewer_id,
                 viewer_id, viewer_id, viewer_id, viewer_id, viewer_id, viewer_id,
                 viewer_id, viewer_id))
            row = cur.fetchone()
    if not row:
        return jsonify({"error": "not_found"}), 404
    root = local_storage_root()
    path = (root / os.path.normpath(path_value).lstrip("./")).resolve()
    if root not in path.parents or not path.is_file():
        return jsonify({"error": "not_found"}), 404
    response = send_file(path, mimetype=row[0], as_attachment=False)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

@app.get("/posts/attachment/<int:owner_id>/<filename>")
def post_attachment(owner_id, filename):
    from services.media_service import local_storage_enabled, local_storage_root
    from services.post_service import _can_view_post
    from services.profile_storage_service import PROFILE_BUCKET, StorageUnavailable, sign_playback_object

    path = f"profiles/{owner_id}/posts/{filename}"
    if request.args.get("display") in ("feed","lite") and not session.get("user_id") and not local_storage_enabled():
        from services.post_service import _collection_visibility_clause
        visibility, params = _collection_visibility_clause(None)
        def authorized(db):
            return db.execute("""
                SELECT su.mime_type FROM social_media_uploads su
                JOIN post_media pm ON pm.storage_path=su.storage_path AND pm.user_id=su.user_id
                JOIN posts p ON p.id=pm.post_id AND p.user_id=su.user_id
                JOIN users u ON u.id=p.user_id
                WHERE su.storage_path=%s AND su.storage_bucket=%s AND su.user_id=%s
                  AND su.moderation_status='approved' AND p.moderation_status='approved'
                  AND p.deleted_at IS NULL AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled
                  AND (""" + visibility + ") LIMIT 1", [path,PROFILE_BUCKET,owner_id]+params).fetchone()
        visible = _feed_read(authorized)
        if not visible:
            return "",404
        if request.args.get("display") == "lite" and (visible[0] or "").startswith("video/"):
            from services.mobile_video import playback
            clip = playback(path)
            if clip is not None:
                return clip
        if visible[0] in ("image/jpeg","image/png","image/webp"):
            from services.public_previews import compact_photo
            photo = compact_photo(path)
            if photo:
                response = app.response_class(photo,mimetype="image/webp")
                response.headers["Cache-Control"]="private, no-store"
                return response
        try:
            response = redirect(sign_playback_object(path))
        except StorageUnavailable:
            return "",503
        response.headers["Cache-Control"]="private, no-store"
        return response
    with _db() as conn:
        row = conn.execute("""
            SELECT p.user_id, p.visibility, su.mime_type
            FROM social_media_uploads su
            JOIN post_media pm ON pm.storage_path = su.storage_path AND pm.user_id = su.user_id
            JOIN posts p ON p.id = pm.post_id AND p.user_id = su.user_id
            WHERE su.storage_path=%s AND su.storage_bucket=%s AND su.user_id=%s
              AND su.moderation_status='approved' AND p.moderation_status='approved'
              AND p.deleted_at IS NULL AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled
            """, (path, PROFILE_BUCKET, owner_id)).fetchone()
        if not row or not _can_view_post(conn, session.get("user_id"), row[0], row[1]):
            return "", 404
    if (request.args.get("display") == "feed" and row[1] == "public"
            and row[2] in ("image/jpeg","image/png","image/webp") and not local_storage_enabled()):
        from services.public_previews import compact_photo
        photo = compact_photo(path)
        if photo:
            response = app.response_class(photo,mimetype="image/webp")
            response.headers["Cache-Control"]="private, no-store"
            return response
    if request.args.get("display") == "lite" and (row[2] or "").startswith("video/") and not local_storage_enabled():
        from services.mobile_video import playback
        clip = playback(path)
        if clip is not None:
            return clip
    if local_storage_enabled():
        response = send_file(local_storage_root() / path, mimetype=row[2])
    else:
        try:
            response = redirect(sign_playback_object(path))
        except StorageUnavailable:
            return "", 503
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/api/photos/post/<int:media_id>", methods=["GET", "POST"])
def api_photo_details(media_id):
    from services.photo_signature import post_photo
    viewer = session.get("user_id")
    with _db() as conn:
        photo = post_photo(conn, media_id, viewer)
        if not photo:
            return jsonify({"error":"Photo unavailable"}),404
        if request.method == "POST":
            if not viewer:
                return jsonify({"error":"Sign in to like this photo"}),401
            from services.post_service import like_post, unlike_post
            wanted = (request.get_json(silent=True) or {}).get("liked")
            if not isinstance(wanted,bool):
                return jsonify({"error":"Invalid reaction"}),400
            result = (like_post if wanted else unlike_post)(conn,viewer,photo["post_id"])
            if not result.get("ok"):
                return jsonify(result),400
            if result.get("changed"):
                socketio.emit("reaction_changed", {"post_id":photo["post_id"],"delta":1 if wanted else -1,"active":wanted},room=f"post:{photo['post_id']}")
            photo = post_photo(conn,media_id,viewer)
            if not photo:
                return jsonify({"error":"Photo unavailable"}),404
    return jsonify(dict(post_id=photo["post_id"], owner=photo["username"], signed_in=bool(viewer),
        liked=bool(photo["liked"]), like_count=photo["like_count"] or 0, comment_count=photo["comment_count"] or 0,
        allow_comments=bool(photo["allow_comments"]), preview_url=photo["preview_url"],
        download_url=f"/api/photos/post/{media_id}/download" if photo["download"] else None,
        share_url=f"/posts/{photo['post_id']}?photo={media_id}" if photo["share"] else None))


@app.get("/api/photos/profile/<uuid:media_id>")
def api_profile_photo_details(media_id):
    from services.photo_signature import profile_photo
    with _db() as conn:
        photo = profile_photo(conn,media_id,session.get("user_id"))
    if not photo:
        return jsonify({"error":"Photo unavailable"}),404
    return jsonify(dict(preview_url=photo["preview_url"],download_url=f"/api/photos/profile/{media_id}/download" if photo["download"] else None))


@app.get("/api/photos/post/<int:media_id>/download")
@app.get("/api/photos/profile/<uuid:media_id>/download")
def api_signed_photo(media_id):
    from services.photo_signature import post_photo, profile_photo, read_photo_bytes, signed_photo, DOWNLOAD_SLOTS, StorageUnavailable
    from PIL import Image
    viewer = session.get("user_id")
    if not viewer:
        return jsonify({"error":"Sign in to download photos"}),401
    profile = "/profile/" in request.path
    with _db() as conn:
        photo = (profile_photo if profile else post_photo)(conn,media_id,viewer)
    if not photo or not photo["download"]:
        return jsonify({"error":"Photo downloads are restricted"}),404
    from services.rate_limit_service import rate_check
    if not rate_check(f"photo-download:{viewer}",12,60):
        return jsonify({"error":"Too many downloads. Try again shortly."}),429
    if not DOWNLOAD_SLOTS.acquire(blocking=False):
        return jsonify({"error":"Photo service is busy. Try again shortly."}),503
    try:
        result,mime,ext,code = signed_photo(read_photo_bytes(photo["storage_path"]),("profile" if profile else "post",media_id),app.secret_key)
    except (ValueError,OSError,Image.DecompressionBombError,StorageUnavailable):
        return jsonify({"error":"Unable to prepare this photo"}),503
    finally:
        DOWNLOAD_SLOTS.release()
    response = send_file(result,mimetype=mime,as_attachment=True,download_name=f"NamVibe-{code}.{ext}",max_age=0)
    response.headers["Cache-Control"]="private, no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-NamVibe-Photo-Code"]=code
    return response


@app.route("/api/posts/create", methods=["POST"])
def api_post_create():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import create_post
    upload_ids = [item.get("upload_id") for item in (data.get("media_items") or [])]
    try:
        with _db() as conn:
            result = create_post(conn, user_id,
                content=data.get("content"),
                visibility=data.get("visibility", "public"),
                allow_comments=data.get("allow_comments", True),
                allow_sharing=data.get("allow_sharing", True),
                location_name=data.get("location_name"),
                location_lat=data.get("location_lat"),
                location_lng=data.get("location_lng"),
                is_nsfw=data.get("is_nsfw", False),
                media_items=data.get("media_items"),
                poll_data=data.get("poll_data"),
                publish_request_key=data.get("publish_request_key"))
            if result["ok"]:
                if result.get("duplicate"):
                    from services.media_service import delete_unconsumed_uploads
                    delete_unconsumed_uploads(conn, user_id, upload_ids)
                return jsonify(result), 201
            from services.media_service import delete_unconsumed_uploads
            delete_unconsumed_uploads(conn, user_id, upload_ids)
            return jsonify(result), 400
    except Exception:
        # A database/storage finalization error must not strand the already
        # uploaded editor bytes or leave a partial post association.
        try:
            with _db() as cleanup_conn:
                from services.media_service import delete_unconsumed_uploads
                delete_unconsumed_uploads(cleanup_conn, user_id, upload_ids)
        except Exception:
            logger.exception("Social upload cleanup failed after post error user=%s", user_id)
        logger.exception("Post media finalization failed user=%s", user_id)
        return jsonify({"error": "post_creation_failed"}), 500


@app.route("/api/posts/<int:post_id>", methods=["GET"])
def api_post_get(post_id):
    from services.post_service import get_post, increment_views
    user_id = session.get("user_id")
    with _db() as conn:
        post = get_post(conn, post_id, user_id)
        if post is None:
            return jsonify({"error": "not_found"}), 404
        increment_views(conn, post_id, user_id)
        return jsonify(post)


@app.route("/api/posts/<int:post_id>/edit", methods=["POST"])
def api_post_edit(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import edit_post
    with _db() as conn:
        result = edit_post(conn, user_id, post_id,
            content=data.get("content"),
            visibility=data.get("visibility"),
            allow_comments=data.get("allow_comments"),
            allow_sharing=data.get("allow_sharing"),
            is_nsfw=data.get("is_nsfw"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/delete", methods=["POST"])
def api_post_delete(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import delete_post
    with _db() as conn:
        result = delete_post(conn, user_id, post_id, hard=data.get("hard", False))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/archive", methods=["POST"])
def api_post_archive(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import archive_post
    with _db() as conn:
        result = archive_post(conn, user_id, post_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/restore", methods=["POST"])
def api_post_restore(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import restore_post
    with _db() as conn:
        result = restore_post(conn, user_id, post_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/save", methods=["POST"])
def api_post_save(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import save_post
    with _db() as conn:
        result = save_post(conn, user_id, post_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/unsave", methods=["POST"])
def api_post_unsave(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import unsave_post
    with _db() as conn:
        result = unsave_post(conn, user_id, post_id)
        return jsonify(result)


@app.route("/api/posts/<int:post_id>/share", methods=["POST"])
def api_post_share(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import share_post
    with _db() as conn:
        result = share_post(conn, user_id, post_id, data.get("shared_to", "feed"),
                            data.get("idempotency_key"))
        if result["ok"]:
            if not result.get("duplicate"):
                socketio.emit("share_created", {
                    "post_id": post_id, "share_id": result["share_id"]
                }, room=f"post:{post_id}")
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/report", methods=["POST"])
def api_post_report(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    reason = data.get("reason", "other")
    if not reason:
        return jsonify({"error": "reason required"}), 400
    from services.post_service import report_post
    with _db() as conn:
        result = report_post(conn, user_id, post_id, reason, data.get("description"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/like", methods=["POST"])
def api_post_like(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import like_post
    with _db() as conn:
        result = like_post(conn, user_id, post_id)
        if result["ok"]:
            if result.get("changed"):
                socketio.emit("reaction_changed", {"post_id": post_id, "delta": 1, "active": True}, room=f"post:{post_id}")
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/unlike", methods=["POST"])
def api_post_unlike(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import unlike_post
    with _db() as conn:
        result = unlike_post(conn, user_id, post_id)
        if result.get("changed"):
            socketio.emit("reaction_changed", {"post_id": post_id, "delta": -1, "active": False}, room=f"post:{post_id}")
        return jsonify(result)


@app.route("/api/posts/<int:post_id>/react", methods=["POST"])
def api_post_react(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    reaction = data.get("reaction")
    if not reaction:
        return jsonify({"error": "reaction required"}), 400
    from services.post_service import react_post
    with _db() as conn:
        result = react_post(conn, user_id, post_id, reaction)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/unreact", methods=["POST"])
def api_post_unreact(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import remove_reaction
    with _db() as conn:
        result = remove_reaction(conn, user_id, post_id)
        return jsonify(result)


@app.route("/api/posts/<int:post_id>/comments", methods=["GET", "POST"])
def api_post_comments(post_id):
    user_id = session.get("user_id")
    if request.method == "GET":
        limit = max(1,min(50,request.args.get("limit", 50, type=int)))
        offset = max(0,request.args.get("offset", 0, type=int))
        from services.post_service import get_comments
        with _db() as conn:
            comments = get_comments(conn, post_id, user_id, limit, offset)
            return jsonify({"comments": comments})
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.form if request.mimetype == "multipart/form-data" else (request.get_json(silent=True) or {})
    content = data.get("content") or ""
    if not isinstance(content,str) or len(content)>1000:
        return jsonify({"error":"Invalid comment"}),400
    upload=request.files.get("media")
    from services.post_service import add_comment, _can_view_post
    with _db() as conn:
        row=conn.execute("SELECT user_id,visibility FROM posts WHERE id=%s AND deleted_at IS NULL AND moderation_status='approved' AND NOT is_archived AND NOT is_draft AND NOT is_scheduled",(post_id,)).fetchone()
        if not row or not _can_view_post(conn,user_id,row[0],row[1]):
            return jsonify({"error":"Post unavailable"}),404
        media=None
        if upload:
            from services.comment_media import prepare
            try:media=prepare(upload)
            except ValueError as exc:return jsonify({"error":str(exc)}),400
        if not content.strip() and not media:return jsonify({"error":"Comment required"}),400
        result = add_comment(conn, user_id, post_id, content.strip() or ("📎" if media else ""), data.get("parent_id"), data.get("idempotency_key"))
        if result["ok"] and media and not result.get("duplicate"):
            conn.execute("INSERT INTO post_comment_media(comment_id,mime_type,payload) VALUES(%s,%s,%s)",(result["comment_id"],*media))
        if result["ok"]:
            if not result.get("duplicate"):
                socketio.emit("comment_created", {
                    "post_id": post_id, "comment_id": result["comment_id"]
                }, room=f"post:{post_id}")
            return jsonify(result), 201
        return jsonify(result), 400


@app.post("/api/comments/<int:comment_id>/report")
def api_comment_report(comment_id):
    uid=session.get("user_id")
    if not uid:return jsonify({"error":"Not authenticated"}),401
    data=request.get_json(silent=True) or {}
    reason=data.get("reason")
    if reason not in ("spam","harassment","hate","sexual_content","violence","other"):
        return jsonify({"error":"Invalid reason"}),400
    from services.post_service import _can_view_post
    with _db() as conn:
        row=conn.execute("""SELECT p.id,p.user_id,p.visibility,c.user_id FROM post_comments c JOIN posts p ON p.id=c.post_id WHERE c.id=%s AND c.deleted_at IS NULL AND p.deleted_at IS NULL AND p.moderation_status='approved' AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled""",(comment_id,)).fetchone()
        if not row or row[3]==uid or not _can_view_post(conn,uid,row[1],row[2]):return jsonify({"error":"Comment unavailable"}),404
        description=f"Comment #{comment_id}"
        conn.execute("SELECT pg_advisory_xact_lock(%s,%s)",(int(uid),int(comment_id)))
        if not conn.execute("SELECT 1 FROM post_reports WHERE post_id=%s AND reporter_id=%s AND description=%s AND status='pending'",(row[0],uid,description)).fetchone():
            conn.execute("INSERT INTO post_reports(post_id,reporter_id,reason,description) VALUES(%s,%s,%s,%s)",(row[0],uid,reason,description))
        return jsonify({"ok":True})


@app.get("/api/comments/<int:comment_id>/media")
def api_comment_media(comment_id):
    import io
    from services.post_service import _can_view_post
    with _db() as conn:
        row=conn.execute("""SELECT p.user_id,p.visibility,m.mime_type,m.payload FROM post_comment_media m JOIN post_comments c ON c.id=m.comment_id JOIN posts p ON p.id=c.post_id WHERE c.id=%s AND c.deleted_at IS NULL AND p.deleted_at IS NULL AND p.moderation_status='approved' AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled""",(comment_id,)).fetchone()
        if not row or not _can_view_post(conn,session.get("user_id"),row[0],row[1]):abort(404)
        response=send_file(io.BytesIO(bytes(row[3])),mimetype=row[2],conditional=True)
        response.headers["Cache-Control"]="private, no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response


@app.route("/api/comments/<int:comment_id>", methods=["POST", "DELETE"])
def api_comment_edit_delete(comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import edit_comment, delete_comment
    if request.method == "DELETE":
        with _db() as conn:
            result = delete_comment(conn, user_id, comment_id)
            if result["ok"]:
                return jsonify(result)
            return jsonify(result), 400
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not content:
        return jsonify({"error": "content required"}), 400
    with _db() as conn:
        result = edit_comment(conn, user_id, comment_id, content)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/comments/<int:comment_id>/like", methods=["POST"])
def api_comment_like(comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import like_comment
    with _db() as conn:
        result = like_comment(conn, user_id, comment_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/comments/<int:comment_id>/unlike", methods=["POST"])
def api_comment_unlike(comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import unlike_comment
    with _db() as conn:
        result = unlike_comment(conn, user_id, comment_id)
        return jsonify(result)


@app.route("/api/posts/<int:post_id>/pin/<int:comment_id>", methods=["POST"])
def api_post_pin_comment(post_id, comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.post_service import pin_comment
    with _db() as conn:
        result = pin_comment(conn, user_id, post_id, comment_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/<int:post_id>/polls/vote", methods=["POST"])
def api_poll_vote(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    option_id = data.get("option_id")
    if not option_id:
        return jsonify({"error": "option_id required"}), 400
    from services.post_service import vote_poll
    with _db() as conn:
        result = vote_poll(conn, user_id, post_id, option_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/discover", methods=["GET"])
def api_discover():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import discover_posts
    with _db() as conn:
        posts = discover_posts(conn, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/following", methods=["GET"])
def api_following_feed():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import following_feed
    with _db() as conn:
        posts = following_feed(conn, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/trending", methods=["GET"])
def api_trending():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import trending_feed
    with _db() as conn:
        posts = trending_feed(conn, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/recommended", methods=["GET"])
def api_recommended():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import recommended_feed
    with _db() as conn:
        posts = recommended_feed(conn, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/saved", methods=["GET"])
def api_saved_posts():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import saved_feed
    with _db() as conn:
        posts = saved_feed(conn, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/user/<int:target_id>", methods=["GET"])
def api_user_posts(target_id):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import user_posts
    with _db() as conn:
        posts = user_posts(conn, target_id, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/hashtag/<tag>", methods=["GET"])
def api_hashtag_search(tag):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import search_hashtag
    with _db() as conn:
        posts = search_hashtag(conn, user_id, tag, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/search", methods=["GET"])
def api_search_posts():
    user_id = session.get("user_id")
    query = request.args.get("q", "")
    if not query:
        return jsonify({"posts": []})
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import search_posts
    with _db() as conn:
        posts = search_posts(conn, query, user_id, limit, offset)
        return jsonify({"posts": posts})


@app.route("/api/posts/schedule", methods=["POST"])
def api_schedule_post():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from datetime import timezone, timedelta
    try:
        when=datetime.fromisoformat(data.get("scheduled_at","").replace("Z","+00:00"))
        now=datetime.now(timezone.utc)
        if when.tzinfo is None or not now < when <= now+timedelta(days=365):
            raise ValueError
        if data.get("visibility","public") not in ("public","followers","friends","private"):
            raise ValueError
        if not isinstance(data.get("content"),str) or not data["content"].strip():
            raise ValueError
    except (ValueError,TypeError,AttributeError):
        return jsonify(ok=False,error="Choose a future date within one year and enter a caption."),400
    from services.post_service import schedule_post
    with _db() as conn:
        result = schedule_post(conn, user_id, data.get("content", ""),
            when, data.get("visibility", "public"),
            data.get("allow_comments", True), data.get("allow_sharing", True),
            data.get("is_nsfw", False))
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/posts/draft", methods=["POST"])
def api_draft_post():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import draft_post
    with _db() as conn:
        result = draft_post(conn, user_id, data.get("content", ""), data.get("visibility", "public"))
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/posts/draft/<int:draft_id>/publish", methods=["POST"])
def api_publish_draft(draft_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.post_service import publish_draft
    with _db() as conn:
        result = publish_draft(conn, user_id, draft_id,
            visibility=data.get("visibility"),
            media_items=data.get("media_items"),
            poll_data=data.get("poll_data"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/posts/nearby", methods=["GET"])
def api_nearby_posts():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.post_service import nearby_feed
    with _db() as conn:
        posts = nearby_feed(conn, user_id, 0, 0, limit=limit, offset=offset)
        return jsonify({"posts": posts})


# ---------------------------------------------------------------------------
# Reel API routes
# ---------------------------------------------------------------------------

@app.route("/api/reels/create", methods=["POST"])
def api_reel_create():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    media = request.files.get("media")
    if not media or not media.filename:
        return jsonify({"error": "media_file_required"}), 400
    from services.media_service import (
        MAX_FILE_SIZES, STORAGE_BUCKET, generate_storage_path,
        delete_from_storage, upload_to_storage, validate_media_file,
    )
    from services.reel_service import create_reel
    content_type = (media.mimetype or "").lower()
    size_limit = MAX_FILE_SIZES["video"]
    file_data = media.stream.read(size_limit + 1)
    if len(file_data) > size_limit:
        return jsonify({"error": "file_too_large"}), 400
    valid, error = validate_media_file(media.filename, content_type, len(file_data))
    if not valid or not content_type.startswith("video/"):
        return jsonify({"error": error or "video_file_required"}), 400
    storage_path = generate_storage_path(user_id, "reel", media.filename)
    uploaded, upload_result = upload_to_storage(
        STORAGE_BUCKET, storage_path, file_data, content_type)
    if not uploaded:
        return jsonify({"error": "storage_upload_failed"}), 502
    data = request.form
    try:
        with _db() as conn:
            result = create_reel(conn, user_id,
                caption=data.get("caption"),
                visibility=data.get("visibility", "public"),
                allow_comments=data.get("allow_comments", "true").lower() == "true",
                allow_sharing=data.get("allow_sharing", "true").lower() == "true",
                location_name=data.get("location_name"),
                location_lat=data.get("location_lat"),
                location_lng=data.get("location_lng"),
                is_nsfw=data.get("is_nsfw", "false").lower() == "true",
                media_items=[{
                    "media_type": "video",
                    "storage_path": storage_path,
                    "file_size": len(file_data),
                    "mime_type": content_type,
                }],
                music_id=data.get("music_id") or None,
                duration_ms=data.get("duration_ms", 0, type=int))
            if result["ok"]:
                return jsonify(result), 201
        delete_from_storage(STORAGE_BUCKET, storage_path)
        return jsonify(result), 400
    except Exception:
        logger.exception("Reel upload database finalization failed user=%s", user_id)
        delete_from_storage(STORAGE_BUCKET, storage_path)
        return jsonify({"error": "reel_creation_failed"}), 500


@app.route("/api/reels/<int:reel_id>", methods=["GET"])
def api_reel_get(reel_id):
    user_id = session.get("user_id")
    from services.reel_service import get_reel, increment_view
    with _db() as conn:
        reel = get_reel(conn, reel_id, user_id)
        if reel is None:
            return jsonify({"error": "not_found"}), 404
        increment_view(conn, reel_id, user_id)
        return jsonify(reel)


@app.route("/api/reels/<int:reel_id>/edit", methods=["POST"])
def api_reel_edit(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.reel_service import edit_reel
    with _db() as conn:
        result = edit_reel(conn, user_id, reel_id,
            caption=data.get("caption"),
            visibility=data.get("visibility"),
            allow_comments=data.get("allow_comments"),
            allow_sharing=data.get("allow_sharing"),
            is_nsfw=data.get("is_nsfw"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/delete", methods=["POST"])
def api_reel_delete(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.reel_service import delete_reel
    with _db() as conn:
        result = delete_reel(conn, user_id, reel_id, hard=data.get("hard", False))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/restore", methods=["POST"])
def api_reel_restore(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import restore_reel
    with _db() as conn:
        result = restore_reel(conn, user_id, reel_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/archive", methods=["POST"])
def api_reel_archive(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import archive_reel
    with _db() as conn:
        result = archive_reel(conn, user_id, reel_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/unarchive", methods=["POST"])
def api_reel_unarchive(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import unarchive_reel
    with _db() as conn:
        result = unarchive_reel(conn, user_id, reel_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/view", methods=["POST"])
def api_reel_view(reel_id):
    user_id = session.get("user_id")
    data = request.get_json(silent=True) or {}
    from services.reel_service import increment_view, watch_progress, track_completion, track_rewatch
    with _db() as conn:
        result = increment_view(conn, reel_id, user_id)
        if not result["ok"]:
            return jsonify({"error": "not_found"}), 404
        if data.get("watch_time_ms"):
            watch_progress(conn, reel_id, user_id, data.get("watch_time_ms", 0), data.get("duration_ms", 0))
        if data.get("completed"):
            track_completion(conn, reel_id, user_id)
        if data.get("rewatch"):
            track_rewatch(conn, reel_id, user_id)
        return jsonify({"ok": True})


@app.route("/api/reels/<int:reel_id>/save", methods=["POST"])
def api_reel_save(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import save_reel
    with _db() as conn:
        result = save_reel(conn, user_id, reel_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/unsave", methods=["POST"])
def api_reel_unsave(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import unsave_reel
    with _db() as conn:
        result = unsave_reel(conn, user_id, reel_id)
        return jsonify(result)


@app.route("/api/reels/<int:reel_id>/share", methods=["POST"])
def api_reel_share(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.reel_service import share_reel
    with _db() as conn:
        result = share_reel(conn, user_id, reel_id, data.get("shared_to", "feed"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/report", methods=["POST"])
def api_reel_report(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    reason = data.get("reason", "other")
    from services.reel_service import report_reel
    with _db() as conn:
        result = report_reel(conn, user_id, reel_id, reason, data.get("description"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/like", methods=["POST"])
def api_reel_like(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import like_reel
    with _db() as conn:
        result = like_reel(conn, user_id, reel_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/unlike", methods=["POST"])
def api_reel_unlike(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import unlike_reel
    with _db() as conn:
        result = unlike_reel(conn, user_id, reel_id)
        return jsonify(result)


@app.route("/api/reels/<int:reel_id>/react", methods=["POST"])
def api_reel_react(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    reaction = data.get("reaction")
    if not reaction:
        return jsonify({"error": "reaction required"}), 400
    from services.reel_service import react_reel
    with _db() as conn:
        result = react_reel(conn, user_id, reel_id, reaction)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/unreact", methods=["POST"])
def api_reel_unreact(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import remove_reaction
    with _db() as conn:
        result = remove_reaction(conn, user_id, reel_id)
        return jsonify(result)


@app.route("/api/reels/<int:reel_id>/comments", methods=["GET", "POST"])
def api_reel_comments(reel_id):
    user_id = session.get("user_id")
    if request.method == "GET":
        limit = request.args.get("limit", 50, type=int)
        offset = request.args.get("offset", 0, type=int)
        from services.reel_service import get_comments
        with _db() as conn:
            comments = get_comments(conn, reel_id, user_id, limit, offset)
            return jsonify({"comments": comments})
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not content:
        return jsonify({"error": "content required"}), 400
    from services.reel_service import add_comment
    with _db() as conn:
        result = add_comment(conn, user_id, reel_id, content, data.get("parent_id"))
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/reel-comments/<int:comment_id>", methods=["POST", "DELETE"])
def api_reel_comment_edit_delete(comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import edit_comment, delete_comment
    if request.method == "DELETE":
        with _db() as conn:
            result = delete_comment(conn, user_id, comment_id)
            if result["ok"]:
                return jsonify(result)
            return jsonify(result), 400
    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not content:
        return jsonify({"error": "content required"}), 400
    with _db() as conn:
        result = edit_comment(conn, user_id, comment_id, content)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reel-comments/<int:comment_id>/like", methods=["POST"])
def api_reel_comment_like(comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import like_comment
    with _db() as conn:
        result = like_comment(conn, user_id, comment_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/<int:reel_id>/pin/<int:comment_id>", methods=["POST"])
def api_reel_pin_comment(reel_id, comment_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.reel_service import pin_comment
    with _db() as conn:
        result = pin_comment(conn, user_id, reel_id, comment_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/reels/feed", methods=["GET"])
def api_reel_feed():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import get_feed
    with _db() as conn:
        reels = get_feed(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/following", methods=["GET"])
def api_reel_following():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import get_following_feed
    with _db() as conn:
        reels = get_following_feed(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/discover", methods=["GET"])
def api_reel_discover():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import get_discover_feed
    with _db() as conn:
        reels = get_discover_feed(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/trending", methods=["GET"])
def api_reel_trending():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import get_trending_feed
    with _db() as conn:
        reels = get_trending_feed(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/recommended", methods=["GET"])
def api_reel_recommended():
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import recommend_reels
    with _db() as conn:
        reels = recommend_reels(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/saved", methods=["GET"])
def api_reel_saved():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import saved_reels_feed
    with _db() as conn:
        reels = saved_reels_feed(conn, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/user/<int:target_id>", methods=["GET"])
def api_reel_user(target_id):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import user_reels
    with _db() as conn:
        reels = user_reels(conn, target_id, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/hashtag/<tag>", methods=["GET"])
def api_reel_hashtag(tag):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import search_hashtag
    with _db() as conn:
        reels = search_hashtag(conn, user_id, tag, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/search", methods=["GET"])
def api_reel_search():
    user_id = session.get("user_id")
    query = request.args.get("q", "")
    if not query:
        return jsonify({"reels": []})
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.reel_service import search_reels
    with _db() as conn:
        reels = search_reels(conn, query, user_id, limit, offset)
        return jsonify({"reels": reels})


@app.route("/api/reels/analytics", methods=["GET"])
def api_reel_analytics():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    reel_id = request.args.get("reel_id", type=int)
    from services.reel_service import get_analytics
    with _db() as conn:
        data = get_analytics(conn, user_id, reel_id)
        if data is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify(data)


# ---------------------------------------------------------------------------
# Call API routes
# ---------------------------------------------------------------------------

@app.route("/api/calls/create", methods=["POST"])
def api_call_create():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.rate_limit_service import rate_check
    if not rate_check(f"call:create:{user_id}", limit=10, window=60):
        return jsonify({"error": "rate_limited"}), 429
    data = request.get_json(silent=True) or {}
    callee_ids = data.get("callee_ids") or data.get("callee_id")
    if not callee_ids:
        return jsonify({"error": "callee_ids required"}), 400
    if isinstance(callee_ids, int):
        callee_ids = [callee_ids]
    from services.call_service import create_call
    with _db() as conn:
        result = create_call(conn, user_id, callee_ids,
                             call_type=data.get("call_type", "voice"))
    if result["ok"]:
        # Invite only after commit so the first ring check can see the call.
        from services.call_service import _emit
        from services.call_push import notify
        for uid in set(map(int, callee_ids)):
            notify(uid, result["call_id"], data.get("call_type", "voice"))
            _emit(f"user:{uid}", "call:incoming", {"call_id": result["call_id"],
                "call_type": data.get("call_type", "voice"), "caller_id": user_id})
        return jsonify(result), 201
    return jsonify(result), 400


@app.route("/api/calls/webrtc-config", methods=["GET"])
def api_call_webrtc_config():
    from services.livekit_service import webrtc_config
    return jsonify(webrtc_config())


@app.route("/api/calls/<int:call_id>", methods=["GET"])
def api_call_get(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import get_call
    with _db() as conn:
        call = get_call(conn, call_id, user_id)
        if not call:
            return jsonify({"error": "not_found"}), 404
        return jsonify(call)


@app.route("/api/calls/<int:call_id>/token", methods=["GET", "POST"])
def api_call_token(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import get_call_token
    with _db() as conn:
        result = get_call_token(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/calls/<int:call_id>/accept", methods=["POST"])
def api_call_accept(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import accept_call
    with _db() as conn:
        result = accept_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/reject", methods=["POST"])
def api_call_reject(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import reject_call
    with _db() as conn:
        result = reject_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/cancel", methods=["POST"])
def api_call_cancel(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import cancel_call
    with _db() as conn:
        result = cancel_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/end", methods=["POST"])
def api_call_end(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import end_call, _cleanup_livekit_room
    rooms = []
    with _db() as conn:
        result = end_call(conn, user_id, call_id, cleanup=rooms.append)
    # Let the other participant observe the committed end immediately.
    for room_name in rooms:
        try:
            socketio.start_background_task(_cleanup_livekit_room, room_name)
        except RuntimeError:
            _cleanup_livekit_room(room_name)
    return jsonify(result), 200 if result["ok"] else 400


@app.route("/api/calls/<int:call_id>/join", methods=["POST"])
def api_call_join(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import join_call
    with _db() as conn:
        result = join_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/leave", methods=["POST"])
def api_call_leave(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import leave_call
    with _db() as conn:
        result = leave_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/mute-audio", methods=["POST"])
def api_call_mute_audio(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.call_service import mute_audio
    with _db() as conn:
        result = mute_audio(conn, user_id, call_id, data.get("muted", True))
        return jsonify(result)


@app.route("/api/calls/<int:call_id>/mute-video", methods=["POST"])
def api_call_mute_video(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.call_service import mute_video
    with _db() as conn:
        result = mute_video(conn, user_id, call_id, data.get("muted", True))
        return jsonify(result)


@app.route("/api/calls/<int:call_id>/camera", methods=["POST"])
def api_call_camera(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.call_service import toggle_camera
    with _db() as conn:
        result = toggle_camera(conn, user_id, call_id, data.get("on", True))
        return jsonify(result)


@app.route("/api/calls/<int:call_id>/screen-share", methods=["POST"])
def api_call_screen_share(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.call_service import toggle_screen_share
    with _db() as conn:
        result = toggle_screen_share(conn, user_id, call_id, data.get("sharing", True))
        return jsonify(result)


@app.route("/api/calls/<int:call_id>/record", methods=["POST"])
def api_call_record(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import record_call
    with _db() as conn:
        result = record_call(conn, user_id, call_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/<int:call_id>/record/stop", methods=["POST"])
def api_call_record_stop(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.call_service import stop_recording
    with _db() as conn:
        result = stop_recording(conn, user_id, call_id,
                                data.get("recording_id"), data.get("recording_url"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/history", methods=["GET"])
def api_call_history():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    from services.call_service import call_history
    with _db() as conn:
        return jsonify({"history": call_history(conn, user_id, limit, offset)})


@app.route("/api/calls/history/delete", methods=["POST"])
def api_call_history_delete():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid selection"}), 400
    ids = data.get("ids", [])
    clear = data.get("all") is True
    if not clear and (not isinstance(ids, list) or not ids or len(ids)>500 or any(type(i) is not int or i<=0 or i>=2**63 for i in ids)):
        return jsonify({"error": "Invalid selection"}), 400
    with _db() as conn:
        with conn.cursor() as cur:
            for table in ("call_history", "missed_calls"):
                sql = "DELETE FROM " + table + " WHERE user_id=%s AND call_id IN (SELECT id FROM calls WHERE status IN ('ended','missed','cancelled','rejected','declined','failed'))"
                if clear:
                    cur.execute(sql, (uid,))
                else:
                    cur.execute(sql + " AND call_id=ANY(%s)", (uid, ids))
        conn.commit()
    return jsonify({"ok": True})


@app.route("/api/calls/missed", methods=["GET"])
def api_call_missed():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import missed_calls, mark_missed_read
    with _db() as conn:
        missed = missed_calls(conn, user_id)
        mark_missed_read(conn, user_id)
        return jsonify({"missed": missed})


@app.route("/api/calls/active", methods=["GET"])
def api_call_active():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if request.args.get("incoming") == "1":
        from services.call_service import incoming_calls
        return jsonify(calls=_feed_read(lambda db: incoming_calls(db, user_id)))
    from services.call_service import active_calls
    return jsonify({"calls": _feed_read(lambda db: active_calls(db, user_id))})


@app.route("/api/calls/devices", methods=["GET", "POST"])
def api_call_devices():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    if request.method == "GET":
        from services.call_service import get_call_devices
        with _db() as conn:
            return jsonify({"devices": get_call_devices(conn, user_id)})
    data = request.get_json(silent=True) or {}
    device_type = data.get("device_type")
    if device_type not in ("audio_input", "audio_output", "video"):
        return jsonify({"error": "invalid_device_type"}), 400
    from services.call_service import upsert_call_device
    with _db() as conn:
        result = upsert_call_device(conn, user_id, device_type,
                                    data.get("device_id"), data.get("device_label"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 400


@app.route("/api/calls/cleanup", methods=["POST"])
def api_call_cleanup():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    from services.call_service import cleanup_expired_rooms
    cleaned = _run_owned_cleanup(cleanup_expired_rooms, "call-api")
    return jsonify({"ok": True, "cleaned": cleaned})


# ---------------------------------------------------------------------------
# Friend API routes
# ---------------------------------------------------------------------------

@app.route("/api/friends/request", methods=["POST"])
def api_friend_request():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    receiver_id = data.get("receiver_id")
    if not receiver_id:
        return jsonify({"error": "receiver_id required"}), 400
    message = data.get("message", "")
    with _db() as conn:
        from services.friend_service import send_request
        result = send_request(conn, user_id, int(receiver_id), message)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 409


@app.route("/api/friends/accept", methods=["POST"])
def api_friend_accept():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    request_id = data.get("request_id")
    if not request_id:
        return jsonify({"error": "request_id required"}), 400
    with _db() as conn:
        from services.friend_service import accept_request
        result = accept_request(conn, user_id, int(request_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 409


@app.route("/api/friends/reject", methods=["POST"])
def api_friend_reject():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    request_id = data.get("request_id")
    if not request_id:
        return jsonify({"error": "request_id required"}), 400
    with _db() as conn:
        from services.friend_service import reject_request
        result = reject_request(conn, user_id, int(request_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 409


@app.route("/api/friends/cancel", methods=["POST"])
def api_friend_cancel():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    request_id = data.get("request_id")
    if not request_id:
        return jsonify({"error": "request_id required"}), 400
    with _db() as conn:
        from services.friend_service import cancel_request
        result = cancel_request(conn, user_id, int(request_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 409


@app.route("/api/friends/remove", methods=["POST"])
def api_friend_remove():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    friend_id = data.get("friend_id")
    if not friend_id:
        return jsonify({"error": "friend_id required"}), 400
    with _db() as conn:
        from services.friend_service import remove_friend
        result = remove_friend(conn, user_id, int(friend_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 409


@app.route("/api/friends", methods=["GET"])
def api_friends():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    with _db() as conn:
        from services.friend_service import get_friends, get_friend_count
        friends = get_friends(conn, user_id, limit=limit, offset=offset)
        total = get_friend_count(conn, user_id)
        return jsonify({"friends": friends, "total": total})


@app.route("/api/friends/requests", methods=["GET"])
def api_friend_requests():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    def read_requests(conn):
        from services.friend_service import get_friend_requests, get_sent_requests
        received = get_friend_requests(conn, user_id, limit=limit, offset=offset)
        sent = get_sent_requests(conn, user_id, limit=limit, offset=offset)
        return jsonify({"received": received, "sent": sent})
    return _feed_read(read_requests)


@app.route("/api/friends/status/<int:target_id>", methods=["GET"])
def api_friend_status(target_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        from services.friend_service import get_friend_status, get_friend_request_id, are_friends
        status = get_friend_status(conn, user_id, target_id)
        result = {"status": status}
        if status == "request_sent":
            rid = get_friend_request_id(conn, user_id, target_id)
            result["request_id"] = rid
        elif status == "request_received":
            rid = get_friend_request_id(conn, target_id, user_id)
            result["request_id"] = rid
        return jsonify(result)


@app.get("/api/friends/find")
def api_friend_find():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"error": "Not authenticated"}), 401
    from services.discovery_policy import public_account_sql
    from services.friend_service import get_friend_status, get_friend_request_id
    from services.follow_service import get_follow_state, _eligible, get_follow_policy
    q = request.args.get("q", "").strip().lstrip("@")[:60]
    with _db() as conn:
        rows = _find_people(conn,uid,q)
        people=[]
        for mid,username,name,avatar in rows:
            state=get_friend_status(conn,uid,mid)
            rid=get_friend_request_id(conn,mid,uid) if state=="request_received" else None
            people.append(dict(id=mid,username=username,avatar=avatar,name=name or username,status=state,request_id=rid,follow=get_follow_state(conn,uid,mid),can_follow=_eligible(conn,uid,mid)[0] and get_follow_policy(conn,mid)!="nobody"))
    return jsonify({"people":people})


def _find_people(conn,uid,q,limit=20,offset=0):
    return conn.execute(f"""SELECT u.id,u.username,u.first_name,{feed_avatar_sql()} FROM users u
          WHERE u.id<>%s AND u.username<>'' AND COALESCE((SELECT pc.profile_status FROM profile_core pc WHERE pc.user_id=u.id),'active')='active'
          AND NOT EXISTS (SELECT 1 FROM profile_privacy pp WHERE pp.user_id=u.id AND (pp.searchable=false OR pp.discoverable=false))
          AND COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv WHERE pv.user_id=u.id),'public') IN ('members','public') AND {public_account_sql('u')}
          AND NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE
          (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocker_id=u.id AND b.blocked_id=%s))
          AND (strpos(lower(u.username),lower(%s))>0 OR strpos(lower(coalesce(u.first_name,'')),lower(%s))>0 OR %s='')
          ORDER BY (lower(u.username)=lower(%s)) DESC,u.username LIMIT %s OFFSET %s""",(uid,uid,uid,q,q,q,q,limit,offset)).fetchall()


def _explore_allowed(uid):
    return _member_access_for(uid)[0]


@app.get("/api/explore/avatar/<int:target_id>")
def explore_avatar(target_id):
    """Resolve the current photo only when a card comes into view."""
    from services.media_service import get_profile_avatar_url
    from services.privacy_service import can_view_profile
    uid = session.get("user_id")
    if not uid or not _explore_allowed(uid):
        abort(403)
    with _db() as conn:
        if not can_view_profile(conn, target_id, uid):
            abort(404)
        url = get_profile_avatar_url(conn, target_id, viewer_id=uid)
    storage = os.getenv("SUPABASE_URL", "").rstrip("/")
    hosted = storage.startswith("https://") and (url or "").startswith(storage + "/storage/v1/")
    if not hosted and not (url or "").startswith(("/profile/photo/", "/profile/media/file/", "/static/")):
        return "", 204, {"Cache-Control":"private, no-store"}
    response = redirect(url)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.get("/api/explore/results")
def explore_results():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in required"), 401
    if not _explore_allowed(uid):
        return jsonify(error="Finish account setup"), 403
    kind = request.args.get("type", "posts")
    term = request.args.get("q", "").strip()[:80]
    mode = request.args.get("sort", "latest")
    offset = request.args.get("offset", 0, type=int)
    if not 0 <= offset <= 10000 or mode not in ("latest", "popular", "photo", "video"):
        abort(400)
    with _db() as conn:
        if kind == "people":
            rows = _find_people(conn, uid, term.lstrip("@")[:60], 21, offset)
            from services.explore_service import member_cards
            items = member_cards(conn, rows)
        elif kind == "communities":
            rows = conn.execute("""SELECT id,name,description,category,member_count
                FROM communities WHERE strpos(lower(concat_ws(' ',name,description,category)),lower(%s))>0
                ORDER BY member_count DESC,id LIMIT 21 OFFSET %s""", (term,offset)).fetchall()
            items = [dict(id=r[0], name=r[1], description=r[2], category=r[3], members=r[4]) for r in rows]
        elif kind == "reels":
            from services.explore_service import explore_reels
            items = explore_reels(conn,uid,term,offset)
        elif kind in ("posts", "hashtags"):
            from services.explore_service import explore_posts
            items = explore_posts(conn,uid,term,kind,mode,offset)
        else:
            abort(400)
    response = jsonify(items=items[:20], more=len(items)>20 and offset<10000)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/api/explore/communities")
def api_explore_communities():
    uid=session.get("user_id")
    if not uid:
        return jsonify({"error":"Not authenticated"}),401
    from services.authz_service import member_access
    q=request.args.get("q","").strip()[:80]
    offset=max(0,min(1000,request.args.get("offset",0,type=int)))
    with _db() as conn:
        if not member_access(conn,uid)[0]:
            return jsonify({"error":"Access denied"}),403
        rows=conn.execute("SELECT id,name,description,category FROM communities WHERE strpos(lower(name),lower(%s))>0 OR strpos(lower(coalesce(description,'')),lower(%s))>0 OR strpos(lower(coalesce(category,'')),lower(%s))>0 ORDER BY member_count DESC,id LIMIT 20 OFFSET %s",(q,q,q,offset)).fetchall()
    return jsonify({"communities":[dict(id=r[0],name=r[1],description=r[2],category=r[3]) for r in rows]})


@app.route("/explore")
def explore_page():
    uid=session.get("user_id")
    if not uid:
        return redirect("/auth/login")
    if not _explore_allowed(uid):
        state = _member_access_for(uid)[2]
        if state.get("state") == "RESTRICTED":
            abort(403)
        return redirect(state.get("next_path") or "/profile")
    return render_template("explore.html")


@app.route("/api/home/trending")
def api_home_trending():
    uid=session.get("user_id")
    if not uid:
        return jsonify({"error":"Not authenticated"}),401
    with _db() as conn:
        rows=conn.execute(f"""WITH recent AS (
            SELECT p.id,p.user_id FROM posts p JOIN users u ON u.id=p.user_id
            JOIN profile_privacy_v2 pv ON pv.user_id=u.id
            LEFT JOIN profile_privacy legacy ON legacy.user_id=u.id
            WHERE p.visibility='public' AND p.deleted_at IS NULL
            AND p.moderation_status='approved' AND NOT p.is_draft AND NOT p.is_archived AND NOT p.is_scheduled
            AND p.created_at>=NOW()-INTERVAL '7 days' AND pv.profile_visibility='public'
            AND COALESCE(legacy.searchable,TRUE) AND {public_account_sql('u')}
            AND NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE
              (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocked_id=%s AND b.blocker_id=u.id))
            ORDER BY p.created_at DESC LIMIT 2000)
            SELECT h.tag,COUNT(DISTINCT r.id),MAX(r.id)
            FROM recent r JOIN post_hashtags ph ON ph.post_id=r.id JOIN hashtags h ON h.id=ph.hashtag_id
            GROUP BY h.tag HAVING COUNT(DISTINCT r.user_id)>=2
            ORDER BY COUNT(DISTINCT r.id) DESC,h.tag LIMIT 8""",(uid,uid)).fetchall()
    response=jsonify({"topics":[dict(tag=r[0],posts=r[1],post_id=r[2]) for r in rows]})
    response.headers["Cache-Control"]="private, no-store"
    return response


@app.route("/api/home/active-friends")
def api_home_active_friends():
    uid=session.get("user_id")
    if not uid:
        return jsonify({"error":"Not authenticated"}),401
    from services.privacy_service import get_profile_field_access
    from services.authz_service import communication_access
    with _db() as conn:
        if not communication_access(conn,uid)[0]:
            return jsonify({"error":"Access denied"}),403
        rows=conn.execute(f"""SELECT u.id,u.username,u.first_name,{feed_avatar_sql()}
            FROM friends f JOIN users u ON u.id=CASE WHEN f.user_one=%s THEN f.user_two ELSE f.user_one END
            JOIN profile_privacy_v2 pv ON pv.user_id=u.id
            LEFT JOIN profile_privacy legacy ON legacy.user_id=u.id
            WHERE (f.user_one=%s OR f.user_two=%s)
            AND u.is_online=TRUE AND u.last_active>=NOW()-INTERVAL '5 minutes'
            AND COALESCE(legacy.show_online_status,TRUE) AND {public_account_sql('u')}
            ORDER BY u.last_active DESC LIMIT 12""",(uid,uid,uid)).fetchall()
        people=[]
        for mid, username, name, avatar in rows:
            access = get_profile_field_access(conn, mid, uid, ["online_status", "photos"])
            if access["online_status"]:
                people.append(dict(username=username, name=name or username,
                                   avatar=avatar if access["photos"] else None))
    response=jsonify({"people":people})
    response.headers["Cache-Control"]="private, no-store"
    return response


@app.route("/api/friends/suggestions", methods=["GET"])
def api_friend_suggestions():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 10, type=int)
    with _db() as conn:
        from services.friend_service import suggest_friends
        suggestions = suggest_friends(conn, user_id, limit=limit)
        return jsonify({"suggestions": suggestions})


@app.route("/api/friends/mutual/<int:target_id>", methods=["GET"])
def api_friend_mutual(target_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        from services.friend_service import get_mutual_friend_count
        count = get_mutual_friend_count(conn, user_id, target_id)
        return jsonify({"mutual_count": count})


# ---------------------------------------------------------------------------
# Reel page routes
# ---------------------------------------------------------------------------

@app.route("/reels")
@app.route("/reels/feed")
@app.route("/reels/hashtag/<tag>")
def reel_feed_page(tag=None):
    from services.reel_service import get_feed, get_following_feed, get_trending_feed, search_hashtag
    uid = session.get("user_id")
    tab = request.args.get("tab", "feed")
    feeds = {"feed": get_feed, "following": get_following_feed, "trending": get_trending_feed}
    if tab not in feeds:
        abort(404)
    if tab == "following" and not uid:
        return redirect("/auth/login?next=/reels")
    fragment = request.args.get("cards") == "1"
    offset = max(0, request.args.get("offset", 0, type=int)) if fragment else 0
    limit = 5 if fragment else 20
    with _db() as conn:
        reels = (search_hashtag(conn, uid, tag.lower(), limit, offset) if tag
                 else feeds[tab](conn, uid, limit, offset))
    return render_template("reels/partials/cards.html" if fragment else "reels/feed.html",
                           reels=reels, tag=tag, tab=tab)


@app.route("/reels/upload")
def reel_upload_page():
    if not session.get("user_id"):
        return redirect(url_for("homepage"))
    return render_template("reels/upload.html")


@app.route("/reels/<int:reel_id>/edit")
def reel_edit_page(reel_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.reel_service import get_reel
    with _db() as conn:
        reel = get_reel(conn, reel_id, user_id)
        if not reel:
            return redirect(url_for("reel_feed_page"))
        if reel["user_id"] != user_id:
            return redirect(url_for("reel_player", reel_id=reel_id))
        return render_template("reels/edit.html", reel=reel)


@app.route("/reels/analytics")
def reel_analytics_page():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.reel_service import get_analytics
    with _db() as conn:
        analytics = get_analytics(conn, user_id)
        return render_template("reels/analytics.html", analytics=analytics)


@app.route("/reels/<int:reel_id>")
def reel_player(reel_id):
    user_id = session.get("user_id")
    from services.reel_service import get_reel, get_comments, increment_view
    with _db() as conn:
        reel = get_reel(conn, reel_id, user_id)
        if not reel:
            return render_template("reels/player.html", reel=None, comments=[])
        increment_view(conn, reel_id, user_id)
        comments = get_comments(conn, reel_id, user_id)
        return render_template("reels/player.html", reel=reel, comments=comments)


# ---------------------------------------------------------------------------
# Call page routes
# ---------------------------------------------------------------------------

@app.route("/calls")
@app.route("/calls/history")
def call_history_page():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.call_service import recent_call_log, call_log_groups
    kind = request.args.get("filter", "all")
    if kind not in ("all","voice","video","missed"):
        kind = "all"
    page = max(1,min(100,request.args.get("page",1,type=int)))
    mode = "video" if request.args.get("mode") == "video" else "voice"
    contacts_open = request.args.get("new") == "1" or "contacts_page" in request.args or "mode" in request.args
    with _db() as conn:
        history=recent_call_log(conn,user_id,kind,limit=31,offset=(page-1)*30)
        from services.contact_picker import friend_contacts
        contacts,contacts_page,more_contacts=friend_contacts(conn,user_id) if contacts_open else ([],1,False)
    response = app.make_response(render_template("calls/history.html",
        groups=call_log_groups(history[:30]), call_filter=kind, page=page, more_history=len(history)>30,
        contact_mode=mode, contacts_open=contacts_open, contacts=contacts,
        contacts_page=contacts_page, more_contacts=more_contacts))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/calls/incoming/<int:call_id>")
def call_incoming_page(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.call_service import get_call
    with _db() as conn:
        call = get_call(conn, call_id, user_id)
        if not call or call["status"] not in ("ringing", "ongoing"):
            return redirect(url_for("call_history_page"))
        me = next((m for m in call["members"] if m["user_id"] == user_id), None)
        if me and me["join_status"] == "joined":
            return redirect(url_for("call_active_page", call_id=call_id))
        if not me or me["role"] != "callee" or me["join_status"] != "pending":
            return redirect(url_for("call_history_page"))
        return render_template("calls/incoming.html", call=call)


@app.route("/calls/active/<int:call_id>")
def call_active_page(call_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.call_service import get_call, get_call_token
    with _db() as conn:
        call = get_call(conn, call_id, user_id)
        if not call or call["status"] not in ("ringing", "ongoing"):
            return redirect(url_for("call_history_page"))
        me = next((m for m in call["members"] if m["user_id"] == user_id), None)
        if me and me["role"] == "callee" and me["join_status"] == "pending":
            return redirect(url_for("call_incoming_page", call_id=call_id))
        token_result = get_call_token(conn, user_id, call_id)
        return render_template("calls/active.html", call=call,
                               token=token_result.get("token") if token_result["ok"] else None,
                               ws_url=token_result.get("ws_url") if token_result["ok"] else "",
                               livekit_configured=(token_result["ok"] if token_result["ok"] else False))


# ---------------------------------------------------------------------------
# Post page routes
# ---------------------------------------------------------------------------

@app.route("/feed")
@app.route("/posts/feed")
def feed_page():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login", next=request.url))
    from services.post_service import discover_posts
    with _db() as conn:
        posts = discover_posts(conn, user_id, limit=20)
        return render_template("posts/feed.html", posts=posts)


@app.route("/posts/composer")
def compose_page():
    if not session.get("user_id"):
        return redirect(url_for("homepage"))
    reuse_id = request.args.get("reuse_photo", type=int)
    reuse_caption = ""
    if reuse_id:
        from services.photo_signature import post_photo
        with _db() as conn:
            photo = post_photo(conn,reuse_id,session.get("user_id"))
        if not photo or not photo["share"]:
            return redirect(url_for("feed_page"))
        reuse_caption = f"Photo by @{photo['username']} on NamVibe. https://www.namvibe.com/posts/{photo['post_id']}?photo={reuse_id}"
    from services.namibia_regions import region
    selected_region = region(request.args.get("region"))
    if selected_region and not reuse_caption:
        reuse_caption = "#" + selected_region["tag"] + " "
    return render_template("posts/composer.html",reuse_caption=reuse_caption,selected_region=selected_region)


@app.route("/posts/<int:post_id>/edit")
def edit_post_page(post_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("homepage"))
    from services.post_service import get_post
    with _db() as conn:
        post = get_post(conn, post_id, user_id)
        if not post:
            return redirect(url_for("feed_page"))
        if post["user_id"] != user_id:
            return redirect(url_for("post_detail", post_id=post_id))
        return render_template("posts/edit.html", post=post)


@app.route("/posts/<int:post_id>")
def post_detail(post_id):
    user_id = session.get("user_id")
    from services.post_service import get_post, get_comments, increment_views
    with _db() as conn:
        post = get_post(conn, post_id, user_id)
        if not post:
            return render_template("posts/detail.html", post=None, comments=[])
        increment_views(conn, post_id, user_id)
        comments = get_comments(conn, post_id, user_id)
        return render_template("posts/detail.html", post=post, comments=comments)


# ---------------------------------------------------------------------------
# Live page routes
# ---------------------------------------------------------------------------

@app.route("/live/studio")
def live_studio_page():
    user_id = session.get("user_id")
    if not user_id:
        destination = "/live/studio?camera-check=1" if "camera-check" in request.args else "/live/studio"
        return redirect(url_for("login", next=destination))
    return render_template("live/studio.html")


@app.route("/live/analytics")
def live_analytics_page():
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login", next="/live/analytics"))
    from services.live_stream_service import creator_streams
    with _db() as conn:
        from services.live_rewards import summary
        rewards = summary(conn,user_id)
        points = conn.execute("SELECT coalesce(sum(gift_price),0) FROM live_gifts WHERE receiver_id=%s",(user_id,)).fetchone()[0]
        streams = creator_streams(conn, user_id, limit=50)
        from services import wallet_vault
        eligible = balance = None
        if wallet_vault.unlocked(conn,user_id) and wallet_vault.verified(conn,user_id):
            from api_routes.vault_routes import funds
            balance, eligible = funds(conn,user_id)
    response=app.make_response(render_template("live/analytics.html", streams=streams, rewards=rewards, points=points, eligible=eligible, balance=balance))
    response.headers["Cache-Control"]="private, no-store"
    return response


@app.route("/live/<int:stream_id>")
def live_watch_page(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login",next=f"/live/{stream_id}"))
    allowed, _, state = _member_access_for(user_id)
    if not allowed:
        return redirect(state.get("next_path") or "/profile/setup")
    from services.live_stream_service import get_stream, get_chat_messages, get_stream_token
    with _db() as conn:
        stream = get_stream(conn, stream_id, user_id)
        if not stream:
            return render_template("live/watch.html", stream=None, messages=[], pinned=[], leaderboard=[])
        if stream["is_banned"]:
            abort(403)
        if stream["is_host"] and stream["status"]=="live":
            return redirect(url_for("live_broadcast_page",stream_id=stream_id))
        messages, _ = get_chat_messages(conn, stream_id, limit=50)
        pinned, board = [], []
        token_result = {"ok": False}
        if stream["status"] == "live" and user_id:
            token_result = get_stream_token(conn, user_id, stream_id)
    return render_template("live/watch.html", stream=stream, messages=messages,
                           pinned=pinned, leaderboard=board,
                           token=token_result.get("token") if token_result.get("ok") else None,
                           ws_url=token_result.get("ws_url") if token_result.get("ok") else "",
                           livekit_configured=bool(token_result.get("ok")))


@app.route("/live/<int:stream_id>/broadcast")
def live_broadcast_page(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login", next=f"/live/{stream_id}/broadcast"))
    from services.live_stream_service import get_stream, get_stream_token
    with _db() as conn:
        stream = get_stream(conn, stream_id, user_id)
        if not stream:
            return redirect(url_for("live_page"))
        if not stream["is_host"]:
            return redirect(url_for("live_watch_page", stream_id=stream_id))
        if stream["status"] != "live":
            return redirect(url_for("live_page"))
        token_result = get_stream_token(conn, user_id, stream_id)
    return render_template(
        "live/broadcast.html", stream=stream,
        token=token_result.get("token") if token_result["ok"] else None,
        ws_url=token_result.get("ws_url") if token_result["ok"] else "",
        livekit_configured=bool(token_result["ok"]),
        is_host=True)


# ---------------------------------------------------------------------------
# Live API routes
# ---------------------------------------------------------------------------

def _live_service():
    from services import live_stream_service
    return live_stream_service


@app.route("/api/live/start", methods=["POST"])
def api_live_start():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    from services.livekit_service import is_configured
    if not is_configured():
        return jsonify(error="Streaming is temporarily unavailable."),503
    svc = _live_service()
    with _db() as conn:
        result = svc.start_stream(
            conn, user_id,
            title=data.get("title", ""),
            description=data.get("description", ""),
            category=data.get("category", "chat"),
            allow_requests=data.get("allow_requests", True),
            chat_enabled=data.get("chat_enabled", True),
            slow_mode_seconds=data.get("slow_mode_seconds", 0),
            language=data.get("language", "en"),
            mature=data.get("mature", False),
            tags=data.get("tags", ""),
        )
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.post("/api/live/<int:stream_id>/progress")
def live_host_progress(stream_id):
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in first"),401
    from services.live_rewards import sample
    with _db() as db:
        state = sample(db,uid,stream_id)
    if state is None:
        return jsonify(error="No active broadcast"),403
    return jsonify(state),200,{"Cache-Control":"private, no-store"}


@app.route("/api/live/<int:stream_id>/end", methods=["POST"])
def api_live_end(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    callbacks = []
    with _db() as conn:
        from services.live_rewards import sample
        if conn.execute("SELECT 1 FROM live_host_progress WHERE host_id=%s AND stream_id=%s",
                        (user_id,stream_id)).fetchone():
            sample(conn,user_id,stream_id,final=True)
        result = svc.end_stream(conn, user_id, stream_id, after_commit=callbacks)
    for callback in callbacks:
        callback()
    return jsonify(result), 200 if result["ok"] else 403


@app.route("/api/live/<int:stream_id>", methods=["GET"])
def api_live_get(stream_id):
    user_id = session.get("user_id")
    svc = _live_service()
    with _db() as conn:
        stream = svc.get_stream(conn, stream_id, user_id)
        if not stream:
            return jsonify({"error": "not_found"}), 404
        return jsonify(stream)


@app.route("/api/live", methods=["GET"])
def api_live_feed():
    user_id = session.get("user_id")
    feed = request.args.get("feed", "featured")
    limit = request.args.get("limit", 30, type=int)
    offset = request.args.get("offset", 0, type=int)
    svc = _live_service()
    with _db() as conn:
        streams = svc.active_streams(conn, feed=feed, user_id=user_id,
                                     limit=limit, offset=offset)
    return jsonify({"streams": streams, "feed": feed})


@app.route("/api/live/<int:stream_id>/join", methods=["POST"])
def api_live_join(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.join_stream(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/leave", methods=["POST"])
def api_live_leave(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.leave_stream(conn, user_id, stream_id)
        return jsonify(result)


@app.route("/api/live/<int:stream_id>/token", methods=["GET", "POST"])
def api_live_token(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.get_stream_token(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/invite", methods=["POST"])
def api_live_invite(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    guest_id = data.get("user_id")
    if not guest_id:
        return jsonify({"error": "user_id required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.invite_guest(conn, user_id, stream_id, int(guest_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/guests/request", methods=["POST"])
def api_live_guest_request(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.request_guest(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/guests/accept-invite", methods=["POST"])
def api_live_guest_accept_invite(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.accept_invite(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/guests", methods=["GET"])
def api_live_guest_list(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        return jsonify({"guests": svc.guest_list(conn, stream_id)})


@app.route("/api/live/<int:stream_id>/moderators", methods=["GET"])
def api_live_moderator_list(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        return jsonify({"moderators": svc.moderator_list(conn, stream_id)})


@app.route("/api/live/<int:stream_id>/bans", methods=["GET"])
def api_live_banned_list(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        return jsonify({"bans": svc.banned_list(conn, stream_id)})


@app.route("/api/live/<int:stream_id>/guests/<int:guest_id>/approve", methods=["POST"])
def api_live_guest_approve(stream_id, guest_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.approve_guest(conn, user_id, stream_id, guest_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/guests/<int:guest_id>/remove", methods=["POST"])
def api_live_guest_remove(stream_id, guest_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.remove_guest(conn, user_id, stream_id, guest_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/moderators", methods=["POST"])
def api_live_moderator_promote(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    target_id = data.get("user_id")
    if not target_id:
        return jsonify({"error": "user_id required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.promote_moderator(conn, user_id, stream_id, int(target_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/moderators/<int:target_id>", methods=["DELETE"])
def api_live_moderator_remove(stream_id, target_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.remove_moderator(conn, user_id, stream_id, target_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/ban", methods=["POST"])
def api_live_ban(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    target_id = data.get("user_id")
    if not target_id:
        return jsonify({"error": "user_id required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.ban_user(conn, user_id, stream_id, int(target_id),
                              reason=data.get("reason", ""),
                              duration_seconds=data.get("duration_seconds"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/unban", methods=["POST"])
def api_live_unban(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    target_id = data.get("user_id")
    if not target_id:
        return jsonify({"error": "user_id required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.unban_user(conn, user_id, stream_id, int(target_id))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/mute", methods=["POST"])
def api_live_mute(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    target_id = data.get("user_id")
    if not target_id:
        return jsonify({"error": "user_id required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.mute_chat(conn, user_id, stream_id, int(target_id),
                               muted=data.get("muted", True))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/chat", methods=["GET", "POST"])
def api_live_chat(stream_id):
    user_id = session.get("user_id")
    svc = _live_service()
    if request.method == "GET":
        limit = request.args.get("limit", 50, type=int)
        before = request.args.get("before", type=int)
        with _db() as conn:
            messages, has_more = svc.get_chat_messages(conn, stream_id,
                                                       limit=min(limit, 100), before=before)
        return jsonify({"messages": messages, "has_more": has_more})
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    with _db() as conn:
        result = svc.send_chat(conn, user_id, stream_id,
                               message=data.get("message", ""),
                               parent_id=data.get("parent_id"))
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/live/<int:stream_id>/chat/<int:chat_id>/pin", methods=["POST"])
def api_live_chat_pin(stream_id, chat_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    svc = _live_service()
    with _db() as conn:
        result = svc.pin_message(conn, user_id, stream_id, chat_id,
                                 pinned=data.get("pinned", True))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/chat/<int:chat_id>", methods=["DELETE"])
def api_live_chat_delete(stream_id, chat_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.delete_message(conn, user_id, stream_id, chat_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/chat/<int:chat_id>/react", methods=["POST"])
def api_live_chat_react(stream_id, chat_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    svc = _live_service()
    with _db() as conn:
        result = svc.react_chat(conn, user_id, stream_id, chat_id,
                                reaction=data.get("reaction", "❤️"))
        return jsonify(result)


@app.route("/api/live/<int:stream_id>/gifts", methods=["POST"])
def api_live_gift(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    if not isinstance(data,dict):
        return jsonify(error="Invalid payment."),400
    gift_id = data.get("gift_id")
    if not gift_id:
        return jsonify({"error": "gift_id required"}), 400
    import uuid
    try:
        confirmation = uuid.UUID(str(data.get("request_id")))
    except ValueError:
        return jsonify(error="Please refresh before sending a gift."),400
    svc = _live_service()
    with _db() as conn:
        result = svc.send_gift(conn, user_id, stream_id, gift_id,
                               recipient=data.get("recipient"),amount=data.get("amount"),request_id=confirmation)
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/live/gifts/catalog", methods=["GET"])
def api_live_gift_catalog():
    return jsonify(gifts=_live_service().live_catalog())


@app.get("/api/live/<int:stream_id>/support")
def live_support(stream_id):
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in first"),401
    with _db() as db:
        result=_live_service().support_snapshot(db,uid,stream_id)
    if not result:
        return jsonify(error="Unavailable"),403
    return jsonify(result),200,{"Cache-Control":"private, no-store"}


@app.route("/api/live/<int:stream_id>/gifts/leaderboard", methods=["GET"])
def api_live_gift_leaderboard(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 10, type=int)
    svc = _live_service()
    with _db() as conn:
        return jsonify({"leaderboard": svc.leaderboard(conn, stream_id, limit)})


@app.route("/api/live/gifts/global-leaderboard", methods=["GET"])
def api_live_gift_global_leaderboard():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    limit = request.args.get("limit", 20, type=int)
    svc = _live_service()
    with _db() as conn:
        return jsonify({"leaderboard": svc.global_leaderboard(conn, limit=limit)})


@app.route("/api/live/<int:stream_id>/like", methods=["POST"])
def api_live_like(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.like_stream(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/record", methods=["POST"])
def api_live_record(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        result = svc.record_stream(conn, user_id, stream_id)
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/record/stop", methods=["POST"])
def api_live_record_stop(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    svc = _live_service()
    with _db() as conn:
        result = svc.stop_recording(conn, user_id, stream_id,
                                    data.get("recording_id"),
                                    data.get("storage_path", ""),
                                    data.get("recording_url", ""))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/replay", methods=["POST"])
def api_live_replay(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    replay_url = data.get("replay_url", "")
    if not replay_url:
        return jsonify({"error": "replay_url required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.save_replay(conn, user_id, stream_id, replay_url,
                                 data.get("recording_id"))
        if result["ok"]:
            return jsonify(result)
        return jsonify(result), 403


@app.route("/api/live/<int:stream_id>/statistics", methods=["GET"])
def api_live_statistics(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    with _db() as conn:
        stats = svc.stream_statistics(conn, stream_id)
        if stats is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify(stats)


@app.route("/api/live/<int:stream_id>/report", methods=["POST"])
def api_live_report(stream_id):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    reason = data.get("reason", "")
    if not reason:
        return jsonify({"error": "reason required"}), 400
    svc = _live_service()
    with _db() as conn:
        result = svc.report_stream(conn, user_id, stream_id,
                                   data.get("reported_user_id"), reason,
                                   data.get("description", ""))
        if result["ok"]:
            return jsonify(result), 201
        return jsonify(result), 400


@app.route("/api/live/creator/<int:target_id>", methods=["GET"])
def api_live_creator(target_id):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    svc = _live_service()
    with _db() as conn:
        streams = svc.creator_streams(conn, target_id, viewer_id=user_id,
                                      limit=limit, offset=offset)
    return jsonify({"streams": streams})


@app.route("/api/live/creator/<int:target_id>/replays", methods=["GET"])
def api_live_creator_replays(target_id):
    user_id = session.get("user_id")
    limit = request.args.get("limit", 20, type=int)
    offset = request.args.get("offset", 0, type=int)
    svc = _live_service()
    with _db() as conn:
        replays = svc.get_replays(conn, target_id, viewer_id=user_id,
                                  limit=limit, offset=offset)
    return jsonify({"replays": replays})


@app.route("/api/live/cleanup", methods=["POST"])
def api_live_cleanup():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    svc = _live_service()
    cleaned = _run_owned_cleanup(svc.cleanup_expired_streams, "live-api")
    return jsonify({"ok": True, "cleaned": cleaned})


@app.route("/api/users/by-username/<username>", methods=["GET"])
def api_user_by_username(username):
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        row = _query_one_on(conn, "SELECT id, username FROM users WHERE username = %s", (username,))
    if not row:
        return jsonify({"error": "not_found"}), 404
    return jsonify({"id": row[0], "username": row[1]})


# ---------------------------------------------------------------------------
# Register blueprints
# ---------------------------------------------------------------------------
from api_routes.profile_routes import profile_bp
from api_routes.media_routes import media_bp
from api_routes.matching_routes import matching_bp
from api_routes.messages_routes import messages_bp
from api_routes.registration_routes import registration_bp
from api_routes.human_verification_routes import human_verification_bp
from api_routes.admin_review_routes import admin_review_bp
from api_routes.staff_admin_routes import staff_admin_bp
from api_routes.advertising_routes import advertising_bp
from api_routes.marketing_video_routes import bp as marketing_video_bp, pink_video_bp
from api_routes.engagement_routes import engagement_bp
from api_routes.whatsapp_verification_routes import whatsapp_verification_bp
app.register_blueprint(profile_bp)
from api_routes.identity_routes import identity_bp
app.register_blueprint(identity_bp)
from api_routes.call_push_routes import push_bp
app.register_blueprint(push_bp)
app.register_blueprint(media_bp)
app.register_blueprint(matching_bp)
from api_routes.dating_routes import dating_bp
app.register_blueprint(dating_bp)
from api_routes.pink_friday import bp as pink_bp
app.register_blueprint(pink_bp)
from api_routes.ludo_routes import bp as ludo_bp
app.register_blueprint(ludo_bp)
from api_routes.snakes_routes import bp as snakes_bp
app.register_blueprint(snakes_bp)
from api_routes.vibe_cards_routes import bp as cards_bp
app.register_blueprint(cards_bp)
from api_routes.omulongo_routes import bp as omulongo_bp
app.register_blueprint(omulongo_bp)
app.register_blueprint(messages_bp)
app.register_blueprint(registration_bp)
app.register_blueprint(human_verification_bp)
app.register_blueprint(admin_review_bp)
from api_routes.guest_editions import bp as editions_bp, public_editions
app.register_blueprint(editions_bp)
app.register_blueprint(staff_admin_bp)
from api_routes.topup_routes import bp as topup_bp
app.register_blueprint(topup_bp)
from api_routes.vault_routes import bp as vault_bp
app.register_blueprint(vault_bp)
from api_routes.coin_routes import bp as coin_bp
app.register_blueprint(coin_bp)
app.register_blueprint(advertising_bp)
app.register_blueprint(marketing_video_bp)
app.register_blueprint(pink_video_bp)
app.register_blueprint(engagement_bp)
from api_routes.business_hub_routes import bp as business_hub_bp
app.register_blueprint(business_hub_bp)
app.register_blueprint(whatsapp_verification_bp)
# H1: the verification-token helper endpoint exists in the URL map ONLY when
# the explicit test flag is enabled. In production this route never exists,
# so it returns Flask's native 404 with no additional surface area.
if app.config.get("ALLOW_TEST_VERIFICATION_ENDPOINT"):
    from api_routes.registration_routes import registration_test_token
    app.add_url_rule(
        "/auth/_test/verification-token/<channel>",
        endpoint="registration_test_token",
        view_func=registration_test_token,
        methods=["GET"],
    )
import api_routes.messages_socket  # noqa: E402,F401


@app.route("/safety")
def safety_center():
    logged_in = is_logged_in()
    user = current_user()
    uid = user["id"] if logged_in and user else None
    data = {"unread_messages": 0, "unread_notifications": 0, "wallet": None}
    if uid:
        try:
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT COUNT(*) FROM notifications n WHERE n.user_id = %s AND n.is_read = FALSE AND " + notification_visibility("n"),
                        (uid,),
                    )
                    data["unread_notifications"] = cur.fetchone()[0]
                    cur.execute(
                        """
                        SELECT COUNT(*) FROM messages
                        WHERE recipient_id = %s
                          AND read_at IS NULL
                          AND deleted_at IS NULL
                          AND deleted_for_everyone_at IS NULL
                        """,
                        (uid,),
                    )
                    data["unread_messages"] = cur.fetchone()[0]
        except Exception as e:
            logger.warning("Safety header counts failed: %s", e)
    return render_template(
        "safety.html",
        logged_in=logged_in,
        user=user,
        data=data,
        now=datetime.now(),
    )


@app.route("/help")
def help_page():
    logged_in = is_logged_in()
    user = current_user()
    return render_template(
        "help.html",
        logged_in=logged_in,
        user=user,
        categories=("account", "billing", "privacy", "report-misconduct", "technical", "safety", "other"),
    )


@app.route("/profile/support/contact", methods=["POST"])
def support_contact():
    auth_redirect = require_auth()
    if auth_redirect:
        return auth_redirect
    uid = session.get("user_id")
    from api_routes.profile_routes import _rate_check
    from services.support_service import SUPPORT_CATEGORIES, create_request, _safe_text

    if not _rate_check("support:contact", limit=5, window=3600):
        from flask import jsonify
        if request.headers.get("Accept") == "application/json":
            return jsonify({"error": "Too many support requests. Please try again later."}), 429
        flash("Too many support requests. Please try again later.", "error")
        return redirect("/help")

    subject = _safe_text(request.form.get("subject"), 120)
    category = _safe_text(request.form.get("category"), 40)
    message = _safe_text(request.form.get("message"), 4000)
    if category not in SUPPORT_CATEGORIES:
        category = "other"
    if not subject or not message:
        if request.headers.get("Accept") == "application/json":
            from flask import jsonify
            return jsonify({"error": "Subject and message are required."}), 400
        flash("Please provide a subject and a message.", "error")
        return redirect("/help")

    reference = None
    try:
        with _db() as conn:
            reference, _request_id = create_request(conn, uid, subject, category, message)
    except Exception as e:
        logger.error("Support request store failed for user %s: %s", uid, e)
        reference = None
    if not reference:
        if request.headers.get("Accept") == "application/json":
            from flask import jsonify
            return jsonify({"error": "Could not save your request. Try again."}), 500
        flash("Could not save your request. Please try again.", "error")
        return redirect("/help")

    flash(f"Thanks! Your reference is {reference}. We'll review it shortly.", "success")
    return redirect("/help?sent=1")


@app.route("/dating")
def dating_landing():
    uid = session.get("user_id")
    if uid:
        from services.dating_settings import load
        from services.dating_policy import eligible
        from services.authz_service import feature_access
        with _db() as conn:
            profile = load(conn, uid)
            if eligible(profile) and feature_access(conn, uid)[0]:
                return redirect("/matches/dating")
    return render_template("dating_landing.html", dating_signed_in=bool(uid))


@app.get("/report")
def report_help():
    return redirect("/help")


@app.errorhandler(404)
def missing_page(error):
    if request.path.startswith("/api/"):
        return jsonify(error="not_found"), 404
    return render_template("missing_page.html"), 404


@app.route("/settings")
def settings_redirect():
    return redirect(url_for("profile_bp.profile_settings"))


# ---------------------------------------------------------------------------
# Runtime schema readiness. DDL is executed only by scripts/run_migrations.py.
# ---------------------------------------------------------------------------
@app.before_request
def ensure_schema_ready():
    if request.endpoint in {"healthz", "readyz"}:
        return None
    if getattr(app, "_schema_readiness_state", "UNINITIALIZED") == "READY":
        return None
    if getattr(app, "_schema_readiness_state", "UNINITIALIZED") == "FAILED":
        return jsonify({"error": "database schema is not ready"}), 503
    try:
        initialize_schema_ready()
    except Exception:
        logger.error("Database schema is not ready; explicit migrations are required")
        return jsonify({"error": "database schema is not ready"}), 503
    return None


def initialize_schema_ready():
    """Run bounded runtime validation once for this worker process.

    Gunicorn calls this from ``post_worker_init`` before the worker accepts
    traffic.  The request hook remains a bounded fallback for development and
    test servers that do not load the Gunicorn lifecycle hook.
    """
    state = getattr(app, "_schema_readiness_state", "UNINITIALIZED")
    if state == "READY":
        return True
    if state == "FAILED":
        raise RuntimeError("database schema readiness previously failed")
    try:
        started = time.perf_counter()
        with _db() as conn:
            validate_runtime_migration_state(conn, database_url=DATABASE_URL)
    except Exception:
        app._schema_readiness_state = "FAILED"
        app._schema_ready = False
        raise
    app._schema_readiness_state = "READY"
    app._schema_ready = True
    logger.info(
        "Worker schema readiness passed: pid=%s elapsed_ms=%.1f",
        os.getpid(),
        (time.perf_counter() - started) * 1000,
    )
    return True


@app.route("/readyz")
def readyz():
    """Report cached worker readiness without triggering initialization."""
    if getattr(app, "_schema_readiness_state", "UNINITIALIZED") == "READY":
        return jsonify({"status": "ready"}), 200
    return jsonify({"status": "not_ready"}), 503


CLEANUP_LOCK_KEY = 782341907


def _run_owned_cleanup(cleanup, label):
    """Run cleanup while ownership and work share one DB connection."""
    with _db() as conn:
        acquired = False
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(%s)", (CLEANUP_LOCK_KEY,))
                acquired = bool(cur.fetchone()[0])
            if not acquired:
                return 0
            return cleanup(conn)
        except Exception:
            logger.warning("%s cleanup cycle failed", label, exc_info=True)
            return 0
        finally:
            if acquired:
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_advisory_unlock(%s)", (CLEANUP_LOCK_KEY,))
                except Exception:
                    logger.warning("Could not release %s cleanup lock", label, exc_info=True)


def _call_cleanup_worker():
    """Periodically expire ringing calls and destroy empty LiveKit rooms."""
    import threading
    import time as _time

    def _run():
        while True:
            try:
                from services.call_service import cleanup_expired_rooms
                cleaned = _run_owned_cleanup(cleanup_expired_rooms, "call")
                if cleaned:
                    logger.info("Call cleanup: handled %s stale calls/rooms", cleaned)
            except Exception as e:
                logger.warning("Call cleanup worker error: %s", e)
            _time.sleep(45)

    t = threading.Thread(target=_run, daemon=True)
    t.start()


def _live_cleanup_worker():
    """Periodically expire stale live streams and destroy orphan LiveKit rooms."""
    import threading
    import time as _time

    def _run():
        while True:
            try:
                from services.live_stream_service import cleanup_expired_streams
                cleaned = _run_owned_cleanup(cleanup_expired_streams, "live")
                if cleaned:
                    logger.info("Live cleanup: ended %s stale streams/rooms", cleaned)
            except Exception as e:
                logger.warning("Live cleanup worker error: %s", e)
            _time.sleep(60)

    t = threading.Thread(target=_run, daemon=True)
    t.start()


if not os.getenv("GUNICORN_WORKER") and "pytest" not in sys.modules:
    _call_cleanup_worker()
    _live_cleanup_worker()


if __name__ == "__main__":
    # L4: never default to a debugger-enabled server. Debug only requires an
    # explicit FLASK_DEBUG=1 / FLASK_ENV=development opt-in.
    _debug = (os.getenv("FLASK_DEBUG") or "").lower() in ("1", "true", "yes", "on")
    if os.getenv("FLASK_ENV", "production") == "development":
        _debug = True
    app.run(host=APP_HOST, port=APP_PORT, debug=_debug)
