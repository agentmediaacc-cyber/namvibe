"""LiveKit connectivity smoke tests (uses real configured LiveKit cloud)."""
import os
import pytest

from conftest import _ensure_test_user


def _has_livekit():
    return bool(os.environ.get("LIVEKIT_API_KEY") and os.environ.get("LIVEKIT_API_SECRET") and os.environ.get("LIVEKIT_URL"))


class TestLiveKit:
    def _u(self, name):
        from app import app
        with app.app_context():
            uid = _ensure_test_user(name)
            if not uid:
                pytest.skip(f"Could not create user {name}")
            return uid

    def test_livekit_configured(self):
        from services.livekit_service import is_configured, get_ws_url
        if not _has_livekit():
            pytest.skip("LiveKit not configured")
        assert is_configured() is True
        assert get_ws_url().startswith("wss://")

    def test_create_and_delete_room(self):
        import uuid
        from services.livekit_service import create_room, delete_room, list_rooms
        if not _has_livekit():
            pytest.skip("LiveKit not configured")
        room_name = f"namvibe-test-{uuid.uuid4().hex[:8]}"
        ok = create_room(room_name)
        assert ok is True
        try:
            rooms = list_rooms()
            assert isinstance(rooms, list)
        finally:
            deleted = delete_room(room_name)
            assert deleted is True

    def test_access_token_generation(self):
        from services.livekit_service import create_access_token
        if not _has_livekit():
            pytest.skip("LiveKit not configured")
        token = create_access_token(identity="smoke_user", name="Smoke", room_name="smoke-room")
        assert token
        assert isinstance(token, str)
        assert "." in token

    def test_token_does_not_expose_secret(self):
        from services.livekit_service import create_access_token
        if not _has_livekit():
            pytest.skip("LiveKit not configured")
        token = create_access_token(identity="smoke2", name="Smoke2", room_name="smoke-room-2")
        secret = os.environ.get("LIVEKIT_API_SECRET")
        assert secret
        assert secret not in token

    def test_ice_servers(self):
        from services.livekit_service import get_ice_servers
        if not _has_livekit():
            pytest.skip("LiveKit not configured")
        servers = get_ice_servers()
        assert isinstance(servers, list)
        serialized = str(servers)
        secret = os.environ.get("LIVEKIT_API_SECRET")
        if secret:
            assert secret not in serialized
