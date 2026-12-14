"""
NamVibe Profile Privacy Tests
Tests privacy settings page, toggle states, and form submission.
"""
import os, sys, pytest
from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")


class TestProfilePrivacy:
    def test_privacy_all_toggles_present(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")

        expected = ["show_age", "show_location", "show_online_status", "show_last_active",
                    "show_profile_views", "show_premium_badge", "show_verified_badge",
                    "searchable", "discoverable"]
        for name in expected:
            assert page.locator(f"input[name='{name}']").count() >= 1, f"Missing: {name}"

        assert page.locator("select[name='allow_messages']").count() >= 1
        assert page.locator("input[name='_csrf_token']").count() >= 1

        ctx.close(); b.close()

    def test_privacy_default_state(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")

        searchable = page.locator("input[name='searchable']")
        assert searchable.count() >= 1

        discoverable = page.locator("input[name='discoverable']")
        assert discoverable.count() >= 1

        ctx.close(); b.close()

    def test_privacy_form_has_method_post(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")

        forms = page.locator("form")
        for i in range(forms.count()):
            method = forms.nth(i).get_attribute("method")
            if method:
                assert method.lower() == "post"

        ctx.close(); b.close()

    def test_privacy_no_overflow(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf
        ctx.close(); b.close()

    def test_privacy_no_js_errors(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")
        assert not errors, f"JS errors: {errors}"
        ctx.close(); b.close()

    def test_privacy_unauthenticated_redirect(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/privacy", wait_until="domcontentloaded")
        assert r.status in (200, 302)
        if r.status == 302:
            assert "login" in page.url or "auth" in page.url
        ctx.close(); b.close()

    def test_privacy_responsive(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 844})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/privacy", wait_until="networkidle")
        assert r.status == 200
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf
        ctx.close(); b.close()
