"""Profile form persistence and real-browser journeys, against an explicit local DB."""
import os
import uuid

import pytest
from playwright.sync_api import expect
from werkzeug.datastructures import MultiDict

from conftest import _EXPLICIT_TEST_DSN
from test_db_guard import validate_explicit_test_dsn


@pytest.fixture
def member():
    validate_explicit_test_dsn(_EXPLICIT_TEST_DSN)
    from app import app, _db
    username = "audit_forms_" + uuid.uuid4().hex[:10]
    with app.app_context(), _db() as conn:
        uid = conn.execute(
            "INSERT INTO users (username,email,password_hash,account_status,first_name,age,gender,bio) "
            "VALUES (%s,%s,'local-demo-only','verified','Audit',25,'male','Original bio') RETURNING id",
            (username, username + "@namvibe.local"),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO profile_core (user_id,display_name,profile_status) VALUES (%s,'Audit member','active')",
            (uid,),
        )
    client = app.test_client()
    token = uuid.uuid4().hex
    with client.session_transaction() as session:
        session["user_id"] = uid
        session["username"] = username
        session["avatar"] = ""
        session["_csrf_token"] = token

    def query(sql, params=()):
        with app.app_context(), _db() as conn:
            result = conn.execute(sql, params)
            return result.fetchall() if result.description else []

    def post(path, values=None):
        data = MultiDict(values or {})
        data["_csrf_token"] = token
        return client.post(path, data=data)

    yield dict(uid=uid, username=username, client=client, token=token, query=query, post=post)
    with app.app_context(), _db() as conn:
        conn.execute("DELETE FROM users WHERE id=%s", (uid,))


def test_edit_saves_and_clears_every_optional_group(member):
    q, uid = member["query"], member["uid"]
    gid = q("SELECT id FROM ref_relationship_goals ORDER BY id LIMIT 1")[0][0]
    iid = q("SELECT id FROM interests ORDER BY id LIMIT 1")[0][0]
    values = {
        "_profile_form": "full", "first_name": "Audit", "username": member["username"],
        "display_name": "A changed name", "bio": "A changed bio", "occupation": "Designer",
        "height_cm": "180", "weight_kg": "75", "pronouns": "they/them",
        "goals": str(gid), "interests": str(iid), "smoking": "occasionally",
        "drinking": "socially", "fitness_level": "active", "diet": "vegetarian",
        "pets": "dog", "has_children": "no", "wants_children": "open",
        "political_views": "moderate", "weekend_activities": "Walking",
        "min_age": "25", "max_age": "40", "max_distance_km": "80",
        "preferred_genders": "Female", "relationship_types": "Friends",
        "children_preference": "open", "mbti": "INFJ", "love_language": "quality_time",
        "attachment_style": "secure", "communication_style": "direct",
        "social_instagram": "https://www.instagram.com/namvibe_demo",
    }
    result = member["post"]("/profile/edit", values)
    assert result.status_code == 302, result.data[:500]
    assert q("SELECT display_name,occupation,height_cm,weight_kg FROM profile_core WHERE user_id=%s", (uid,))[0] == ("A changed name", "Designer", 180, 75)
    assert q("SELECT smoking,has_children,wants_children FROM profile_lifestyle WHERE user_id=%s", (uid,))[0] == ("occasionally", False, "open")
    assert q("SELECT love_language,attachment_style FROM profile_personality WHERE user_id=%s", (uid,))[0] == ("quality_time", "secure")
    assert q("SELECT children_preference FROM profile_looking_for WHERE user_id=%s", (uid,))[0][0] == ["open"]
    assert len(q("SELECT 1 FROM profile_goals WHERE user_id=%s", (uid,))) == 1
    assert len(q("SELECT 1 FROM user_interests WHERE user_id=%s", (uid,))) == 1
    cleared = {key: "" for key in values if key not in {"_profile_form", "username", "first_name", "goals", "interests", "preferred_genders", "relationship_types", "children_preference"}}
    cleared.update(_profile_form="full", first_name="Audit", username=member["username"])
    assert member["post"]("/profile/edit", cleared).status_code == 302
    assert q("SELECT display_name,occupation,height_cm,weight_kg FROM profile_core WHERE user_id=%s", (uid,))[0] == ("", "", None, None)
    assert q("SELECT smoking,has_children,wants_children FROM profile_lifestyle WHERE user_id=%s", (uid,))[0] == (None, None, None)
    assert q("SELECT love_language,attachment_style FROM profile_personality WHERE user_id=%s", (uid,))[0] == (None, None)
    assert q("SELECT min_age,max_age,preferred_genders,relationship_types,children_preference FROM profile_looking_for WHERE user_id=%s", (uid,))[0] == (None, None, None, None, None)
    for table in ("profile_goals", "user_interests", "profile_social_links"):
        assert q("SELECT 1 FROM " + table + " WHERE user_id=%s", (uid,)) == []


@pytest.mark.parametrize("values,error_text", [
    ({"username": "!"}, b"Username must be"),
    ({"first_name": ""}, b"Enter your first name"),
    ({"age": "17"}, b"Age must be"),
    ({"height_cm": "abc"}, b"Height cm must be"),
    ({"weight_kg": "501"}, b"Weight kg must be"),
    ({"max_distance_km": "0"}, b"Max distance km must be"),
    ({"min_age": "45", "max_age": "25"}, b"Maximum age must"),
    ({"children_preference": "anybody"}, b"Choose valid children preference"),
    ({"smoking": "invalid"}, b"Choose a valid smoking"),
    ({"goals": "99999999"}, b"valid goals"),
    ({"interests": "abc"}, b"Choose valid interests"),
    ({"social_instagram": "javascript:alert(1)"}, b"complete http"),
])
def test_invalid_edit_keeps_entries_and_does_not_partially_save(member, values, error_text):
    result = member["post"]("/profile/edit", dict(bio="Unsaved draft", **values))
    assert result.status_code == 422
    assert error_text in result.data
    assert b"Unsaved draft" in result.data
    assert b"Profile updated!" not in result.data
    assert member["query"]("SELECT bio FROM users WHERE id=%s", (member["uid"],))[0][0] == "Original bio"


def test_partial_edit_preserves_unsubmitted_values(member):
    q, uid = member["query"], member["uid"]
    q("UPDATE profile_core SET occupation='Keep this' WHERE user_id=%s", (uid,))
    assert member["post"]("/profile/edit", {"bio": "Only the bio changed"}).status_code == 302
    assert q("SELECT first_name,bio FROM users WHERE id=%s", (uid,))[0] == ("Audit", "Only the bio changed")
    assert q("SELECT occupation FROM profile_core WHERE user_id=%s", (uid,))[0][0] == "Keep this"


def test_onboarding_photo_round_trip_then_finish_persists(member):
    result = member["post"]("/profile/onboarding", {"action": "photo", "display_name": "Photo draft", "bio": "Saved before media"})
    assert result.status_code == 302
    assert result.headers["Location"] == "/profile/media?next=/profile/onboarding"
    uid, q = member["uid"], member["query"]
    assert q("SELECT display_name FROM profile_core WHERE user_id=%s", (uid,))[0][0] == "Photo draft"
    assert not any(row[0] for row in q("SELECT completed FROM profile_onboarding WHERE user_id=%s", (uid,)))
    assert member["post"]("/profile/onboarding", {"action": "finish", "display_name": "Finished", "bio": ""}).status_code == 302
    assert q("SELECT completed FROM profile_onboarding WHERE user_id=%s", (uid,))[0][0] is True
    assert q("SELECT bio FROM users WHERE id=%s", (uid,))[0][0] == ""
    home = member["client"].get("/")
    assert home.status_code == 200
    assert b"Continue setup" not in home.data
    assert b"Finish your profile" not in home.data


def test_onboarding_skip_completes_without_replacing_details(member):
    result = member["post"]("/profile/onboarding", {"action": "skip", "display_name": "Ignored", "bio": "Ignored"})
    assert result.status_code == 302
    q, uid = member["query"], member["uid"]
    assert q("SELECT completed FROM profile_onboarding WHERE user_id=%s", (uid,))[0][0] is True
    assert q("SELECT bio FROM users WHERE id=%s", (uid,))[0][0] == "Original bio"
    assert q("SELECT display_name FROM profile_core WHERE user_id=%s", (uid,))[0][0] == "Audit member"


def test_onboarding_invalid_action_or_long_content_does_not_finish(member):
    for values in ({"action": "unknown"}, {"action": "finish", "display_name": "x" * 101}):
        result = member["post"]("/profile/onboarding", values)
        assert result.status_code == 422
    assert not any(row[0] for row in member["query"]("SELECT completed FROM profile_onboarding WHERE user_id=%s", (member["uid"],)))


def test_prompt_create_update_delete_and_ownership(member):
    result = member["post"]("/profile/api/prompt", {"prompt_text": "My ideal weekend", "answer": "A long walk"})
    assert result.status_code == 200
    prompt_id = result.json["prompt_id"]
    assert member["post"]("/profile/api/prompt", {"prompt_id": str(prompt_id), "prompt_text": "My ideal weekend", "answer": "A long walk and coffee"}).json["prompt_id"] == prompt_id
    assert member["query"]("SELECT answer FROM profile_prompts WHERE user_id=%s", (member["uid"],)) == [("A long walk and coffee",)]
    assert member["post"]("/profile/api/prompt", {"prompt_id": "2147483647", "prompt_text": "No", "answer": "No"}).status_code == 404
    deleted = member["client"].delete("/profile/api/prompt/" + str(prompt_id), headers={"X-CSRF-Token": member["token"]})
    assert deleted.status_code == 200 and deleted.json["ok"]
    assert not member["query"]("SELECT id FROM profile_prompts WHERE user_id=%s", (member["uid"],))


def test_prompt_limit_enforced_by_server(member):
    for index in range(8):
        assert member["post"]("/profile/api/prompt", {"prompt_text": "Question " + str(index), "answer": "Demo answer"}).status_code == 200
    result = member["post"]("/profile/api/prompt", {"prompt_text": "Ninth", "answer": "Must not be saved"})
    assert result.status_code == 400
    assert len(member["query"]("SELECT id FROM profile_prompts WHERE user_id=%s", (member["uid"],))) == 8


@pytest.fixture
def browser_page(member, pw):
    base = os.environ.get("BASE_URL", "http://127.0.0.1:55441")
    browser = pw.chromium.launch()
    context = browser.new_context(viewport={"width": 390, "height": 844})
    cookie = member["client"].get_cookie("session")
    context.add_cookies([{"name": "session", "value": cookie.value, "url": base}])
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    yield page, base
    assert not errors, errors
    context.close()
    browser.close()


def test_browser_edit_save_reopen_and_clear_persisted_options(member, browser_page):
    page, base = browser_page
    page.goto(base + "/profile/edit", wait_until="domcontentloaded")
    page.locator("#display_name").fill("Demo form member")
    page.locator("summary").filter(has_text="More about you").click()
    page.locator("#has_children").select_option("no")
    page.locator("#smoking").select_option("occasionally")
    page.locator("#love_language").select_option("quality_time")
    page.get_by_role("button", name="Save Changes", exact=True).click()
    page.wait_for_url(base + "/profile")
    page.goto(base + "/profile/edit", wait_until="domcontentloaded")
    expect(page.locator("#display_name")).to_have_value("Demo form member")
    expect(page.locator("#has_children")).to_have_value("no")
    expect(page.locator("#smoking")).to_have_value("occasionally")
    expect(page.locator("#love_language")).to_have_value("quality_time")
    page.locator("summary").filter(has_text="More about you").click()
    page.locator("#smoking").select_option("")
    page.locator("#has_children").select_option("")
    page.locator("#love_language").select_option("")
    page.get_by_role("button", name="Save Changes", exact=True).click()
    page.wait_for_url(base + "/profile")
    assert member["query"]("SELECT smoking,has_children FROM profile_lifestyle WHERE user_id=%s", (member["uid"],))[0] == (None, None)


def test_browser_prompt_repeated_save_and_remove(member, browser_page):
    page, base = browser_page
    page.goto(base + "/profile/edit", wait_until="domcontentloaded")
    page.locator("summary").filter(has_text="Icebreaker prompts").click()
    page.get_by_role("button", name="+ Add prompt", exact=True).click()
    card = page.locator(".prompt-edit-card").last
    card.locator('[data-field="prompt_text"]').fill("My weekend")
    card.locator('[data-field="answer"]').fill("Coffee")
    card.get_by_role("button", name="Save", exact=True).click()
    expect(card.locator(".prompt-status")).to_have_text("Saved.")
    first_id = card.get_attribute("data-prompt-id")
    assert first_id
    card.locator('[data-field="answer"]').fill("Coffee and walks")
    card.get_by_role("button", name="Save", exact=True).click()
    expect(card.locator(".prompt-status")).to_have_text("Saved.")
    assert card.get_attribute("data-prompt-id") == first_id
    assert member["query"]("SELECT answer FROM profile_prompts WHERE user_id=%s", (member["uid"],)) == [("Coffee and walks",)]
    card.get_by_role("button", name="Remove", exact=True).click()
    expect(page.locator(".prompt-edit-card")).to_have_count(0)
    assert member["query"]("SELECT id FROM profile_prompts WHERE user_id=%s", (member["uid"],)) == []
    page.reload(wait_until="domcontentloaded")
    expect(page.locator(".prompt-edit-card")).to_have_count(0)


@pytest.mark.parametrize("action", ["finish", "skip"])
def test_browser_short_setup_finishes_and_stays_finished(member, browser_page, action):
    page, base = browser_page
    page.goto(base + "/profile/onboarding", wait_until="domcontentloaded")
    expect(page.locator("#setupForm")).to_be_visible()
    if action == "finish":
        page.locator("#name").fill("Finished on mobile")
        page.locator("#bio").fill("A short setup works.")
    page.locator('button[name="action"][value="' + action + '"]').click()
    page.wait_for_url(base + "/")
    assert member["query"]("SELECT completed FROM profile_onboarding WHERE user_id=%s", (member["uid"],))[0][0] is True
    expect(page.get_by_text("Finish your profile", exact=True)).to_have_count(0)
    page.reload(wait_until="domcontentloaded")
    expect(page.get_by_text("Continue setup", exact=True)).to_have_count(0)
    if action == "finish":
        assert member["query"]("SELECT bio FROM users WHERE id=%s", (member["uid"],))[0][0] == "A short setup works."


def test_browser_deep_link_validation_and_menu_keyboard(browser_page):
    page, base = browser_page
    page.goto(base + "/profile/edit#height_cm", wait_until="domcontentloaded")
    expect(page.locator("#height_cm")).to_be_focused()
    assert page.locator("#height_cm").evaluate("el => el.closest('details').open")
    page.locator("#height_cm").fill("30")
    page.locator("#height_cm").evaluate("el => el.closest('details').open = false")
    page.get_by_role("button", name="Save Changes", exact=True).click()
    expect(page.locator("#height_cm")).to_be_focused()
    assert page.locator("#height_cm").evaluate("el => el.closest('details').open")
    page.goto(base + "/profile#setup-menu", wait_until="domcontentloaded")
    panel = page.locator("[data-command-center]")
    expect(panel).to_be_visible()
    close = panel.locator("[data-command-center-close]")
    expect(close).to_be_focused()
    page.keyboard.press("Shift+Tab")
    assert panel.evaluate("el => el.contains(document.activeElement)")
    page.keyboard.press("Tab")
    expect(close).to_be_focused()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(page.locator("[data-command-center-open]").first).to_be_focused()
    assert not page.url.endswith("#setup-menu")
    triggers = page.locator("[data-command-center-open]")
    for index in range(triggers.count()):
        triggers.nth(index).click()
        expect(panel).to_be_visible()
        page.keyboard.press("Escape")
        expect(triggers.nth(index)).to_be_focused()


def test_browser_tabs_keyboard_and_reload(browser_page):
    page, base = browser_page
    page.goto(base + "/profile", wait_until="domcontentloaded")
    tabs = page.locator(".profile-nav__tab")
    assert tabs.count() >= 2
    tabs.nth(1).click()
    selected = tabs.nth(1).get_attribute("href")
    expect(tabs.nth(1)).to_have_attribute("aria-selected", "true")
    expect(page.locator(selected)).to_be_visible()
    assert page.locator('[role="tabpanel"]:visible').count() == 1
    page.reload(wait_until="domcontentloaded")
    expect(tabs.nth(1)).to_have_attribute("aria-selected", "true")
    tabs.nth(1).focus()
    page.keyboard.press("ArrowRight")
    expect(tabs.nth(2 if tabs.count() > 2 else 0)).to_be_focused()
    assert page.locator('[role="tabpanel"]:visible').count() == 1
    page.keyboard.press("Home")
    expect(tabs.first).to_be_focused()
    expect(tabs.first).to_have_attribute("aria-selected", "true")
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")


def test_browser_member_navigation_keeps_authenticated_home(browser_page):
    page, base = browser_page
    page.goto(base + "/profile", wait_until="domcontentloaded")
    for label, path in (("Home", "/"), ("Discover", "/matches"),
                        ("Create", "/posts/composer"), ("Chats", "/messages"),
                        ("Profile", "/profile")):
        nav = page.locator(".member-bottom-nav")
        expect(nav).to_be_visible()
        nav.get_by_role("link", name=label, exact=True).click()
        page.wait_for_url(base + path)
        expect(page.locator(".member-bottom-nav").get_by_role("link", name=label, exact=True)).to_have_attribute("aria-current", "page")
        assert not page.locator('a[href="/auth/login"]:visible, a[href="/auth/register"]:visible').count()
        assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
