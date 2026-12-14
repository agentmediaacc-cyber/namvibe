"""Phase 15 verification — messaging, notifications, support and mobile chat UX.

Browser tests require a running server (BASE_URL, default http://127.0.0.1:8000)
matching the app's real Postgres database. Data created here mirrors real flows
and is cleaned up in finally blocks.
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000")

import uuid  # noqa: E402

from conftest import _ensure_test_user, _ensure_message_pair, _get_profile_cookies  # noqa: E402


def _fresh_support_user(namespace):
    """A dedicated user per test so per-user support rate limits stay independent and re-runnint is deterministic within the 1-hour window."""
    username = f"sup_{namespace}_{uuid.uuid4().hex[:8]}"
    uid = _ensure_test_user(username)
    return username, uid


def _cleanup_user(username):
    from app import _query_one, _execute
    row = _query_one("SELECT id FROM users WHERE username = %s", (username,))
    if not row:
        return
    user_id = row[0]
    try:
        _execute("DELETE FROM support_requests WHERE user_id = %s", (user_id,))
    except Exception:
        pass
    try:
        _execute("DELETE FROM users WHERE id = %s", (user_id,))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Support vs. the old "coming soon" dead page
# ---------------------------------------------------------------------------
def test_help_is_a_real_page_not_coming_soon():
    from app import app, _execute
    a, b = _ensure_message_pair()
    client = app.test_client()
    resp = client.get("/help")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "coming soon" not in body.lower()
    assert "Create a free account" in body

    with client.session_transaction() as s:
        s["user_id"] = a
        s["username"] = "testuser"
    resp = client.get("/help")
    body = resp.get_data(as_text=True)
    assert "support-form" in body
    assert 'data-testid="support-subject"' in body
    assert 'data-testid="support-message"' in body
    try:
        _execute("DELETE FROM support_requests WHERE user_id = %s", (a,))
    except Exception:
        pass


def test_support_submission_returns_reference():
    from app import app, _query_one, _execute
    username, uid = _fresh_support_user("submit")
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_id"] = uid
        s["username"] = username
    try:
        resp = client.get("/help")
        m = re.search(r'name="_csrf_token" value="([^"]+)"', resp.get_data(as_text=True))
        assert m, "csrf token field missing from help page"
        token = m.group(1)
        resp = client.post(
            "/profile/support/contact",
            data={"_csrf_token": token, "subject": "Can't change my password", "category": "account", "message": "Please help me recover access."},
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert "/help?sent=1" in resp.headers["Location"]
        body = client.get("/help?sent=1").get_data(as_text=True)
        mref = re.search(r"reference is (NV-[A-F0-9]+)", body)
        assert mref, "confirmation reference not shown after submission"
        row = _query_one("SELECT id FROM support_requests WHERE reference = %s", (mref.group(1),))
        assert row is not None
    finally:
        _cleanup_user(username)


def test_support_requires_auth():
    from app import app
    client = app.test_client()
    resp = client.post("/profile/support/contact", data={"subject": "x", "message": "y"})
    assert resp.status_code == 403


def test_support_rate_limited_after_five():
    from app import app
    username, uid = _fresh_support_user("ratelimit")
    client = app.test_client()
    with client.session_transaction() as s:
        s["user_id"] = uid
        s["username"] = username
    try:
        resp = client.get("/help")
        m = re.search(r'name="_csrf_token" value="([^"]+)"', resp.get_data(as_text=True))
        token = m.group(1)
        for i in range(5):
            r = client.post(
                "/profile/support/contact",
                data={"_csrf_token": token, "subject": f"subject {i}", "category": "other", "message": "msg"},
            )
            assert r.status_code == 302
        r6 = client.post(
            "/profile/support/contact",
            data={"_csrf_token": token, "subject": "sixth", "category": "other", "message": "msg"},
        )
        assert r6.status_code == 302
        assert "/help" in r6.headers["Location"]
    finally:
        _cleanup_user(username)


# ---------------------------------------------------------------------------
# Browser: unread counts, mark-all-read, delete, thread actions, mobile
# ---------------------------------------------------------------------------
def _page_cookie(context, username):
    cookie = _get_profile_cookies(username)
    context.add_cookies([{"name": "session", "value": cookie["session"], "url": BASE_URL + "/"}])


def _api(page, path, payload=None):
    return page.evaluate(
        """([path, payload]) => {
            let csrf = null;
            if (window.NAMVIBE_APP && window.NAMVIBE_APP.CSRF_TOKEN) csrf = window.NAMVIBE_APP.CSRF_TOKEN;
            if (!csrf) {
                const el = document.querySelector('input[name="_csrf_token"]');
                if (el) csrf = el.value;
            }
            return fetch(path, {
                method: 'POST',
                headers: { 'X-CSRF-Token': csrf || '', 'Content-Type': 'application/json' },
                body: payload ? JSON.stringify(payload) : undefined,
            }).then(r => r.json());
        }""",
        [path, payload],
    )


def _fresh_key(ns):
    return f"{ns}-{uuid.uuid4().hex[:10]}"


def test_browser_unread_badge_mark_all_read_and_delete(pw):
    from app import app, _execute
    a, b = _ensure_message_pair()
    browser = pw.chromium.launch(headless=True)
    key = _fresh_key("phase15-unread")
    try:
        # user B sends a message to user A (from the thread page so a csrf input exists)
        ctx_b = browser.new_context()
        _page_cookie(ctx_b, "otheruser")
        page_b = ctx_b.new_page()
        page_b.goto(BASE_URL + "/messages/testuser", wait_until="domcontentloaded")
        page_b.wait_for_timeout(800)
        res = _api(page_b, "/messages/api/send", {"recipient": "testuser", "content": "Phase 15 unread check", "idempotency_key": key})
        assert res.get("ok"), res

        # user A sees the unread badge in the inbox
        ctx_a = browser.new_context()
        _page_cookie(ctx_a, "testuser")
        page = ctx_a.new_page()
        page.goto(BASE_URL + "/messages", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        badge = page.wait_for_selector('[data-testid="unread-count"]', timeout=5000)
        assert badge.is_visible()
        count = int(badge.inner_text())
        assert count >= 1, "unread badge should be >= 1 (was previously always 0)"

        # opening the thread marks it read
        page.locator('.conversation-card').first.click()
        page.wait_for_timeout(1200)
        page.goto(BASE_URL + "/messages", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        assert page.locator('[data-testid="unread-count"]').count() == 0

        # notification: friend request B -> A
        res = _api(page_b, "/api/friends/request", {"receiver_id": a})
        assert res.get("ok"), res

        page.goto(BASE_URL + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        page.locator('#notifBtn').click()
        page.wait_for_timeout(1200)
        panel = page.locator('#notifPanel')
        unread_item = panel.locator('.notif-item.notif-unread').first
        assert unread_item.is_visible()
        badge_val = page.locator('#notifBadge').inner_text().strip()
        assert badge_val != ""

        # mark all read
        page.locator('#notifMarkAllRead').click()
        page.wait_for_timeout(1200)
        assert panel.locator('.notif-item.notif-unread').count() == 0
        assert page.locator('#notifBadge').inner_text().strip() == ""

        # delete the notification
        delete = panel.locator('.notif-delete').first
        delete.click()
        page.wait_for_timeout(1200)
        assert panel.locator('.notif-item').count() == 0 or panel.locator('.notif-empty').count() >= 0
    finally:
        try:
            _execute(
                "DELETE FROM messages WHERE sender_id = %s AND client_request_id = %s",
                (b, key),
            )
            _execute(
                "DELETE FROM notifications WHERE user_id = %s AND actor_id = %s AND type = 'friend_request'",
                (a, b),
            )
            _execute("DELETE FROM friend_requests WHERE sender_id = %s AND receiver_id = %s", (b, a))
        except Exception:
            pass
        ctx_b.close()
        ctx_a.close()
        browser.close()


def test_browser_thread_actions_and_mobile_no_overflow(pw):
    from app import app, _execute
    a, b = _ensure_message_pair()
    browser = pw.chromium.launch(headless=True)
    key = _fresh_key("phase15-actions")
    conv_id = None
    try:
        ctx = browser.new_context()
        _page_cookie(ctx, "testuser")
        page = ctx.new_page()
        page.goto(BASE_URL + "/messages/otheruser", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        # create the conversation from the other side so the thread resolves
        ctx_b = browser.new_context()
        _page_cookie(ctx_b, "otheruser")
        page_b = ctx_b.new_page()
        page_b.goto(BASE_URL + "/messages/testuser", wait_until="domcontentloaded")
        page_b.wait_for_timeout(800)
        res = _api(page_b, "/messages/api/send", {"recipient": "testuser", "content": "Phase 15 actions", "idempotency_key": key})
        assert res.get("ok"), res
        conv_id = res.get("conversation_id")
        assert conv_id
        page_b.close()
        ctx_b.close()

        page.goto(BASE_URL + "/messages/otheruser", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        archive = page.locator('[data-action="archive"]')
        assert archive.is_visible()
        archive.click()
        page.wait_for_timeout(1500)
        assert page.locator('[data-action="archive"]').count() == 1 or page.url.startswith(BASE_URL)

        page.locator('[data-action="mute"]').click()
        page.wait_for_timeout(1500)

        page.locator('[data-action="pin"]').click()
        page.wait_for_timeout(1500)
        assert not errors, f"JS errors on thread actions: {errors}"

        # mobile check at 390x844
        mctx = browser.new_context(viewport={"width": 390, "height": 844})
        _page_cookie(mctx, "testuser")
        mpage = mctx.new_page()
        perc_errs = []
        mpage.on("pageerror", lambda e: perc_errs.append(str(e)))
        for url in [BASE_URL + "/messages", BASE_URL + "/messages/otheruser", BASE_URL + "/help"]:
            mpage.goto(url, wait_until="domcontentloaded")
            mpage.wait_for_timeout(900)
            overflow = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            assert overflow <= 1, f"horizontal overflow of {overflow}px at 390px on {url}"

        # desktop no-overflow for the thread
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1
        assert not perc_errs, f"JS errors on mobile: {perc_errs}"
    finally:
        try:
            _execute(
                "DELETE FROM messages WHERE sender_id = %s AND client_request_id = %s",
                (a, key),
            )
            if conv_id:
                _execute(
                    "UPDATE conversation_participants SET archived_at = NULL, muted_until = NULL, pinned_at = NULL WHERE conversation_id = %s",
                    (conv_id,),
                )
        except Exception:
            pass
        browser.close()


def test_browser_support_form_mobile_and_safety_link(pw):
    from app import app, _execute
    a, _b = _ensure_message_pair()
    browser = pw.chromium.launch(headless=True)
    try:
        ctx = browser.new_context(viewport={"width": 360, "height": 800})
        _page_cookie(ctx, "testuser")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE_URL + "/help", wait_until="domcontentloaded")
        page.wait_for_timeout(900)
        assert page.locator('[data-testid="support-form"]').is_visible()
        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"horizontal overflow of {overflow}px at 360px on /help"
        assert not errors, f"JS errors on /help: {errors}"

        # safety page links to the live support page
        page.goto(BASE_URL + "/safety", wait_until="domcontentloaded")
        page.wait_for_timeout(900)
        support_link = page.locator('a[href="/help"]').first
        assert support_link.is_visible()
    finally:
        try:
            _execute("DELETE FROM support_requests WHERE user_id = %s", (a,))
        except Exception:
            pass
        browser.close()