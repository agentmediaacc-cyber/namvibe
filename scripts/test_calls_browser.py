import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from conftest import _get_profile_cookies, _ensure_test_user

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5001")


def _auth_ctx(pw, viewport, username):
    cookies = _get_profile_cookies(username)
    browser = pw.chromium.launch()
    context = browser.new_context(viewport=viewport)
    context.add_cookies([
        {"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
        for k, v in cookies.items()
    ])
    return browser, context


def _attach_browser_diagnostics(page):
    diagnostics = {"responses": [], "requests_failed": [], "console": [], "pageerrors": []}

    def on_response(resp):
        if resp.status >= 400:
            try:
                body = resp.text()
            except Exception:
                body = ""
            diagnostics["responses"].append({
                "url": resp.url, "status": resp.status,
                "method": resp.request.method,
                "resource_type": resp.request.resource_type,
                "body": body[:400],
            })

    page.on("response", on_response)
    page.on(
        "requestfailed",
        lambda req: diagnostics["requests_failed"].append({
            "url": req.url, "method": req.method,
            "resource_type": req.resource_type,
            "failure": str(req.failure or ""),
        }),
    )
    page.on("pageerror", lambda exc: diagnostics["pageerrors"].append(str(exc)))
    page.on("console", lambda msg: diagnostics["console"].append(msg.text) if msg.type == "error" else None)
    return diagnostics


def _ensure_active_call(caller_name, callee_name, call_type="voice"):
    from app import app, _db
    from services.call_service import create_call
    caller = _ensure_test_user(caller_name)
    callee = _ensure_test_user(callee_name)
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM calls WHERE caller_id IN (%s, %s)", (caller, callee))
        result = create_call(conn, caller, [callee], call_type=call_type)
        assert result["ok"], result
        return caller, callee, result["call_id"]


VIEWPORTS = {
    "desktop": {"width": 1440, "height": 1000},
    "tablet": {"width": 768, "height": 1024},
    "mobile": {"width": 390, "height": 844},
}


def _check_clean(diagnostics, label):
    assert not diagnostics["pageerrors"], f"[{label}] Page errors: {diagnostics['pageerrors']}"
    assert not diagnostics["console"], f"[{label}] Console errors: {diagnostics['console']}"
    assert not diagnostics["responses"], f"[{label}] Failed responses: {diagnostics['responses']}"
    assert not diagnostics["requests_failed"], f"[{label}] Failed requests: {diagnostics['requests_failed']}"


def _no_overflow(page, label):
    assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2"), \
        f"[{label}] horizontal overflow detected"


def test_calls_history_page_desktop(pw):
    _ensure_test_user("cb_hist")
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"], "cb_hist")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + "/calls/history", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='call-history-page']")
        _no_overflow(page, "history-desktop")
        _check_clean(diagnostics, "history-desktop")
    finally:
        context.close()
        browser.close()


def test_calls_history_page_mobile(pw):
    _ensure_test_user("cb_hist_m")
    browser, context = _auth_ctx(pw, VIEWPORTS["mobile"], "cb_hist_m")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + "/calls/history", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='call-history-page']")
        _no_overflow(page, "history-mobile")
        _check_clean(diagnostics, "history-mobile")
    finally:
        context.close()
        browser.close()


def test_calls_active_page_desktop(pw):
    caller, callee, call_id = _ensure_active_call("cb_act_a", "cb_act_b", "voice")
    from app import _db
    from services.call_service import accept_call
    with _db() as conn:
        assert accept_call(conn, callee, call_id)["ok"]
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"], "cb_act_b")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + f"/calls/active/{call_id}", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='call-active-page']")
        _no_overflow(page, "active-desktop")
        _check_clean(diagnostics, "active-desktop")
    finally:
        context.close()
        browser.close()


def test_calls_active_page_mobile(pw):
    caller, callee, call_id = _ensure_active_call("cb_act_c", "cb_act_d", "video")
    from app import _db
    from services.call_service import accept_call
    with _db() as conn:
        assert accept_call(conn, callee, call_id)["ok"]
    browser, context = _auth_ctx(pw, VIEWPORTS["mobile"], "cb_act_d")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + f"/calls/active/{call_id}", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='call-active-page']")
        _no_overflow(page, "active-mobile")
        _check_clean(diagnostics, "active-mobile")
    finally:
        context.close()
        browser.close()


def test_calls_incoming_page(pw):
    caller, callee, call_id = _ensure_active_call("cb_inc_a", "cb_inc_b", "voice")
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"], "cb_inc_b")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + f"/calls/incoming/{call_id}", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='call-incoming-page']")
        _no_overflow(page, "incoming-desktop")
        _check_clean(diagnostics, "incoming-desktop")
    finally:
        context.close()
        browser.close()


def test_profile_recent_calls_section(pw):
    from app import app, _db
    from services.call_service import create_call, end_call
    caller = _ensure_test_user("cb_prof_a")
    callee = _ensure_test_user("cb_prof_b")
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM calls WHERE caller_id IN (%s, %s)", (caller, callee))
        cid = create_call(conn, caller, [callee])["call_id"]
        end_call(conn, caller, cid)
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"], "cb_prof_a")
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + "/profile", wait_until="load")
        assert r is not None and r.status == 200
        page.evaluate("document.fonts.ready.then(() => true)")
        page.locator('a[href="/calls?mode=voice#friend-contacts"]').click()
        page.wait_for_selector("[data-testid='call-history-row']")
        assert page.locator("[data-testid='call-history-section']").is_visible()
        _no_overflow(page, "profile-desktop")
        _check_clean(diagnostics, "profile-desktop")
    finally:
        context.close()
        browser.close()
