"""Read-only guest checks. Run with python scripts/check_public_release.py."""
import os
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import Error, sync_playwright

ORIGIN = "https://www.namvibe.com"
ROUTES = ("/", "/auth/login", "/auth/register", "/dating", "/communities",
          "/live", "/games/ludo")
PRIVATE = re.compile(r"postgres(?:ql)?://|SUPABASE_SERVICE_ROLE_KEY|-----BEGIN PRIVATE KEY")


def check_page(page, route, errors):
    errors.clear()
    response = page.goto(ORIGIN + route, wait_until="domcontentloaded")
    expected = "/auth/login" if route == "/games/ludo" else route
    if not response or response.status != 200 or urlsplit(page.url).path != expected:
        errors.append("unexpected response or redirect")
    if not page.url.startswith(ORIGIN + "/"):
        errors.append("unexpected origin")
        return
    page.locator("body").wait_for(state="visible")
    if route == "/":
        page.locator(".vibe-shell").wait_for(state="visible")
    if expected in ("/auth/login", "/auth/register"):
        page.locator("form:visible").first.wait_for()
    page.wait_for_timeout(1000)  # Observe deferred requests and layout shifts.
    if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
        errors.append("horizontal overflow")
    if not page.locator("body").inner_text().strip():
        errors.append("empty page")
    if PRIVATE.search(page.content()):
        errors.append("possible private configuration in HTML")


def main():
    failed = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL") or None)
        for host in ("namvibe.com", "www.namvibe.com"):
            api = pw.request.new_context(base_url="https://" + host)
            for endpoint, status in (("/healthz", "ok"), ("/readyz", "ready")):
                try:
                    response = api.get(endpoint, timeout=15000)
                    ok = response.status == 200 and response.json().get("status") == status
                except (Error, ValueError, AttributeError):
                    ok = False
                print(host, endpoint, "PASS" if ok else "FAIL")
                failed |= not ok
            api.dispose()
        for width in (375, 1366):
            page = browser.new_page(viewport={"width": width, "height": 830},
                                    is_mobile=width < 500, has_touch=width < 500)
            errors = []
            page.on("pageerror", lambda exc: errors.append("JavaScript exception"))
            page.on("response", lambda r: errors.append(f"HTTP {r.status}")
                    if r.status >= 400 and r.url.startswith(ORIGIN + "/") else None)
            for route in ROUTES:
                try:
                    check_page(page, route, errors)
                except Error as exc:
                    errors.append(type(exc).__name__)
                print(width, route, ", ".join(errors) if errors else "PASS")
                failed |= bool(errors)
            page.close()
        browser.close()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
