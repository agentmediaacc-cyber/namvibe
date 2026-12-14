"""Bounded publish/delete and local clipboard/QR journeys on disposable accounts."""
from urllib.parse import urlparse
import os
import re
import uuid

import pytest
from playwright.sync_api import expect
from test_profile_follow_controls import network


@pytest.fixture
def journey_pages(network, pw):
    base = os.getenv("BASE_URL", "http://127.0.0.1:55441")
    browser = pw.chromium.launch()
    contexts, pages, errors = [], {}, []
    for role in ("owner", "requester"):
        context = browser.new_context(viewport={"width": 390, "height": 844},
                                      permissions=["clipboard-read", "clipboard-write"])
        context.add_cookies([{"name": "session", "value": network[role]["client"].get_cookie("session").value, "url": base}])
        page = context.new_page()
        page.set_default_timeout(12000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        contexts.append(context)
        pages[role] = page
    pages["base"] = base
    yield pages
    assert not errors, errors
    for context in contexts:
        context.close()
    browser.close()


def test_publish_from_profile_visible_on_profile_and_home_then_delete(network, journey_pages):
    page, visitor, base = journey_pages["owner"], journey_pages["requester"], journey_pages["base"]
    content = "Disposable NamVibe profile journey " + uuid.uuid4().hex
    page.goto(base + "/profile", wait_until="domcontentloaded")
    page.locator(".member-bottom-nav").get_by_role("link", name="Create", exact=True).click()
    page.wait_for_url(base + "/posts/composer")
    page.get_by_test_id("composer-textarea").fill(content)
    page.get_by_test_id("composer-visibility").select_option("public")
    with page.expect_response(lambda response: response.url == base + "/api/posts/create" and response.request.method == "POST") as published:
        page.get_by_test_id("composer-submit").click()
    assert published.value.status == 201, published.value.text()
    page.wait_for_url(re.compile(re.escape(base) + r"/posts/\d+$"))
    post_id = int(urlparse(page.url).path.rsplit("/", 1)[1])
    assert network["query"]("SELECT content,user_id FROM posts WHERE id=%s", (post_id,))[0] == (content, network["owner"]["id"])
    expect(page.locator(".post-detail__content")).to_have_text(content)
    expect(page.get_by_test_id("post-delete")).to_be_visible()

    page.locator(".member-bottom-nav").get_by_role("link", name="Profile", exact=True).click()
    page.wait_for_url(base + "/profile")
    expect(page.locator("#posts").get_by_text(content, exact=True)).to_be_visible()
    page.locator(".member-bottom-nav").get_by_role("link", name="Home", exact=True).click()
    page.wait_for_url(base + "/")
    expect(page.locator('[data-testid="homepage-post-card"]').get_by_text(content, exact=True)).to_be_visible()
    assert not page.locator('a[href="/auth/login"]:visible, a[href="/auth/register"]:visible').count()

    visitor.goto(base + "/posts/" + str(post_id), wait_until="domcontentloaded")
    expect(visitor.get_by_test_id("post-delete")).to_have_count(0)
    denied = visitor.request.post(base + "/api/posts/" + str(post_id) + "/delete",
                                  data={}, headers={"X-CSRF-Token": network["requester"]["token"]})
    assert denied.status == 400 and denied.json()["error"] == "not_owner"
    assert network["query"]("SELECT deleted_at FROM posts WHERE id=%s", (post_id,))[0][0] is None

    page.goto(base + "/posts/" + str(post_id), wait_until="domcontentloaded")
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_test_id("post-delete").click()
    expect(page.get_by_test_id("post-delete")).to_be_enabled()
    expect(page.locator(".post-detail__content")).to_have_text(content)
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(lambda response: response.url == base + "/api/posts/" + str(post_id) + "/delete") as deleted:
        page.get_by_test_id("post-delete").click()
    assert deleted.value.status == 200
    page.wait_for_url(base + "/profile#posts")
    expect(page.get_by_text(content, exact=True)).to_have_count(0)
    page.locator(".member-bottom-nav").get_by_role("link", name="Home", exact=True).click()
    page.wait_for_url(base + "/")
    expect(page.get_by_text(content, exact=True)).to_have_count(0)
    assert network["query"]("SELECT deleted_at FROM posts WHERE id=%s", (post_id,))[0][0] is not None
    page.goto(base + "/posts/" + str(post_id), wait_until="domcontentloaded")
    expect(page.get_by_text("Post not found.", exact=True)).to_be_visible()
    expect(page.get_by_text(content, exact=True)).to_have_count(0)


def test_profile_share_copies_only_public_link_and_qr_copy_matches(network, journey_pages):
    page, base = journey_pages["owner"], journey_pages["base"]
    page.goto(base + "/profile", wait_until="domcontentloaded")
    share = page.locator("[data-copy-url]")
    expected = share.get_attribute("data-copy-url")
    share.click()
    expect(share).to_have_text("Copied!")
    assert page.evaluate("navigator.clipboard.readText()") == expected
    parsed = urlparse(expected)
    assert parsed.path == "/profile/@" + network["owner"]["username"]
    assert not parsed.query and not parsed.fragment

    page.locator("[data-command-center-open]").first.click()
    page.locator("[data-command-center]").get_by_role("link", name="QR code", exact=True).click()
    page.wait_for_url(base + "/profile/qr")
    expect(page.get_by_test_id("qr-image").locator("svg")).to_be_visible()
    qr_url = page.get_by_test_id("qr-url").inner_text().strip()
    assert urlparse(qr_url).path == parsed.path
    assert not urlparse(qr_url).query and not urlparse(qr_url).fragment
    page.get_by_test_id("qr-copy-btn").click()
    expect(page.locator(".qr-copy-text")).to_have_text("Copied!")
    assert page.evaluate("navigator.clipboard.readText()") == qr_url
