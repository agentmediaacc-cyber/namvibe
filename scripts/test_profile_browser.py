"""
NamVibe Profile Browser Verification Suite
Full browser testing for all profile pages across viewports.
"""
import os, sys, time, pytest
from playwright.sync_api import sync_playwright, expect
from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "profile-verification")
os.makedirs(SS_DIR, exist_ok=True)

VIEWPORTS = {
    "desktop":     {"width": 1440, "height": 1000},
    "laptop":      {"width": 1280, "height": 800},
    "tablet_port": {"width": 768,  "height": 1024},
    "mobile_large": {"width": 430, "height": 932},
    "mobile_std":  {"width": 390, "height": 844},
}

MOBILE_VP = {k: v for k, v in VIEWPORTS.items() if v["width"] <= 768}

def _ss(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=False)


# ============================================================
# 1. PROFILE VIEW — all viewports
# ============================================================
@pytest.mark.parametrize("vname,vp", VIEWPORTS.items())
def test_profile_view(pw, vname, vp):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=vp)
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    r = page.goto(BASE + "/profile", wait_until="networkidle")
    assert r.status == 200
    assert page.locator(".profile-hero").count() >= 1
    assert page.locator(".profile-hero__name").count() >= 1
    assert page.locator(".profile-hero__username").count() >= 1

    assert "testuser" in page.content()

    ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    assert not ovf, f"Overflow on profile at {vname}"
    assert not errors, f"JS errors: {errors}"

    _ss(page, f"profile_view_{vname}.png")
    ctx.close(); b.close()


# ============================================================
# 2. PROFILE EDIT — form elements
# ============================================================
def test_profile_edit_form(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/edit", wait_until="networkidle")

    assert page.locator("#first_name").count() >= 1
    assert page.locator("#last_name").count() >= 1
    assert page.locator("#age").count() >= 1
    assert page.locator("#gender").count() >= 1
    assert page.locator("#location").count() >= 1
    assert page.locator("#bio").count() >= 1

    csrf = page.locator("input[name='_csrf_token']")
    assert csrf.count() >= 1

    submit = page.locator("button[type='submit']")
    assert submit.count() >= 1

    _ss(page, "profile_edit_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 3. PROFILE EDIT — bio char counter
# ============================================================
def test_profile_edit_bio_counter(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/edit", wait_until="networkidle")

    bio = page.locator("#bio")
    bio.fill("Hello world")
    count_text = page.locator("#bioCount").inner_text()
    assert count_text == "11"

    ctx.close(); b.close()


# ============================================================
# 4. PROFILE PRIVACY — toggles
# ============================================================
def test_profile_privacy_toggles(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/privacy", wait_until="networkidle")

    toggles = ["show_age", "show_location", "show_online_status", "show_last_active",
               "show_profile_views", "searchable", "discoverable"]
    for name in toggles:
        assert page.locator(f"input[name='{name}']").count() >= 1, f"Missing toggle: {name}"

    assert page.locator("select[name='allow_messages']").count() >= 1

    _ss(page, "profile_privacy_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 5. PROFILE SECURITY — session cards
# ============================================================
def test_profile_security_page(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/security", wait_until="networkidle")

    assert page.locator(".section-heading").count() >= 1

    _ss(page, "profile_security_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 6. PROFILE ANALYTICS
# ============================================================
def test_profile_analytics_page(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/analytics", wait_until="networkidle")

    assert page.locator(".analytics-stats").count() >= 1
    stats = page.locator(".analytics-stat")
    assert stats.count() >= 3

    _ss(page, "profile_analytics_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 7. PROFILE MEDIA
# ============================================================
def test_profile_media_page(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/media", wait_until="networkidle")

    assert page.locator(".upload-zone").count() >= 1
    assert page.locator("#dropZoneProfile").count() >= 1
    assert page.locator("#dropZoneGallery").count() >= 1

    _ss(page, "profile_media_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 8. ONBOARDING — step flow
# ============================================================
def test_profile_onboarding(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile/onboarding", wait_until="networkidle")

    expect(page.locator("#setupForm")).to_be_visible()
    expect(page.get_by_role("heading", name="Make it yours.")).to_be_visible()
    expect(page.get_by_role("button", name="Finish setup", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Skip for now", exact=True)).to_be_visible()
    # Full save, skip, photo return, and persistence are exercised with isolated
    # per-test demo accounts in test_profile_forms_regression.py.

    _ss(page, "profile_onboarding_desktop.png")
    ctx.close(); b.close()


# ============================================================
# 9. RESPONSIVE — all profile pages
# ============================================================
@pytest.mark.parametrize("vname,vp", MOBILE_VP.items())
def test_profile_responsive(pw, vname, vp):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=vp)
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    for path in ["/profile", "/profile/edit", "/profile/privacy", "/profile/analytics"]:
        r = page.goto(BASE + path, wait_until="networkidle")
        assert r.status == 200
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, f"Overflow {path} at {vname}"
    ctx.close(); b.close()


# ============================================================
# 10. EMPTY STATES — no fake data
# ============================================================
def test_profile_no_fake_data(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")

    fake = page.evaluate("""() => {
        const h = document.body.innerHTML.toLowerCase();
        return ['fake profile','fake user','mock user','demo user','sample user']
            .filter(p => h.includes(p));
    }""")
    assert not fake, f"Fake content: {fake}"

    html = page.content().lower()
    for bad in ["password_hash", "secret_key", "database_url"]:
        assert bad not in html, f"Leaked: {bad}"

    ctx.close(); b.close()


# ============================================================
# 11. LINK AUDIT — profile pages
# ============================================================
def test_profile_link_audit(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")

    bad = page.evaluate("""() => {
        const bad = [];
        document.querySelectorAll('a').forEach(a => {
            const h = a.getAttribute('href');
            if (h === '#' || h === '' || h === 'javascript:void(0)')
                bad.push({href: h, text: a.textContent.trim().slice(0,40)});
        });
        return bad;
    }""")
    assert not bad, f"Bad links: {bad}"

    refs = page.evaluate("""() => {
        const h = document.body.innerHTML;
        return ['DatingApp','dating-app','dating_app'].filter(p => h.includes(p));
    }""")
    assert not refs, f"Refs: {refs}"

    ctx.close(); b.close()


# ============================================================
# 12. ACCESSIBILITY — heading hierarchy
# ============================================================
def test_profile_accessibility(pw):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    ctx.add_cookies([{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cookies.items()])
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")

    headings = page.evaluate("""() => {
        return Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
            .map(h => ({tag: h.tagName, text: h.textContent.trim().slice(0,40)}));
    }""")
    assert headings, "No headings"
    assert any(h["tag"] == "H1" for h in headings), "No H1"

    refs = page.evaluate("() => ['DatingApp','dating-app'].filter(p => document.body.innerHTML.includes(p))")
    assert not refs, f"Refs: {refs}"

    ctx.close(); b.close()
