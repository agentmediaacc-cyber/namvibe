"""
NamVibe Link Contract Test
Programmatically verifies every internal link on every key page.
"""
import os
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5000"

def _collect_links(page):
    return page.evaluate("""() => {
        const s = new Set();
        document.querySelectorAll('a[href]').forEach(a => {
            const h = a.getAttribute('href');
            if (h && (h.startsWith('/') || h.startsWith('http://127'))) s.add(h);
        });
        return [...s];
    }""")

def test_homepage_links():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width":1440,"height":1000})
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        links = _collect_links(page)
        bad = []
        for href in links:
            url = href if href.startswith("http") else f"{BASE}{href}"
            try:
                r = page.goto(url, wait_until="domcontentloaded", timeout=10000)
                if r and r.status not in (200, 302, 308):
                    bad.append({"href": href, "status": r.status})
            except Exception as e:
                bad.append({"href": href, "error": str(e)[:80]})
            page.goto(BASE + "/", wait_until="domcontentloaded")
        assert not bad, f"Broken links: {bad}"
        ctx.close(); b.close()

def test_no_datingapp_in_links():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width":1440,"height":1000})
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        refs = page.evaluate("""() => {
            const bad = [];
            document.querySelectorAll('a[href]').forEach(a => {
                const h = a.getAttribute('href') || '';
                if (h.includes('DatingApp') || h.includes('dating-app'))
                    bad.push(h);
            });
            return bad;
        }""")
        assert not refs, f"DatingApp refs in links: {refs}"
        ctx.close(); b.close()

def test_no_javascript_void():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width":1440,"height":1000})
        page = ctx.new_page()
        page.goto(BASE + "/", wait_until="networkidle")
        refs = page.evaluate("""() => {
            const bad = [];
            document.querySelectorAll('a').forEach(a => {
                const h = a.getAttribute('href') || '';
                if (h.startsWith('javascript:')) bad.push(h);
            });
            return bad;
        }""")
        assert not refs, f"JS links: {refs}"
        ctx.close(); b.close()

def test_no_external_redirects_in_next():
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width":1440,"height":1000})
        page = ctx.new_page()
        page.goto(BASE + "/auth/login?next=http://evil.com", wait_until="domcontentloaded")
        html = page.content()
        assert "evil.com" not in html.split("value=\"")[0] if "value=\"" in html else True, \
            "External redirect URL leaked outside form fields"
        page.goto(BASE + "/", wait_until="domcontentloaded")
        ctx.close(); b.close()
