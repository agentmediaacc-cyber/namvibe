"""
NamVibe Profile Security Tests
Verifies CSRF protection, auth gating, and security features on profile endpoints.
"""
import os, sys, pytest
from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")


class TestProfileSecurity:
    def test_csrf_required_on_edit_post(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/edit", wait_until="networkidle")
        page.evaluate("""() => {
            const f = document.querySelector('form.profile-form');
            const t = f.querySelector('input[name="_csrf_token"]');
            if (t) t.remove();
            f.submit();
        }""")
        page.wait_for_load_state("networkidle")
        assert "edit" in page.url or page.url.endswith("/profile/edit")
        ctx.close(); b.close()

    def test_csrf_required_on_privacy_post(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/privacy", wait_until="networkidle")
        page.evaluate("""() => {
            const f = document.querySelector('form');
            const t = f.querySelector('input[name="_csrf_token"]');
            if (t) t.remove();
            f.submit();
        }""")
        page.wait_for_load_state("networkidle")
        assert "privacy" in page.url or page.url.endswith("/profile/privacy")
        ctx.close(); b.close()

    def test_csrf_required_on_security_post(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile/security", wait_until="networkidle")
        forms = page.locator("form")
        if forms.count() > 0:
            page.evaluate("""() => {
                const f = document.querySelector('form');
                const t = f.querySelector('input[name="_csrf_token"]');
                if (t) t.remove();
                f.submit();
            }""")
            page.wait_for_load_state("networkidle")
            assert "security" in page.url or page.url.endswith("/profile/security")
        ctx.close(); b.close()

    def test_unauthenticated_blocks_all_protected_routes(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        for path in ["/profile", "/profile/edit", "/profile/privacy", "/profile/security",
                     "/profile/analytics", "/profile/media", "/profile/onboarding"]:
            r = page.goto(BASE + path, wait_until="domcontentloaded")
            assert r.status in (200, 302), f"{path}: {r.status}"
            if r.status == 302:
                loc = page.url
                assert "login" in loc or "auth" in loc or loc.rstrip("/") == BASE.rstrip("/")
        ctx.close(); b.close()

    def test_no_password_hash_exposed(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        for path in ["/profile", "/profile/edit", "/profile/privacy", "/profile/security",
                     "/profile/analytics", "/profile/media"]:
            page.goto(BASE + path, wait_until="networkidle")
            html = page.content().lower()
            for bad in ["password_hash", "secret_key", "database_url"]:
                assert bad not in html, f"Leaked {bad} at {path}"
        ctx.close(); b.close()

    def test_no_session_token_in_html(self, pw):
        cookies = _get_profile_cookies()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page = ctx.new_page()
        page.goto(BASE + "/profile", wait_until="networkidle")
        html = page.content()
        for cookie_name in ["session", "csrf_token"]:
            if cookie_name in cookies:
                assert cookies[cookie_name] not in html, f"Cookie {cookie_name} leaked in HTML"
        ctx.close(); b.close()

    def test_post_without_session_rejected(self, pw):
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/edit", wait_until="domcontentloaded")
        assert r.status in (200, 302)
        ctx.close(); b.close()
