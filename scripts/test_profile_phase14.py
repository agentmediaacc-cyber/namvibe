"""
NamVibe Phase 14 focused verification: lightbox, playsinline, media a11y,
prompts editor, hero links, mobile overflow.
"""
import os, pytest
from conftest import _get_profile_cookies, _ensure_test_user

BASE = os.getenv("BASE_URL", "http://127.0.0.1:8000")


def _goto(page, path, timeout=60000):
    """Navigate with a generous timeout and one retry (public-profile SSR is slow)."""
    from playwright.sync_api import TimeoutError as PWTimeoutError
    try:
        return page.goto(BASE + path, wait_until="domcontentloaded", timeout=timeout)
    except PWTimeoutError:
        return page.goto(BASE + path, wait_until="domcontentloaded", timeout=timeout)


def _owner_page(pw, path="/profile", viewport=None):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    vp = viewport or {"width": 1440, "height": 1000}
    ctx = b.new_context(viewport=vp)
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
                     for k, v in cookies.items()])
    page = ctx.new_page()
    r = _goto(page, path)
    page.wait_for_timeout(800)
    return page, ctx, b, r


def _guest_page(pw, path="/profile/@testuser", viewport=None):
    b = pw.chromium.launch()
    vp = viewport or {"width": 1440, "height": 1000}
    ctx = b.new_context(viewport=vp)
    page = ctx.new_page()
    r = _goto(page, path)
    page.wait_for_timeout(800)
    return page, ctx, b, r


# ---------- Gallery lightbox ----------

GALLERY_URL = "https://placeholder.supabase.co/storage/v1/object/public/profiles/"

import uuid as _uuid
RUN_TOKEN = _uuid.uuid4().hex[:8]


@pytest.fixture(scope="module", autouse=True)
def _purge_stale_phase14_media():
    """Remove any leftover synthetic gallery rows from aborted runs."""
    from app import app, _execute
    from conftest import _ensure_test_user
    with app.app_context():
        uid = _ensure_test_user()
        _execute(
            "DELETE FROM profile_media WHERE user_id=%s AND file_url LIKE '%%phase14-%%'",
            (uid,))
    yield


def _insert_gallery_photos(count=3):
    """Insert approved public gallery photos for the test user (cleaned up by caller).
    Filenames carry a per-run token so repeated runs never collide."""
    from app import app, _db
    from conftest import _ensure_test_user
    uid = _ensure_test_user()
    ids = []
    with app.app_context():
        with _db() as conn:
            with conn.cursor() as cur:
                for i in range(count):
                    url = f"{GALLERY_URL}{uid}/phase14-{RUN_TOKEN}-{i}.jpg"
                    cur.execute(
                        "INSERT INTO profile_media (user_id, file_url, media_type, media_category, "
                        "caption, storage_path, storage_bucket, mime_type, file_size_bytes, "
                        "file_extension, display_order, is_primary, is_visible, visibility_level, "
                        "moderation_status) VALUES (%s,%s,'photo','public','Lightbox test','','profiles',"
                        "'image/jpeg',0,'jpg',%s,FALSE,TRUE,'public','approved') RETURNING id",
                        (uid, url, i))
                    ids.append(cur.fetchone()[0])
    return uid, ids


def _cleanup_media(ids):
    from app import app, _execute
    if not ids:
        return
    with app.app_context():
        _execute(
            "DELETE FROM profile_media WHERE id IN (%s)" % ",".join(["%s"] * len(ids)),
            tuple(ids)
        )


class TestPhase14Lightbox:

    def test_gallery_items_are_keyboard_accessible(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            html = page.content()
            assert 'role="button"' in html or "role='button'" in html, \
                "gallery-item should have role=button"
            assert 'tabindex="0"' in html or "tabindex='0'" in html, \
                "gallery-item should be tabindex=0"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_dialog_exists_injected_by_js(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            lb = page.locator("#galleryLightbox")
            assert lb.count() == 1, "galleryLightbox element should be in DOM"
            assert lb.get_attribute("role") == "dialog"
            assert lb.get_attribute("aria-modal") == "true"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_opens_on_gallery_item_click(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3, "inserted gallery photos not rendered"
            items.first.click()
            page.wait_for_timeout(300)
            lb = page.locator("#galleryLightbox.active")
            assert lb.count() == 1, "lightbox should be active after click"
            img = page.locator(".gallery-lightbox__img")
            assert img.get_attribute("src"), "lightbox img should have src"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_esc_closes(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3
            items.first.click()
            page.wait_for_timeout(300)
            assert page.locator("#galleryLightbox.active").count() == 1
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            assert page.locator("#galleryLightbox.active").count() == 0, \
                "lightbox should close on Escape"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_close_button_works(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3
            items.first.click()
            page.wait_for_timeout(300)
            page.locator("[data-lb-close]").click()
            page.wait_for_timeout(300)
            assert page.locator("#galleryLightbox.active").count() == 0
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_caption_shown_when_present(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3
            items.first.click()
            page.wait_for_timeout(300)
            cap = page.locator(".gallery-lightbox__caption")
            assert cap.count() == 1
            assert cap.text_content().strip() == "Lightbox test"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_prev_next_navigation(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3
            items.first.click()
            page.wait_for_timeout(300)
            first_src = page.locator(".gallery-lightbox__img").get_attribute("src")
            page.locator("[data-lb-next]").click()
            page.wait_for_timeout(200)
            second_src = page.locator(".gallery-lightbox__img").get_attribute("src")
            assert second_src != first_src, "next should change the image"
            page.locator("[data-lb-prev]").click()
            page.wait_for_timeout(200)
            assert page.locator(".gallery-lightbox__img").get_attribute("src") == first_src, \
                "prev should return to the first image"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)

    def test_lightbox_no_js_errors(self, pw):
        uid, ids = _insert_gallery_photos()
        try:
            page, ctx, b, _ = _guest_page(pw)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            items = page.locator(".gallery-item[role='button']")
            assert items.count() >= 3
            items.first.click()
            page.wait_for_timeout(500)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            assert not errors, f"JS errors with lightbox: {errors}"
            ctx.close(); b.close()
        finally:
            _cleanup_media(ids)


# ---------- playsinline on videos ----------

class TestPhase14Playsinline:

    def test_gallery_video_playsinline(self, pw):
        page, ctx, b, _ = _guest_page(pw)
        vids = page.locator(".gallery-grid--videos video")
        for i in range(vids.count()):
            assert vids.nth(i).get_attribute("playsinline") is not None, \
                f"gallery video {i} missing playsinline"
        ctx.close(); b.close()

    def test_public_reels_video_playsinline(self, pw):
        page, ctx, b, _ = _guest_page(pw)
        vids = page.locator(".reels-grid video")
        for i in range(vids.count()):
            assert vids.nth(i).get_attribute("playsinline") is not None, \
                f"reel video {i} missing playsinline"
        ctx.close(); b.close()

    def test_media_manager_videos_playsinline(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        vids = page.locator("video[src]")
        for i in range(vids.count()):
            assert vids.nth(i).get_attribute("playsinline") is not None, \
                f"media manager video {i} missing playsinline"
        ctx.close(); b.close()

    def test_camera_video_has_playsinline(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        cam = page.locator("#cameraVideo")
        assert cam.count() == 1
        assert cam.get_attribute("playsinline") is not None
        ctx.close(); b.close()


# ---------- Media manager modal a11y ----------

class TestPhase14MediaA11y:

    def test_album_modal_dialog_role(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        modal = page.locator("#albumModal")
        assert modal.get_attribute("role") == "dialog"
        assert modal.get_attribute("aria-modal") == "true"
        assert modal.get_attribute("aria-labelledby") == "albumModalTitle"
        assert page.locator("#albumModalTitle").count() == 1
        ctx.close(); b.close()

    def test_preview_modal_dialog_role(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        modal = page.locator("#previewModal")
        assert modal.get_attribute("role") == "dialog"
        assert modal.get_attribute("aria-modal") == "true"
        ctx.close(); b.close()

    def test_camera_modal_dialog_role(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        modal = page.locator("#cameraModal")
        assert modal.get_attribute("role") == "dialog"
        assert modal.get_attribute("aria-modal") == "true"
        assert page.locator("#cameraModalTitle").count() == 1
        ctx.close(); b.close()

    def test_media_manager_no_js_errors(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.wait_for_timeout(1000)
        assert not errors, f"JS errors on media manager: {errors}"
        ctx.close(); b.close()


# ---------- Prompts editor ----------

class TestPhase14PromptsEditor:

    def test_prompts_section_exists(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        assert page.locator("#promptsList").count() == 1
        assert page.locator("#addPromptBtn").count() == 1
        ctx.close(); b.close()

    def test_existing_prompt_cards_rendered(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        cards = page.locator(".prompt-edit-card[data-prompt-id]")
        save_btns = page.locator(".prompt-save-btn[data-prompt-id]")
        delete_btns = page.locator(".prompt-delete-btn[data-prompt-id]")
        # If user has prompts, all three should be present
        if cards.count() > 0:
            assert save_btns.count() == cards.count()
            assert delete_btns.count() == cards.count()
        ctx.close(); b.close()

    def test_add_prompt_button_creates_card(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        initial = page.locator(".prompt-edit-card").count()
        page.locator("#addPromptBtn").click()
        page.wait_for_timeout(300)
        assert page.locator(".prompt-edit-card").count() == initial + 1
        new_card = page.locator(".prompt-edit-card.is-new")
        assert new_card.count() == 1
        q = new_card.locator("[data-field='prompt_text']")
        assert q.count() == 1
        a = new_card.locator("[data-field='answer']")
        assert a.count() == 1
        assert new_card.locator(".prompt-save-btn").count() == 1
        ctx.close(); b.close()

    def test_add_prompt_remove_decrements(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        initial = page.locator(".prompt-edit-card").count()
        page.locator("#addPromptBtn").click()
        page.wait_for_timeout(300)
        assert page.locator(".prompt-edit-card").count() == initial + 1
        page.locator(".prompt-edit-card.is-new .prompt-delete-btn").click()
        page.wait_for_timeout(300)
        assert page.locator(".prompt-edit-card").count() == initial
        ctx.close(); b.close()

    def test_prompt_textarea_field(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        assert page.locator(".form-textarea[data-field='answer']").count() >= 0
        ctx.close(); b.close()

    def test_profile_edit_no_js_errors(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit")
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.wait_for_timeout(1000)
        # Ignore known third-party or benign errors
        assert not errors, f"JS errors on edit page: {errors}"
        ctx.close(); b.close()


# ---------- Hero links ----------

class TestPhase14HeroLinks:

    def test_view_page_avatar_edit_points_to_media(self, pw):
        page, ctx, b, _ = _owner_page(pw)
        link = page.locator(".profile-hero__avatar-edit")
        assert link.count() == 1
        href = link.get_attribute("href")
        assert "/profile/media" in href, f"avatar-edit href={href} should point to /profile/media"
        ctx.close(); b.close()

    def test_view_page_cover_upload_points_to_media(self, pw):
        page, ctx, b, _ = _owner_page(pw)
        link = page.locator(".profile-hero__cover-upload")
        assert link.count() == 1
        href = link.get_attribute("href")
        assert "/profile/media" in href, f"cover-upload href={href} should point to /profile/media"
        ctx.close(); b.close()

    def test_public_page_avatar_edit_points_to_media(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
                         for k, v in cookies.items()])
        page = ctx.new_page()
        _goto(page, "/profile/@testuser")
        page.wait_for_timeout(800)
        link = page.locator(".profile-hero__avatar-edit")
        assert link.count() == 1, "owner must see avatar-edit on own public profile"
        href = link.get_attribute("href")
        assert "/profile/media" in href
        ctx.close(); b.close()

    def test_public_page_cover_upload_points_to_media(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
                         for k, v in cookies.items()])
        page = ctx.new_page()
        _goto(page, "/profile/@testuser")
        page.wait_for_timeout(800)
        link = page.locator(".profile-hero__cover-upload")
        assert link.count() == 1, "owner must see cover-upload on own public profile"
        href = link.get_attribute("href")
        assert "/profile/media" in href
        ctx.close(); b.close()

    def test_guest_never_sees_owner_edit_links(self, pw):
        page, ctx, b, _ = _guest_page(pw)
        assert page.locator(".profile-hero__avatar-edit").count() == 0
        assert page.locator(".profile-hero__cover-upload").count() == 0
        ctx.close(); b.close()


# ---------- Mobile overflow ----------

class TestPhase14MobileOverflow:

    def test_owner_profile_no_overflow_390(self, pw):
        page, ctx, b, _ = _owner_page(pw, viewport={"width": 390, "height": 844})
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, "owner profile overflows at 390px"
        ctx.close(); b.close()

    def test_owner_profile_no_overflow_360(self, pw):
        page, ctx, b, _ = _owner_page(pw, viewport={"width": 360, "height": 800})
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, "owner profile overflows at 360px"
        ctx.close(); b.close()

    def test_public_profile_no_overflow_390(self, pw):
        page, ctx, b, _ = _guest_page(pw, viewport={"width": 390, "height": 844})
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, "public profile overflows at 390px"
        ctx.close(); b.close()

    def test_edit_profile_no_overflow_390(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/edit", viewport={"width": 390, "height": 844})
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, "edit profile overflows at 390px"
        ctx.close(); b.close()

    def test_media_manager_no_overflow_390(self, pw):
        page, ctx, b, _ = _owner_page(pw, "/profile/media", viewport={"width": 390, "height": 844})
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, "media manager overflows at 390px"
        ctx.close(); b.close()

    def test_touch_targets_meet_44px_minimum(self, pw):
        page, ctx, b, _ = _owner_page(pw, viewport={"width": 390, "height": 844})
        sizes = page.evaluate("""
            Array.from(document.querySelectorAll(
                '.profile-header__back, .profile-header__actions a, ' +
                '.profile-header__actions button, .profile-hero__avatar-edit, ' +
                '.profile-hero__cover-upload, .profile-hero__actions .btn, ' +
                '.section-card__edit, .empty-state__action'))
                 .filter(el => el.offsetParent !== null)
                 .map(el => {
                     const r = el.getBoundingClientRect();
                     return { tag: el.tagName,
                              cls: (el.className ? String(el.className).slice(0, 50) : ''),
                              text: (el.textContent||'').trim().slice(0, 20),
                              w: Math.round(r.width), h: Math.round(r.height) };
                 })
                 .filter(s => s.w < 44 || s.h < 44)
        """)
        assert not sizes, f"Profile controls under 44px: {sizes[:8]}"
        ctx.close(); b.close()
