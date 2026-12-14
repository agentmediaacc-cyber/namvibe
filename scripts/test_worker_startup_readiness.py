"""Regression tests for pre-request worker readiness."""

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


def test_gunicorn_hook_initializes_worker_before_traffic():
    source = (Path(__file__).resolve().parents[1] / "scripts" / "gunicorn_config.py").read_text()
    assert "post_worker_init" in source
    assert "initialize_schema_ready" in source


def test_request_fallback_is_cached_and_ready_route_does_not_initialize():
    source = (Path(__file__).resolve().parents[1] / "app.py").read_text()
    start = source.index("@app.before_request\ndef ensure_schema_ready")
    end = source.index("\ndef initialize_schema_ready", start)
    readiness = source[start:end]
    assert 'request.endpoint in {"healthz", "readyz"}' in readiness
    assert '"READY"' in readiness
    assert "initialize_schema_ready()" in readiness
    assert "validate_runtime_migration_state" not in readiness


def test_readyz_is_cached_only():
    source = (Path(__file__).resolve().parents[1] / "app.py").read_text()
    start = source.index('@app.route("/readyz")')
    end = source.index("CLEANUP_LOCK_KEY", start)
    route = source[start:end]
    assert "_schema_readiness_state" in route
    assert "initialize_schema_ready" not in route


def test_worker_hook_propagates_failed_startup_validation(monkeypatch):
    from scripts.gunicorn_config import post_worker_init

    def fail():
        raise RuntimeError("database unavailable")

    monkeypatch.setitem(sys.modules, "app", SimpleNamespace(initialize_schema_ready=fail))
    with pytest.raises(RuntimeError, match="database unavailable"):
        post_worker_init(SimpleNamespace(pid=123, log=SimpleNamespace(info=lambda *args: None)))
