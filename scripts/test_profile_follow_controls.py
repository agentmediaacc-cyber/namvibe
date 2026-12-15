"""Follower consent, authorization, audience isolation, and browser journeys."""
import os
import uuid
import pytest
from playwright.sync_api import expect
from conftest import _EXPLICIT_TEST_DSN
from test_db_guard import validate_explicit_test_dsn


@pytest.fixture
def network():
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    from app import app, _db
    members = {}
    suffix = uuid.uuid4().hex[:8]
    for role in ("owner", "requester", "other"):
        username = "audit_follow_" + role + "_" + suffix
        with app.app_context(), _db() as conn:
            uid = conn.execute(
                "INSERT INTO users (username,email,password_hash,account_status,first_name,age,gender) "
                "VALUES (%s,%s,'local-demo-only','verified','Demo',25,'male') RETURNING id",
                (username, username + "@namvibe.local"),
            ).fetchone()[0]
            conn.execute("INSERT INTO profile_core (user_id,display_name,profile_status) VALUES (%s,%s,'active')",
                         (uid, "Demo " + role))
        client = app.test_client()
        token = uuid.uuid4().hex
        with client.session_transaction() as session:
            session.update(user_id=uid, username=username, avatar="", _csrf_token=token)
        members[role] = dict(id=uid, username=username, client=client, token=token)

    def query(sql, params=()):
        with app.app_context(), _db() as conn:
            cursor = conn.execute(sql, params)
            return cursor.fetchall() if cursor.description else []

    def post(role, path, values=None, json=True):
        member = members[role]
        return member["client"].post(path, data=dict(values or {}, _csrf_token=member["token"]),
                                      headers={"Accept": "application/json"} if json else {})

    def policy(value):
        from services.follow_service import set_follow_policy
        with app.app_context(), _db() as conn:
            set_follow_policy(conn, members["owner"]["id"], value)

    members.update(query=query, post=post, policy=policy)
    yield members
    with app.app_context(), _db() as conn:
        conn.execute("DELETE FROM users WHERE id=ANY(%s)", ([members[role]["id"] for role in ("owner", "requester", "other")],))


def request(network, role="requester"):
    return network["post"](role, "/profile/action/follow", {"target_id": network["owner"]["id"]})


def pending_id(network):
    return network["query"]("SELECT id FROM profile_follow_requests WHERE follower_id=%s AND following_id=%s",
                            (network["requester"]["id"], network["owner"]["id"]))[0][0]


def test_everyone_follow_and_idempotence(network):
    first = request(network)
    assert first.status_code == 200 and first.json["status"] == "followed"
    again = request(network)
    assert again.status_code == 200 and again.json["status"] == "already_following"
    assert network["query"]("SELECT COUNT(*) FROM profile_follows WHERE following_id=%s",
                            (network["owner"]["id"],))[0][0] == 1
    assert network["query"]("SELECT COUNT(*) FROM notifications WHERE user_id=%s AND actor_id=%s",
                            (network["owner"]["id"], network["requester"]["id"]))[0][0] == 1


def test_approval_requires_owner_and_never_grants_friend_media(network):
    from app import app, _db
    from services.privacy_service import can_view_field
    from services.friend_service import are_friends
    network["policy"]("approval")
    owner, requester = network["owner"]["id"], network["requester"]["id"]
    network["query"]("UPDATE profile_privacy_v2 SET photos_vis='friends' WHERE user_id=%s", (owner,))
    assert request(network).json["status"] == "requested"
    assert request(network).json["status"] == "requested"
    assert network["query"]("SELECT COUNT(*) FROM profile_follow_requests WHERE following_id=%s", (owner,))[0][0] == 1
    assert network["query"]("SELECT COUNT(*) FROM profile_follows WHERE following_id=%s", (owner,))[0][0] == 0
    request_id = pending_id(network)
    for role in ("requester", "other"):
        result = network["post"](role, f"/profile/action/follow-request/{request_id}/accept")
        assert result.status_code == 404
    with app.app_context(), _db() as conn:
        assert not are_friends(conn, requester, owner)
        assert not can_view_field(conn, owner, requester, "photos")
    result = network["post"]("owner", f"/profile/action/follow-request/{request_id}/accept")
    assert result.status_code == 200 and result.json["status"] == "accepted"
    assert not network["query"]("SELECT id FROM profile_follow_requests WHERE id=%s", (request_id,))
    with app.app_context(), _db() as conn:
        assert not are_friends(conn, requester, owner)
        assert not can_view_field(conn, owner, requester, "photos")
    assert network["query"]("SELECT COUNT(*) FROM profile_follows WHERE following_id=%s", (owner,))[0][0] == 1


def test_owner_decline_and_requester_cancel_are_scoped(network):
    network["policy"]("approval")
    assert request(network).status_code == 200
    request_id = pending_id(network)
    assert network["post"]("other", "/profile/action/unfollow", {"target_id": network["owner"]["id"]}).status_code == 200
    assert pending_id(network) == request_id
    assert network["post"]("owner", f"/profile/action/follow-request/{request_id}/decline").json["status"] == "declined"
    assert not network["query"]("SELECT id FROM profile_follow_requests WHERE id=%s", (request_id,))
    assert request(network).status_code == 200
    assert network["post"]("requester", "/profile/action/unfollow", {"target_id": network["owner"]["id"]}).json["unfollowed"]
    assert not network["query"]("SELECT id FROM profile_follow_requests WHERE follower_id=%s", (network["requester"]["id"],))
    assert not network["query"]("SELECT id FROM profile_follows WHERE follower_id=%s", (network["requester"]["id"],))


def test_nobody_rejects_new_requests_clears_pending_and_keeps_existing(network):
    assert request(network).status_code == 200
    network["policy"]("approval")
    assert request(network, "other").json["status"] == "requested"
    network["policy"]("nobody")
    assert not network["query"]("SELECT id FROM profile_follow_requests WHERE following_id=%s", (network["owner"]["id"],))
    assert request(network, "other").status_code == 403
    assert len(network["query"]("SELECT id FROM profile_follows WHERE following_id=%s", (network["owner"]["id"],))) == 1
    from app import app, _db
    from services.profile_service import follow_user
    with app.app_context(), _db() as conn:
        assert follow_user(conn, network["other"]["id"], network["owner"]["id"]) == (False, "not_allowed")


def test_remove_follower_only_removes_owners_incoming_relationship(network):
    assert request(network).status_code == 200
    assert network["post"]("requester", "/profile/action/follow", {"target_id": network["other"]["id"]}).status_code == 200
    result = network["post"]("owner", "/profile/action/remove-follower", {"target_id": network["requester"]["id"]})
    assert result.status_code == 200 and result.json["removed"]
    assert not network["query"]("SELECT id FROM profile_follows WHERE following_id=%s", (network["owner"]["id"],))
    assert len(network["query"]("SELECT id FROM profile_follows WHERE following_id=%s", (network["other"]["id"],))) == 1


@pytest.mark.parametrize("direction", ["owner", "requester"])
def test_both_block_directions_deny_follow_and_acceptance(network, direction):
    network["policy"]("approval")
    assert request(network).status_code == 200
    request_id = pending_id(network)
    blocker = network[direction]["id"]
    blocked = network["requester" if direction == "owner" else "owner"]["id"]
    network["query"]("INSERT INTO profile_blocked (blocker_id,blocked_id) VALUES (%s,%s)", (blocker, blocked))
    assert request(network).status_code == 403
    assert network["post"]("owner", f"/profile/action/follow-request/{request_id}/accept").status_code == 404
    assert not network["query"]("SELECT id FROM profile_follows WHERE following_id=%s", (network["owner"]["id"],))
    incoming = network["owner"]["client"].get("/profile/connections?tab=followers")
    assert incoming.status_code == 200
    assert str(request_id).encode() not in incoming.data


@pytest.mark.parametrize("target", ["self", "missing", "suspended", "private"])
def test_unavailable_targets_cannot_be_followed(network, target):
    target_id = network["owner"]["id"]
    if target == "self":
        target_id = network["requester"]["id"]
    elif target == "missing":
        target_id = 2147483647
    elif target == "suspended":
        network["query"]("UPDATE users SET account_status='suspended' WHERE id=%s", (target_id,))
    else:
        network["policy"]("everyone")
        network["query"]("UPDATE profile_privacy_v2 SET profile_visibility='nobody' WHERE user_id=%s", (target_id,))
    assert network["post"]("requester", "/profile/action/follow", {"target_id": target_id}).status_code == 403
    denied_html = network["post"]("requester", "/profile/action/follow", {"target_id": target_id}, json=False)
    assert denied_html.status_code == 302 and denied_html.headers["Location"] == "/profile"
    assert not network["query"]("SELECT id FROM profile_follows WHERE follower_id=%s", (network["requester"]["id"],))


def test_privacy_policy_and_media_audiences_save_and_reject_invalid(network):
    values = dict(follow_policy="approval", profile_visibility="members", photos_vis="friends",
                  videos_vis="nobody", stories_vis="matches", voice_intro_vis="members",
                  allow_messages="matches", show_age="on", searchable="on")
    result = network["post"]("owner", "/profile/privacy", values, json=False)
    assert result.status_code == 302
    row = network["query"]("SELECT follow_policy,profile_visibility,photos_vis,videos_vis,stories_vis,voice_intro_vis "
                          "FROM profile_privacy_v2 WHERE user_id=%s", (network["owner"]["id"],))[0]
    assert row == ("approval", "members", "friends", "nobody", "matches", "members")
    page = network["owner"]["client"].get("/profile/privacy")
    assert page.status_code == 200 and b'value="approval" selected' in page.data
    result = network["post"]("owner", "/profile/privacy", dict(values, follow_policy="invalid", photos_vis="public"), json=False)
    assert result.status_code == 422
    assert network["query"]("SELECT follow_policy,photos_vis FROM profile_privacy_v2 WHERE user_id=%s", (network["owner"]["id"],))[0] == ("approval", "friends")


def test_follow_mutations_require_csrf(network):
    client = network["requester"]["client"]
    result = client.post("/profile/action/follow", data={"target_id": network["owner"]["id"]}, headers={"Accept": "application/json"})
    assert result.status_code in (400, 403)
    assert not network["query"]("SELECT id FROM profile_follows WHERE follower_id=%s", (network["requester"]["id"],))


@pytest.fixture
def pages(network, pw):
    base = os.getenv("BASE_URL", "http://127.0.0.1:55441")
    browser = pw.chromium.launch()
    contexts, result, errors = [], {}, []
    for role in ("owner", "requester"):
        context = browser.new_context(viewport={"width": 390, "height": 844})
        context.add_cookies([{"name": "session", "value": network[role]["client"].get_cookie("session").value, "url": base}])
        page = context.new_page()
        page.set_default_timeout(10000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        contexts.append(context)
        result[role] = page
    result["base"] = base
    yield result
    assert not errors, errors
    for context in contexts:
        context.close()
    browser.close()


def test_browser_request_accept_remove_and_cancel(network, pages):
    owner, visitor, base = pages["owner"], pages["requester"], pages["base"]
    owner.goto(base + "/profile/privacy", wait_until="domcontentloaded")
    owner.locator("#follow_policy").select_option("approval")
    owner.locator("#photos_vis").select_option("friends")
    owner.get_by_role("button", name="Save Privacy", exact=True).click()
    expect(owner.locator("#follow_policy")).to_have_value("approval")
    visitor.goto(base + "/profile/@" + network["owner"]["username"], wait_until="domcontentloaded")
    visitor.get_by_role("button", name="Request to follow", exact=True).click()
    expect(visitor.get_by_role("button", name="Cancel request", exact=True)).to_be_visible()
    owner.goto(base + "/profile/connections?tab=followers", wait_until="domcontentloaded")
    owner.locator("[data-follow-request-id]").get_by_role("button", name="Accept", exact=True).click()
    expect(owner.locator("[data-follow-request-id]")).to_have_count(0)
    expect(owner.locator('[data-member-id="' + str(network["requester"]["id"]) + '"]')).to_be_visible()
    visitor.reload(wait_until="domcontentloaded")
    expect(visitor.get_by_role("button", name="Unfollow", exact=True)).to_be_visible()
    owner.get_by_role("button", name="Remove follower", exact=True).click()
    expect(owner.locator('[data-member-id="' + str(network["requester"]["id"]) + '"]')).to_have_count(0)
    visitor.reload(wait_until="domcontentloaded")
    visitor.get_by_role("button", name="Request to follow", exact=True).click()
    visitor.goto(base + "/profile/connections?tab=following", wait_until="domcontentloaded")
    visitor.get_by_role("button", name="Cancel request", exact=True).click()
    expect(visitor.locator("[data-follow-request-id]")).to_have_count(0)
    assert not network["query"]("SELECT id FROM profile_follow_requests WHERE follower_id=%s", (network["requester"]["id"],))


def test_browser_nobody_and_responsive_privacy_connections(network, pages):
    owner, visitor, base = pages["owner"], pages["requester"], pages["base"]
    owner.goto(base + "/profile/privacy", wait_until="domcontentloaded")
    owner.locator("#follow_policy").select_option("nobody")
    owner.get_by_role("button", name="Save Privacy", exact=True).click()
    visitor.goto(base + "/profile/@" + network["owner"]["username"], wait_until="domcontentloaded")
    expect(visitor.get_by_role("button", name="Follows unavailable", exact=True)).to_be_disabled()
    for width, height in [(390, 844), (768, 1024), (1440, 1000)]:
        owner.set_viewport_size({"width": width, "height": height})
        for path in ("/profile/privacy", "/profile/connections?tab=followers", "/profile/connections?tab=following", "/profile/connections?tab=requests"):
            owner.goto(base + path, wait_until="domcontentloaded")
            assert not owner.evaluate("document.documentElement.scrollWidth > innerWidth + 1"), (width, path)


def test_browser_report_opens_closes_and_keeps_keyboard_focus_without_submission(network, pages):
    page, base = pages["requester"], pages["base"]
    page.goto(base + "/profile/@" + network["owner"]["username"], wait_until="domcontentloaded")
    modal = page.locator("#report-modal")
    expect(modal).to_be_hidden()
    more = page.locator("summary[aria-label='More profile actions']")
    more.click()
    page.get_by_role("button", name="Report", exact=True).click()
    expect(modal).to_be_visible()
    expect(modal.locator("#report-reason")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(modal.get_by_role("button", name="Submit report", exact=True)).to_be_focused()
    page.keyboard.press("Tab")
    expect(modal.locator("#report-reason")).to_be_focused()
    modal.get_by_role("button", name="Cancel", exact=True).click()
    expect(modal).to_be_hidden()
    expect(more).to_be_focused()
    more.click()
    page.get_by_role("button", name="Report", exact=True).click()
    page.keyboard.press("Escape")
    expect(modal).to_be_hidden()
    expect(more).to_be_focused()


def test_legacy_requester_is_visible_and_approvable_but_unverified_signup_is_denied(network):
    from app import app, _db
    from services.follow_service import get_follow_requests, request_follow

    owner = network["owner"]["id"]
    legacy = network["requester"]["id"]
    unverified = network["other"]["id"]
    network["policy"]("approval")
    network["query"]("UPDATE users SET account_status='registered' WHERE id=%s", (legacy,))
    assert not network["query"]("SELECT user_id FROM registration_account WHERE user_id=%s", (legacy,))
    assert request(network).json["status"] == "requested"
    request_id = pending_id(network)
    with app.app_context(), _db() as conn:
        incoming = get_follow_requests(conn, owner)
        assert any(item["id"] == legacy and item["request_id"] == str(request_id) for item in incoming)
    page = network["owner"]["client"].get("/profile/connections?tab=followers")
    assert page.status_code == 200 and str(request_id).encode() in page.data
    accepted = network["post"]("owner", f"/profile/action/follow-request/{request_id}/accept")
    assert accepted.status_code == 200 and accepted.json["status"] == "accepted"

    network["query"]("UPDATE users SET account_status='registered' WHERE id=%s", (unverified,))
    network["query"](
        "INSERT INTO registration_account (user_id,date_of_birth,age_at_registration) "
        "VALUES (%s,DATE '2000-01-01',26)", (unverified,)
    )
    with app.app_context(), _db() as conn:
        assert request_follow(conn, unverified, owner) == (False, "unavailable")
        assert not any(item["id"] == unverified for item in get_follow_requests(conn, owner))
    assert not network["query"](
        "SELECT id FROM profile_follow_requests WHERE follower_id=%s AND following_id=%s",
        (unverified, owner),
    )
    assert not network["query"](
        "SELECT id FROM profile_follows WHERE follower_id=%s AND following_id=%s",
        (unverified, owner),
    )


def test_connections_are_visible_without_posts_and_respect_blocks(network):
    owner, reader, other = (network[k]["id"] for k in ("owner","requester","other"))
    query = network["query"]
    query("INSERT INTO friends (user_one,user_two) VALUES (LEAST(%s,%s),GREATEST(%s,%s))",
          (reader,owner,reader,owner))
    query("INSERT INTO profile_follows (follower_id,following_id) VALUES (%s,%s)", (reader,other))
    client = network["requester"]["client"]
    for tab,expected,absent in (("friends",owner,other),("following",other,owner)):
        html = client.get("/?feed="+tab).get_data(as_text=True)
        assert html.count(f'data-person="{expected}"') == 1
        assert f'data-person="{absent}"' not in html
        directory = client.get("/profile/connections?tab="+tab).get_data(as_text=True)
        assert f'data-member-id="{expected}"' in directory
        assert f'data-member-id="{absent}"' not in directory
        empty = client.get("/profile/connections",query_string={"tab":tab,"q":"no_user_matches_here"})
        assert b"No matching connections" in empty.data
    query("INSERT INTO profile_blocked (blocker_id,blocked_id) VALUES (%s,%s),(%s,%s)",
          (owner,reader,reader,other))
    for tab in ("friends","following"):
        assert b'data-person="' not in client.get("/?feed="+tab).data
        assert b'data-member-id="' not in client.get("/profile/connections?tab="+tab).data
