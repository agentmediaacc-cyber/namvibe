"""Behavior regressions for profile/media privacy; no network or database writes."""
from contextlib import contextmanager
from uuid import UUID

import pytest
from flask import Flask

import api_routes.profile_routes as routes
import services.authz_service as authz
import services.friend_service as friends
import services.media_service as media
import services.privacy_service as privacy
import services.profile_service as profiles

MEDIA_ID = UUID("10000000-0000-0000-0000-000000000007")
ALBUM_ID = UUID("20000000-0000-0000-0000-000000000007")


class RowsConnection:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.statements = []
        self.response = {}

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.statements.append((sql, params))
        self.response = next(self.responses)

    def fetchone(self):
        return self.response.get("one")

    def fetchall(self):
        return self.response.get("all", [])


@pytest.fixture
def policy(monkeypatch):
    state = {"settings": {"profile_visibility": "public", "photos_vis": "public"},
             "blocked": False, "friends": False, "member": True, "matches": False}
    monkeypatch.setattr(privacy, "_get_moderation_status", lambda *args: "active")
    monkeypatch.setattr(privacy, "_get_privacy_dict", lambda *args: state["settings"])
    monkeypatch.setattr(privacy, "_is_any_blocked", lambda conn, owner, viewer: bool(viewer) and state["blocked"])
    # These audience tests use an active profile owner and vary the viewer independently.
    monkeypatch.setattr(authz, "feature_access", lambda conn, owner: (True, None, {"state": "ACTIVE"}))
    monkeypatch.setattr(authz, "member_access", lambda conn, viewer: (bool(viewer) and state["member"], None))
    monkeypatch.setattr(friends, "are_friends", lambda *args: state["friends"])
    monkeypatch.setattr(media, "_album_view_relationship", lambda conn, owner, viewer: {
        "blocked": bool(viewer) and state["blocked"],
        "member": bool(viewer) and state["member"],
        "friends": bool(viewer) and state["friends"],
        "matches": bool(viewer) and state["matches"],
    })
    return state


@pytest.mark.parametrize("viewer,active,expected", [(None, True, False), (0, True, False), (8, False, False), (8, True, True)])
def test_members_audience_requires_an_active_member(policy, viewer, active, expected):
    policy["member"] = active
    assert privacy._evaluate_visibility(None, "members", 7, viewer) is expected


def test_following_never_unlocks_friends_audience(policy, monkeypatch):
    monkeypatch.setattr(profiles, "is_following", lambda *args: True)
    assert privacy._evaluate_visibility(None, "friends", 7, 8) is False
    policy["friends"] = True
    assert privacy._evaluate_visibility(None, "friends", 7, 8) is True


def test_unknown_audience_fails_closed(policy):
    assert privacy._evaluate_visibility(None, "unexpected-mode", 7, 8) is False


def test_field_cannot_escape_private_profile(policy):
    policy["settings"]["profile_visibility"] = "nobody"
    assert not privacy.can_view_field(None, 7, 8, "photos")
    assert privacy.can_view_field(None, 7, 7, "photos")
    assert not profiles.is_profile_visible_to(None, 7, None)


def gallery_row(**overrides):
    value = {"visibility": "public", "bucket": "profiles", "album": None,
             "album_visibility": None, "album_owner": None, "category": "public",
             "type": "photo", "mime": "image/jpeg", "review": None}
    value.update(overrides)
    return (MEDIA_ID, "https://media.invalid/photo.jpg", "", "Caption", "Photo", 1, False,
            value["visibility"], value["mime"], 100, value["type"], value["category"],
            "profiles/7/photos/photo.jpg", 1, 1, None, None, "approved", value["bucket"],
            value["album"], value["review"], value["album_visibility"], value["album_owner"])


def test_anonymous_gallery_respects_members_photo_setting(policy):
    policy["settings"]["photos_vis"] = "members"
    conn = RowsConnection([{"all": [gallery_row()]}])
    assert media.get_visible_media(conn, 7, None) == []


def test_public_media_in_private_album_is_not_in_public_gallery(policy):
    conn = RowsConnection([{"all": [gallery_row(album=ALBUM_ID, album_visibility="nobody", album_owner=7)]}])
    assert media.get_visible_media(conn, 7, None) == []


def test_approved_signup_photo_keeps_proxy_and_obeys_audience(policy):
    row = gallery_row(bucket="namvibe_private", type="profile_photo", category="private", review="approved")
    conn = RowsConnection([{"all": [row]}])
    assert media.get_visible_media(conn, 7, None)[0]["file_url"] == f"/profile/photo/{MEDIA_ID}"
    policy["settings"]["photos_vis"] = "nobody"
    conn = RowsConnection([{"all": [row]}])
    assert media.get_visible_media(conn, 7, None) == []


def test_story_video_obeys_story_audience_before_video_audience(policy):
    policy["settings"].update(stories_vis="nobody", videos_vis="public")
    conn = RowsConnection([{"all": [gallery_row(type="story", mime="video/mp4")]}])
    assert media.get_visible_media(conn, 7, None) == []


def test_owner_media_manager_uses_actual_storage_bucket(monkeypatch):
    signed = []
    monkeypatch.setattr(media, "get_signed_url", lambda bucket, path: signed.append((bucket, path)) or "signed-test-url")
    row = (MEDIA_ID, "", "", "", 1, False, True, "approved", "nobody", "image/jpeg", 100,
           "profiles/7/photos/photo.jpg", "photo", "private", None, None, "custom-private")
    conn = RowsConnection([{"all": [row]}])
    assert media.get_media_by_type(conn, 7, "photo", include_hidden=True)[0]["file_url"] == "signed-test-url"
    assert signed == [("custom-private", "profiles/7/photos/photo.jpg")]


def test_private_storage_uses_authorized_delivery_url():
    item = {"id": MEDIA_ID, "storage_bucket": "namvibe_profile_media", "file_url": "should-not-be-rendered", "thumb_url": "unsafe"}
    result = media.apply_media_urls(item)
    assert result["file_url"] == f"/profile/media/file/{MEDIA_ID}"
    assert result["thumb_url"] == ""


def test_album_global_photo_privacy_filters_items_and_counts(policy):
    policy["settings"]["photos_vis"] = "nobody"
    album = (ALBUM_ID, 7, "Demo album", "", None, "public", 1, None, "demo-owner")
    photo = (MEDIA_ID, "https://media.invalid/photo.jpg", "", "", "", 1, False,
             "public", "image/jpeg", 100, "profiles/7/photos/photo.jpg", "profiles", "photo", "public",
             1, 1, None, "approved", None)
    conn = RowsConnection([{"one": album}, {"all": [photo]}])
    result = media.get_album_for_viewer(conn, ALBUM_ID, None)
    assert result["media"] == []
    assert result["media_count"] == 0
    album_list_row = (ALBUM_ID, "Demo album", "", None, "public", 1, None)
    count_row = (ALBUM_ID, "photo", "image/jpeg", "public", "public", "profiles", None, "approved")
    conn = RowsConnection([{"all": [album_list_row]}, {"all": [count_row]}])
    assert media.get_albums_for_viewer(conn, 7, None)[0]["media_count"] == 0


def test_album_direct_link_cannot_escape_private_profile(policy):
    policy["settings"]["profile_visibility"] = "nobody"
    album = (ALBUM_ID, 7, "Demo album", "", None, "public", 1, None, "demo-owner")
    conn = RowsConnection([{"one": album}])
    assert media.get_album_for_viewer(conn, ALBUM_ID, None) is None


def test_legacy_avatar_cannot_escape_global_photo_privacy(policy):
    policy["settings"]["photos_vis"] = "nobody"
    conn = RowsConnection([{"one": None}])
    assert media.get_profile_avatar_url(conn, 7, None) == ""


def test_public_profile_rejects_anonymous_private_profile_before_loading_data(policy, monkeypatch):
    policy["settings"]["profile_visibility"] = "members"
    monkeypatch.setattr(profiles, "get_full_profile", lambda *args: pytest.fail("Private profile data must not be loaded"))
    assert profiles.get_public_profile(None, 7, None) is None


@pytest.mark.parametrize("change,viewer,expected", [
    ({}, None, 200), ({"visibility": "nobody"}, None, 404),
    ({"visibility": "members"}, None, 404), ({"visibility": "members"}, 8, 200),
    ({"visibility": "friends"}, 8, 404), ({"visibility": "friends", "friends": True}, 8, 200),
    ({"visibility": "matches"}, 8, 404), ({"visibility": "matches", "matches": True}, 8, 200),
    ({"is_visible": False}, 8, 404), ({"moderation": "pending"}, 8, 404),
    ({"review": "pending"}, 8, 404), ({"blocked": True}, 8, 404),
    ({"profile_visibility": "nobody"}, 8, 404), ({"photos_vis": "members"}, None, 404),
    ({"account_status": "deactivated"}, 8, 404),
    ({"visibility": "nobody", "review": "pending", "moderation": "pending", "is_visible": False}, 7, 200),
])
def test_signup_photo_bytes_enforce_current_policy(policy, monkeypatch, tmp_path, change, viewer, expected):
    values = {"visibility": "public", "review": "approved", "moderation": "approved", "is_visible": True, "account_status": "verified"}
    values.update(change)
    policy.update({key: change[key] for key in ("friends", "matches", "blocked") if key in change})
    policy["settings"].update({key: change[key] for key in ("profile_visibility", "photos_vis") if key in change})
    photo_path = tmp_path / "profiles" / "7" / "signup.jpg"
    photo_path.parent.mkdir(parents=True)
    photo_path.write_bytes(b"disposable-photo-fixture")
    monkeypatch.setenv("NAMVIBE_PRIVATE_STORAGE_ROOT", str(tmp_path))
    row = (7, "profiles/7/signup.jpg", "image/jpeg", values["review"], values["account_status"],
           "namvibe_private", values["visibility"], "private", values["is_visible"], values["moderation"], None)
    conn = RowsConnection([{"one": row}])
    @contextmanager
    def db():
        yield conn
    monkeypatch.setattr(routes, "_db", db)
    monkeypatch.setattr(routes, "_uid", lambda: viewer)
    app = Flask(__name__)
    app.secret_key = "disposable-unit-secret"
    app.register_blueprint(routes.profile_bp)
    with app.test_client() as client:
        response = client.get(f"/profile/photo/{MEDIA_ID}")
        assert response.status_code == expected
        if expected == 200:
            assert response.data == b"disposable-photo-fixture"
            assert response.headers["Cache-Control"] == "private, no-store"
        else:
            assert b"disposable-photo-fixture" not in response.data
        response.close()


def test_anonymous_public_route_applies_profile_gate(policy, monkeypatch):
    policy["settings"]["profile_visibility"] = "members"
    conn = RowsConnection([{"one": (7,)}])
    @contextmanager
    def db():
        yield conn
    monkeypatch.setattr(routes, "_db", db)
    monkeypatch.setattr(routes, "is_account_active", lambda *args: True)
    app = Flask(__name__)
    app.secret_key = "disposable-unit-secret"
    app.register_blueprint(routes.profile_bp)
    with app.test_client() as client:
        assert client.get("/profile/@demo-owner").status_code == 404


def test_preloaded_album_fields_still_require_current_profile_gate(policy):
    policy["settings"]["profile_visibility"] = "nobody"
    album_row = (ALBUM_ID, "Demo album", "", None, "public", 1, None)
    conn = RowsConnection([{"all": [album_row]}])
    supplied = {field: True for field in ("profile", "photos", "videos", "stories", "voice_intro")}
    assert media.get_albums_for_viewer(conn, 7, None, _field_access=supplied, _authorized_media=[]) == []


def test_preloaded_album_rows_still_require_album_audience(policy):
    album_row = (ALBUM_ID, "Demo album", "", None, "nobody", 1, None)
    conn = RowsConnection([{"all": [album_row]}])
    supplied = {field: True for field in ("profile", "photos", "videos", "stories", "voice_intro")}
    assert media.get_albums_for_viewer(conn, 7, None, _field_access=supplied, _authorized_media=[]) == []


def test_preloaded_album_counts_recheck_owner_visibility_and_moderation(policy):
    album_row = (ALBUM_ID, "Demo album", "", None, "public", 1, None)
    conn = RowsConnection([{"all": [album_row]}])
    supplied = {field: True for field in ("profile", "photos", "videos", "stories", "voice_intro")}
    valid = {"user_id": 7, "media_type": "photo", "mime_type": "image/jpeg", "visibility_level": "public",
             "media_category": "public", "is_visible": True, "moderation_status": "approved",
             "album_id": ALBUM_ID, "album_visibility": "public", "album_owner_id": 7}
    items = [valid, {**valid, "user_id": 9}, {**valid, "is_visible": False},
             {**valid, "moderation_status": "pending"}, {**valid, "visibility_level": "nobody"}]
    result = media.get_albums_for_viewer(conn, 7, None, _field_access=supplied, _authorized_media=items)
    assert result[0]["media_count"] == 1
    assert len(conn.statements) == 1
