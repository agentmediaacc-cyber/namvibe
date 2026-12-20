"""Read-only startup/cleanup contracts; never imports the application."""

from pathlib import Path

import pytest

from scripts.run_migrations import (
    apply_migrations,
    migration_requires_autocommit,
    split_sql_statements,
    verify_schema,
)


ROOT = Path(__file__).resolve().parents[1]


def _read(path):
    return (ROOT / path).read_text()


def test_requests_only_check_schema_ledger_and_never_execute_ddl():
    app = _read("app.py")
    startup = app[app.index("@app.before_request\ndef ensure_schema_ready") : app.index("CLEANUP_LOCK_KEY")]
    assert "CREATE TABLE" not in startup
    assert "ALTER TABLE" not in startup
    assert "validate_runtime_migration_state" in startup
    assert "validate_application_migration_state" not in startup
    assert "verify_schema" not in startup
    assert 'return jsonify({"error": "database schema is not ready"}), 503' in startup


def test_migration_runner_is_explicit_versioned_and_locked():
    runner = _read("scripts/run_migrations.py")
    assert "schema_migrations" in runner
    assert "pg_advisory_lock" in runner
    assert "checksum mismatch" in runner
    assert "if not args.apply" in runner
    assert "--dry-run" in runner


def test_cleanup_workers_are_guarded_and_live_cleanup_is_expiry_based():
    app = _read("app.py")
    live = _read("services/live_stream_service.py")
    assert 'if not os.getenv("GUNICORN_WORKER") and "pytest" not in sys.modules:' in app
    assert "pg_try_advisory_lock" in app
    assert "pg_advisory_unlock" in app
    assert "WHERE status = 'live' AND started_at IS NOT NULL AND started_at < %s" in live
    assert "UPDATE live_streams SET status = 'ended', is_live = FALSE" in live
    assert "DELETE FROM live_streams" not in live
    assert 'cleaned = _run_owned_cleanup(cleanup_expired_rooms, "call-api")' in app
    assert 'cleaned = _run_owned_cleanup(svc.cleanup_expired_streams, "live-api")' in app
    cleanup = app[app.index("def _run_owned_cleanup") : app.index("def _call_cleanup_worker")]
    assert "with _db() as work_conn" not in cleanup
    assert "return cleanup(conn)" in cleanup
    assert "_delete_orphan_call_room" in _read("services/call_service.py")
    assert "_delete_orphan_live_room" in live


def test_call_cleanup_only_marks_expired_ringing_calls():
    calls = _read("services/call_service.py")
    assert "WHERE status = 'ringing' AND created_at <= clock_timestamp()" in calls
    assert "UPDATE calls SET status = 'missed'" in calls
    assert '_finalize_history(conn, call_id, "missed", 0)' in calls


def test_base_schema_preflight_is_explicit_and_non_destructive():
    preflight = _read("sql/migrations/00000000_verify_base_schema.sql")
    assert "to_regclass('public.users')" in preflight
    assert "CREATE TABLE" not in preflight


class _FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.next_row = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params=None):
        self.connection.statements.append((sql, params))
        if "to_regclass('public.schema_migrations')" in sql:
            self.next_row = (None,)
        elif "SELECT checksum FROM schema_migrations" in sql:
            self.next_row = ((self.connection.applied.get(params[0]),) if params[0] in self.connection.applied else None)
        elif "pg_advisory_unlock" in sql:
            self.connection.unlocks += 1
        elif "information_schema.tables" in sql:
            self.next_rows = [(name,) for name in self.connection.required_tables]
        elif "information_schema.columns" in sql:
            self.next_rows = self.connection.required_columns
        elif "pg_indexes" in sql:
            self.next_rows = [(name,) for name in self.connection.required_indexes]
        elif "pg_constraint" in sql:
            self.next_rows = [(name,) for name in self.connection.required_constraints]

    def fetchone(self):
        return self.next_row

    def fetchall(self):
        return getattr(self, "next_rows", [])


class _FakeTransaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_args):
        return False


class _FakeConnection:
    def __init__(self):
        self.applied = {}
        self.statements = []
        self.unlocks = 0
        self.required_tables = set()
        self.required_columns = []
        self.required_indexes = set()
        self.required_constraints = set()

    def cursor(self):
        return _FakeCursor(self)

    def transaction(self):
        return _FakeTransaction(self)

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if "FAIL MIGRATION" in sql:
            raise RuntimeError("migration failed")
        if "INSERT INTO schema_migrations" in sql:
            self.applied[params[0]] = params[1]


def test_mock_runner_records_success_and_releases_lock_after_failure(tmp_path):
    good = tmp_path / "20260101_good.sql"
    bad = tmp_path / "20260102_bad.sql"
    good.write_text("SELECT 1")
    bad.write_text("FAIL MIGRATION")
    connection = _FakeConnection()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("scripts.run_migrations.verify_schema", lambda _conn: None)
        with pytest.raises(RuntimeError, match="migration failed"):
            apply_migrations(connection, (good, bad))

    assert "20260101_good.sql" in connection.applied
    assert "20260102_bad.sql" not in connection.applied
    assert connection.unlocks == 1
    assert any("pg_try_advisory_lock" in sql for sql, _ in connection.statements)


def test_conflicting_runner_flags_are_rejected():
    from scripts.run_migrations import main

    with pytest.raises(SystemExit):
        main(["--dry-run", "--apply"])


def test_transaction_incompatible_sql_is_detected():
    assert migration_requires_autocommit("CREATE INDEX CONCURRENTLY idx ON users (id)")
    assert not migration_requires_autocommit("CREATE INDEX idx ON users (id)")


def test_nontransactional_sql_is_split_into_individual_commands():
    statements = split_sql_statements(
        "CREATE INDEX CONCURRENTLY a ON users (id);\n"
        "CREATE INDEX CONCURRENTLY b ON users (username);"
    )
    assert statements == (
        "CREATE INDEX CONCURRENTLY a ON users (id)",
        "CREATE INDEX CONCURRENTLY b ON users (username)",
    )


def test_schema_contract_rejects_incomplete_schema():
    connection = _FakeConnection()
    with pytest.raises(RuntimeError, match="runtime schema missing tables"):
        verify_schema(connection)


def test_schema_contract_accepts_complete_mock_schema():
    from scripts.run_migrations import REQUIRED_COLUMNS, REQUIRED_CONSTRAINTS, REQUIRED_INDEXES

    connection = _FakeConnection()
    connection.required_tables = set(REQUIRED_COLUMNS)
    connection.required_columns = [
        (table, column, kind)
        for table, columns in REQUIRED_COLUMNS.items()
        for column, kind in columns.items()
    ]
    connection.required_indexes = set(REQUIRED_INDEXES)
    connection.required_constraints = set(REQUIRED_CONSTRAINTS)
    verify_schema(connection)


def test_transition_marker_is_not_recorded_when_contract_fails(tmp_path, monkeypatch):
    marker = tmp_path / "20260922_runtime_ddl_transition.sql"
    marker.write_text("SELECT 1")
    connection = _FakeConnection()

    monkeypatch.setattr(
        "scripts.run_migrations.verify_schema",
        lambda _conn: (_ for _ in ()).throw(RuntimeError("incomplete schema")),
    )
    with pytest.raises(RuntimeError, match="incomplete schema"):
        apply_migrations(connection, (marker,))
    assert marker.name not in connection.applied
