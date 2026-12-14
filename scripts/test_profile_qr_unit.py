import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import app
from api_routes import profile_routes as routes
from services.profile_service import get_profile_canonical_url, _normalize_username


def test_canonical_profile_url_normalizes_username():
    assert _normalize_username("Test User!") == "testuser"
    assert get_profile_canonical_url("Test User!") == "https://namvibe.com/profile/@testuser"


def test_qr_png_and_svg_helpers_emit_expected_formats():
    url = "https://namvibe.com/profile/@testuser"
    png = routes.generate_profile_qr_png_bytes(url)
    svg = routes.generate_profile_qr_svg_str(url)
    assert png[:4] == b"\x89PNG"
    assert b"<svg" in svg


def test_profile_qr_get_uses_canonical_url_and_not_token(monkeypatch):
    captured = {}

    def fail_token(*args, **kwargs):
        raise AssertionError("generate_qr_token should not be called on QR GET")

    def fake_render_template(template_name, **context):
        captured["template"] = template_name
        captured["context"] = context
        return "ok"

    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "generate_qr_token", fail_token)
    monkeypatch.setattr(routes, "get_full_profile", lambda conn, uid: {"username": "Test User"})
    monkeypatch.setattr(routes, "can_share_qr", lambda conn, uid: (True, None))
    monkeypatch.setattr(routes, "generate_profile_qr_svg", lambda url: f"<svg>{url}</svg>")
    monkeypatch.setattr(routes, "render_template", fake_render_template)
    monkeypatch.setattr(routes, "_db", lambda: _fake_db())

    with app.test_request_context("/profile/qr?url=https://evil.example", base_url="https://namvibe.com"):
        result = routes.profile_qr()

    assert result == "ok"
    assert captured["template"] == "profile/qr.html"
    assert captured["context"]["canonical_url"] == "https://namvibe.com/profile/@testuser"
    assert captured["context"]["qr_data"] is None
    assert "evil.example" not in captured["context"]["canonical_url"]


def test_profile_qr_download_and_svg_use_owner_username(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "get_full_profile", lambda conn, uid: {"username": "Test User"})
    monkeypatch.setattr(routes, "can_share_qr", lambda conn, uid: (True, None))
    monkeypatch.setattr(routes, "generate_profile_qr_png_bytes", lambda url: b"PNG")
    monkeypatch.setattr(routes, "generate_profile_qr_svg_str", lambda url: b"<svg/>")
    monkeypatch.setattr(routes, "_db", lambda: _fake_db())

    with app.test_request_context("/profile/qr/download", base_url="https://namvibe.com"):
        png_response = routes.profile_qr_download()
    assert png_response.status_code == 200
    assert png_response.headers["Content-Type"] == "image/png"
    assert "namvibe-qr-testuser.png" in png_response.headers["Content-Disposition"]

    with app.test_request_context("/profile/qr/download.svg", base_url="https://namvibe.com"):
        svg_response = routes.profile_qr_download_svg()
    assert svg_response.status_code == 200
    assert svg_response.headers["Content-Type"] == "image/svg+xml"
    assert "namvibe-qr-testuser.svg" in svg_response.headers["Content-Disposition"]


def test_profile_qr_rejects_ineligible_or_missing_profile(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (101, None))
    monkeypatch.setattr(routes, "get_full_profile", lambda conn, uid: None)
    monkeypatch.setattr(routes, "can_share_qr", lambda conn, uid: (False, "suspended"))
    monkeypatch.setattr(routes, "_db", lambda: _fake_db())

    with app.test_request_context("/profile/qr", base_url="https://namvibe.com"):
        try:
            routes.profile_qr_download()
        except Exception as exc:
            assert getattr(exc, "code", None) == 404
        else:
            raise AssertionError("expected QR download rejection")


def test_profile_qr_auth_required(monkeypatch):
    monkeypatch.setattr(routes, "_require_auth", lambda: (None, "login"))
    with app.test_request_context("/profile/qr", base_url="https://namvibe.com"):
        assert routes.profile_qr() == "login"


class _FakeConn:
    def cursor(self):
        return self

    def execute(self, *args, **kwargs):
        return None

    def fetchone(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeDB:
    def __enter__(self):
        return _FakeConn()

    def __exit__(self, exc_type, exc, tb):
        return False


def _fake_db():
    return _FakeDB()
