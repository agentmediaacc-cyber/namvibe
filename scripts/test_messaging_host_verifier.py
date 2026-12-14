import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from scripts.messaging_host_verifier import parse_socketio_open_packet


def test_parse_socketio_open_packet_accepts_websocket_upgrade_metadata():
    handshake = parse_socketio_open_packet(
        200,
        '0{"sid":"abc123","upgrades":["websocket"],"pingTimeout":20000,"pingInterval":25000,"maxPayload":1000000}',
    )
    assert handshake.sid == "abc123"
    assert handshake.upgrades == ["websocket"]
    assert handshake.ping_timeout == 20000
    assert handshake.ping_interval == 25000
    assert handshake.max_payload == 1000000


def test_parse_socketio_open_packet_accepts_polling_only():
    handshake = parse_socketio_open_packet(
        200,
        '0{"sid":"abc123","upgrades":[],"pingTimeout":20000,"pingInterval":25000}',
    )
    assert handshake.sid == "abc123"
    assert handshake.upgrades == []


@pytest.mark.parametrize(
    "status, body",
    [
        (200, '{"sid":"abc123"}'),
        (200, '0{"upgrades":[],"pingTimeout":20000,"pingInterval":25000}'),
        (500, "Internal Server Error"),
        (400, '0{"sid":"abc123","upgrades":[],"pingTimeout":20000,"pingInterval":25000}'),
    ],
)
def test_parse_socketio_open_packet_rejects_invalid_payloads(status, body):
    with pytest.raises(ValueError):
        parse_socketio_open_packet(status, body)
