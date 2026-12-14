"""Provision a complete disposable NamVibe PostgreSQL test database.

This is deliberately explicit: the canonical migration runner starts after
the operator-managed base schemas, so a fresh test database must install the
same base prerequisites first.  The DSN is accepted only from
NAMVIBE_TEST_DATABASE_URL and is required to be local by test_db_guard.
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg

from scripts.test_db_guard import validate_explicit_test_dsn


ROOT = Path(__file__).resolve().parents[1]
BASE_SCHEMAS = (
    ROOT / "sql" / "homepage_schema.sql",
    ROOT / "sql" / "profile_legacy_schema.sql",
    ROOT / "sql" / "profile_schema.sql",
)


def _dsn():
    return validate_explicit_test_dsn(os.environ.get("NAMVIBE_TEST_DATABASE_URL", ""))


def provision(dsn=None):
    dsn = validate_explicit_test_dsn(dsn or _dsn())
    with psycopg.connect(dsn, autocommit=True) as conn:
        for path in BASE_SCHEMAS:
            conn.execute(path.read_text())

        from scripts.run_migrations import apply_migrations, migration_files

        apply_migrations(conn, migration_files())
        # A second canonical run proves ledger/checksum idempotency.
        apply_migrations(conn, migration_files())
        return tuple(path.name for path in BASE_SCHEMAS)


if __name__ == "__main__":
    print("Applied base schemas:", ", ".join(provision()))
