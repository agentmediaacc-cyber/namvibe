"""Static contracts for retry-safe social engagement and the editor shell."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return (ROOT / name).read_text()


def test_engagement_migration_is_additive_and_retry_safe():
    sql = read("sql/migrations/20261002_add_social_stories.sql")
    assert "ADD COLUMN IF NOT EXISTS idempotency_key" in sql
    assert "uq_post_comments_request" in sql
    assert "uq_shared_posts_request" in sql
    assert "uq_notifications_dedupe" in sql
    assert "DROP TABLE" not in sql
    assert "DROP COLUMN" not in sql


def test_comment_and_share_services_use_authoritative_conflicts():
    service = read("services/post_service.py")
    assert "comment_conflict" in service
    assert "share_conflict" in service
    assert '"duplicate": False' in service
    assert "comment:{comment_id}" in service
    assert "share:{inserted[0]}" in service


def test_socket_events_have_authorized_rooms():
    app = read("app.py")
    assert '@socketio.on("posts:join")' in app
    assert '@socketio.on("notifications:join")' in app
    assert 'socketio.emit("comment_created"' in app
    assert 'socketio.emit("share_created"' in app
    assert 'socketio.emit("reaction_changed"' in app


def test_client_reconciles_retry_and_realtime_contracts():
    posts = read("static/js/posts.js")
    home = read("static/js/home-social.js")
    assert "idempotency_key" in posts
    assert "appendCommentFromId" in posts
    assert "posts:join" in posts
    assert "notifications:join" in posts
    assert "reaction_changed" in posts
    assert "notification:new" in home


def test_editor_has_real_core_controls_without_eager_publish():
    template = read("templates/home.html")
    script = read("static/js/home-social.js")
    for token in ("data-editor-aspect", "data-editor-zoom", "data-editor-rotate-left", "data-editor-rotate-right", "data-editor-reset"):
        assert token in template
    assert "canvas" in script
    assert "URL.createObjectURL" in script
    assert "Open full composer" not in template
    assert "Continue to publish" in template
