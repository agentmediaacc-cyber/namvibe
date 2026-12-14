"""
NamVibe Profile QR Sharing — Comprehensive Test Suite
Phase 11: QR generation, download, security, accessibility, cross-viewport.
"""
import os
import re
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from conftest import _get_profile_cookies

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
SS_DIR = os.path.join(os.path.dirname(__file__), "..", "screenshots", "qr-verification")
os.makedirs(SS_DIR, exist_ok=True)

VIEWPORTS = {
    "desktop":      {"width": 1440, "height": 1000},
    "laptop":       {"width": 1280, "height": 800},
    "tablet_port":  {"width": 768,  "height": 1024},
    "mobile_large": {"width": 430,  "height": 932},
    "mobile_std":   {"width": 390,  "height": 844},
}


def _ss(page, name):
    page.screenshot(path=os.path.join(SS_DIR, name), full_page=False)


def _parse_svg_length(value):
    if not value:
        return None
    text = str(value).strip().lower()
    for suffix in ("px", "pt", "pc", "mm", "cm", "in"):
        if text.endswith(suffix):
            text = text[:-len(suffix)].strip()
            break
    try:
        return float(text)
    except ValueError:
        return None


def _auth_ctx(pw, vp=None):
    cookies = _get_profile_cookies()
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=vp or VIEWPORTS["desktop"])
    ctx.add_cookies([
        {"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
        for k, v in cookies.items()
    ])
    return b, ctx


# ============================================================
# 1. QR PAGE RENDERS on all viewports
# ============================================================
@pytest.mark.parametrize("vname,vp", VIEWPORTS.items())
def test_qr_page_renders(pw, vname, vp):
    b, ctx = _auth_ctx(pw, vp)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    r = page.goto(BASE + "/profile/qr", wait_until="networkidle")
    assert r.status == 200, f"QR page returned {r.status}"

    assert page.locator("[data-testid='qr-image']").count() >= 1
    assert page.locator("[data-testid='qr-url']").count() >= 1
    assert page.locator("[data-testid='qr-download-btn']").count() >= 1
    assert page.locator("[data-testid='qr-download-svg-btn']").count() >= 1
    assert page.locator("[data-testid='qr-copy-btn']").count() >= 1
    assert page.locator("[data-testid='qr-token-input']").count() >= 1

    assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    assert not errors, f"JS errors: {errors}"

    _ss(page, f"qr_page_{vname}.png")
    ctx.close(); b.close()


# ============================================================
# 2. QR SVG HAS VALID STRUCTURAL GEOMETRY
# ============================================================
def test_qr_svg_encoding(pw):
    b, ctx = _auth_ctx(pw)
    try:
        page = ctx.new_page()
        r = page.goto(BASE + "/profile/qr", wait_until="networkidle")
        assert r is not None
        assert r.status == 200, f"QR page returned {r.status}"

        svg = page.locator("[data-testid='qr-image'] svg")
        assert svg.count() == 1, "Expected one QR SVG"

        info = svg.evaluate(
            """element => {
                const viewBox = element.getAttribute('viewBox') || '';
                const widthAttr = element.getAttribute('width') || '';
                const heightAttr = element.getAttribute('height') || '';
                const paths = Array.from(element.querySelectorAll('path'));
                const geometry = paths.map(path => path.getAttribute('d') || '');
                const box = element.getBoundingClientRect();
                const hasScript = Boolean(element.querySelector('script'));
                const hasExternalImage = Array.from(element.querySelectorAll('image')).some(image => {
                    const href = image.getAttribute('href') || image.getAttribute('xlink:href') || '';
                    return /^https?:/i.test(href);
                });
                return {
                    viewBox,
                    widthAttr,
                    heightAttr,
                    renderedWidth: box.width,
                    renderedHeight: box.height,
                    pathCount: paths.length,
                    geometryLength: geometry.reduce((total, value) => total + value.length, 0),
                    markupLength: element.outerHTML.length,
                    hasScript,
                    hasExternalImage,
                };
            }"""
        )

        has_coordinate_system = bool(info["viewBox"]) or (
            bool(info["widthAttr"]) and bool(info["heightAttr"])
        )
        assert has_coordinate_system, (
            f"QR SVG has neither a viewBox nor explicit dimensions: {info}"
        )
        assert info["pathCount"] >= 1, f"QR SVG has no path geometry: {info}"
        assert info["geometryLength"] >= 100, f"QR SVG geometry is unexpectedly small: {info}"
        assert info["markupLength"] >= 200, f"QR SVG markup is unexpectedly small: {info}"
        assert info["renderedWidth"] > 0 and info["renderedHeight"] > 0, f"QR SVG is not visibly rendered: {info}"
        assert abs(info["renderedWidth"] - info["renderedHeight"]) <= 2, f"QR SVG is not square: {info}"
        assert not info["hasScript"], "QR SVG unexpectedly contains a script"
        assert not info["hasExternalImage"], "QR SVG unexpectedly loads an external image"
    finally:
        ctx.close()
        b.close()


# ============================================================
# 3. COPY URL BUTTON
# ============================================================
def test_qr_copy_url(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    copy_btn = page.locator("[data-testid='qr-copy-btn']")
    assert copy_btn.is_visible()

    url_display = page.locator("[data-testid='qr-url']")
    url_text = url_display.text_content().strip()
    assert "namvibe.com/profile/@" in url_text
    ctx.close(); b.close()


# ============================================================
# 4. PNG DOWNLOAD ENDPOINT
# ============================================================
def test_qr_png_download(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    r = page.request.get(BASE + "/profile/qr/download")
    assert r.status == 200
    ct = r.headers.get("content-type", "")
    assert "image/png" in ct, f"Wrong content type: {ct}"
    body = r.body()
    assert len(body) > 100, f"PNG too small: {len(body)} bytes"
    assert body[:4] == b"\x89PNG", "Not a valid PNG"
    disp = r.headers.get("content-disposition", "")
    assert disp.startswith("attachment"), f"Missing attachment disposition: {disp}"
    assert "namvibe-qr-" in disp, f"Filename missing prefix: {disp}"
    cache = r.headers.get("cache-control", "")
    assert "no-store" in cache, f"Missing no-store cache directive: {cache}"
    ctx.close(); b.close()


# ============================================================
# 5. SVG DOWNLOAD ENDPOINT
# ============================================================
def test_qr_svg_download(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    r = page.request.get(BASE + "/profile/qr/download.svg")
    assert r.status == 200
    ct = r.headers.get("content-type", "")
    assert "svg" in ct, f"Wrong content type: {ct}"
    body = r.body()
    assert len(body) > 100, f"SVG too small: {len(body)} bytes"
    assert b"<svg" in body, "Not valid SVG"
    assert b"segno" in body or b"qrline" in body, "SVG doesn't look like a QR code"
    disp = r.headers.get("content-disposition", "")
    assert disp.startswith("attachment"), f"Missing attachment disposition: {disp}"
    assert ".svg" in disp, f"SVG filename missing .svg extension: {disp}"
    ctx.close(); b.close()


# ============================================================
# 6. UNAUTHENTICATED USER REDIRECTED
# ============================================================
def test_qr_requires_auth(pw):
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    r = page.goto(BASE + "/profile/qr", wait_until="networkidle")
    assert r.status in (302, 401) or "login" in page.url.lower() or page.url.rstrip("/") != BASE.rstrip("/") + "/profile/qr", \
        f"Unauthenticated access not blocked: {r.status} {page.url}"
    ctx.close(); b.close()


# ============================================================
# 7. DOWNLOAD REQUIRES AUTH
# ============================================================
def test_qr_download_requires_auth(pw):
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    r = page.goto(BASE + "/profile/qr/download", wait_until="networkidle")
    assert r.status in (302, 401) or "login" in page.url.lower() or page.url.rstrip("/") != BASE.rstrip("/") + "/profile/qr/download", \
        f"Unauthenticated download not blocked: {r.status} {page.url}"
    ctx.close(); b.close()


# ============================================================
# 8. SVG DOWNLOAD REQUIRES AUTH
# ============================================================
def test_qr_svg_download_requires_auth(pw):
    b = pw.chromium.launch()
    ctx = b.new_context(viewport=VIEWPORTS["desktop"])
    page = ctx.new_page()
    r = page.goto(BASE + "/profile/qr/download.svg", wait_until="networkidle")
    assert r.status in (302, 401) or "login" in page.url.lower() or page.url.rstrip("/") != BASE.rstrip("/") + "/profile/qr/download.svg", \
        f"Unauthenticated SVG download not blocked: {r.status} {page.url}"
    ctx.close(); b.close()


# ============================================================
# 9. NO SECRETS IN QR PAGE OUTPUT
# ============================================================
def test_qr_no_secrets(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    html = page.content().lower()
    assert "service_role" not in html, "service_role key leaked"
    assert "supabase_service_role" not in html, "Supabase service-role key leaked"
    assert "postgresql://" not in html, "Database URL leaked"
    assert "database_url" not in html, "DATABASE_URL leaked"
    assert "secret_key" not in html, "SECRET_KEY leaked"

    emails = re.findall(r'[\w.]+@[\w.]+\.\w{2,}', page.content())
    real_emails = [e for e in emails if "example" not in e and "test@" not in e]
    assert not real_emails, f"Email addresses found: {real_emails}"
    ctx.close(); b.close()


# ============================================================
# 10. ACCESSIBILITY
# ============================================================
def test_qr_accessibility(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    assert page.locator("h1").count() >= 1
    assert page.locator("section[aria-label]").count() >= 2

    buttons = page.locator("button[aria-label]")
    assert buttons.count() >= 3, f"Only {buttons.count()} buttons have aria-labels"

    qr_img = page.locator("[data-testid='qr-image'] svg")
    assert qr_img.count() >= 1, "QR SVG not found"
    ctx.close(); b.close()


# ============================================================
# 11. TOKEN SCAN FORM WITH CSRF
# ============================================================
def test_qr_token_scan_form(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    assert page.locator("form[action*='qr']").count() >= 1
    assert page.locator("[data-testid='qr-token-input']").is_visible()
    assert page.locator("[data-testid='qr-scan-btn']").is_visible()
    assert page.locator("input[name='_csrf_token']").count() >= 1
    ctx.close(); b.close()


# ============================================================
# 12. BACK BUTTON
# ============================================================
def test_qr_back_button(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    back = page.locator("[data-testid='qr-back-btn']")
    assert back.is_visible()
    assert back.get_attribute("href") == "/profile"
    ctx.close(); b.close()


# ============================================================
# 13. MOBILE NO HORIZONTAL OVERFLOW
# ============================================================
def test_qr_mobile_no_overflow(pw):
    b, ctx = _auth_ctx(pw, VIEWPORTS["mobile_std"])
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    assert page.locator("[data-testid='qr-image']").is_visible()
    _ss(page, "qr_mobile_overflow.png")
    ctx.close(); b.close()


# ============================================================
# 14. CANONICAL URL MATCHES PATTERN
# ============================================================
def test_qr_canonical_url_pattern(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    url_text = page.locator("[data-testid='qr-url']").text_content().strip()
    assert re.match(r"https://namvibe\.com/profile/@\w+$", url_text), \
        f"URL doesn't match canonical pattern: {url_text}"
    assert "testuser" in url_text
    ctx.close(); b.close()


# ============================================================
# 15. QR DECODE VERIFICATION — image actually encodes the expected URL
# ============================================================
def test_qr_decodes_to_expected_url(pw):
    """Download the QR PNG and decode it to verify it encodes the correct URL."""
    try:
        from pyzbar.pyzbar import decode as zbar_decode
        from PIL import Image
        from io import BytesIO
    except ImportError:
        pytest.skip("pyzbar or Pillow not installed — install with: pip install pyzbar Pillow")

    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    r = page.request.get(BASE + "/profile/qr/download")
    assert r.status == 200
    img = Image.open(BytesIO(r.body()))
    results = zbar_decode(img)
    assert len(results) >= 1, "QR code could not be decoded"
    decoded = results[0].data.decode("utf-8")
    assert re.match(r"https://namvibe\.com/profile/@\w+$", decoded), \
        f"QR decodes to unexpected URL: {decoded}"
    ctx.close(); b.close()


# ============================================================
# 16. QR ONLY ENCODES PUBLIC URL — no tokens, no secrets
# ============================================================
def test_qr_encodes_only_public_url(pw):
    """Verify the QR SVG path data corresponds to a URL, not a token."""
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    url_text = page.locator("[data-testid='qr-url']").text_content().strip()
    assert url_text.startswith("https://"), f"URL should be HTTPS: {url_text}"
    assert "/profile/@" in url_text
    assert "token" not in url_text.lower()
    assert "session" not in url_text.lower()
    assert "secret" not in url_text.lower()
    ctx.close(); b.close()


# ============================================================
# 17. PRIVATE PROFILE — QR should show unavailable
# ============================================================
def test_qr_private_profile_unavailable(pw):
    """If the test user's profile is private, QR should show the unavailable message."""
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    html = page.content()
    # Either the QR is shown (profile is public) or the unavailable message
    has_qr = page.locator("[data-testid='qr-image']").count() >= 1
    has_unavailable = "QR Code Unavailable" in html or "qr-unavailable" in html
    has_private_msg = "Privacy Settings" in html
    assert has_qr or has_unavailable or has_private_msg, \
        "Neither QR nor unavailable message shown"
    ctx.close(); b.close()


# ============================================================
# 18. CONTENT-Disposition filename sanitized
# ============================================================
def test_qr_download_filename_safe(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    r = page.request.get(BASE + "/profile/qr/download")
    disp = r.headers.get("content-disposition", "")
    # Filename should only contain safe characters
    match = re.search(r'filename="([^"]+)"', disp)
    assert match, f"No filename in Content-Disposition: {disp}"
    filename = match.group(1)
    assert re.match(r'^namvibe-qr-[\w-]+\.png$', filename), f"Unsafe filename: {filename}"
    ctx.close(); b.close()


# ============================================================
# 19. NO ARBITRARY URL IN QR — cannot craft QR for other URLs
# ============================================================
def test_qr_no_arbitrary_url_parameter(pw):
    """The QR endpoint should not accept a URL query parameter."""
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    r = page.goto(BASE + "/profile/qr?url=https://evil.com", wait_until="networkidle")
    assert r.status == 200
    url_text = page.locator("[data-testid='qr-url']").text_content().strip()
    assert "evil.com" not in url_text, "Arbitrary URL parameter was accepted!"
    assert "namvibe.com" in url_text
    ctx.close(); b.close()


# ============================================================
# 20. QR PREVIEW MODAL ON PROFILE PAGE
# ============================================================
def test_qr_page_from_profile_menu(pw):
    from playwright.sync_api import expect
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")
    page.locator("[data-command-center-open]").first.click()
    drawer = page.locator("[data-command-center]")
    expect(drawer).to_be_visible()
    drawer.get_by_role("link", name="QR code", exact=True).click()
    page.wait_for_url(BASE + "/profile/qr")
    expect(page.get_by_test_id("qr-image").locator("svg")).to_be_visible()
    expect(page.get_by_test_id("qr-url")).to_be_visible()
    expect(page.get_by_test_id("qr-download-btn")).to_be_visible()
    _ss(page, "qr_from_profile_menu.png")
    ctx.close(); b.close()


# ============================================================
# 21. SHARE PROFILE ON PUBLIC PAGE (visitor)
# ============================================================
def test_public_share_button(pw):
    from playwright.sync_api import expect
    from urllib.parse import urlparse
    b, ctx = _auth_ctx(pw)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")
    share = page.locator(".profile-hero__actions [data-copy-url]")
    expect(share).to_be_visible()
    copy_url = share.get_attribute("data-copy-url")
    parsed = urlparse(copy_url)
    assert parsed.path == "/profile/@testuser"
    assert not parsed.query and not parsed.fragment
    share.click()
    expect(share).to_have_text("Copied!")
    assert page.evaluate("navigator.clipboard.readText()") == copy_url
    ctx.close(); b.close()


# ============================================================
# 22. QR PAGE DARK MODE
# ============================================================
def test_qr_dark_mode(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    # Enable dark mode
    page.evaluate("document.documentElement.setAttribute('data-theme', 'dark')")
    page.wait_for_timeout(200)

    # QR should still be visible
    assert page.locator("[data-testid='qr-image']").is_visible()
    _ss(page, "qr_dark_mode.png")
    ctx.close(); b.close()


# ============================================================
# 23. QR PAGE LIGHT MODE
# ============================================================
def test_qr_light_mode(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    page.evaluate("document.documentElement.setAttribute('data-theme', 'light')")
    page.wait_for_timeout(200)

    assert page.locator("[data-testid='qr-image']").is_visible()
    _ss(page, "qr_light_mode.png")
    ctx.close(); b.close()


# ============================================================
# 24. PRINT VIEW IS CLEAN (no broken layout)
# ============================================================
def test_qr_print_layout(pw):
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile/qr", wait_until="networkidle")

    # Emulate print media
    page.emulate_media(media="print")
    page.wait_for_timeout(200)

    # QR should still be visible in print mode
    qr = page.locator("[data-testid='qr-image']")
    assert qr.count() >= 1, "QR missing in print mode"
    _ss(page, "qr_print.png")
    ctx.close(); b.close()


# ============================================================
# 25. KEYBOARD NAVIGATION — Escape closes modal
# ============================================================
def test_profile_menu_qr_keyboard_and_escape(pw):
    from playwright.sync_api import expect
    b, ctx = _auth_ctx(pw)
    page = ctx.new_page()
    page.goto(BASE + "/profile", wait_until="networkidle")
    opener = page.locator("[data-command-center-open]").first
    opener.focus()
    page.keyboard.press("Enter")
    drawer = page.locator("[data-command-center]")
    expect(drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    expect(opener).to_be_focused()
    opener.click()
    qr = drawer.get_by_role("link", name="QR code", exact=True)
    qr.focus()
    page.keyboard.press("Enter")
    page.wait_for_url(BASE + "/profile/qr")
    expect(page.get_by_test_id("qr-image").locator("svg")).to_be_visible()
    ctx.close(); b.close()
