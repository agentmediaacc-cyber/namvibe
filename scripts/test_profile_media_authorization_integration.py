"""Rollback-only profile/media privacy checks against an explicitly local test DB."""
import os
import uuid

import psycopg
import pytest

from test_db_guard import validate_explicit_test_dsn
from services import media_service as media
from services import privacy_service as privacy
from services import profile_service as profiles


@pytest.fixture
def isolated_accounts():
    dsn = os.environ.get("NAMVIBE_TEST_DATABASE_URL", "")
    if not dsn:
        pytest.skip("Requires an explicitly configured disposable local database")
    validate_explicit_test_dsn(dsn)
    with psycopg.connect(dsn) as conn:
        with conn.transaction(force_rollback=True):
            suffix = uuid.uuid4().hex[:10]
            ids = []
            for role in ("owner", "viewer"):
                row = conn.execute(
                    "INSERT INTO users(username,email,password_hash,account_status) "
                    "VALUES(%s,%s,'test-only','verified') RETURNING id",
                    (f"privacy_{role}_{suffix}", f"privacy_{role}_{suffix}@example.invalid"),
                ).fetchone()
                ids.append(row[0])
            owner, viewer = ids
            item = conn.execute(
                "INSERT INTO profile_media(user_id,file_url,media_type,media_category,storage_bucket,"
                "storage_path,mime_type,is_visible,is_primary,moderation_status,visibility_level) "
                "VALUES(%s,'','photo','public','namvibe_profile_media',%s,'image/jpeg',true,false,'approved','public') RETURNING id",
                (owner, f"profiles/{owner}/photos/disposable.jpg"),
            ).fetchone()[0]
            yield conn, owner, viewer, item


def test_gallery_obeys_global_media_profile_and_block_policies(isolated_accounts):
    conn, owner, viewer, item = isolated_accounts
    assert [value["id"] for value in media.get_visible_media(conn, owner, None)] == [item]
    profiles.update_privacy_v2(conn, owner, {"photos_vis": "members"})
    assert media.get_visible_media(conn, owner, None) == []
    assert [value["id"] for value in media.get_visible_media(conn, owner, viewer)] == [item]
    profiles.update_privacy_v2(conn, owner, {"profile_visibility": "nobody"})
    assert profiles.get_public_profile(conn, owner, None) is None
    assert profiles.get_public_profile(conn, owner, viewer) is None
    assert len(media.get_visible_media(conn, owner, owner)) == 1
    profiles.update_privacy_v2(conn, owner, {"profile_visibility": "public", "photos_vis": "public"})
    conn.execute("INSERT INTO profile_blocked(blocker_id,blocked_id) VALUES(%s,%s)", (owner, viewer))
    assert media.get_visible_media(conn, owner, viewer) == []
    assert not privacy.can_view_profile(conn, owner, viewer)


def test_friend_and_match_audiences_require_real_relationship(isolated_accounts):
    conn, owner, viewer, item = isolated_accounts
    profiles.update_privacy_v2(conn, owner, {"photos_vis": "friends"})
    conn.execute("INSERT INTO profile_follows(follower_id,following_id) VALUES(%s,%s)", (viewer, owner))
    assert media.get_visible_media(conn, owner, viewer) == []
    left, right = sorted((owner, viewer))
    conn.execute("INSERT INTO friends(user_one,user_two) VALUES(%s,%s)", (left, right))
    assert len(media.get_visible_media(conn, owner, viewer)) == 1
    conn.execute("UPDATE profile_media SET visibility_level='matches',media_category='private' WHERE id=%s", (item,))
    assert media.get_visible_media(conn, owner, viewer) == []
    conn.execute("INSERT INTO matches(user_id_1,user_id_2,compatibility,status,matched_via) VALUES(%s,%s,90,'matched','manual')", (left, right))
    assert len(media.get_visible_media(conn, owner, viewer)) == 1


def test_album_and_flat_gallery_use_same_privacy(isolated_accounts):
    conn, owner, viewer, item = isolated_accounts
    album = conn.execute("INSERT INTO profile_albums(user_id,name,visibility_level) VALUES(%s,'Disposable audit album','nobody') RETURNING id", (owner,)).fetchone()[0]
    conn.execute("UPDATE profile_media SET album_id=%s WHERE id=%s", (album, item))
    assert media.get_visible_media(conn, owner, viewer) == []
    assert media.get_album_for_viewer(conn, album, viewer) is None
    assert media.get_albums_for_viewer(conn, owner, viewer) == []
    assert len(media.get_album_for_viewer(conn, album, owner)["media"]) == 1
    conn.execute("UPDATE profile_albums SET visibility_level='public' WHERE id=%s", (album,))
    profiles.update_privacy_v2(conn, owner, {"photos_vis": "nobody"})
    assert media.get_album_for_viewer(conn, album, viewer)["media"] == []
    assert media.get_albums_for_viewer(conn, owner, viewer)[0]["media_count"] == 0


def test_owner_manager_public_profile_and_restricted_accounts(isolated_accounts):
    conn, owner, viewer, item = isolated_accounts
    expected = f"/profile/media/file/{item}"
    assert media.get_media_by_type(conn, owner, "photo", include_hidden=True)[0]["file_url"] == expected
    profile = profiles.get_public_profile(conn, owner, viewer)
    assert profile["photos"][0]["file_url"] == expected
    for status in ("pending_admin_review", "suspended"):
        conn.execute("UPDATE users SET account_status=%s WHERE id=%s", (status, owner))
        assert media.get_visible_media(conn, owner, viewer) == []
        assert profiles.get_public_profile(conn, owner, viewer) is None


@pytest.mark.parametrize("hide_mode", ["legacy_toggle", "distance_audience"])
def test_real_location_is_hidden_for_viewers_but_available_to_owner(isolated_accounts, monkeypatch, hide_mode):
    from contextlib import contextmanager
    from flask import session
    import app as app_module
    import api_routes.profile_routes as routes
    from services.location_service import upsert_location

    conn, owner, viewer, _item = isolated_accounts
    upsert_location(conn, owner, -22.57, 17.08, city="AUDIT_PRIVATE_CITY", country="Namibia", country_code="NA", visibility="city")
    upsert_location(conn, viewer, -22.68, 17.19, city="AUDIT_VIEWER_CITY", country="Namibia", country_code="NA", visibility="city")
    profiles.update_privacy(conn, owner, {"show_location": True})
    profiles.update_privacy_v2(conn, owner, {"distance_vis": "public"})
    username = conn.execute("SELECT username FROM users WHERE id=%s", (owner,)).fetchone()[0]

    @contextmanager
    def db():
        yield conn

    monkeypatch.setattr(routes, "_db", db)
    monkeypatch.setattr(app_module, "_db", db)

    def rendered(as_user):
        with app_module.app.test_request_context(f"/profile/@{username}"):
            session["user_id"] = as_user
            return routes.profile_public(username)

    assert "km away" in rendered(viewer)
    if hide_mode == "legacy_toggle":
        profiles.update_privacy(conn, owner, {"show_location": False})
    else:
        profiles.update_privacy_v2(conn, owner, {"distance_vis": "nobody"})
    private_page = rendered(viewer)
    assert "km away" not in private_page
    assert "AUDIT_PRIVATE_CITY" not in private_page
    assert "AUDIT_PRIVATE_CITY" in rendered(owner)


@pytest.mark.parametrize("audience", ["public", "members", "friends", "matches", "nobody"])
def test_admin_photo_approval_preserves_selected_audience(isolated_accounts, monkeypatch, audience):
    from contextlib import contextmanager
    from flask import Flask, session
    import api_routes.admin_review_routes as reviews

    conn, owner, reviewer, item = isolated_accounts
    # Use the existing disposable owner if this local test database is seeded.
    existing = conn.execute("SELECT user_id FROM staff_accounts WHERE is_platform_owner").fetchone()
    if existing:
        reviewer = existing[0]
    else:
        conn.execute("INSERT INTO staff_accounts(user_id,role_code,status,is_platform_owner) VALUES(%s,'super_admin','active',true)", (reviewer,))
    conn.execute("UPDATE profile_media SET media_type='profile_photo',review_status='pending',moderation_status='pending',visibility_level=%s WHERE id=%s", (audience, item))

    class RollbackOnlyConnection:
        def __getattr__(self, name):
            return getattr(conn, name)

        def commit(self):
            # The endpoint's commit remains inside this test's outer rollback.
            pass

    @contextmanager
    def db():
        yield RollbackOnlyConnection()

    monkeypatch.setattr(reviews, "_db", db)
    app = Flask(__name__)
    app.secret_key = "disposable-review-test"
    with app.test_request_context(f"/admin/review/photos/{item}/approve", method="POST", data={"reason": "Disposable approval test"}):
        session["user_id"] = reviewer
        response = reviews.photo_review_action(item, "approve")
        assert response.status_code == 200
    result = conn.execute("SELECT review_status,moderation_status,visibility_level FROM profile_media WHERE id=%s", (item,)).fetchone()
    assert result == ("approved", "approved", audience)


def test_photo_approval_still_requires_durable_staff_capability(isolated_accounts, monkeypatch):
    from contextlib import contextmanager
    from flask import Flask, session
    import api_routes.admin_review_routes as reviews

    conn, owner, viewer, item = isolated_accounts
    conn.execute("UPDATE profile_media SET media_type='profile_photo',review_status='pending',moderation_status='pending',visibility_level='nobody' WHERE id=%s", (item,))

    @contextmanager
    def db():
        yield conn

    monkeypatch.setattr(reviews, "_db", db)
    app = Flask(__name__)
    app.secret_key = "disposable-review-test"
    with app.test_request_context(f"/admin/review/photos/{item}/approve", method="POST"):
        session["user_id"] = viewer
        session["role"] = "admin"  # A session claim is not a durable staff assignment.
        response, status = reviews.photo_review_action(item, "approve")
        assert status == 403
    assert conn.execute("SELECT review_status,visibility_level FROM profile_media WHERE id=%s", (item,)).fetchone() == ("pending", "nobody")


def test_shared_home_story_audiences(isolated_accounts):
    from services.story_service import create_text_story, list_story_rail
    conn, owner, viewer, _ = isolated_accounts
    conn.execute("UPDATE users SET profile_completion=49 WHERE id=%s", (owner,))
    def visible(uid, sid):
        return bool(list_story_rail(conn, uid, story_id=sid))
    public = create_text_story(conn, owner, "Public", "public")["story_id"]
    private = create_text_story(conn, owner, "Private", "private")["story_id"]
    assert visible(None, public) and visible(viewer, public)
    assert not visible(None, private) and not visible(viewer, private)
    assert visible(owner, private)
    profiles.update_privacy_v2(conn, owner, {"stories_vis": "members"})
    assert not visible(None, public) and visible(viewer, public)
    conn.execute("INSERT INTO profile_blocked(blocker_id,blocked_id) VALUES(%s,%s)", (owner, viewer))
    assert not visible(viewer, public)
    conn.execute("UPDATE stories SET expires_at=now()-interval '1 minute' WHERE id=%s", (public,))
    assert not visible(owner, public)
