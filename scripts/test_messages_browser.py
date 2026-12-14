import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from conftest import _get_profile_cookies, _ensure_message_pair

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")


def _auth_ctx(pw, viewport, username="testuser"):
    cookies = _get_profile_cookies(username)
    browser = pw.chromium.launch()
    context = browser.new_context(viewport=viewport)
    context.add_cookies([
        {"name": k, "value": v, "domain": "127.0.0.1", "path": "/"}
        for k, v in cookies.items()
    ])
    return browser, context


def _attach_browser_diagnostics(page):
    diagnostics = {"responses": [], "requests_failed": [], "console": [], "pageerrors": [], "send_mode": []}

    def on_response(resp):
        if resp.status >= 400:
            try:
                body = resp.text()
            except Exception:
                body = ""
            diagnostics["responses"].append(
                {
                    "url": resp.url,
                    "status": resp.status,
                    "method": resp.request.method,
                    "resource_type": resp.request.resource_type,
                    "body": body[:400],
                }
            )

    page.on("response", on_response)
    page.on(
        "requestfailed",
        lambda req: diagnostics["requests_failed"].append(
            {
                "url": req.url,
                "method": req.method,
                "resource_type": req.resource_type,
                "failure": req.failure.error_text if req.failure else "",
            }
        ),
    )
    page.on("pageerror", lambda exc: diagnostics["pageerrors"].append(str(exc)))
    page.on("console", lambda msg: diagnostics["console"].append(msg.text) if msg.type == "error" else None)
    return diagnostics


VIEWPORTS = {
    "desktop": {"width": 1440, "height": 1000},
    "mobile": {"width": 390, "height": 844},
}


def test_messages_inbox_and_thread_render(pw):
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"])
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + "/messages", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='conversation-list'], [data-testid='messages-empty']")
        assert page.locator("[data-testid='conversation-list'], [data-testid='messages-empty']").count() >= 1
        assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not diagnostics["pageerrors"], f"Page errors: {diagnostics['pageerrors']}"
        assert not diagnostics["console"], f"Console errors: {diagnostics['console']}"
        assert not diagnostics["responses"], f"Failed responses: {diagnostics['responses']}"
    finally:
        context.close()
        browser.close()


def test_messages_thread_send_flow(pw):
    browser, context = _auth_ctx(pw, VIEWPORTS["desktop"])
    try:
        page = context.new_page()
        diagnostics = _attach_browser_diagnostics(page)
        r = page.goto(BASE + "/messages/otheruser", wait_until="domcontentloaded")
        assert r is not None and r.status == 200
        page.wait_for_selector("[data-testid='message-input']")
        page.wait_for_function("() => window.__messagesJoined === 'true'")
        page.locator("[data-testid='message-input']").fill("Hello from end-to-end test")
        page.locator("[data-testid='message-send']").click()
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll(\"[data-testid='message-status']\")).some(node => /Sent|Delivered|Read/.test(node.textContent || ''))"
        )
        assert page.locator("[data-testid='message-item']").count() >= 1
        assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
        assert not diagnostics["pageerrors"], f"Page errors: {diagnostics['pageerrors']}"
        assert not diagnostics["console"], f"Console errors: {diagnostics['console']} | Requests failed: {diagnostics['requests_failed']} | Responses: {diagnostics['responses']}"
        assert not diagnostics["responses"], f"Failed responses: {diagnostics['responses']} | Requests failed: {diagnostics['requests_failed']}"
        assert not diagnostics["requests_failed"], f"Request failures: {diagnostics['requests_failed']} | Responses: {diagnostics['responses']}"
    finally:
        context.close()
        browser.close()


def test_messages_live_realtime_flow(pw):
    _ensure_message_pair()
    browser_a, context_a = _auth_ctx(pw, VIEWPORTS["desktop"], "testuser")
    browser_b, context_b = _auth_ctx(pw, VIEWPORTS["desktop"], "otheruser")
    try:
        page_a = context_a.new_page()
        page_b = context_b.new_page()
        diag_a = _attach_browser_diagnostics(page_a)
        diag_b = _attach_browser_diagnostics(page_b)

        ra = page_a.goto(BASE + "/messages/otheruser", wait_until="domcontentloaded")
        rb = page_b.goto(BASE + "/messages/testuser", wait_until="domcontentloaded")
        assert ra is not None and ra.status == 200
        assert rb is not None and rb.status == 200
        page_a.wait_for_selector("[data-testid='message-input']")
        page_b.wait_for_selector("[data-testid='message-input']")
        convo_a = page_a.locator("[data-testid='message-thread']").get_attribute("data-conversation-id")
        convo_b = page_b.locator("[data-testid='message-thread']").get_attribute("data-conversation-id")
        assert convo_a == convo_b, f"Conversation mismatch: {convo_a} != {convo_b}"
        page_a.wait_for_function("() => document.querySelector('[data-testid=\"socket-status\"]')?.textContent?.includes('Connected')")
        page_b.wait_for_function("() => document.querySelector('[data-testid=\"socket-status\"]')?.textContent?.includes('Connected')", timeout=60000)
        page_a.wait_for_function("() => window.__messagesSocketTransport === 'websocket'")
        page_b.wait_for_function("() => window.__messagesSocketTransport === 'websocket'")
        page_a.wait_for_function("() => window.__messagesJoined === 'true'")
        page_b.wait_for_function("() => window.__messagesJoined === 'true'")
        page_a.wait_for_function("() => document.querySelector('[data-testid=\"presence-status\"]')?.textContent?.includes('Online')")

        baseline_b = page_b.locator("[data-testid='message-item']").count()
        page_a.locator("[data-testid='message-input']").fill("Realtime hello from A")
        page_a.locator("[data-testid='message-send']").click()
        try:
            page_b.wait_for_function(
                "(count) => document.querySelectorAll(\"[data-testid='message-item']\").length > count",
                arg=baseline_b,
            )
        except Exception as exc:
            current_count = page_b.locator("[data-testid='message-item']").count()
            diag_state_b = page_b.evaluate("window.__messagesDiagnostics || null")
            send_mode_a = page_a.evaluate("window.__messagesLastSendMode || ''")
            raise AssertionError(
                "Recipient did not receive the realtime message | "
                f"baseline={baseline_b} | "
                f"current={current_count} | "
                f"diag_a={diag_a} | diag_b={diag_b} | diag_state_b={diag_state_b} | "
                f"send_mode_a={send_mode_a}"
            ) from exc
        page_a.wait_for_function(
            "() => Array.from(document.querySelectorAll(\"[data-testid='message-status']\")).some(node => /Delivered|Read/.test(node.textContent || ''))"
        )
        page_b.locator("[data-testid='message-input']").fill("Typing from B")
        page_a.wait_for_function("() => document.querySelector('[data-testid=\"typing-status\"]')?.textContent?.includes('Typing')", timeout=60000)
        page_b.locator("[data-testid='message-send']").click()
        page_b.wait_for_function("() => Array.from(document.querySelectorAll('[data-testid=\"message-status\"]')).some(node => /Read/.test(node.textContent || ''))")
        page_b.close()
        page_a.wait_for_function("() => /Offline|Last seen/.test(document.querySelector('[data-testid=\"presence-status\"]')?.textContent || '')", timeout=90000)

        assert not diag_a["pageerrors"], f"Page errors A: {diag_a['pageerrors']}"
        assert not diag_b["pageerrors"], f"Page errors B: {diag_b['pageerrors']}"
        assert not diag_a["console"], f"Console errors A: {diag_a['console']} | Requests failed A: {diag_a['requests_failed']} | Responses A: {diag_a['responses']}"
        assert not diag_b["console"], f"Console errors B: {diag_b['console']} | Requests failed B: {diag_b['requests_failed']} | Responses B: {diag_b['responses']}"
        assert not diag_a["responses"], f"Failed responses A: {diag_a['responses']} | Requests failed A: {diag_a['requests_failed']}"
        assert not diag_b["responses"], f"Failed responses B: {diag_b['responses']} | Requests failed B: {diag_b['requests_failed']}"
        assert not diag_a["requests_failed"], f"Request failures A: {diag_a['requests_failed']} | Responses A: {diag_a['responses']}"
        assert not diag_b["requests_failed"], f"Request failures B: {diag_b['requests_failed']} | Responses B: {diag_b['responses']}"
        assert not page_a.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
    finally:
        context_a.close()
        context_b.close()
        browser_a.close()
        browser_b.close()


def test_messages_responsive(pw):
    for viewport in VIEWPORTS.values():
        browser, context = _auth_ctx(pw, viewport)
        try:
            page = context.new_page()
            diagnostics = _attach_browser_diagnostics(page)
            r = page.goto(BASE + "/messages", wait_until="domcontentloaded")
            assert r is not None and r.status == 200
            page.wait_for_selector("[data-testid='conversation-list'], [data-testid='messages-empty']")
            page.wait_for_function("() => window.__messagesJoined !== 'false'")
            assert not page.evaluate("document.body.scrollWidth > document.body.clientWidth + 2")
            assert not diagnostics["pageerrors"], f"Page errors: {diagnostics['pageerrors']}"
            assert not diagnostics["console"], f"Console errors: {diagnostics['console']} | Requests failed: {diagnostics['requests_failed']} | Responses: {diagnostics['responses']}"
            assert not diagnostics["responses"], f"Failed responses: {diagnostics['responses']} | Requests failed: {diagnostics['requests_failed']}"
            assert not diagnostics["requests_failed"], f"Request failures: {diagnostics['requests_failed']} | Responses: {diagnostics['responses']}"
        finally:
            context.close()
            browser.close()
