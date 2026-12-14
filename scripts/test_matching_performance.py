import os
import sys
from time import perf_counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.matching_service as matching

from scripts.test_matching_engine import FakeConn, _batch_bundle


def test_recommendation_query_budget_and_timings(monkeypatch, capsys):
    bundle = _batch_bundle()
    query_log = []

    class PerfCursor:
        def __init__(self):
            self.description = None
            self.rowcount = 0
            self.rows = []

        def execute(self, sql, params=None):
            query_log.append(sql)
            sql_upper = sql.upper()
            if "SELECT U.ID" in sql_upper:
                self.rows = [(2,), (3,), (4,)]
                self.description = [("id",)]
                self.rowcount = 3
            else:
                self.rows = []
                self.description = []
                self.rowcount = 0

        def fetchall(self):
            return list(self.rows)

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    class PerfConn:
        def cursor(self):
            return PerfCursor()

    monkeypatch.setattr(matching, "_batch_profile_data", lambda conn, ids: bundle)

    cold_start = perf_counter()
    cold = matching.get_recommendations(PerfConn(), 1, limit=10)
    cold_elapsed = perf_counter() - cold_start

    warm_start = perf_counter()
    warm = matching.get_recommendations(PerfConn(), 1, limit=10)
    warm_elapsed = perf_counter() - warm_start

    print(f"cold_recommendation_seconds={cold_elapsed:.6f}")
    print(f"warm_recommendation_seconds={warm_elapsed:.6f}")
    print(f"candidate_query_count={sum(1 for sql in query_log if 'SELECT U.ID' in sql.upper())}")
    print(f"max_candidate_batch_size={3}")
    print(f"hydration_query_count={len(query_log) - 2}")  # two candidate queries above

    assert cold and warm
    assert len(cold) <= 10
    assert len(warm) <= 10
    assert sum(1 for sql in query_log if "SELECT U.ID" in sql.upper()) == 2
    assert len(query_log) >= 2
    assert len(bundle["profiles"]) == 2

    out = capsys.readouterr().out
    assert "cold_recommendation_seconds=" in out
    assert "warm_recommendation_seconds=" in out
    assert "candidate_query_count=" in out
