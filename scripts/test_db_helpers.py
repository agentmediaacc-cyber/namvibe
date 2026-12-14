import os
import sys
from contextlib import contextmanager
import logging

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as app_module


class _FakeCursor:
    def __init__(self):
        self.description = None
        self.rowcount = 0
        self._rows = []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        sql_type = app_module._sql_command(sql)
        if sql_type == "SELECT":
            self.description = [("value",)]
            self._rows = [(1,)]
            self.rowcount = 1
        elif "RETURNING" in sql.upper():
            self.description = [("id",)]
            self._rows = [(7,)]
            self.rowcount = 1
        else:
            self.description = None
            self._rows = []
            self.rowcount = 2 if sql_type == "UPDATE" else 1

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakeConn:
    def __init__(self, fail=False):
        self.fail = fail
        self.committed = False
        self.rolled_back = False

    def cursor(self):
        return _FakeCursor()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type:
            self.rolled_back = True
        else:
            self.committed = True
        return False


@contextmanager
def _fake_db(fail=False):
    yield _FakeConn(fail=fail)


def test_query_select_returns_rows(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    rows = app_module._query("SELECT 1 AS value")
    assert rows and rows[0][0] == 1


def test_query_rejects_mutation(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    try:
        app_module._query("UPDATE users SET first_name = first_name WHERE 1 = 0")
    except RuntimeError as exc:
        assert "_query() requires a row-producing statement" in str(exc)
    else:
        raise AssertionError("_query() accepted a mutation")


def test_query_one_select_returns_row(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    row = app_module._query_one("SELECT 1 AS value")
    assert row[0] == 1


def test_query_one_returns_none_for_zero_rows(monkeypatch):
    class EmptyCursor(_FakeCursor):
        def execute(self, sql, params=None):
            self.executed.append((sql, params))
            self.description = [("value",)]
            self._rows = []
            self.rowcount = 0

    class EmptyConn(_FakeConn):
        def cursor(self):
            return EmptyCursor()

    @contextmanager
    def fake_db():
        yield EmptyConn()

    monkeypatch.setattr(app_module, "_db", fake_db)
    assert app_module._query_one("SELECT 1 WHERE 1 = 0") is None


def test_query_supports_returning(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    rows = app_module._query("INSERT INTO users DEFAULT VALUES RETURNING id")
    assert rows[0][0] == 7


def test_execute_update_returns_rowcount(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    count = app_module._execute("UPDATE users SET first_name = first_name WHERE 1 = 0")
    assert count == 2


def test_execute_can_update_last_active_without_fetch_error(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    count = app_module._execute("UPDATE users SET last_active = NOW() WHERE 1 = 0")
    assert count == 2


def test_execute_propagates_errors(monkeypatch):
    class BoomCursor(_FakeCursor):
        def execute(self, sql, params=None):
            raise RuntimeError("boom")

    class BoomConn(_FakeConn):
        def cursor(self):
            return BoomCursor()

    @contextmanager
    def fake_db():
        yield BoomConn()

    monkeypatch.setattr(app_module, "_db", fake_db)
    try:
        app_module._execute("UPDATE users SET first_name = first_name WHERE 1 = 0")
    except RuntimeError as exc:
        assert "boom" in str(exc)
    else:
        raise AssertionError("Expected execute failure")


def test_db_context_commits_and_rolls_back(monkeypatch):
    commits = []
    rollbacks = []

    class TxCursor(_FakeCursor):
        pass

    class TxConn(_FakeConn):
        def __exit__(self, exc_type, exc, tb):
            if exc_type:
                rollbacks.append(True)
            else:
                commits.append(True)
            return False

        def cursor(self):
            return TxCursor()

    class TxPool:
        @contextmanager
        def connection(self):
            with TxConn() as conn:
                yield conn

    monkeypatch.setattr(app_module, "_get_pool", lambda: TxPool())
    rows = app_module._query("SELECT 1")
    assert rows[0][0] == 1
    assert commits and not rollbacks

    commits.clear()
    rollbacks.clear()

    class FailCursor(TxCursor):
        def execute(self, sql, params=None):
            raise RuntimeError("fail")

    class FailConn(TxConn):
        def cursor(self):
            return FailCursor()

    class FailPool:
        @contextmanager
        def connection(self):
            with FailConn() as conn:
                yield conn

    monkeypatch.setattr(app_module, "_get_pool", lambda: FailPool())
    try:
        app_module._query("SELECT 1")
    except RuntimeError:
        pass
    assert rollbacks


def test_sql_with_leading_comments_and_whitespace(monkeypatch):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    rows = app_module._query("\n  -- comment\n  SELECT 1")
    assert rows[0][0] == 1


def test_helper_logging_hides_parameters(monkeypatch, caplog):
    monkeypatch.setattr(app_module, "_db", _fake_db)
    caplog.set_level(logging.DEBUG, logger="namvibe")
    secret = "super-secret-token"
    app_module._query("SELECT 1 WHERE %s = %s", (secret, secret))
    joined = "\n".join(record.message for record in caplog.records)
    assert secret not in joined
