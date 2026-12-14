from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict


@dataclass(frozen=True)
class SocketHandshake:
    sid: str
    upgrades: list[str]
    ping_timeout: int
    ping_interval: int
    max_payload: int | None = None


def parse_socketio_open_packet(http_status: int, body: str) -> SocketHandshake:
    if http_status != 200:
        raise ValueError(f"Unexpected HTTP status: {http_status}")
    if not body:
        raise ValueError("Empty handshake body")
    if not body.startswith("0"):
        raise ValueError("Handshake body does not start with Engine.IO open packet type 0")

    payload_text = body[1:]
    try:
        payload: Dict[str, Any] = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        raise ValueError("Handshake payload is not valid JSON") from exc

    sid = payload.get("sid")
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError("Handshake sid missing or invalid")

    ping_timeout = payload.get("pingTimeout")
    if not isinstance(ping_timeout, int) or ping_timeout <= 0:
        raise ValueError("Handshake pingTimeout missing or invalid")

    ping_interval = payload.get("pingInterval")
    if not isinstance(ping_interval, int) or ping_interval <= 0:
        raise ValueError("Handshake pingInterval missing or invalid")

    upgrades = payload.get("upgrades") or []
    if not isinstance(upgrades, list) or any(not isinstance(item, str) for item in upgrades):
        raise ValueError("Handshake upgrades must be a string list")

    max_payload = payload.get("maxPayload")
    if max_payload is not None and (not isinstance(max_payload, int) or max_payload <= 0):
        raise ValueError("Handshake maxPayload invalid")

    return SocketHandshake(
        sid=sid,
        upgrades=upgrades,
        ping_timeout=ping_timeout,
        ping_interval=ping_interval,
        max_payload=max_payload,
    )
