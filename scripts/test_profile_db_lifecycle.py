import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SECRET_KEY", "profile-db-lifecycle-test")

from app import app
from api_routes import profile_routes as routes
import services.live_stream_service as live_stream_service
import services.media_service as media_service
import services.post_service as post_service


class _ClosedConnectionError(AssertionError):
    pass


class _Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.sql = []
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        if self.connection.closed:
            raise _ClosedConnectionError("SQL executed after _db() context closed")
        self.sql.append(sql)
        if "FROM users" in sql:
            self._row = (42,)
        else:
            self._row = None

    def fetchone(self):
        if self.connection.closed:
            raise _ClosedConnectionError("fetchone called after _db() context closed")
        return self._row


class _Connection:
    def __init__(self):
        self.closed = False
        self.cursors = []

    def cursor(self):
        if self.closed:
            raise _ClosedConnectionError("cursor opened after _db() context closed")
        cursor = _Cursor(self)
        self.cursors.append(cursor)
        return cursor


class _DBContext:
    def __init__(self, connections):
        self.connections = connections
        self.connection = _Connection()

    def __enter__(self):
        self.connections.append(self.connection)
        return self.connection

    def __exit__(self, exc_type, exc, tb):
        self.connection.closed = True
        return False


def test_public_profile_uses_one_connection_and_skips_unused_streams(monkeypatch):
    connections = []

    def fake_db():
        return _DBContext(connections)

    monkeypatch.setattr(routes, "_db", fake_db)
    monkeypatch.setattr(routes, "is_profile_visible_to", lambda *args: True)
    monkeypatch.setattr("api_routes.identity_routes.identity_status", lambda *args: None)
    monkeypatch.setattr(routes, "render_template", lambda *args, **kwargs: "ok")
    monkeypatch.setattr(routes, "is_account_active", lambda conn, user_id: True)
    monkeypatch.setattr(routes, "get_privacy", lambda conn, user_id: {"discoverable": True})
    monkeypatch.setattr(routes, "get_privacy_v2", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_public_profile", lambda conn, user_id, viewer_id, relationship=None, _legacy_privacy=None, _display_out=None: {
        "_authorized_field_access": {"social_links": True, "timeline": True, "travel": True},
        "username": "fixture-user"
    })
    monkeypatch.setattr(routes, "get_public_profile_extras", lambda conn, user_id: {
        "social_links": [], "lifestyle": {}, "personality": {},
        "looking_for": {}, "timeline": [], "travel": {},
    })
    monkeypatch.setattr(routes, "get_core_profile", lambda conn, user_id: {
        "display_name": "Fixture User"
    })
    monkeypatch.setattr(routes, "get_photos", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_prompts", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_user_interests", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_profile_goals", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_user_badges", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_follow_counts", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_social_links", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_lifestyle", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_personality", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_looking_for", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_timeline", lambda conn, user_id: [])
    monkeypatch.setattr(routes, "get_travel", lambda conn, user_id: {})
    monkeypatch.setattr(routes, "get_view_count", lambda conn, user_id: 0)
    monkeypatch.setattr(routes, "get_current_location", lambda conn, user_id: None)
    monkeypatch.setattr(routes, "get_visible_location", lambda conn, user_id, viewer_id, location=None: None)
    monkeypatch.setattr(post_service, "user_posts", lambda *args, **kwargs: [])
    monkeypatch.setattr(media_service, "get_albums_for_viewer", lambda *args, **kwargs: [])
    monkeypatch.setattr(media_service, "get_profile_avatar_url", lambda *args, **kwargs: "")
    monkeypatch.setattr(media_service, "get_profile_cover_media", lambda *args, **kwargs: None)
    monkeypatch.setattr(live_stream_service, "get_replays", lambda *args, **kwargs: [])

    with app.test_request_context("/profile/@fixture-user"):
        response = routes.profile_public("fixture-user")

    assert response == "ok"
    assert len(connections) == 1
    assert connections[0].closed
    statements = [sql for cursor in connections[0].cursors for sql in cursor.sql]
    assert statements == ["SELECT id FROM users WHERE LOWER(username) = %s"]
