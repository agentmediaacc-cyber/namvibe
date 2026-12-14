"""Focused unit coverage for the profile-media upload contracts.

These tests do not connect to PostgreSQL or Supabase. Storage and the DB
cursor are replaced with small fakes so the security decisions stay local.
"""
from pathlib import Path
from uuid import UUID
from io import BytesIO

import pytest
from flask import Flask

import services.media_service as media
import api_routes.media_routes as media_routes
import services.profile_service as profile_service


class FakeStorage:
    def __init__(self, items):
        self.items = items
        self.storage = self

    def from_(self, bucket):
        return self

    def list(self, path):
        return self.items.get(path, [])


class FakeCursor:
    def __init__(self, row):
        self.row = row
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=()):
        self.statements.append((sql, params))

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []


class FakeConnection:
    def __init__(self, row=(UUID("00000000-0000-0000-0000-000000000001"),)):
        self.cursor_obj = FakeCursor(row)

    def cursor(self):
        return self.cursor_obj


class SequenceCursor(FakeCursor):
    def __init__(self, rows):
        super().__init__(None)
        self.rows = iter(rows)

    def fetchone(self):
        return next(self.rows, None)


class SequenceConnection:
    def __init__(self, rows):
        self.cursor_obj = SequenceCursor(rows)

    def cursor(self):
        return self.cursor_obj


def test_media_type_is_derived_from_mime():
    assert media.resolve_media_type("photo", "image/jpeg") == "photo"
    assert media.resolve_media_type("photo", "video/mp4") == "video"
    assert media.resolve_media_type("photo", "audio/mpeg") == "voice"
    assert media.resolve_media_type("cover", "image/webp") == "cover_photo"
    assert media.resolve_media_type("cover", "video/mp4") == "cover_video"
    assert media.resolve_media_type("profile_photo", "video/mp4") is None


@pytest.mark.parametrize(
    ("filename", "mime"),
    [("photo.jpg", "image/jpeg"), ("clip.mp4", "video/mp4"),
     ("voice.mp3", "audio/mpeg")],
)
def test_allowed_media_types_and_extensions(filename, mime):
    assert media.validate_media_file(filename, mime, 1024) == (True, "")


@pytest.mark.parametrize(
    ("filename", "mime", "size"),
    [("photo.jpg", "image/jpeg", 10 * 1024 * 1024 + 1),
     ("clip.mp4", "video/mp4", 50 * 1024 * 1024 + 1),
     ("voice.mp3", "audio/mpeg", 15 * 1024 * 1024 + 1)],
)
def test_per_category_size_limits(filename, mime, size):
    ok, error = media.validate_media_file(filename, mime, size)
    assert not ok
    assert "mb" in error.lower()


def test_invalid_extension_and_path_are_rejected():
    assert not media.validate_media_file("photo.exe", "image/jpeg", 10)[0]
    assert not media.validate_media_file("photo.txt", "image/jpeg", 10)[0]
    assert not media.validate_media_file("../photo.jpg", "image/jpeg", 10)[0]


def test_storage_object_requires_exact_owned_path(monkeypatch):
    client = FakeStorage({"profiles/7/photos": [{
        "name": "object.jpg", "metadata": {"size": "1024", "mimetype": "image/jpeg"}
    }]})
    monkeypatch.setattr(media, "get_supabase_client", lambda: client)
    assert media.verify_storage_object(
        "profiles", "profiles/7/photos/object.jpg", 7, 1024, "image/jpeg"
    ) == (True, "")
    assert not media.verify_storage_object(
        "profiles", "profiles/8/photos/object.jpg", 7, 1024, "image/jpeg"
    )[0]
    assert not media.verify_storage_object(
        "profiles", "profiles/7/photos/missing.jpg", 7, 1024, "image/jpeg"
    )[0]
    assert not media.verify_storage_object(
        "profiles", "profiles/70/photos/object.jpg", 7, 1024, "image/jpeg"
    )[0]


def test_confirmation_fails_closed_for_unverified_object(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (False, "missing"))
    monkeypatch.setattr(media, "delete_from_storage", lambda *args: True)
    conn = FakeConnection(row=None)
    result = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co/storage/v1/object/public/profiles/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", mime_type="image/jpeg", file_size=1024,
    )
    assert result is None


def test_confirmation_rejects_invalid_visibility(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (True, ""))
    conn = FakeConnection(row=None)
    result = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co/storage/v1/object/public/profiles/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", visibility="not-a-real-mode",
        mime_type="image/jpeg", file_size=1024,
    )
    assert result is None


def test_confirmation_accepts_verified_object_and_starts_pending(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (True, ""))
    conn = FakeConnection()
    result = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co/storage/v1/object/public/profiles/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", mime_type="image/jpeg", file_size=1024,
    )
    assert result
    assert any("moderation_status" in sql and "'pending'" in sql for sql, _ in conn.cursor_obj.statements)


def test_avatar_delete_clears_legacy_pointer(monkeypatch):
    media_id = UUID("00000000-0000-0000-0000-000000000002")
    media_row = (
        media_id, 7, "profile_photo", "public", "https://project/photo.jpg", "",
        "profiles/7/profile/photo.jpg", "profiles", 1024, "image/jpeg", "jpg",
        "", "", 0, True, True, "pending", "public", None, None, None, None, None,
    )
    conn = SequenceConnection([media_row, (media_id,)])
    monkeypatch.setattr(media, "delete_from_storage", lambda *args: True)
    assert media.delete_media_with_storage(conn, 7, media_id) is True
    assert any("UPDATE users SET avatar" in sql for sql, _ in conn.cursor_obj.statements)


def test_non_avatar_delete_does_not_touch_legacy_pointer(monkeypatch):
    media_id = UUID("00000000-0000-0000-0000-000000000004")
    media_row = (
        media_id, 7, "photo", "public", "https://project/photo.jpg", "",
        "profiles/7/photo/photo.jpg", "profiles", 1024, "image/jpeg", "jpg",
        "", "", 0, False, True, "pending", "public", None, None, None, None, None,
    )
    conn = SequenceConnection([media_row, (media_id,)])
    monkeypatch.setattr(media, "delete_from_storage", lambda *args: True)
    assert media.delete_media_with_storage(conn, 7, media_id) is True
    assert not any("UPDATE users SET avatar" in sql for sql, _ in conn.cursor_obj.statements)


def test_failed_storage_delete_preserves_row_and_avatar_pointer(monkeypatch):
    media_id = UUID("00000000-0000-0000-0000-000000000005")
    media_row = (
        media_id, 7, "profile_photo", "public", "https://project/photo.jpg", "",
        "profiles/7/profile/photo.jpg", "profiles", 1024, "image/jpeg", "jpg",
        "", "", 0, True, True, "pending", "public", None, None, None, None, None,
    )
    conn = SequenceConnection([media_row])
    monkeypatch.setattr(media, "delete_from_storage", lambda *args: False)
    assert media.delete_media_with_storage(conn, 7, media_id) is False
    assert not any("DELETE FROM profile_media" in sql for sql, _ in conn.cursor_obj.statements)
    assert not any("UPDATE users SET avatar" in sql for sql, _ in conn.cursor_obj.statements)


def test_strict_url_validation_rejects_host_suffix_attack(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (True, ""))
    conn = FakeConnection()
    result = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co.attacker.example/storage/v1/object/public/profiles/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", mime_type="image/jpeg", file_size=1024,
    )
    assert result is None


def test_strict_url_validation_requires_configured_bucket_and_exact_object(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (True, ""))
    conn = FakeConnection()
    wrong_bucket = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co/storage/v1/object/public/other/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", mime_type="image/jpeg", file_size=1024,
    )
    wrong_object = media.confirm_upload(
        conn, 7,
        "https://project.supabase.co/storage/v1/object/public/profiles/profiles/7/photo/b.jpg",
        "profiles/7/photo/a.jpg", "photo", mime_type="image/jpeg", file_size=1024,
    )
    assert wrong_bucket is None
    assert wrong_object is None


def test_media_only_scope_does_not_advertise_story_upload():
    template = Path("templates/profile/media_manager.html").read_text()
    assert "story" not in template.lower()
    assert 'name="media_file"' in template
    assert 'enctype="multipart/form-data"' in template
    assert "media-status-pending" in template
    assert "media-badge-hidden" in template
    assert "'nobody':'Only me'" in template


def test_non_js_form_and_supabase_failure_keep_fallback_available():
    template = Path("templates/profile/media_manager.html").read_text()
    javascript = Path("static/js/profile-media.js").read_text()
    assert 'method="post"' in template
    assert 'action="{{ url_for(\'media_bp.upload_media_multipart\') }}"' in template
    assert 'name="media_type"' in template
    assert 'name="visibility"' in template
    assert 'type="submit"' in template
    assert "ready to upload" in javascript
    assert "form.requestSubmit()" not in javascript
    assert "form.submit()" not in javascript


def test_media_request_cap_is_path_specific_and_reels_ui_matches_backend():
    app_source = Path("app.py").read_text()
    reels_js = Path("static/js/reels.js").read_text()
    assert 'request.path == "/profile/media/upload"' in app_source
    assert 'app.config["MAX_CONTENT_LENGTH"]' in app_source
    assert "50 * 1024 * 1024" in reels_js
    assert "Max 50MB" in reels_js
    assert "500 * 1024 * 1024" not in reels_js


def test_cover_video_is_existing_schema_and_rendering_type():
    schema = Path("sql/profile_schema.sql").read_text()
    service = Path("services/profile_service.py").read_text()
    route = Path("api_routes/media_routes.py").read_text()
    template = Path("templates/profile/public.html").read_text()
    assert "'cover_video'" in schema
    assert "cover_photo" in service and "cover_video" in service
    assert "cover_videos" in route
    assert "cover_video" in template


def test_public_media_queries_require_all_safety_predicates():
    class QueryConnection:
        def __init__(self):
            self.cursor_obj = FakeCursor(None)

        def cursor(self):
            return self.cursor_obj

    conn = QueryConnection()
    media.get_media_by_type(conn, 7, "photo", include_hidden=False)
    profile_service.get_photos(conn, 7, include_hidden=False)
    # Avatar and cover reads now resolve qualified per-audience media through
    # can_view_media; their output policy is exercised behaviorally in
    # test_profile_media_authorization_unit.py and the rollback integration suite.
    public_sql = [sql.lower() for sql, _ in conn.cursor_obj.statements]
    relevant = [sql for sql in public_sql if "profile_media" in sql]
    assert relevant
    for sql in relevant:
        assert "is_visible = true" in sql
        assert "moderation_status = 'approved'" in sql
        assert "coalesce(visibility_level, 'public') = 'public'" in sql
        assert "coalesce(media_category, 'public') = 'public'" in sql


def test_visibility_maps_to_media_category(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setattr(media, "verify_storage_object", lambda *args, **kwargs: (True, ""))
    private_conn = FakeConnection()
    media.confirm_upload(
        private_conn, 7,
        "https://project.supabase.co/storage/v1/object/public/profiles/profiles/7/photo/a.jpg",
        "profiles/7/photo/a.jpg", "photo", visibility="nobody",
        mime_type="image/jpeg", file_size=1024,
    )
    insert_params = next(params for sql, params in private_conn.cursor_obj.statements
                         if sql.lstrip().startswith("INSERT"))
    assert "private" in insert_params
    assert "nobody" in insert_params


class NullDB(FakeConnection):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def valid_jpeg():
    from PIL import Image
    output = BytesIO()
    Image.new("RGB", (16, 16), "blue").save(output, format="JPEG")
    return output.getvalue()


def valid_wav():
    import wave
    output = BytesIO()
    with wave.open(output, "wb") as voice:
        voice.setnchannels(1)
        voice.setsampwidth(2)
        voice.setframerate(8000)
        voice.writeframes(b"\x00\x00" * 80)
    return output.getvalue()


@pytest.mark.parametrize(
    ("requested_type", "filename", "mime", "payload", "resolved_type"),
    [
        ("photo", "photo.jpg", "image/jpeg", valid_jpeg(), "photo"),
        ("photo", "clip.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom", "video"),
        ("voice_intro", "voice.wav", "audio/wav", valid_wav(), "voice_intro"),
    ],
)
def test_multipart_route_uploads_complete_bytes(monkeypatch, requested_type, filename,
                                                mime, payload, resolved_type):
    from services import profile_storage_service as private_storage
    app = Flask("media-upload-test")
    app.secret_key = "unit-test"
    app.register_blueprint(media_routes.media_bp)
    captured = {}
    conn = NullDB()
    monkeypatch.setattr(media_routes, "_require_auth", lambda: (42, None))
    monkeypatch.setattr(media_routes, "_rate_check", lambda *args: True)
    monkeypatch.setattr(media_routes, "_db", lambda: conn)
    monkeypatch.setattr(media, "count_user_media", lambda connection, uid, media_type: 0)

    def fake_upload(uid, path, file_data, content_type):
        captured.update(uid=uid, path=path, data=file_data, mime=content_type)

    monkeypatch.setattr(private_storage, "upload_private_object", fake_upload)
    with app.test_request_context(
        "/profile/media/upload", method="POST",
        data={"media_file": (BytesIO(payload), filename, mime),
              "media_type": requested_type, "visibility": "friends", "_csrf_token": "unit-test"},
        content_type="multipart/form-data", headers={"Accept": "application/json"},
    ):
        response = media_routes.upload_media_multipart()
    response, status = response if isinstance(response, tuple) else (response, 200)
    assert status == 200
    assert captured["data"] == payload
    assert captured["path"].startswith("profiles/42/")
    insert = next((sql, params) for sql, params in conn.cursor_obj.statements if sql.startswith("INSERT"))
    assert "'pending',FALSE,TRUE" in insert[0]
    params = insert[1]
    assert params[1] == 42
    assert params[3] == resolved_type
    assert params[5] == private_storage.PROFILE_BUCKET
    assert params[8] == len(payload)
    assert params[10] == "friends"
    assert params[2].startswith("/profile/media/file/")


def test_multipart_confirmation_exception_cleans_up_storage(monkeypatch):
    from services import profile_storage_service as private_storage
    app = Flask("media-upload-cleanup-test")
    app.secret_key = "unit-test"
    app.register_blueprint(media_routes.media_bp)
    captured = {}
    conn = NullDB()

    def fail_insert(sql, params=()):
        if sql.startswith("INSERT"):
            raise RuntimeError("db unavailable")

    conn.cursor_obj.execute = fail_insert
    monkeypatch.setattr(media_routes, "_require_auth", lambda: (42, None))
    monkeypatch.setattr(media_routes, "_rate_check", lambda *args: True)
    monkeypatch.setattr(media_routes, "_db", lambda: conn)
    monkeypatch.setattr(media, "count_user_media", lambda connection, uid, media_type: 0)
    monkeypatch.setattr(private_storage, "upload_private_object", lambda uid, path, data, mime: captured.update(stored=path))
    monkeypatch.setattr(private_storage, "delete_private_object", lambda path: captured.update(deleted=path) or True)
    with app.test_request_context(
        "/profile/media/upload", method="POST",
        data={"media_file": (BytesIO(valid_jpeg()), "photo.jpg", "image/jpeg"),
              "media_type": "photo", "visibility": "public", "_csrf_token": "unit-test"},
        content_type="multipart/form-data", headers={"Accept": "application/json"},
    ):
        response = media_routes.upload_media_multipart()
    _, status = response if isinstance(response, tuple) else (response, 200)
    assert status == 502
    assert captured["stored"] == captured["deleted"]
    assert captured["deleted"].startswith("profiles/42/")
