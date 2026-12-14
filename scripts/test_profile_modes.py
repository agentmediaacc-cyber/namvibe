"""
NamVibe Profile Three-Mode View Tests
Verifies Owner, Visitor, and Guest modes for profile views.
"""
import os, sys, pytest
from playwright.sync_api import sync_playwright, expect
from conftest import _get_profile_cookies
from test_profile_follow_controls import network

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "profile-modes")
os.makedirs(SS_DIR, exist_ok=True)


def _ss(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=False)


# ============================================================
# 1. OWNER VIEW — authenticated user viewing own profile
# ============================================================
class TestOwnerView:
    def test_owner_profile_controls(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile", wait_until="networkidle")
        assert r.status == 200
        html = page.content()
        assert "Edit profile" in html
        assert page.locator("[data-testid='profile-actions']").count() == 1
        assert page.locator("[data-testid='primary-edit-profile']").count() == 1
        assert page.locator("[data-testid='primary-add-media']").count() == 1
        assert page.locator(".member-menu-toggle[data-command-center-open]").count() == 1
        assert "Manage media" in html
        assert "/profile/edit" in html
        assert "/profile/media" in html
        assert "/profile/analytics" in html
        assert "/matches/preferences" in html
        assert "/profile/qr" in html
        assert "Share" in html
        assert "/profile/privacy" in html
        assert "/profile/security" in html
        assert "/profile/settings" in html
        assert "/auth/logout" in html
        assert page.locator("form[action='/auth/logout']").count() >= 1
        _ss(page, "owner_view.png")
        ctx.close(); b.close()

    def test_owner_no_visitor_actions(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        assert "action/like" not in html
        assert "action/follow" not in html
        assert "action/wave" not in html
        assert "action/report" not in html
        assert "action/block" not in html
        assert "guest-cta" not in html
        ctx.close(); b.close()

    def test_owner_account_section(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        assert "Settings" in html
        assert "/profile/settings" in html
        ctx.close(); b.close()

    def test_owner_completion_bar(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        assert "progress-bar" in html or "completion" in html.lower() or "Complete" in html
        ctx.close(); b.close()

    def test_owner_all_sections_present(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        tabs = [" ".join(text.split()) for text in page.locator(".profile-nav__tab").all_text_contents()]
        assert tabs == ["Posts", "Media", "About", "Friends"]
        assert page.locator("[data-testid='profile-hero']").count() == 1
        assert page.locator("[data-testid='profile-actions']").count() == 1
        assert page.locator(".member-menu-toggle[data-command-center-open]").count() == 1
        assert "Edit profile" in html
        assert "Manage media" in html
        assert "Overview" not in html
        assert page.locator("#overview, [data-nav='overview'], [data-testid='profile-section-overview']").count() == 0
        profile_content = page.locator(".profile-content").inner_text()
        for removed in ["Profile Management", "Wallet", "Recent Activity", "Privacy Controls"]:
            assert removed not in profile_content, f"Dashboard section still rendered: {removed}"
        ctx.close(); b.close()

    def test_owner_owner_label(self, pw, network):
        b = pw.chromium.launch()
        for role in ("owner", "requester", None):
            ctx = b.new_context(viewport={"width": 390, "height": 844})
            if role:
                cookie = network[role]["client"].get_cookie("session")
                ctx.add_cookies([{"name": "session", "value": cookie.value, "url": BASE}])
            page = ctx.new_page()
            path = "/profile" if role == "owner" else "/profile/@" + network["owner"]["username"]
            response = page.goto(BASE + path, wait_until="domcontentloaded")
            assert response.status == 200
            if role == "owner":
                expect(page.get_by_text("My profile", exact=True)).to_be_visible()
                expect(page.get_by_test_id("primary-edit-profile")).to_be_visible()
                expect(page.get_by_test_id("primary-add-media")).to_be_visible()
            else:
                expect(page.get_by_test_id("primary-edit-profile")).to_have_count(0)
                expect(page.get_by_test_id("primary-add-media")).to_have_count(0)
                expect(page.locator("[data-command-center]")).to_have_count(0)
                assert not page.locator('a[href="/profile/edit"], a[href="/profile/media"]').count()
            ctx.close()
        b.close()

    @pytest.mark.parametrize("vname,vp", {
        "mobile": {"width": 390, "height": 844},
        "desktop": {"width": 1440, "height": 1000},
    }.items())
    def test_owner_viewport(self, pw, vname, vp):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport=vp)
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile", wait_until="networkidle")
        assert r.status == 200
        assert page.locator(".profile-hero").count() == 1
        _ss(page, f"owner_{vname}.png")
        ctx.close(); b.close()


# ============================================================
# 2. VISITOR VIEW — signed-in user viewing another profile
# ============================================================
class TestVisitorView:
    def test_visitor_action_buttons(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        html = page.content()
        assert "/like" in html
        assert "/follow" in html
        assert "/wave" in html
        assert "/report" in html
        assert "/block" in html
        _ss(page, "visitor_view.png")
        ctx.close(); b.close()

    def test_visitor_does_not_show_feature_directory(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "Audio Call" not in html
        assert "Video Call" not in html
        assert "Send Gift" not in html
        tabs = [" ".join(text.split()) for text in page.locator(".profile-nav__tab").all_text_contents()]
        assert tabs == ["Posts", "Media", "About"]
        assert page.locator("[data-testid='profile-hero']").count() == 1
        assert page.locator("#overview, [data-nav='overview'], [data-testid='profile-section-overview']").count() == 0
        assert "More" in html
        ctx.close(); b.close()

    def test_visitor_no_owner_controls(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "Profile Management" not in html
        assert "/auth/logout" not in html
        assert "/profile/analytics" not in html
        assert "/profile/qr" not in html
        assert "/profile/privacy" not in html
        assert "/profile/security" not in html
        assert "/profile/settings" not in html
        ctx.close(); b.close()

    def test_visitor_report_modal(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert page.locator("#report-modal").count() >= 1
        assert page.locator("[data-modal-open='report-modal']").count() == 1
        assert page.locator("#report-modal[role='dialog'] form[action='/profile/action/report']").count() == 1
        ctx.close(); b.close()

    def test_visitor_no_guest_cta(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "guest-cta" not in html
        ctx.close(); b.close()

    @pytest.mark.parametrize("vname,vp", {
        "mobile": {"width": 390, "height": 844},
        "desktop": {"width": 1440, "height": 1000},
    }.items())
    def test_visitor_viewport(self, pw, vname, vp):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport=vp)
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        _ss(page, f"visitor_{vname}.png")
        ctx.close(); b.close()


# ============================================================
# 3. GUEST VIEW — unauthenticated user viewing public profile
# ============================================================
class TestGuestView:
    def test_guest_public_fields(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        html = page.content()
        assert "otheruser" in html.lower() or "Other" in html
        _ss(page, "guest_view.png")
        ctx.close(); b.close()

    def test_guest_auth_redirects(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "/login" in html or "/auth/login" in html
        assert "/signup" in html or "/auth/register" in html
        ctx.close(); b.close()

    def test_guest_no_action_buttons(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "action-form" not in html
        assert "action-buttons" not in html
        ctx.close(); b.close()

    def test_guest_no_owner_controls(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "Profile Management" not in html
        assert "/auth/logout" not in html
        assert "/profile/edit" not in html
        ctx.close(); b.close()

    def test_guest_cta_section(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "guest-cta" in html
        assert "sign up" in html.lower() or "log in" in html.lower()
        ctx.close(); b.close()

    def test_guest_no_private_data(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content().lower()
        assert "password_hash" not in html
        assert "secret_key" not in html
        assert "database_url" not in html
        ctx.close(); b.close()

    def test_guest_empty_states_hidden(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        html = page.content()
        assert "Privacy Controls" not in html
        assert "Wallet" not in html
        assert "Analytics" not in html
        ctx.close(); b.close()

    @pytest.mark.parametrize("vname,vp", {
        "mobile": {"width": 390, "height": 844},
        "desktop": {"width": 1440, "height": 1000},
    }.items())
    def test_guest_viewport(self, pw, vname, vp):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport=vp)
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        _ss(page, f"guest_{vname}.png")
        ctx.close(); b.close()


# ============================================================
# 4. CROSS-MODE — route tests
# ============================================================
class TestCrossMode:
    def test_owner_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile", wait_until="networkidle")
        assert r.status == 200
        ctx.close(); b.close()

    def test_owner_viewing_another_shows_visitor_actions(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        html = page.content()
        assert "/like" in html
        assert "Profile Management" not in html
        ctx.close(); b.close()

    def test_guest_unauthenticated_redirects_to_login(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile", wait_until="domcontentloaded")
        assert "login" in page.url or "auth" in page.url
        ctx.close(); b.close()

    def test_guest_public_profile_200(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        assert r.status == 200
        ctx.close(); b.close()

    def test_no_js_errors_across_modes(self, pw):
        errors = []
        # Guest mode
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"guest: {e}"))
        page.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        ctx.close(); b.close()
        # Owner mode
        cookies = _get_profile_cookies()
        b2 = pw.chromium.launch()
        ctx2 = b2.new_context(viewport={"width": 1440, "height": 1000})
        ctx2.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page2 = ctx2.new_page()
        page2.on("pageerror", lambda e: errors.append(f"owner: {e}"))
        page2.goto(BASE + "/profile", wait_until="networkidle")
        ctx2.close(); b2.close()
        # Visitor mode
        b3 = pw.chromium.launch()
        ctx3 = b3.new_context(viewport={"width": 1440, "height": 1000})
        ctx3.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page3 = ctx3.new_page()
        page3.on("pageerror", lambda e: errors.append(f"visitor: {e}"))
        page3.goto(BASE + "/profile/@otheruser", wait_until="networkidle")
        ctx3.close(); b3.close()
        assert not errors, f"JS errors: {errors}"
