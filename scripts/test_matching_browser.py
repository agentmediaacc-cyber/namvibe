import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
VIEWPORTS = {
    "desktop": {"width": 1440, "height": 1000},
    "laptop": {"width": 1280, "height": 800},
    "tablet": {"width": 768, "height": 1024},
    "mobile_large": {"width": 430, "height": 932},
    "mobile_std": {"width": 390, "height": 844},
}


def _auth_ctx(pw, viewport):
    cookies = _get_profile_cookies()
    browser = pw.chromium.launch()
    context = browser.new_context(viewport=viewport)
    context.add_cookies([
        {"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
        for k, v in cookies.items()
    ])
    return browser, context


def _assert_clean(page):
    assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")


def test_matches_page_renders_and_is_responsive(pw):
    for name, viewport in VIEWPORTS.items():
        browser, context = _auth_ctx(pw, viewport)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        response = page.goto(BASE + "/matches", wait_until="networkidle")
        assert response is not None and response.status == 200
        assert page.locator("[data-testid='match-card'], [data-testid='match-empty']").count() >= 1
        assert page.locator("[data-testid='match-prefs-link']").count() >= 1
        _assert_clean(page)
        assert not errors, f"{name} had errors: {errors}"
        context.close()
        browser.close()


def test_match_preferences_page_renders_and_validates(pw):
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"])
    try:
        page = context.new_page()
        response = page.goto(BASE + "/matches/preferences", wait_until="networkidle")
        assert response is not None and response.status == 200
        form = page.locator("[data-testid='match-preferences-form']")
        assert form.count() == 1
        assert page.locator("input[name='min_age']").count() == 1
        assert page.locator("input[name='max_age']").count() == 1
        assert page.locator("input[name='max_distance_km']").count() == 1
        _assert_clean(page)
    finally:
        context.close()
        browser.close()
