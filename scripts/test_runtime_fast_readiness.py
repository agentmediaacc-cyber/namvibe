"""Fast worker-readiness contract tests; no database writes or application import."""

from pathlib import Path

import pytest

from scripts import run_migrations as runner


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.row = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        self.conn.statements.append(statement)
        if "current_database" in statement:
            self.row = (self.conn.database,)

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, database="neondb"):
        self.database = database
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append(statement)

    def cursor(self):
        return _Cursor(self)


def _paths(tmp_path):
    names = (
        "20260922_runtime_ddl_transition.sql",
        "20260923_add_reel_moderation_workflow.sql",
        "20260929_current_feature.sql",
    )
    for name in names:
        (tmp_path / name).write_text("SELECT 1")
    return tuple(tmp_path / name for name in names)


def _state(paths):
    checksums = {path.name: runner.migration_checksum(path) for path in paths}
    return (
        "preledger_reconciled",
        runner.RECONCILIATION_CHECKPOINT,
        "baseline",
        "fingerprint-that-runtime-must-not-recompute",
        {runner.RECONCILIATION_CHECKPOINT: checksums[runner.RECONCILIATION_CHECKPOINT]},
        "marker-checksum",
    ), checksums


def _patch(monkeypatch, paths, ledger, state):
    monkeypatch.setattr(runner, "read_migration_ledger", lambda _conn: ledger)
    monkeypatch.setattr(runner, "read_reconciliation_state", lambda _conn: state)
    monkeypatch.setattr(runner, "_set_validation_timeouts", lambda *_args, **_kwargs: None)


def test_valid_reconciled_runtime_state_does_not_run_deep_fingerprint(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    state, checksums = _state(paths)
    ledger = {
        runner.RECONCILIATION_MARKER: state[-1],
        "20260929_current_feature.sql": checksums["20260929_current_feature.sql"],
    }
    _patch(monkeypatch, paths, ledger, state)
    monkeypatch.setattr(runner, "validate_reconciled_state", lambda *_args: (_ for _ in ()).throw(AssertionError("deep validation called")))
    conn = _Connection()
    result = runner.validate_runtime_migration_state(conn, paths, "postgresql://u@host/neondb")
    assert result["mode"] == "preledger_reconciled"
    assert not any("pg_get_indexdef" in sql for sql in conn.statements)


@pytest.mark.parametrize("kind", ["missing", "mismatch", "sentinel", "checkpoint", "database"])
def test_runtime_state_fails_closed(tmp_path, monkeypatch, kind):
    paths = _paths(tmp_path)
    state, checksums = _state(paths)
    ledger = {
        runner.RECONCILIATION_MARKER: state[-1],
        "20260929_current_feature.sql": checksums["20260929_current_feature.sql"],
    }
    if kind == "missing":
        ledger = {runner.RECONCILIATION_MARKER: state[-1]}
    elif kind == "mismatch":
        ledger["20260929_current_feature.sql"] = "bad-checksum"
    elif kind == "sentinel":
        ledger[runner.RECONCILIATION_MARKER] = "bad-marker"
    elif kind == "checkpoint":
        state = (state[0], "20260922_runtime_ddl_transition.sql", *state[2:])
    _patch(monkeypatch, paths, ledger, state)
    conn = _Connection("otherdb" if kind == "database" else "neondb")
    with pytest.raises(RuntimeError):
        runner.validate_runtime_migration_state(conn, paths, "postgresql://u@host/neondb")


def test_runtime_validator_does_not_call_schema_fingerprint(tmp_path, monkeypatch):
    paths = _paths(tmp_path)
    state, checksums = _state(paths)
    ledger = {
        runner.RECONCILIATION_MARKER: state[-1],
        "20260929_current_feature.sql": checksums["20260929_current_feature.sql"],
    }
    _patch(monkeypatch, paths, ledger, state)
    monkeypatch.setattr(runner, "validate_reconciled_state", lambda *_args: (_ for _ in ()).throw(AssertionError))
    assert runner.validate_runtime_migration_state(_Connection(), paths, "postgresql://u@host/neondb")["database"] == "neondb"


def test_request_readiness_uses_fast_validator_only():
    app_source = (Path(__file__).resolve().parents[1] / "app.py").read_text()
    startup = app_source[app_source.index("@app.before_request\ndef ensure_schema_ready") : app_source.index("CLEANUP_LOCK_KEY")]
    assert "validate_runtime_migration_state" in startup
    assert "validate_application_migration_state" not in startup
    assert "verify_schema" not in startup
