"""Focused, read-only contracts for the social-first homepage split."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOME = (ROOT / "templates/home.html").read_text()
CSS = (ROOT / "static/css/app.css").read_text()


def render_home(member=False, data=None):
    from app import app
    from flask import render_template
    with app.test_request_context("/"):
        return render_template("home.html", app_name="NamVibe", logged_in=member,
                               user={"username": "viewer"} if member else None,
                               data=data or {}, editions=[], posts=[])


def test_guest_and_member_branches_are_explicit():
    guest, member = render_home(), render_home(True)
    # Both audiences get one story rail, only members get the composer.
    assert guest.count('data-story-rail') == member.count('data-story-rail') == 1
    assert 'id="discover-stream"' in guest and 'id="discover-stream"' not in member
    assert 'href="/posts/composer"' not in guest and 'href="/posts/composer"' in member


def test_member_home_uses_real_bounded_sources_and_existing_routes():
    assert "data.get('nearby_users') or data.get('featured_members') or []" in HOME
    assert "data.get('stories', [])" in HOME
    assert "data-story-rail" in HOME
    member = render_home(True)
    for href in ("/posts/composer", "/feed", "/dating", "/messages", "/profile", "/safety"):
        assert 'href="'+href+'"' in member


def test_empty_states_do_not_fabricate_activity():
    page = render_home(True)
    assert "Your feed is ready for a first hello" in page
    assert 'data-testid="homepage-post-card"' not in page
    assert 'id="community-title"' not in page


def test_mobile_navigation_and_content_clearance_exist():
    page = render_home(True)
    assert page.count('class="member-bottom-nav"') == 1
    assert 'class="member-bottom-nav"' not in render_home()
    css = (ROOT / "static/css/member-app.css").read_text()
    assert "body:has(>.member-bottom-nav)" in css and "safe-area-inset-bottom" in css


def test_authenticated_home_is_social_first_and_not_marketing_first():
    page = render_home(True)
    assert page.index("data-story-rail") < page.index('id="feed-title"')
    assert 'href="/posts/composer"' in page and 'id="discover-stream"' not in page


def test_story_expiry_privacy_and_unique_view_contract():
    migration = (ROOT / "sql/migrations/20261002_add_social_stories.sql").read_text()
    service = (ROOT / "services/story_service.py").read_text()
    assert "INTERVAL '24 hours'" in migration
    assert "stories_privacy_check" in migration
    assert "PRIMARY KEY (story_id, viewer_id)" in migration
    assert "expires_at, created_at" in migration
    assert "expires_at, s.created_at" in service
    assert "ON CONFLICT DO NOTHING" in service
    assert "ORDER BY RANDOM()" not in service


def test_story_viewer_pauses_and_reconciles_realtime():
    script = (ROOT / "static/js/home-social.js").read_text()
    assert "visibilitychange" in script
    assert "story_created" in script
    assert "showModal" in script
    assert "video.onended" in script
    assert "refreshStories" in script


def test_ad_slot_is_empty_and_hidden_until_real_inventory_exists():
    assert 'data-testid="sponsored-card"' not in render_home(True)
    campaign = {"placement": "home_sidebar", "id": 1, "title": "Example"}
    page = render_home(True, {"advertisements": [campaign]})
    assert page.count('data-testid="sponsored-card"') == 1 and "Sponsored" in page


def test_guest_does_not_render_presence_or_private_fields():
    private = {"username": "private-member-marker", "email": "private-email-marker",
               "is_online": "private-presence-marker"}
    page = render_home(data={"nearby_users": [private], "active_members": [private]})
    assert all(value not in page for value in private.values())


def test_guest_feed_waits_for_pipeline_before_fetching(monkeypatch):
    """Fetching an unfinished result forces another remote database trip."""
    from contextlib import contextmanager
    from unittest.mock import MagicMock
    import app as mod

    conn = MagicMock()
    synced = False

    @contextmanager
    def pipeline():
        nonlocal synced
        yield
        synced = True

    def rows():
        assert synced
        return []

    conn.pipeline = pipeline
    conn.cursor.return_value.fetchall.side_effect = rows
    conn.execute.return_value.fetchall.side_effect = rows
    monkeypatch.setattr(mod, "_feed_read", lambda operation: operation(conn))
    with mod.app.test_request_context("/api/home/guest-feed"):
        assert 'id="discover-stream"' in mod._guest_feed_html(0)
    conn.cursor.return_value.fetchall.assert_called_once()


def test_no_simulations_in_production_home():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]
    for page in [render_home(),render_home(True),(root/'templates/login.html').read_text(),(root/'api_routes/home_assets.py').read_text()]:
        for marker in ('guest-tour','guest_tour.html','nv-tour','data-spot-feed','cast/slots','Try a demo'):
            assert marker not in page


def test_incomplete_registration_home_does_not_request_protected_feeds():
    from app import app
    from flask import render_template
    with app.test_request_context("/"):
        page = render_template("home.html", app_name="NamVibe", logged_in=True,preview_only=True,
                               user={"username": "viewer"}, data={}, editions=[], posts=[])
    assert 'data-home-reels' not in page and '/static/js/home-feed.js' not in page
    assert 'data-home-reels' in render_home(True)


def test_public_preview_checks_both_block_directions(monkeypatch):
    from services import post_service
    monkeypatch.setattr(post_service,"_feed_cursor",lambda *args:args)
    result=post_service.guest_posts_cursor(None,exclude_blocked_for=42)
    assert result[1] is None and result[3]==[42,42]
    assert "p.visibility = 'public'" in result[2] and "profile_blocked" in result[2]


def test_guest_first_posts_are_in_document_with_no_duplicate_fetch(monkeypatch):
    import app as mod
    with mod.app.test_request_context("/?post_offset=6"):
        seen = []
        def batch(offset):
            seen.append(offset)
            return '<article id="first-batch"></article>'
        monkeypatch.setattr(mod, "_guest_feed_html", batch)
        page = mod._guest_homepage()
        assert seen == [6] and page.count('id="first-batch"') == 1
        assert "window.nvGuestFeed=fetch" not in page
        assert 'id="guest-feed-async"' not in page


def test_guest_first_batch_failure_retains_retry(monkeypatch):
    import app as mod
    def fail(offset):
        raise RuntimeError("unavailable")
    monkeypatch.setattr(mod, "_guest_feed_html", fail)
    with mod.app.test_request_context("/"):
        page = mod._guest_homepage()
        assert 'id="guest-feed-async"' in page
        assert "window.nvGuestFeed=fetch" in page
