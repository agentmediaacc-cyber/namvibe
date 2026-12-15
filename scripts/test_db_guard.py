"""Fail-closed database guard for pytest fixtures.

Writable tests must opt in with NAMVIBE_TEST_DATABASE_URL.  The application
DATABASE_URL is deliberately ignored by the test harness, so a developer's
production dotenv file cannot silently become a fixture database.
"""

from urllib.parse import parse_qs, urlparse, urlunparse


PRODUCTION_ENDPOINT_MARKERS = (
    "ep-lucky-sunset-ap27vysx",
    "br-frosty-river-apkxjjxn",
    "br-tiny-hill-ap88bu0o",
    "br-shy-wave-ap1508hu",
)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _dsn_host_port(dsn):
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    port = parsed.port or 5432
    return parsed, host.lower(), port


def validate_explicit_test_dsn(dsn):
    """Validate a DSN before any writable test connection is opened."""
    if not dsn or not dsn.strip():
        raise RuntimeError(
            "Writable database tests require explicit NAMVIBE_TEST_DATABASE_URL; "
            "DATABASE_URL fallback is disabled."
        )
    parsed, host, port = _dsn_host_port(dsn)
    if parsed.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("NAMVIBE_TEST_DATABASE_URL must be a PostgreSQL DSN")
    if host not in LOCAL_HOSTS:
        raise RuntimeError("refusing writable tests against non-local PostgreSQL")
    if any(marker in dsn for marker in PRODUCTION_ENDPOINT_MARKERS):
        raise RuntimeError("refusing production or recovery Neon endpoint")
    if parsed.path.lstrip("/") in {"", "neondb"}:
        raise RuntimeError("refusing ambiguous/default production database name")
    return dsn


def explicit_test_dsn():
    import os

    return validate_explicit_test_dsn(os.environ.get("NAMVIBE_TEST_DATABASE_URL", ""))


def dsn_without_credentials(dsn):
    """Return a safe DSN summary for diagnostics without exposing passwords."""
    parsed = urlparse(dsn)
    host = parsed.hostname or ""
    port = parsed.port or 5432
    database = parsed.path.lstrip("/")
    return urlunparse((parsed.scheme, f"{host}:{port}", f"/{database}", "", "", ""))


def test_dsn_without_credentials():
    sample = "postgresql://tester:example@localhost:5433/local_test?sslmode=disable"
    assert dsn_without_credentials(sample) == "postgresql://localhost:5433/local_test"
