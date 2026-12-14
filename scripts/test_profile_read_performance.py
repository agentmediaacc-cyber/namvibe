"""Disposable-PostgreSQL regression checks for public-profile query budgets."""

import os
import statistics
import time
from contextlib import contextmanager
from urllib.parse import urlparse

import pytest

if not os.getenv("DATABASE_URL"):
    pytest.skip("requires disposable PostgreSQL DATABASE_URL", allow_module_level=True)

import psycopg
import app


TARGET_USERNAME = "fs_acc_a"
VIEWER_USERNAME = "fs_acc_b"
_FIXTURE_IDS = {}


def _qa_dsn():
    """Return a local disposable DSN or fail closed before any fixture write."""
    if os.getenv("NAMVIBE_DISPOSABLE_QA") != "1":
        raise RuntimeError("fixture setup requires NAMVIBE_DISPOSABLE_QA=1")
    parsed = urlparse(os.environ["DATABASE_URL"])
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("fixture setup requires a local PostgreSQL host")
    database = (parsed.path or "").lstrip("/").lower()
    if not any(token in database for token in ("test", "qa", "profile")):
        raise RuntimeError("fixture setup requires a test/qa/profile database name")
    return os.environ["DATABASE_URL"]


def _ensure_disposable_fixture():
    """Create deterministic profile data only in an explicitly disposable DB."""
    dsn = _qa_dsn()
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM users WHERE username IN (%s, %s)",
                (TARGET_USERNAME, VIEWER_USERNAME),
            )
            users = {}
            for username, first_name in (
                (TARGET_USERNAME, "Fixture Target"),
                (VIEWER_USERNAME, "Fixture Visitor"),
            ):
                cur.execute(
                    """
                    INSERT INTO users
                        (username, email, password_hash, first_name, last_name,
                         avatar, bio, age, gender, location, latitude, longitude,
                         verified, profile_completion, account_status)
                    VALUES (%s, %s, 'disposable-test-only', %s, 'QA', '',
                            'Deterministic disposable profile fixture', 30,
                            'prefer_not', 'Windhoek', -22.56, 17.08, TRUE, 100,
                            'registered')
                    RETURNING id
                    """,
                    (username, f"{username}@example.test", first_name),
                )
                users[username] = cur.fetchone()[0]
            target_id = users[TARGET_USERNAME]
            viewer_id = users[VIEWER_USERNAME]

            cur.execute(
                """
                INSERT INTO profile_core
                    (user_id, display_name, country, region, city, profile_status,
                     personal_story, life_motto)
                VALUES (%s, 'Fixture Target', 'Namibia', 'Khomas', 'Windhoek',
                        'active', 'Synthetic QA profile', 'Test safely')
                """,
                (target_id,),
            )
            for uid in (target_id, viewer_id):
                cur.execute("INSERT INTO profile_privacy (user_id) VALUES (%s)", (uid,))
                cur.execute("INSERT INTO profile_privacy_v2 (user_id) VALUES (%s)", (uid,))
                cur.execute(
                    "INSERT INTO profile_lifestyle (user_id, smoking, drinking) VALUES (%s, 'no', 'no')",
                    (uid,),
                )
                cur.execute(
                    "INSERT INTO profile_personality (user_id, mbti, love_language) VALUES (%s, 'INFJ', 'quality_time')",
                    (uid,),
                )
                cur.execute(
                    "INSERT INTO profile_looking_for (user_id, min_age, max_age, max_distance_km) VALUES (%s, 25, 45, 100)",
                    (uid,),
                )

            cur.execute(
                "INSERT INTO profile_prompts (user_id, prompt_text, answer, sort_order) VALUES (%s, 'My ideal weekend', 'A quiet hike and good coffee.', 1)",
                (target_id,),
            )
            cur.execute(
                "INSERT INTO profile_social_links (user_id, platform, url, username) VALUES (%s, 'instagram', 'https://example.test/fs_acc_a', 'fs_acc_a')",
                (target_id,),
            )
            cur.execute(
                "INSERT INTO profile_timeline (user_id, event_type, event_label, event_date, event_notes) VALUES (%s, 'milestone', 'Disposable QA fixture', CURRENT_DATE, 'Not production data')",
                (target_id,),
            )
            cur.execute(
                "INSERT INTO profile_travel (user_id, visited_countries, dream_destinations) VALUES (%s, ARRAY['NA'], ARRAY['ZA'])",
                (target_id,),
            )

            cur.execute("SELECT id FROM interests ORDER BY id LIMIT 1")
            interest = cur.fetchone()
            if not interest:
                cur.execute(
                    "INSERT INTO interests (name, icon, category) VALUES ('Disposable hiking', '◎', 'qa') RETURNING id"
                )
                interest = cur.fetchone()
            cur.execute(
                "INSERT INTO user_interests (user_id, interest_id) VALUES (%s, %s)",
                (target_id, interest[0]),
            )
            cur.execute("SELECT id FROM ref_relationship_goals ORDER BY id LIMIT 1")
            goal = cur.fetchone()
            if not goal:
                cur.execute(
                    "INSERT INTO ref_relationship_goals (slug, label, icon) VALUES ('qa-connection', 'QA connection', '') RETURNING id"
                )
                goal = cur.fetchone()
            cur.execute(
                "INSERT INTO profile_goals (user_id, goal_id) VALUES (%s, %s)",
                (target_id, goal[0]),
            )
            cur.execute("SELECT id FROM ref_badges ORDER BY id LIMIT 1")
            badge = cur.fetchone()
            if badge:
                cur.execute(
                    "INSERT INTO profile_badges (user_id, badge_id, is_active) VALUES (%s, %s, TRUE)",
                    (target_id, badge[0]),
                )
            cur.execute(
                "INSERT INTO profile_moderation (user_id, account_status, verification_status) VALUES (%s, 'active', 'verified')",
                (target_id,),
            )

            albums = []
            for name, visibility in (
                ("Public QA album", "public"),
                ("Friends QA album", "friends"),
                ("Empty QA album", "public"),
            ):
                cur.execute(
                    "INSERT INTO profile_albums (user_id, name, visibility_level) VALUES (%s, %s, %s) RETURNING id",
                    (target_id, name, visibility),
                )
                albums.append(cur.fetchone()[0])
            media_rows = [
                ("profile_photo", "public", True, "approved", True, None),
                ("cover_photo", "public", True, "approved", True, albums[0]),
                ("photo", "public", True, "approved", False, albums[0]),
                ("photo", "public", True, "approved", False, albums[0]),
                ("photo", "nobody", True, "approved", False, albums[1]),
                ("photo", "public", True, "pending", False, albums[0]),
                ("photo", "public", False, "rejected", False, albums[0]),
            ]
            for index, (media_type, visibility, visible, moderation, primary, album_id) in enumerate(media_rows):
                cur.execute(
                    """
                    INSERT INTO profile_media
                        (user_id, album_id, media_type, media_category, file_url,
                         thumb_url, storage_path, mime_type, file_extension,
                         display_order, is_primary, is_visible, moderation_status,
                         visibility_level, alt_text)
                    VALUES (%s, %s, %s, 'public', %s, %s, %s, 'image/jpeg', 'jpg',
                            %s, %s, %s, %s, %s, %s)
                    """,
                    (target_id, album_id, media_type,
                     f"https://cdn.example.test/{TARGET_USERNAME}/{index}.jpg",
                     f"https://cdn.example.test/{TARGET_USERNAME}/{index}-thumb.jpg",
                     f"profiles/{target_id}/photos/{index}.jpg", index, primary,
                     visible, moderation, visibility, f"Fixture photo {index}"),
                )
            cur.execute(
                """
                INSERT INTO profile_follows (follower_id, following_id)
                VALUES (%s, %s)
                """,
                (viewer_id, target_id),
            )
            lo, hi = sorted((viewer_id, target_id))
            cur.execute("INSERT INTO friends (user_one, user_two) VALUES (%s, %s)", (lo, hi))
            for visibility in ("public", "public", "friends", "private"):
                cur.execute(
                    """
                    INSERT INTO posts (user_id, content, visibility, moderation_status,
                                       is_archived, is_draft, is_scheduled)
                    VALUES (%s, %s, %s, 'approved', FALSE, FALSE, FALSE)
                    """,
                    (target_id, f"Disposable QA post ({visibility})", visibility),
                )
        conn.commit()
    _FIXTURE_IDS.update(users)


@pytest.fixture(scope="session", autouse=True)
def disposable_profile_fixture():
    _ensure_disposable_fixture()
    yield


class _State:
    def __init__(self):
        self.sql = []

    @property
    def application_sql(self):
        return [sql for sql in self.sql if "pg_try_advisory_lock" not in sql and "pg_advisory_unlock" not in sql]


class _Cursor:
    def __init__(self, cursor, state):
        self._cursor = cursor
        self._state = state

    def execute(self, sql, params=None, *args, **kwargs):
        self._state.sql.append(sql)
        return self._cursor.execute(sql, params, *args, **kwargs)

    def executemany(self, sql, params_seq, *args, **kwargs):
        self._state.sql.append(sql)
        return self._cursor.executemany(sql, params_seq, *args, **kwargs)

    def __enter__(self):
        self._cursor.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._cursor.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _Connection:
    def __init__(self, conn, state):
        self._conn = conn
        self._state = state

    def cursor(self, *args, **kwargs):
        return _Cursor(self._conn.cursor(*args, **kwargs), self._state)

    def __getattr__(self, name):
        return getattr(self._conn, name)


class _Pool:
    def __init__(self, pool, state):
        self._pool = pool
        self._state = state

    @contextmanager
    def connection(self):
        with self._pool.connection() as conn:
            yield _Connection(conn, self._state)

    def __getattr__(self, name):
        return getattr(self._pool, name)


def _request(username=TARGET_USERNAME, viewer_id=None):
    if viewer_id == "fixture":
        viewer_id = _FIXTURE_IDS[VIEWER_USERNAME]
    app._close_pool()
    real_pool = app._get_pool()
    state = _State()
    original_get_pool = app._get_pool
    app._get_pool = lambda: _Pool(real_pool, state)
    app.app._schema_readiness_state = "READY"
    client = app.app.test_client()
    if viewer_id is not None:
        with client.session_transaction() as session:
            session["user_id"] = viewer_id
    started = time.perf_counter()
    response = client.get(f"/profile/@{username}")
    elapsed = time.perf_counter() - started
    app._get_pool = original_get_pool
    app._pool = real_pool
    app._close_pool()
    return response, len(state.application_sql), elapsed


def test_representative_profile_query_budgets():
    anonymous, anonymous_count, _ = _request()
    authenticated, authenticated_count, _ = _request(viewer_id="fixture")
    assert anonymous.status_code == 200
    assert authenticated.status_code == 200
    print(f"query counts anonymous={anonymous_count} authenticated={authenticated_count}")
    assert anonymous_count <= 32
    assert authenticated_count <= 60


def test_repeated_profiles_remain_bounded_and_successful():
    anonymous_results = [_request()[0:3] for _ in range(10)]
    authenticated_results = [_request(viewer_id="fixture")[0:3] for _ in range(10)]
    assert all(response.status_code == 200 for response, _, _ in anonymous_results)
    assert all(response.status_code == 200 for response, _, _ in authenticated_results)
    assert max(count for _, count, _ in anonymous_results) <= 32
    assert max(count for _, count, _ in authenticated_results) <= 60
    print(
        "anonymous median/max %.3f/%.3fs; authenticated median/max %.3f/%.3fs"
        % (
            statistics.median(t for _, _, t in anonymous_results),
            max(t for _, _, t in anonymous_results),
            statistics.median(t for _, _, t in authenticated_results),
            max(t for _, _, t in authenticated_results),
        )
    )
