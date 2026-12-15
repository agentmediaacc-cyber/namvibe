"""
NamVibe Authenticated Homepage Fixture Test
Uses Flask test client to inject a signed session cookie,
then verifies the logged-in homepage renders correctly.
"""
import os, pytest

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "homepage-verification")
os.makedirs(SS_DIR, exist_ok=True)

def _get_auth_cookie():
    from conftest import _get_profile_cookies
    return _get_profile_cookies()


class TestAuthenticatedHomepage:
    def test_auth_homepage_200(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        r = page.goto(BASE + "/", wait_until="domcontentloaded")
        assert r.status == 200
        _ss(page, "auth_home_desktop.png")
        ctx.close(); b.close()

    def test_auth_shows_username(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page.goto(BASE + "/", wait_until="domcontentloaded")
        assert page.locator("a.home-avatar[href='/profile']").count() >= 1
        ctx.close(); b.close()

    def test_auth_no_guest_ctas(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page.goto(BASE + "/", wait_until="domcontentloaded")
        hero = page.locator(".hero")
        assert hero.count() == 0, "Hero (guest CTA) should not appear for logged-in user"
        ctx.close(); b.close()

    def test_auth_shows_profile_link(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page.goto(BASE + "/", wait_until="domcontentloaded")
        assert page.locator("a:has-text('Profile')").count() >= 1
        ctx.close(); b.close()

    def test_auth_signout_form(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page.goto(BASE + "/", wait_until="domcontentloaded")
        signout = page.locator("form[action*='logout']")
        assert signout.count() >= 1, "No POST sign-out form found"
        assert signout.locator("input[name='_csrf_token']").count() >= 1, "No CSRF token in sign-out"
        ctx.close(); b.close()

    def test_auth_notifications(self, pw):
        cookies = _get_auth_cookie()
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
        page.goto(BASE + "/", wait_until="domcontentloaded")
        assert page.locator("#notifBtn").count() >= 1, "No notification button"
        ctx.close(); b.close()

def _ss(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=False)
