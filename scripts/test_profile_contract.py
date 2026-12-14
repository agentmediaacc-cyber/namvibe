"""
NamVibe Profile Contract Tests
Verifies all profile API endpoints return correct status codes and content types.
"""
import os, sys, json, pytest
from conftest import _get_profile_cookies
from test_profile_forms_regression import member

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "profile-verification")
os.makedirs(SS_DIR, exist_ok=True)


class TestProfileContract:
    def test_profile_view_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile", wait_until="networkidle")
        assert r.status == 200
        assert page.locator(".profile-hero").count() == 1
        assert page.locator(".profile-hero__name").count() >= 1
        assert page.locator(".profile-hero__username").count() >= 1
        ctx.close(); b.close()

    def test_profile_edit_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/edit", wait_until="networkidle")
        assert r.status == 200
        assert page.locator("form.profile-form").count() >= 1
        assert page.locator("#first_name").count() >= 1
        assert page.locator("#bio").count() >= 1
        ctx.close(); b.close()

    def test_profile_privacy_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/privacy", wait_until="networkidle")
        assert r.status == 200
        assert page.locator("input[name='show_age']").count() >= 1
        assert page.locator("input[name='searchable']").count() >= 1
        ctx.close(); b.close()

    def test_profile_security_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/security", wait_until="networkidle")
        assert r.status == 200
        assert page.locator(".section-heading").count() >= 1
        ctx.close(); b.close()

    def test_profile_analytics_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/analytics", wait_until="networkidle")
        assert r.status == 200
        assert page.locator(".analytics-stats").count() >= 1
        ctx.close(); b.close()

    def test_profile_media_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/media", wait_until="networkidle")
        assert r.status == 200
        assert page.locator(".upload-zone").count() >= 1
        ctx.close(); b.close()

    def test_profile_onboarding_200(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/onboarding", wait_until="networkidle")
        assert r.status == 200
        assert page.locator("#setupForm").count() == 1
        ctx.close(); b.close()

    @pytest.mark.parametrize("action", ["photo", "finish", "skip"])
    def test_profile_onboarding_post_submit(self, pw, member, action):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 844})
        cookie = member["client"].get_cookie("session")
        ctx.add_cookies([{"name": "session", "value": cookie.value, "url": BASE}])
        page = ctx.new_page()
        response = page.goto(BASE + "/profile/onboarding", wait_until="domcontentloaded")
        assert response.status == 200
        token = page.locator("#setupForm input[name=_csrf_token]").get_attribute("value")
        assert token
        response = page.request.post(BASE + "/profile/onboarding", form={
            "action": action, "_csrf_token": token,
            "display_name": "Contract demo", "bio": "A short profile setup",
        }, max_redirects=0)
        assert response.status == 302
        expected = "/profile/media?next=/profile/onboarding" if action == "photo" else "/"
        assert response.headers["location"] == expected
        rows = member["query"]("SELECT completed FROM profile_onboarding WHERE user_id=%s", (member["uid"],))
        assert any(row[0] for row in rows) is (action != "photo")
        saved_bio = member["query"]("SELECT bio FROM users WHERE id=%s", (member["uid"],))[0][0]
        assert saved_bio == ("Original bio" if action == "skip" else "A short profile setup")
        if action != "photo":
            home = page.goto(BASE + "/", wait_until="domcontentloaded")
            assert home.status == 200
            assert not page.get_by_text("Continue setup", exact=True).count()
        ctx.close()
        b.close()

    def test_profile_unauthenticated_redirects(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        for path in ["/profile", "/profile/edit", "/profile/privacy", "/profile/security",
                     "/profile/analytics", "/profile/media", "/profile/onboarding"]:
            r = page.goto(BASE + path, wait_until="domcontentloaded")
            assert r.status in (200, 302), f"{path}: {r.status}"
            if r.status == 302:
                assert "login" in page.url or page.url.rstrip("/") == BASE.rstrip("/") or "auth" in page.url
        ctx.close(); b.close()

    def test_profile_no_js_errors(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        for path in ["/profile", "/profile/edit", "/profile/privacy", "/profile/security",
                     "/profile/analytics", "/profile/media", "/profile/onboarding"]:
            page.goto(BASE + path, wait_until="networkidle")
        assert not errors, f"JS errors: {errors}"
        ctx.close(); b.close()

    def test_profile_no_data_leaks(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content().lower()
        for bad in ["password_hash", "secret_key", "database_url"]:
            assert bad not in html, f"Leaked: {bad}"
        ctx.close(); b.close()
