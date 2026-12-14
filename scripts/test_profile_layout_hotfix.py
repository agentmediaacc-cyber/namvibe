"""Render-level contracts for the current owner/public profile hotfix."""

from html.parser import HTMLParser
from pathlib import Path

from flask import Flask, render_template


ROOT = Path(__file__).resolve().parents[1]


class _DOM(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self._stack = []

    def handle_starttag(self, tag, attrs):
        element = {"tag": tag, "attrs": dict(attrs), "text": ""}
        self.elements.append(element)
        self._stack.append(element)

    def handle_endtag(self, tag):
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index]["tag"] == tag:
                self._stack = self._stack[:index]
                break

    def handle_data(self, data):
        for element in self._stack:
            element["text"] += data


def _render(*, owner, avatar="", cover=""):
    app = Flask(__name__, template_folder=str(ROOT / "templates"))
    app.config["SECRET_KEY"] = "render-test-only"
    with app.test_request_context("/"):
        app.jinja_env.globals.update(
            csrf_token=lambda: "test-csrf",
            get_flashed_messages=lambda **kwargs: [],
            url_for=lambda endpoint, **kwargs: "#",
        )
        html = render_template(
            "profile/public.html",
            app_name="NamVibe",
            profile={"id": 1, "username": "chain", "avatar": avatar,
                     "cover_image": cover, "cover_video": "", "verified": False,
                     "premium": True, "bio": "", "location": "", "age": None},
            core={"display_name": "Chain"}, photos=[], posts=[], albums=[],
            prompts=[], interests=[{"name":"Music"}], goals=[{"label":"Friendship"}], personality={}, lifestyle={},
            looking_for={}, privacy={"show_online_status": True}, privacy_v2={},
            social_links=[], friend_preview=[], follow_counts={"followers": 1, "following": 0},
            setup_steps=[("Create account", True, None), ("Profile photo", False, "/profile/media")],
            setup_percent=50,
            onboarding={"completed": True}, is_own=owner, viewer_id=1 if owner else 2,
            is_liked=False, is_following=False, friend_status="none",
            pending_request_id=None, visible_location=None, viewer_distance=None,
        )
    dom = _DOM()
    dom.feed(html)
    return html, dom


def _text_count(dom, text):
    return sum(1 for element in dom.elements if element["text"].strip() == text)


def _testid_count(dom, testid):
    return sum(1 for element in dom.elements if element["attrs"].get("data-testid") == testid)


def test_owner_no_media_has_single_action_cluster_and_add_controls():
    html, dom = _render(owner=True)
    assert html.count('data-command-center-open') == 1
    assert html.count('data-testid="profile-actions"') == 1
    assert _testid_count(dom, "add-cover") == 1
    assert _testid_count(dom, "edit-cover") == 0
    assert _testid_count(dom, "add-profile-photo") == 1
    assert _testid_count(dom, "edit-profile-photo") == 0
    assert _testid_count(dom, "primary-edit-profile") == 1
    assert _testid_count(dom, "primary-add-media") == 1
    assert "mobile-bar" not in html


def test_owner_with_selected_media_has_edit_controls_only():
    html, dom = _render(owner=True, avatar="https://cdn.example/avatar.jpg",
                        cover="https://cdn.example/cover.jpg")
    assert _testid_count(dom, "add-cover") == 0
    assert _testid_count(dom, "edit-cover") == 1
    assert _testid_count(dom, "add-profile-photo") == 0
    assert _testid_count(dom, "edit-profile-photo") == 1
    assert html.count('data-command-center-open') == 1
    assert "mobile-bar" not in html


def test_owner_command_center_has_one_closed_accessible_instance():
    html, dom = _render(owner=True)
    triggers = [e for e in dom.elements if "data-command-center-open" in e["attrs"]]
    drawers = [e for e in dom.elements if "data-command-center" in e["attrs"]]
    close_buttons = [e for e in dom.elements if "profile-command__close" in e["attrs"].get("class", "")]
    backdrops = [e for e in dom.elements if "data-command-center-backdrop" in e["attrs"]]

    assert len(triggers) == 1
    assert len(drawers) == 1
    assert len(close_buttons) == 1
    assert len(backdrops) == 1
    assert triggers[0]["attrs"].get("aria-controls") == "profileCommandCenter"
    assert triggers[0]["attrs"].get("aria-expanded") == "false"
    assert "hidden" in drawers[0]["attrs"]
    assert drawers[0]["attrs"].get("aria-hidden") == "true"
    assert "hidden" in backdrops[0]["attrs"]
    assert close_buttons[0]["attrs"].get("type") == "button"
    assert close_buttons[0]["attrs"].get("aria-label") == "Close menu"


def test_command_center_controller_has_single_state_model_and_closed_pointer_contract():
    js = (ROOT / "static/js/profile.js").read_text()
    css = (ROOT / "static/css/profile-premium.css").read_text()
    assert js.count("function initCommandCenter()") == 1
    assert "function toggleMenu()" in js
    assert "setAttribute('aria-expanded', String(isOpen))" in js
    assert "panel.querySelectorAll('a[href]')" in js
    assert ".profile-command-backdrop.is-open" in css
    assert ".profile-command.is-open" in css
    assert "pointer-events: none" in css


def test_visitor_has_no_owner_media_controls():
    html, dom = _render(owner=False, avatar="https://cdn.example/avatar.jpg",
                        cover="https://cdn.example/cover.jpg")
    assert _testid_count(dom, "add-cover") == 0
    assert _testid_count(dom, "edit-cover") == 0
    assert _testid_count(dom, "add-profile-photo") == 0
    assert _testid_count(dom, "edit-profile-photo") == 0
    assert 'data-command-center-open' not in html


def test_setup_progress_and_creator_tools_are_owner_only():
    owner, _ = _render(owner=True)
    visitor, _ = _render(owner=False)
    assert "50% complete · 50% left" in owner
    assert 'aria-label="Creator tools"' in owner
    assert 'aria-label="Creator tools"' not in visitor
    assert "50% left" not in visitor
    assert "Friendship" in owner and "Music" in owner


def test_badges_and_tabs_are_distinct_focusable_elements():
    html, dom = _render(owner=True)
    assert 'class="profile-badges profile-hero__badges"' in html
    premium = [el for el in dom.elements if "profile-hero__badge--premium" in el["attrs"].get("class", "").split()]
    assert len(premium) == 1 and premium[0]["text"].strip() == "Premium"
    assert _text_count(dom, "This is you") == 0
    tabs = [e for e in dom.elements if "profile-nav__tab" in e["attrs"].get("class", "")]
    assert tabs and all(e["tag"] == "a" and e["attrs"].get("href", "").startswith("#") for e in tabs)


def test_media_role_selection_keeps_moderation_and_visibility_separate():
    from services.media_service import media_selection_allowed

    base = {"media_type": "profile_photo", "mime_type": "image/jpeg",
            "is_visible": True, "moderation_status": "approved",
            "visibility_level": "public", "media_category": "public"}
    assert media_selection_allowed(base)
    assert not media_selection_allowed({**base, "moderation_status": "pending"})
    assert not media_selection_allowed({**base, "moderation_status": "rejected"})
    assert not media_selection_allowed({**base, "visibility_level": "nobody",
                                       "media_category": "private"})
    assert not media_selection_allowed({**base, "media_type": "video"})
    assert not media_selection_allowed({**base, "media_type": "voice"})
    assert media_selection_allowed({**base, "media_type": "cover_photo"})
    assert media_selection_allowed({**base, "media_type": "cover_video",
                                    "mime_type": "video/mp4"})
