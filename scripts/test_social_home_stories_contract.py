"""Read-only contracts for the server-authoritative Stories/Vibes rail."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_story_routes_are_authenticated_and_view_is_idempotent():
    app = (ROOT / "app.py").read_text()
    service = (ROOT / "services/story_service.py").read_text()
    assert '@app.route("/api/stories", methods=["GET", "POST"])' in app
    assert '@app.route("/api/stories/<int:story_id>/view", methods=["POST"])' in app
    assert 'if not user_id:' in app[app.index('@app.route("/api/stories"'):app.index('@app.route("/")')]
    assert 'INSERT INTO story_views' in service
    assert 'ON CONFLICT DO NOTHING' in service


def test_story_visibility_is_server_side_and_internal_accounts_are_filtered():
    service = (ROOT / "services/story_service.py").read_text()
    assert "COALESCE(s.expires_at, s.created_at + INTERVAL '24 hours') > NOW()" in service
    assert "public_account_sql('u')" in service
    assert "profile_blocked" in service
    assert "s.privacy = 'public'" in service
    assert "profile_follows" in service
    assert "friends" in service


def test_media_editor_does_not_upload_on_file_selection():
    script = (ROOT / "static/js/home-social.js").read_text()
    assert "URL.createObjectURL(file)" in script
    assert "Nothing is uploaded until" in (ROOT / "templates/home.html").read_text()
    assert "Continue to publish" in (ROOT / "templates/home.html").read_text()


def test_social_home_has_no_random_story_selection_or_fake_counts():
    app = (ROOT / "app.py").read_text()
    service = (ROOT / "services/story_service.py").read_text()
    assert "ORDER BY RANDOM()" not in service
    assert "fake" not in (ROOT / "templates/home.html").read_text().lower()
    assert "story_created" in app
