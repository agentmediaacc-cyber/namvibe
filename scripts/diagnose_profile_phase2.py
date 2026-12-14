"""Disposable-QA-only profile SQL timing probe; never enable in production."""

import os
import re
import statistics
import sys
import time
from collections import defaultdict
from contextlib import contextmanager

if not os.getenv("DATABASE_URL"):
    raise SystemExit("DATABASE_URL is required for disposable QA")

import app
sys.path.insert(0, os.path.dirname(__file__))
from test_profile_read_performance import _FIXTURE_IDS, VIEWER_USERNAME, _ensure_disposable_fixture

_ensure_disposable_fixture()


def normalize(sql):
    return re.sub(r"\s+", " ", sql).strip()


class State:
    def __init__(self):
        self.rows = []


class Cursor:
    def __init__(self, cursor, state):
        self.cursor = cursor
        self.state = state

    def execute(self, sql, params=None, *args, **kwargs):
        started = time.perf_counter()
        try:
            delay_ms = float(os.getenv("PROFILE_SQL_DELAY_MS", "0"))
            if delay_ms:
                time.sleep(delay_ms / 1000)
            return self.cursor.execute(sql, params, *args, **kwargs)
        finally:
            self.state.rows.append((normalize(sql), time.perf_counter() - started))

    def executemany(self, sql, params_seq, *args, **kwargs):
        started = time.perf_counter()
        try:
            delay_ms = float(os.getenv("PROFILE_SQL_DELAY_MS", "0"))
            if delay_ms:
                time.sleep(delay_ms / 1000)
            return self.cursor.executemany(sql, params_seq, *args, **kwargs)
        finally:
            self.state.rows.append((normalize(sql), time.perf_counter() - started))

    def __enter__(self):
        self.cursor.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self.cursor.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class Connection:
    def __init__(self, conn, state):
        self.conn = conn
        self.state = state

    def cursor(self, *args, **kwargs):
        return Cursor(self.conn.cursor(*args, **kwargs), self.state)

    def __getattr__(self, name):
        return getattr(self.conn, name)


class Pool:
    def __init__(self, pool, state):
        self.pool = pool
        self.state = state

    @contextmanager
    def connection(self):
        started = time.perf_counter()
        with self.pool.connection() as conn:
            yield Connection(conn, self.state)
        self.state.rows.append(("<db-context>", time.perf_counter() - started))

    def __getattr__(self, name):
        return getattr(self.pool, name)


def request(viewer_id=None):
    app._close_pool()
    real_pool = app._get_pool()
    state = State()
    original = app._get_pool
    app._get_pool = lambda: Pool(real_pool, state)
    app.app._schema_readiness_state = "READY"
    client = app.app.test_client()
    if viewer_id is not None:
        with client.session_transaction() as session:
            session["user_id"] = viewer_id
    started = time.perf_counter()
    response = client.get("/profile/@fs_acc_a")
    elapsed = time.perf_counter() - started
    app._get_pool = original
    app._pool = real_pool
    app._close_pool()
    return response, state, elapsed


def report(label, viewer_id=None):
    response, state, elapsed = request(viewer_id)
    grouped = defaultdict(list)
    for sql, duration in state.rows:
        if sql != "<db-context>":
            grouped[sql].append(duration)
    print(f"{label}: status={response.status_code} elapsed={elapsed:.3f}s statements={sum(map(len, grouped.values()))} contexts={sum(1 for sql, _ in state.rows if sql == '<db-context>')}")
    ranked = sorted(grouped.items(), key=lambda item: sum(item[1]), reverse=True)
    for sql, durations in ranked:
        print(f"  count={len(durations):2d} total={sum(durations):.4f}s max={max(durations):.4f}s sql={sql[:220]}")


if __name__ == "__main__":
    report("anonymous")
    report("authenticated", viewer_id=_FIXTURE_IDS[VIEWER_USERNAME])
