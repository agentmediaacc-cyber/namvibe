"""LiveKit integration service.

Handles access-token generation, room lifecycle (create / destroy / list)
and the WebRTC (ICE/STUN/TURN) configuration exposed to clients.

Server-side only. The LiveKit API secret never leaves the server.
"""
import logging
import os
import ssl
from datetime import timedelta

import certifi

logger = logging.getLogger(__name__)

_LIVEKIT_URL = os.getenv("LIVEKIT_URL", "")
_LIVEKIT_API_KEY = os.getenv("LIVEKIT_API_KEY", "")
_LIVEKIT_API_SECRET = os.getenv("LIVEKIT_API_SECRET", "")
_LIVEKIT_WS_URL = os.getenv("LIVEKIT_WS_URL", "")

_ready = bool(_LIVEKIT_URL and _LIVEKIT_API_KEY and _LIVEKIT_API_SECRET)


# aiohttp builds its default SSL context via ssl.create_default_context();
# on macOS Homebrew Python the system roots are missing, so route HTTPS
# verification through certifi's bundle. Applied idempotently; app.py already
# applies the same patch before any third-party import.
if not getattr(ssl, "_NAMVIBE_CERTIFI_PATCHED", False):
    _orig_default_context = ssl.create_default_context
    ssl.create_default_context = lambda *a, **k: _orig_default_context(cafile=certifi.where(), *a, **k)
    ssl._NAMVIBE_CERTIFI_PATCHED = True


def is_configured():
    return _ready


def get_ws_url():
    return _LIVEKIT_WS_URL or _LIVEKIT_URL


def get_url():
    return _LIVEKIT_URL


def _async_api():
    from livekit.api.livekit_api import LiveKitAPI
    return LiveKitAPI(url=_LIVEKIT_URL, api_key=_LIVEKIT_API_KEY,
                      api_secret=_LIVEKIT_API_SECRET)


def create_access_token(identity, name, room_name, *, room_admin=False,
                        can_publish=True, can_subscribe=True,
                        ttl_seconds=3600):
    """Return a signed LiveKit JWT for a participant in ``room_name``."""
    if not _ready:
        return None
    from livekit.api import AccessToken
    from livekit.api.access_token import VideoGrants
    grants = VideoGrants(
        room_join=True,
        room=room_name,
        room_create=room_admin,
        room_admin=room_admin,
        room_list=room_admin,
        can_publish=can_publish,
        can_subscribe=can_subscribe,
        can_publish_data=True,
        can_update_own_metadata=True,
    )
    token = (AccessToken(_LIVEKIT_API_KEY, _LIVEKIT_API_SECRET)
             .with_identity(identity)
             .with_name(name)
             .with_grants(grants)
             .with_ttl(timedelta(seconds=ttl_seconds)))
    return token.to_jwt()


def create_room(room_name, empty_timeout=60, max_participants=8):
    """Create a LiveKit room; returns True on success."""
    if not _ready:
        return False
    try:
        from livekit.api.room_service import CreateRoomRequest

        async def _run():
            api = _async_api()
            try:
                await api.room.create_room(CreateRoomRequest(
                    name=room_name, empty_timeout=empty_timeout,
                    max_participants=max_participants))
                return True
            finally:
                await api.aclose()

        import asyncio
        return asyncio.run(_run())
    except Exception as e:
        logger.warning("LiveKit create_room failed for %s: %s", room_name, e)
        return False


def delete_room(room_name):
    """Destroy a LiveKit room; returns True when the room is gone."""
    if not _ready:
        return False
    try:
        from livekit.api.room_service import DeleteRoomRequest

        async def _run():
            api = _async_api()
            try:
                await api.room.delete_room(DeleteRoomRequest(room=room_name))
                return True
            finally:
                await api.aclose()

        import asyncio
        return asyncio.run(_run())
    except Exception as e:
        logger.debug("LiveKit delete_room failed for %s: %s", room_name, e)
        return False


def list_rooms():
    """Return the names of currently open LiveKit rooms."""
    if not _ready:
        return []
    try:
        from livekit.api.room_service import ListRoomsRequest

        async def _run():
            api = _async_api()
            try:
                resp = await api.room.list_rooms(ListRoomsRequest())
                return [r.name for r in resp.rooms]
            finally:
                await api.aclose()

        import asyncio
        return asyncio.run(_run())
    except Exception as e:
        logger.warning("LiveKit list_rooms failed: %s", e)
        return []


def get_ice_servers():
    """WebRTC ICE configuration (STUN/TURN). LiveKit handles candidate
    negotiation over its signaling; we expose STUN/TURN relays as well."""
    servers = [
        {"urls": "stun:stun.l.google.com:19302"},
    ]
    if _LIVEKIT_URL:
        host = _LIVEKIT_URL.replace("https://", "").replace("http://", "").rstrip("/")
        servers.append({"urls": f"turn:{host}:3478?transport=udp"})
        servers.append({"urls": f"turn:{host}:443?transport=tcp"})
    return servers


def webrtc_config():
    return {
        "ws_url": get_ws_url(),
        "livekit_url": get_url(),
        "ice_servers": get_ice_servers(),
        "configured": _ready,
    }
