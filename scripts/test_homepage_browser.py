"""
NamVibe Homepage Browser Verification Suite — Batched by viewport.
"""
import os, sys, time, json, pytest
from playwright.sync_api import sync_playwright, expect

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "homepage-verification")
os.makedirs(SS_DIR, exist_ok=True)

VIEWPORTS = {
    "desktop":      {"width": 1440, "height": 1000},
    "laptop":       {"width": 1280, "height": 800},
    "tablet_land":  {"width": 1024, "height": 768},
    "tablet_port":  {"width": 768,  "height": 1024},
    "mobile_large": {"width": 430,  "height": 932},
    "mobile_std":   {"width": 390,  "height": 844},
    "mobile_small": {"width": 360,  "height": 800},
}

MOBILE_VP = {k: v for k, v in VIEWPORTS.items() if v["width"] <= 768}
DESKTOP_VP = {k: v for k, v in VIEWPORTS.items() if v["width"] >= 1280}

def _ss(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=False)

def _ss_full(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=True)

# ============================================================
# 1. GUEST HOMEPAGE — one browser per viewport
# ============================================================
@pytest.mark.parametrize("vname,vp", VIEWPORTS.items())
def test_guest_homepage(pw, vname, vp):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=vp)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    failed_reqs = []
    page.on("requestfailed", lambda r: failed_reqs.append(r.url))

    r = page.goto(BASE + "/", wait_until="networkidle")
    assert r.status == 200, f"Status {r.status}"

    logo = page.locator(".nav-logo")
    expect(logo).to_be_visible()
    assert "NamVibe" in logo.inner_text()

    if vp["width"] <= 768:
        assert page.locator("a:has-text('Log In')").count() >= 1 or page.locator(".drawer-login").count() >= 1
        assert page.locator("a:has-text('Sign Up')").count() >= 1 or page.locator("a.hero-cta").count() >= 1
    else:
        assert page.locator("a:has-text('Log In')").count() >= 1
        assert page.locator("a:has-text('Sign Up')").count() >= 1 or page.locator("a.hero-cta").count() >= 1

    hero = page.locator(".hero")
    assert hero.count() >= 1, "No hero for logged-out user"
    text = page.locator(".hero-title").inner_text().lower()
    assert "match your vibe" in text or "vibe" in text, f"Hero headline missing vibe: {text}"

    html = page.content().lower()
    for bad in ["user_id", "password_hash", "secret_key"]:
        assert bad not in html, f"Leaked: {bad}"

    ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    assert not ovf, f"Overflow at {vname}"
    assert not errors, f"JS errors: {errors}"

    _ss(page, f"guest_home_{vname}.png")
    _ss_full(page, f"guest_home_{vname}_full.png")
    ctx.close(); browser.close()

# ============================================================
# 2. HAMBURGER + DRAWER — mobile/tablet only
# ============================================================
@pytest.mark.parametrize("vname,vp", MOBILE_VP.items())
def test_hamburger_drawer(pw, vname, vp):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=vp)
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")

    hb = page.locator(".hamburger")
    expect(hb).to_be_visible()

    # ARIA on hamburger
    assert hb.get_attribute("aria-label"), "No aria-label"
    assert hb.get_attribute("aria-expanded") == "false"
    assert hb.get_attribute("aria-controls") == "mobileDrawer"

    # Open drawer
    hb.click(); page.wait_for_timeout(500)
    assert "open" in page.locator(".mobile-drawer").get_attribute("class")
    assert "visible" in page.locator(".drawer-overlay").get_attribute("class")
    assert page.evaluate("document.body.classList.contains('drawer-open')")

    _ss(page, f"drawer_open_{vname}.png")

    # Close with button
    page.locator("#drawerClose").click(force=True); page.wait_for_timeout(600)
    assert not page.evaluate("document.body.classList.contains('drawer-open')"), "Close button didn't close drawer"

    # Reopen and close with backdrop (JS dispatch for reliability)
    hb.click(force=True); page.wait_for_timeout(600)
    assert page.evaluate("document.body.classList.contains('drawer-open')"), "Reopen failed"
    page.evaluate("document.getElementById('drawerOverlay').click()"); page.wait_for_timeout(600)
    assert not page.evaluate("document.body.classList.contains('drawer-open')"), "Backdrop didn't close drawer"

    # Reopen and close with Escape
    hb.click(force=True); page.wait_for_timeout(600)
    page.keyboard.press("Escape"); page.wait_for_timeout(600)
    assert not page.evaluate("document.body.classList.contains('drawer-open')"), "Escape didn't close drawer"

    # Focus returns to hamburger
    fid = page.evaluate("document.activeElement.id || document.activeElement.className")
    assert "hamburger" in fid.lower(), f"Focus: {fid}"

    # Repeated open/close no duplicates
    for _ in range(3):
        hb.click(force=True); page.wait_for_timeout(350)
        page.locator("#drawerClose").click(force=True); page.wait_for_timeout(350)
    assert page.locator(".drawer-overlay").count() == 1

    # Drawer semantics
    d = page.locator(".mobile-drawer")
    assert d.get_attribute("role") == "dialog"
    assert d.get_attribute("aria-modal") == "true"

    # Drawer links have destinations
    hb.click(); page.wait_for_timeout(400)
    links = page.locator(".drawer-links a")
    for i in range(links.count()):
        href = links.nth(i).get_attribute("href")
        assert href and href != "#" and not href.startswith("javascript:"), f"Bad drawer link #{i}: {href}"

    # Touch targets >= 40px
    for i in range(links.count()):
        link = links.nth(i)
        if link.is_visible():
            box = link.bounding_box()
            if box:
                assert box["height"] >= 40, f"Touch target {box['height']}px for link #{i}"

    ctx.close(); browser.close()

# ============================================================
# 3. DESKTOP SCROLL
# ============================================================
def test_desktop_scroll(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    page.goto(BASE + "/", wait_until="networkidle")

    # Nav visible at top
    expect(page.locator(".nav-bar")).to_be_visible()

    # Hamburger hidden at top
    assert not page.locator(".hamburger").is_visible()

    # Scroll down
    page.evaluate("window.scrollTo(0, 200)"); page.wait_for_timeout(500)
    assert page.evaluate("document.body.classList.contains('nav-scrolled')")
    _ss(page, "desktop_scrolled_nav.png")

    # Scroll back
    page.evaluate("window.scrollTo(0, 0)"); page.wait_for_timeout(500)
    assert not page.evaluate("document.body.classList.contains('nav-scrolled')")

    # Cycling
    for _ in range(5):
        page.evaluate("window.scrollTo(0, 200)"); page.wait_for_timeout(150)
        page.evaluate("window.scrollTo(0, 0)"); page.wait_for_timeout(150)
    assert not errors, f"JS errors during scroll: {errors}"

    ctx.close(); browser.close()

# ============================================================
# 4. LINK AUDIT
# ============================================================
def test_link_audit(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()

    page.goto(BASE + "/", wait_until="networkidle")

    # No href="#"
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

    # No javascript links
    js = page.evaluate("""() => Array.from(document.querySelectorAll('a[href^="javascript:"]'))
        .map(a => a.getAttribute('href'))""")
    assert not js, f"JS links: {js}"

    # No DatingApp refs
    refs = page.evaluate("""() => {
        const h = document.body.innerHTML;
        return ['DatingApp','dating-app','dating_app'].filter(p => h.includes(p));
    }""")
    assert not refs, f"Refs: {refs}"

    # All internal links respond
    links = page.evaluate("""() => {
        const s = new Set();
        document.querySelectorAll('a[href]').forEach(a => {
            const h = a.getAttribute('href');
            if (h && (h.startsWith('/') || h.startsWith('http://127'))) s.add(h);
        });
        return [...s];
    }""")
    bad_links = []
    for href in links:
        url = href if href.startswith("http") else f"{BASE}{href}"
        try:
            r = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            if r and r.status not in (200, 302, 308):
                bad_links.append({"href": href, "status": r.status})
        except Exception as e:
            bad_links.append({"href": href, "error": str(e)[:80]})
        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=30000)
    assert not bad_links, f"Broken: {bad_links}"

    ctx.close(); browser.close()

# ============================================================
# 5. BUTTON AUDIT
# ============================================================
def test_button_audit(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")

    dead = page.evaluate("""() => {
        const dead = [];
        document.querySelectorAll('button').forEach(b => {
            const hasForm = !!b.closest('form');
            const type = b.getAttribute('type');
            const ctrl = b.getAttribute('aria-controls');
            const isDisabled = b.disabled;
            const hasId = !!b.id;
            const hasSvg = b.querySelector('svg') !== null;
            if (!hasForm && type !== 'submit' && !ctrl && !isDisabled && !hasId && !hasSvg)
                dead.push(b.textContent.trim().slice(0,40));
        });
        return dead;
    }""")
    assert not dead, f"Dead buttons: {dead}"
    ctx.close(); browser.close()

# ============================================================
# 6. CONSOLE + NETWORK
# ============================================================
@pytest.mark.parametrize("vname,vp", VIEWPORTS.items())
def test_console_network(pw, vname, vp):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=vp)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    failed = []
    page.on("requestfailed", lambda r: failed.append(r.url))
    page.goto(BASE + "/", wait_until="load")
    page.wait_for_timeout(2500)
    assert not errors, f"Console errors at {vname}: {errors}"
    assert not failed, f"Failed requests at {vname}: {failed}"
    ctx.close(); browser.close()

# ============================================================
# 7. ALL ROUTES — console errors
# ============================================================
def test_all_routes_no_console_errors(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for path in ["/auth/login", "/auth/register", "/coming-soon/dating",
                  "/coming-soon/reels", "/coming-soon/live", "/events",
                  "/communities", "/live", "/games", "/profile"]:
        page.goto(BASE + path, wait_until="networkidle", timeout=15000)
    assert not errors, f"Errors: {errors}"
    ctx.close(); browser.close()

# ============================================================
# 8. MEDIA
# ============================================================
def test_no_broken_images(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")
    broken = page.evaluate("""() => {
        const b = [];
        document.querySelectorAll('img').forEach(i => {
            if (!i.complete || i.naturalWidth === 0) b.push(i.src);
        });
        return b;
    }""")
    assert not broken, f"Broken: {broken}"
    ctx.close(); browser.close()

# ============================================================
# 9. EMPTY STATES
# ============================================================
def test_empty_states(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")

    fake = page.evaluate("""() => {
        const h = document.body.innerHTML.toLowerCase();
        return ['fake profile','fake user','mock user','demo user','sample user',
                'compatibility:','1,234 members','5,678 online','99% match']
            .filter(p => h.includes(p));
    }""")
    assert not fake, f"Fake content: {fake}"
    ctx.close(); browser.close()

# ============================================================
# 10. AUTH PAGES
# ============================================================
@pytest.mark.parametrize("path,field", [("/auth/login","email"),("/auth/register","username")])
def test_auth_page(pw, path, field):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    r = page.goto(BASE + path, wait_until="networkidle")
    assert r.status == 200
    assert page.locator(f"#{field}").count() >= 1
    submit = page.locator("button[type=submit]")
    assert submit.count() >= 1

    # No overflow
    ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    assert not ovf, f"Overflow on {path}"

    # Back link
    back = page.locator(".back-link")
    assert back.count() >= 1

    # No DatingApp
    refs = page.evaluate("document.body.innerHTML.includes('DatingApp')")
    assert not refs, f"Branding on {path}"

    # Form labels
    inputs = page.locator("input:not([type=hidden])")
    for i in range(inputs.count()):
        inp = inputs.nth(i)
        iid = inp.get_attribute("id")
        if iid:
            assert page.locator(f"label[for='{iid}']").count() >= 1, f"No label for #{iid}"

    _ss(page, f"auth_{path.split('/')[-1]}_desktop.png")
    ctx.close(); browser.close()

@pytest.mark.parametrize("vname,vp", VIEWPORTS.items())
def test_auth_responsive(pw, vname, vp):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=vp)
    page = ctx.new_page()
    for path in ["/auth/login", "/auth/register"]:
        r = page.goto(BASE + path, wait_until="networkidle")
        assert r.status == 200
        ovf = page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not ovf, f"Overflow {path} at {vname}"
    ctx.close(); browser.close()

def test_auth_login_form_elements(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/auth/login", wait_until="networkidle")
    assert page.locator("#email").count() >= 1
    assert page.locator("#password").count() >= 1
    assert page.locator("button[type=submit]").count() >= 1
    _ss(page, "login_desktop.png")
    ctx.close(); browser.close()

def test_auth_register_form_elements(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/auth/register", wait_until="networkidle")
    assert page.locator("#username").count() >= 1
    assert page.locator("#email").count() >= 1
    assert page.locator("#password").count() >= 1
    assert page.locator("#confirm_password").count() >= 1
    _ss(page, "register_desktop.png")
    ctx.close(); browser.close()

def test_auth_back_to_home(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/auth/login", wait_until="networkidle")
    page.locator(".back-link").click()
    page.wait_for_load_state("networkidle")
    assert page.url.rstrip("/") == BASE.rstrip("/")
    ctx.close(); browser.close()

# ============================================================
# 11. ACCESSIBILITY
# ============================================================
def test_accessibility(pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")

    # Heading hierarchy
    headings = page.evaluate("""() => {
        return Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6'))
            .map(h => ({tag: h.tagName, text: h.textContent.trim().slice(0,40)}));
    }""")
    assert headings, "No headings"
    assert any(h["tag"] == "H1" for h in headings), "No H1"

    # No DatingApp branding
    refs = page.evaluate("() => ['DatingApp','dating-app'].filter(p => document.body.innerHTML.includes(p))")
    assert not refs, f"Refs: {refs}"

    # Focus indicators exist in CSS
    css = open(os.path.join(os.path.dirname(__file__), "..", "static", "css", "app.css")).read()
    assert "focus-visible" in css, "No focus-visible styles"

    ctx.close(); browser.close()

# ============================================================
# 12. COMING SOON
# ============================================================
@pytest.mark.parametrize("feature", ["dating", "reels", "live", "events", "communities",
                                       "voice-rooms", "ice-breakers", "premium", "gifts"])
def test_coming_soon(pw, feature):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    r = page.goto(BASE + f"/coming-soon/{feature}", wait_until="networkidle")
    if feature in {"dating", "reels", "live", "events", "communities"}:
        assert r.status == 200 and page.url.endswith("/" + feature)
    else:
        assert r.status == 404
        assert page.locator('a[href="/"]').is_visible()
    assert page.locator('form[action="/api/notify-me"]').count() == 0
    _ss(page, f"coming_soon_{feature}.png")
    ctx.close(); browser.close()
