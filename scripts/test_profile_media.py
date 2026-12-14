"""
NamVibe Profile Media Tests — Phase 8
Tests media service validation, routes, template rendering, upload flow, and storage integration.
"""
import os, sys, json, pytest
from conftest import _get_profile_cookies, _ensure_test_user

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")


class TestMediaServiceValidation:
    """Test file validation logic in media_service.py."""

    def test_validate_valid_image(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("photo.jpg", "image/jpeg", 5 * 1024 * 1024)
        assert ok is True
        assert err == ""

    def test_validate_valid_png(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("image.png", "image/png", 3 * 1024 * 1024)
        assert ok is True

    def test_validate_valid_webp(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("photo.webp", "image/webp", 2 * 1024 * 1024)
        assert ok is True

    def test_validate_valid_mp4(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("video.mp4", "video/mp4", 40 * 1024 * 1024)
        assert ok is True

    def test_validate_valid_mp3(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("voice.mp3", "audio/mpeg", 10 * 1024 * 1024)
        assert ok is True

    def test_validate_blocked_exe(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("virus.exe", "application/octet-stream", 1000)
        assert ok is False
        assert "not allowed" in err.lower()

    def test_validate_blocked_svg(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("image.svg", "image/svg+xml", 1000)
        assert ok is False

    def test_validate_blocked_php(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("shell.php", "application/x-php", 1000)
        assert ok is False

    def test_validate_oversized_image(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("huge.jpg", "image/jpeg", 15 * 1024 * 1024)
        assert ok is False
        assert "mb" in err.lower()

    def test_validate_oversized_video(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("huge.mp4", "video/mp4", 60 * 1024 * 1024)
        assert ok is False
        assert "mb" in err.lower()

    def test_validate_missing_filename(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("", "image/jpeg", 1000)
        assert ok is False

    def test_validate_missing_content_type(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("photo.jpg", "", 1000)
        assert ok is False

    def test_validate_unsupported_type(self):
        from services.media_service import validate_media_file
        ok, err = validate_media_file("data.bin", "application/octet-stream", 1000)
        assert ok is False
        assert "not supported" in err.lower()


class TestStoragePathGeneration:
    """Test storage path generation."""

    def test_path_has_user_id(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(42, "profile_photo", "avatar.jpg")
        assert "profiles/42/" in path

    def test_path_has_category(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(42, "cover_photo", "cover.jpg")
        assert "/cover/" in path

    def test_path_has_extension(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(42, "photo", "image.png")
        assert path.endswith(".png")

    def test_path_unique(self):
        from services.media_service import generate_storage_path
        p1 = generate_storage_path(42, "photo", "a.jpg")
        p2 = generate_storage_path(42, "photo", "a.jpg")
        assert p1 != p2

    def test_path_voice_category(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(10, "voice_intro", "hello.mp3")
        assert "/voice/" in path

    def test_path_video_category(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(10, "video_intro", "intro.mp4")
        assert "/videos/" in path

    def test_path_story_category(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(10, "story", "story.jpg")
        assert "/stories/" in path

    def test_path_reel_category(self):
        from services.media_service import generate_storage_path
        path = generate_storage_path(10, "reel", "reel.mp4")
        # Reels use the documented durable storage folder ``reels``. The
        # service still accepts the singular media context for compatibility.
        assert "/reels/" in path


    @pytest.mark.parametrize(("media_type", "folder"), [
        ("profile_photo", "avatar"), ("photo", "photos"),
        ("cover_photo", "cover"), ("cover_video", "cover"),
        ("voice", "voice"), ("voice_intro", "voice"),
        ("video", "videos"), ("video_intro", "videos"),
        ("story", "stories"), ("reel", "reels"),
    ])
    def test_all_upload_roles_use_documented_folders(self, media_type, folder):
        from services.media_service import generate_storage_path
        from services.profile_storage_service import owned_path
        path = generate_storage_path(42, media_type, "audit.png")
        assert path.startswith(f"profiles/42/{folder}/")
        assert owned_path(42, path)
        assert not owned_path(43, path)

    def test_unknown_media_type_has_no_fallback_storage_folder(self):
        from services.media_service import generate_storage_path
        with pytest.raises(ValueError):
            generate_storage_path(42, "unknown", "audit.png")


class TestMediaCategoryMapping:
    """Test MIME type to category mapping."""

    def test_image_to_image(self):
        from services.media_service import get_media_category_from_mime
        assert get_media_category_from_mime("image/jpeg") == "image"

    def test_video_to_video(self):
        from services.media_service import get_media_category_from_mime
        assert get_media_category_from_mime("video/mp4") == "video"

    def test_audio_to_audio(self):
        from services.media_service import get_media_category_from_mime
        assert get_media_category_from_mime("audio/mpeg") == "audio"

    def test_unknown_defaults_to_image(self):
        from services.media_service import get_media_category_from_mime
        assert get_media_category_from_mime("application/pdf") == "image"


class TestMediaRoutes:
    """Test media API routes return correct responses."""

    def test_media_page_renders(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert r.status == 200
        ctx.close(); b.close()

    def test_media_page_has_upload_zone(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert page.locator(".upload-zone").count() >= 1
        ctx.close(); b.close()

    def test_media_page_has_tabs(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/media", wait_until="networkidle")
        tabs = page.locator(".mm-tab")
        assert tabs.count() >= 4
        ctx.close(); b.close()

    def test_media_page_has_stats(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert page.locator(".mm-stat").count() >= 4
        ctx.close(); b.close()

    def test_media_page_uses_authenticated_server_upload_forms(self, pw):
        cookies = _get_profile_cookies()
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width":1440,"height":1000})
        context.add_cookies([{"name":k,"value":v,"domain":"127.0.0.1","path":"/"} for k,v in cookies.items()])
        page = context.new_page()
        response = page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert response.status == 200
        forms = page.locator("form.media-upload-form")
        assert forms.count() == 5
        for form in forms.all():
            assert form.get_attribute("method").lower() == "post"
            assert form.get_attribute("action") == "/profile/media/upload"
            assert form.get_attribute("enctype") == "multipart/form-data"
            assert form.locator("input[name='_csrf_token']").count() == 1
            assert form.locator("select[name='visibility']").count() == 1
        provider_config_present = any(marker in page.content() for marker in
            ("__SUPABASE_URL__", "__SUPABASE_ANON_KEY__", "__SUPABASE_BUCKET__"))
        assert provider_config_present is False
        context.close()
        browser.close()

    def test_media_page_needs_no_browser_storage_sdk(self, pw):
        cookies = _get_profile_cookies()
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width":1440,"height":1000})
        context.add_cookies([{"name":k,"value":v,"domain":"127.0.0.1","path":"/"} for k,v in cookies.items()])
        page = context.new_page()
        response = page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert response.status == 200
        sources = page.locator("script[src]").evaluate_all("(scripts)=>scripts.map(script=>script.src)")
        assert any("/static/js/profile-media.js" in source for source in sources)
        browser_sdk_present = any("supabase" in source.lower() for source in sources)
        assert browser_sdk_present is False
        javascript = page.request.get(BASE + "/static/js/profile-media.js")
        assert javascript.status == 200
        direct_storage_upload_present = "uploadFileToSupabase" in javascript.text()
        assert direct_storage_upload_present is False
        context.close()
        browser.close()

    def test_media_page_no_overflow(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/media", wait_until="networkidle")
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf
        ctx.close(); b.close()

    def test_media_page_no_js_errors(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert not errors, f"JS errors: {errors}"
        ctx.close(); b.close()

    def test_media_api_requires_auth(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/media/api/stats", wait_until="networkidle")
        assert r.status in (302, 401)
        ctx.close(); b.close()

    def test_media_upload_confirm_requires_json(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        resp = page.request.post(BASE + "/profile/media/api/upload-confirm",
            data="invalid",
            headers={"Content-Type": "application/json", "Accept": "application/json"})
        assert resp.status in (400, 403)
        ctx.close(); b.close()

    def test_media_upload_config_validates_file(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        resp = page.request.post(BASE + "/profile/media/api/upload-config",
            data=json.dumps({"filename": "virus.exe", "content_type": "application/octet-stream", "file_size": 1000}),
            headers={"Content-Type": "application/json", "Accept": "application/json"})
        assert resp.status in (400, 403)
        ctx.close(); b.close()

    def test_media_page_responsive(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 844})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert r.status == 200
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf
        ctx.close(); b.close()


class TestProfileMediaRendering:
    """Test that profile templates correctly render media."""

    def test_public_page_uses_file_url(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@testuser", wait_until="networkidle")
        html = page.content()
        assert "photo.url" not in html or "photo.file_url" in html
        ctx.close(); b.close()

    def test_public_page_uses_media_type(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@testuser", wait_until="networkidle")
        html = page.content()
        assert "photo.type" not in html or "photo.media_type" in html
        ctx.close(); b.close()

    def test_view_page_uses_file_url(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        assert "photo_url" not in html
        ctx.close(); b.close()


class TestUploadPersistence:
    """Retired client confirmations must never insert media metadata.

    Successful validated multipart persistence and schema categories are tested
    against real PostgreSQL in test_profile_private_upload.py.
    """

    def _retired_confirm(self, visibility):
        import secrets
        from app import app, _query_one
        uid = _ensure_test_user()
        before = _query_one("SELECT COUNT(*) FROM profile_media WHERE user_id=%s", (uid,))[0]
        client = app.test_client()
        token = secrets.token_hex(24)
        with client.session_transaction() as session:
            session["user_id"] = uid
            session["username"] = "testuser"
            session["_csrf_token"] = token
        response = client.post("/profile/media/api/upload-confirm",
            json={"file_url":"https://untrusted.invalid/object.jpg",
                  "storage_path":f"profiles/{uid}/photo/claimed.jpg",
                  "media_type":"photo","visibility":visibility,
                  "mime_type":"image/jpeg","file_size":2048},
            headers={"Accept":"application/json","X-CSRF-Token":token})
        after = _query_one("SELECT COUNT(*) FROM profile_media WHERE user_id=%s", (uid,))[0]
        assert response.status_code == 410
        assert response.json["upload_url"] == "/profile/media/upload"
        assert "id" not in response.json
        assert after == before

    def test_retired_public_confirmation_cannot_insert(self):
        self._retired_confirm("public")

    def test_retired_members_confirmation_cannot_insert(self):
        self._retired_confirm("members")


class TestProfileHeroMediaReflection:
    """Regression: profile hero must reflect the uploaded primary profile photo and cover
    (looked up from profile_media, not only the users.avatar column)."""

    MARKER = "https://placeholder.supabase.co/storage/v1/object/public/profiles/"

    def _insert_rows(self):
        from app import app, _db
        uid = _ensure_test_user()
        avatar_url = f"{self.MARKER}{uid}/hero-avatar.jpg"
        cover_url = f"{self.MARKER}{uid}/hero-cover.jpg"
        with app.app_context():
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO profile_media (user_id, file_url, media_type, media_category, "
                        "caption, storage_path, storage_bucket, mime_type, file_size_bytes, "
                        "file_extension, display_order, is_primary, is_visible, visibility_level, "
                        "moderation_status) VALUES (%s,%s,'profile_photo','public','','','profiles',"
                        "'image/jpeg',0,'jpg',0,TRUE,TRUE,'public','approved') RETURNING id",
                        (uid, avatar_url))
                    avatar_id = cur.fetchone()[0]
                    cur.execute(
                        "INSERT INTO profile_media (user_id, file_url, media_type, media_category, "
                        "caption, storage_path, storage_bucket, mime_type, file_size_bytes, "
                        "file_extension, display_order, is_primary, is_visible, visibility_level, "
                        "moderation_status) VALUES (%s,%s,'cover_photo','public','','','profiles',"
                        "'image/jpeg',0,'jpg',0,TRUE,TRUE,'public','approved') RETURNING id",
                        (uid, cover_url))
                    cover_id = cur.fetchone()[0]
        return uid, avatar_id, cover_id, avatar_url, cover_url

    def test_owner_hero_shows_primary_photo_and_cover(self, pw):
        from app import app, _execute
        uid, avatar_id, cover_id, avatar_url, cover_url = self._insert_rows()
        try:
            cookies = _get_profile_cookies()
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1440, "height": 1000})
            ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
            page = ctx.new_page()
            page.goto(BASE + "/profile", wait_until="networkidle")
            html = page.content()
            assert avatar_url in html
            assert cover_url in html
            ctx.close(); b.close()
        finally:
            with app.app_context():
                _execute("DELETE FROM profile_media WHERE id IN (%s,%s)", (avatar_id, cover_id))

    def test_public_hero_shows_primary_photo_and_cover(self, pw):
        from app import app, _execute
        uid, avatar_id, cover_id, avatar_url, cover_url = self._insert_rows()
        try:
            cookies = _get_profile_cookies()
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1440, "height": 1000})
            ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
            page = ctx.new_page()
            page.goto(BASE + "/profile/@testuser", wait_until="networkidle")
            html = page.content()
            assert avatar_url in html
            assert cover_url in html
            ctx.close(); b.close()
        finally:
            with app.app_context():
                _execute("DELETE FROM profile_media WHERE id IN (%s,%s)", (avatar_id, cover_id))


class TestProfileMediaSecurityHardening:
    """Phase 8 -- media security hardening regression suite.
    Verifies moderation-aware read gating, private-media signed-URL handling,
    ownership enforcement and secret hygiene on profile media."""

    MARKER = "https://placeholder.supabase.co/storage/v1/object/public/profiles/"

    def _insert(self, uid, media_type, moderation, visibility="public",
                category="public", storage_path="", url=None, primary=True):
        """Insert a single synthetic media row and return its id."""
        from app import app, _db
        url = url or f"{self.MARKER}{uid}/{moderation}-{media_type}.jpg"
        with app.app_context():
            with _db() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO profile_media (user_id, file_url, media_type, "
                        "media_category, caption, storage_path, storage_bucket, "
                        "mime_type, file_size_bytes, file_extension, display_order, "
                        "is_primary, is_visible, visibility_level, moderation_status) "
                        "VALUES (%s, %s, %s, %s, '', %s, %s, 'image/jpeg', 0, 'jpg', "
                        "0, %s, TRUE, %s, %s) RETURNING id",
                        (uid, url, media_type, category, storage_path, "profiles",
                         primary, visibility, moderation))
                    return cur.fetchone()[0]

    def _guest_page(self, pw, path="/profile/@testuser"):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + path, wait_until="networkidle")
        html = page.content()
        ctx.close(); b.close()
        return html

    def _owner_page(self, pw, path="/profile"):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + path, wait_until="networkidle")
        html = page.content()
        ctx.close(); b.close()
        return html

    def _cleanup(self, media_ids):
        from app import app, _execute
        ids = [i for i in media_ids if i]
        if not ids:
            return
        with app.app_context():
            _execute(f"DELETE FROM profile_media WHERE id IN ({','.join(['%s']*len(ids))})", tuple(ids))

    # ------------------------------------------------------------------
    # 1. Moderation gating: pending media is not exposed publicly
    # ------------------------------------------------------------------
    def test_pending_not_public_via_url(self, pw):
        from app import app, _db
        from conftest import _ensure_test_user
        from services.profile_service import get_photos
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/pending-photo-public.jpg"
        mid = self._insert(uid, "photo", "pending", url=url)
        try:
            html = self._guest_page(pw)
            assert url not in html, "pending media leaked to public page"
            with app.app_context():
                with _db() as conn:
                    photos = get_photos(conn, uid)
                    assert all(p["id"] != mid for p in photos), "get_photos public leaked pending"
                    owner = get_photos(conn, uid, include_hidden=True)
                    assert any(p["id"] == mid for p in owner), "owner must see pending"
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 2. Moderation gating: pending media is visible to the owner
    # ------------------------------------------------------------------
    def test_pending_visible_to_owner(self, pw):
        from conftest import _ensure_test_user
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/pending-owner-photo.jpg"
        mid = self._insert(uid, "photo", "pending", url=url)
        try:
            html = self._owner_page(pw)
            assert url in html, "owner must preview own pending media"
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 3. Moderation gating: approved media is public
    # ------------------------------------------------------------------
    def test_approved_public_visible(self, pw):
        from conftest import _ensure_test_user
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/approved-photo.jpg"
        mid = self._insert(uid, "photo", "approved", url=url)
        try:
            html = self._guest_page(pw)
            assert url in html, "approved media must be public"
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 4. Moderation gating: rejected media is not public
    # ------------------------------------------------------------------
    def test_rejected_not_public(self, pw):
        from conftest import _ensure_test_user
        from services.profile_service import get_photos
        from app import app, _db
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/rejected-photo.jpg"
        mid = self._insert(uid, "photo", "rejected", url=url)
        try:
            html = self._guest_page(pw)
            assert url not in html, "rejected media leaked to public page"
            with app.app_context():
                with _db() as conn:
                    photos = get_photos(conn, uid)
                    assert all(p["id"] != mid for p in photos)
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 5. Moderation gating: flagged media is not public
    # ------------------------------------------------------------------
    def test_flagged_not_public(self, pw):
        from conftest import _ensure_test_user
        from services.profile_service import get_photos
        from app import app, _db
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/flagged-photo.jpg"
        mid = self._insert(uid, "photo", "flagged", url=url)
        try:
            html = self._guest_page(pw)
            assert url not in html, "flagged media leaked to public page"
            with app.app_context():
                with _db() as conn:
                    photos = get_photos(conn, uid)
                    assert all(p["id"] != mid for p in photos)
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 6. Private media: no permanent public URL is ever served
    # ------------------------------------------------------------------
    def test_private_media_uses_signed_url_no_permanent_url(self, pw, monkeypatch):
        import services.media_service as media_service
        from app import app, _db
        uid = _ensure_test_user()
        member = _ensure_test_user("otheruser")
        storage_path = f"profiles/{uid}/photos/private-photo.jpg"
        permanent = f"{self.MARKER}{uid}/private-photo.jpg"
        media_id = self._insert(uid,"photo","approved",visibility="members",
                                category="private",storage_path=storage_path,url=permanent)
        monkeypatch.setattr(media_service,"get_signed_url",
                            lambda bucket,path:f"https://sign.example/{path}?token=disposable-test")
        try:
            guest_html = self._guest_page(pw)
            owner_html = self._owner_page(pw)
            guest_leaked = permanent in guest_html
            owner_leaked = permanent in owner_html
            assert guest_leaked is False
            assert owner_leaked is False
            with app.app_context():
                with _db() as connection:
                    for anonymous in (None,0):
                        denied = media_service.get_visible_media(connection,uid,viewer_id=anonymous,media_type="photo")
                        assert all(item["id"] != media_id for item in denied)
                    allowed = media_service.get_visible_media(connection,uid,viewer_id=member,media_type="photo")
                    item = next((item for item in allowed if item["id"] == media_id),None)
                    assert item is not None, "An authorized member should see approved members-only media."
                    signed_delivery = item["file_url"].startswith("https://sign.example/")
                    permanent_delivery = item["file_url"] == permanent
                    assert signed_delivery is True
                    assert permanent_delivery is False
        finally:
            self._cleanup([media_id])

    def _resolve(self, media):
        from services.media_service import resolve_media_url
        return resolve_media_url("profiles", media["storage_path"], media["file_url"],
                                 media["visibility_level"], media["media_category"])

    def test_private_media_never_falls_back_to_permanent_url(self):
        from conftest import _ensure_test_user
        uid = _ensure_test_user()
        permanent = f"{self.MARKER}{uid}/private.jpg"
        storage_path = f"profiles/{uid}/private.jpg"
        # Without storage_path (legacy rows) signing is impossible: fail closed to "".
        no_storage = {"storage_path": "", "file_url": permanent,
                      "visibility_level": "members", "media_category": "private"}
        assert self._resolve(no_storage) == ""
        # With storage_path, a signed URL is returned instead of the permanent one.
        with_storage = {"storage_path": storage_path, "file_url": permanent,
                        "visibility_level": "members", "media_category": "private"}
        resolved = self._resolve(with_storage)
        assert resolved != permanent
        assert resolved.endswith(storage_path) or resolved == ""
        # Public media keeps its public URL.
        public = {"storage_path": storage_path, "file_url": permanent,
                  "visibility_level": "public", "media_category": "public"}
        assert self._resolve(public) == permanent

    # ------------------------------------------------------------------
    # 7. Private media: signed-URL failure FAILS CLOSED
    # ------------------------------------------------------------------
    def test_signed_url_fails_closed_when_signature_unavailable(self, monkeypatch):
        from conftest import _ensure_test_user
        import services.media_service as ms
        uid = _ensure_test_user()
        permanent = f"{self.MARKER}{uid}/private.jpg"
        storage_path = f"profiles/{uid}/private.jpg"
        # Force the entire signing path unavailable (as in a Supabase outage).
        monkeypatch.setattr(ms, "get_signed_url", lambda *a, **k: None)
        monkeypatch.setattr(ms, "get_supabase_client", lambda *a, **k: None)
        resolved = ms.resolve_media_url("profiles", storage_path, permanent,
                                        "members", "private")
        assert resolved == "", "must fail closed, never return the permanent URL"

    # ------------------------------------------------------------------
    # 8. Ownership: delete requires ownership
    # ------------------------------------------------------------------
    def test_delete_requires_ownership(self):
        from app import app, _db
        from conftest import _ensure_test_user
        from services.media_service import delete_media_with_storage
        uid = _ensure_test_user()
        other = _ensure_test_user("otheruser")
        mid = self._insert(uid, "photo", "approved")
        try:
            with app.app_context():
                with _db() as conn:
                    assert delete_media_with_storage(conn, other, mid) is False, \
                        "cross-user delete must be rejected"
                    # Row still exists for the legitimate owner.
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1 FROM profile_media WHERE id=%s", (mid,))
                        assert cur.fetchone() is not None
                    # Owner can delete.
                    assert delete_media_with_storage(conn, uid, mid) is True
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1 FROM profile_media WHERE id=%s", (mid,))
                        assert cur.fetchone() is None
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 9. Upload-confirm: a user cannot confirm another user's object
    # ------------------------------------------------------------------
    def test_confirm_upload_rejects_foreign_storage_path(self):
        from app import app, _db
        from conftest import _ensure_test_user
        from services.media_service import confirm_upload
        uid = _ensure_test_user()
        other = _ensure_test_user("otheruser")
        host = os.getenv("SUPABASE_URL", "https://placeholder.supabase.co").replace("https://", "").rstrip("/")
        foreign_path = f"profiles/{other}/victim.jpg"
        foreign_url = f"https://{host}/storage/v1/object/public/{foreign_path}"
        with app.app_context():
            with _db() as conn:
                mid = confirm_upload(conn, uid, foreign_url, foreign_path, "photo",
                                     mime_type="image/jpeg", file_size=2048)
                assert mid is None, "must reject a storage path owned by another user"
                # Traversal is also rejected.
                traversal_path = f"../profiles/{other}/victim.jpg"
                mid2 = confirm_upload(conn, uid, foreign_url, traversal_path, "photo",
                                      mime_type="image/jpeg", file_size=2048)
                assert mid2 is None, "must reject storage path traversal"
                # Verify nothing was inserted.
                with conn.cursor() as cur:
                    cur.execute("SELECT COUNT(*) FROM profile_media WHERE user_id=%s AND file_url=%s",
                                (uid, foreign_url))
                    assert cur.fetchone()[0] == 0

    # ------------------------------------------------------------------
    # 10. Avatar/cover: same moderation + signed-URL rules apply
    # ------------------------------------------------------------------
    def test_pending_avatar_not_public_but_visible_to_owner(self, pw):
        from conftest import _ensure_test_user
        uid = _ensure_test_user()
        url = f"{self.MARKER}{uid}/pending-avatar.jpg"
        mid = self._insert(uid, "profile_photo", "pending", url=url, primary=True)
        try:
            guest = self._guest_page(pw)
            assert url not in guest, "pending avatar leaked publicly"
            owner = self._owner_page(pw)
            assert url in owner, "owner must preview own pending avatar"
        finally:
            self._cleanup([mid])

    def test_private_cover_not_exposed_publicly(self, pw):
        from conftest import _ensure_test_user
        uid = _ensure_test_user()
        storage_path = f"profiles/{uid}/private-cover.jpg"
        url = f"{self.MARKER}{uid}/private-cover.jpg"
        mid = self._insert(uid, "cover_photo", "approved", visibility="members",
                           category="private", storage_path=storage_path, url=url)
        try:
            guest = self._guest_page(pw)
            assert url not in guest, "private cover leaked its permanent public URL"
            owner = self._owner_page(pw)
            assert url not in owner, "owner page must serve signed URL, not permanent URL"
        finally:
            self._cleanup([mid])

    # ------------------------------------------------------------------
    # 11. No service-role key or privileged credential in browser output
    # ------------------------------------------------------------------
    def test_no_service_role_key_in_pages_or_js(self, pw):
        """Always exercise a configured sentinel; optionally scan the live key."""
        import secrets
        import subprocess
        from pathlib import Path
        _ensure_test_user()
        sentinel = "private-media-audit-" + secrets.token_hex(32)
        environment = os.environ.copy()
        environment["SUPABASE_SERVICE_ROLE_KEY"] = sentinel
        environment["SUPABASE_URL"] = "https://audit.supabase.invalid"
        child = r'''
import json, os, secrets, sys
sys.path.insert(0,"scripts")
from conftest import _ensure_test_user
from app import app
uid = _ensure_test_user()
client = app.test_client()
token = secrets.token_hex(24)
with client.session_transaction() as session:
    session["user_id"] = uid
    session["username"] = "testuser"
    session["_csrf_token"] = token
responses = [
    app.test_client().get("/profile/@testuser"),
    client.get("/profile"),
    client.get("/profile/media"),
    client.get("/profile/media/api/stats"),
    client.get("/static/js/profile-media.js"),
    client.post("/profile/media/api/upload-config",
        json={"filename":"photo.png","content_type":"image/png","file_size":128},
        headers={"Accept":"application/json","X-CSRF-Token":token}),
]
key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
bodies = [response.get_data(as_text=True) for response in responses]
result = {
    "responses_ok": all(response.status_code == 200 for response in responses),
    "key_exposed": any(key in body for body in bodies),
    "privileged_field_exposed": any(marker in body.lower() for body in bodies
        for marker in ("supabase_service_role_key","__supabase_service_role_key__")),
}
print(json.dumps(result))
'''
        run = subprocess.run([sys.executable,"-c",child],
            cwd=Path(__file__).resolve().parents[1],env=environment,
            capture_output=True,text=True,timeout=60)
        child_ok = run.returncode == 0
        assert child_ok, "The isolated credential-disclosure check could not complete."
        result = json.loads(run.stdout.strip().splitlines()[-1])
        assert result["responses_ok"] is True
        assert result["key_exposed"] is False
        assert result["privileged_field_exposed"] is False

        # A reviewer may provide the actual key silently to additionally scan
        # live rendered pages. Assertions never include its value or page body.
        service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY","")
        if service_key:
            for html in (self._guest_page(pw), self._owner_page(pw),
                         self._owner_page(pw,"/profile/media")):
                leaked = service_key in html
                assert leaked is False, "A privileged credential reached rendered HTML."
            cookies = _get_profile_cookies()
            browser = pw.chromium.launch()
            context = browser.new_context()
            context.add_cookies([{"name":k,"value":v,"domain":"127.0.0.1","path":"/"} for k,v in cookies.items()])
            page = context.new_page()
            for path in ("/profile/media/api/stats","/static/js/profile-media.js"):
                response = page.request.get(BASE + path)
                assert response.status == 200
                leaked = service_key in response.text()
                assert leaked is False, "A privileged credential reached an API or JavaScript response."
            context.close()
            browser.close()
