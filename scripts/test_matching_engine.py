import os
import sys
from contextlib import contextmanager

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

import services.matching_service as matching


class FakeCursor:
    def __init__(self, handler):
        self.handler = handler
        self.description = None
        self.rowcount = 0
        self.rows = []
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        self.rows, self.description, self.rowcount = self.handler(sql, params)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeTx:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConn:
    def __init__(self, handler):
        self.handler = handler
        self.executed = []

    def cursor(self):
        return FakeCursor(self.handler)

    def transaction(self):
        return FakeTx()


def _eligible_account_fixture(sql):
    normalized = " ".join(sql.upper().split())
    if "SELECT U.ACCOUNT_STATUS, PM.ACCOUNT_STATUS FROM USERS U" in normalized:
        return [("verified", "active")], [("account_status",), ("moderation_status",)], 1
    if "FROM USERS U LEFT JOIN REGISTRATION_ACCOUNT R" in normalized:
        # Active legacy test members have no incomplete registration row.
        return [("verified", None, None, None, 0, True, False)], None, 1
    if "SELECT ACCOUNT_STATUS FROM PROFILE_MODERATION" in normalized:
        return [("active",)], [("account_status",)], 1
    return None


def _batch_bundle():
    return {
        "profiles": {
            1: {
                "id": 1, "username": "alice", "first_name": "Alice", "last_name": "A",
                "avatar": "", "bio": "Travel and music", "age": 29, "gender": "female",
                "location": "Windhoek", "latitude": -22.57, "longitude": 17.09,
                "verified": True, "premium": False, "profile_completion": 88,
                "is_online": True, "last_active": None, "created_at": None,
            },
            2: {
                "id": 2, "username": "bob", "first_name": "Bob", "last_name": "B",
                "avatar": "", "bio": "Music and hiking", "age": 31, "gender": "male",
                "location": "Windhoek", "latitude": -22.57, "longitude": 17.09,
                "verified": False, "premium": True, "profile_completion": 74,
                "is_online": False, "last_active": None, "created_at": None,
            },
        },
        "goals": [
            {"user_id": 1, "slug": "serious"},
            {"user_id": 2, "slug": "serious"},
        ],
        "interests": [
            {"user_id": 1, "name": "travel", "category": "lifestyle"},
            {"user_id": 1, "name": "music", "category": "entertainment"},
            {"user_id": 2, "name": "travel", "category": "lifestyle"},
            {"user_id": 2, "name": "music", "category": "entertainment"},
        ],
        "languages": [
            {"user_id": 1, "language": "English"},
            {"user_id": 1, "language": "Oshiwambo"},
            {"user_id": 2, "language": "English"},
            {"user_id": 2, "language": "Oshiwambo"},
        ],
        "lifestyle": {
            1: {"smoking": "no", "drinking": "socially", "wants_children": "open", "pets": "dog", "political_views": "moderate"},
            2: {"smoking": "no", "drinking": "socially", "wants_children": "open", "pets": "dog", "political_views": "moderate"},
        },
        "looking_for": {
            1: {"min_age": 25, "max_age": 35, "max_distance_km": 100, "languages": ["english"], "preferred_genders": ["male"], "relationship_types": ["serious"], "children_preference": ["open"], "lifestyle_prefs": ["no"], "interest_prefs": ["travel"], "personality_traits": [], "preferred_religions": [], "education_preferences": [], "preferred_locations": ["Windhoek"]},
            2: {"min_age": 26, "max_age": 36, "max_distance_km": 100, "languages": ["english"], "preferred_genders": ["female"], "relationship_types": ["serious"], "children_preference": ["open"], "lifestyle_prefs": ["no"], "interest_prefs": ["travel"], "personality_traits": [], "preferred_religions": [], "education_preferences": [], "preferred_locations": ["Windhoek"]},
        },
        "personality": {
            1: {"love_language": "quality_time", "communication_style": "direct", "attachment_style": "secure", "introvert_extrovert": 55, "emotional_intelligence": 76, "adventure_level": 60},
            2: {"love_language": "quality_time", "communication_style": "direct", "attachment_style": "secure", "introvert_extrovert": 58, "emotional_intelligence": 72, "adventure_level": 62},
        },
        "privacy": {1: {"profile_visibility": "public", "discoverable": True}, 2: {"profile_visibility": "public", "discoverable": True}},
        "moderation": {1: {"account_status": "active"}, 2: {"account_status": "active"}},
    }


def test_preference_helpers_validate_and_summarize():
    class Form:
        def get(self, key, default=""):
            return {"min_age": "24", "max_age": "36", "max_distance_km": "120"}.get(key, default)

        def getlist(self, key):
            return {"preferred_genders": ["female,male"], "languages": ["English, Oshiwambo"]}.get(key, [])

    prefs = matching.normalize_preferences_form(Form())
    assert prefs["min_age"] == 24
    assert prefs["max_age"] == 36
    assert prefs["max_distance_km"] == 120
    labels = matching.preference_summary(prefs)
    assert "Age range" in labels
    assert "Distance" in labels


def test_compatibility_score_uses_shared_profile_data():
    bundle = _batch_bundle()
    score = matching._compatibility_score(FakeConn(lambda s, p: ([], None, 0)), 1, 2, bundle)
    assert 0 <= score["score"] <= 100
    assert score["score"] >= 70
    assert any("interests" in reason.lower() for reason in score["reasons"])
    assert any("speak" in reason.lower() for reason in score["reasons"])


def test_recommendations_are_deterministic(monkeypatch):
    bundle = _batch_bundle()
    monkeypatch.setattr(matching, "_candidate_ids", lambda conn, user_id, limit=24: [2])
    monkeypatch.setattr(matching, "_batch_profile_data", lambda conn, ids: bundle)
    recs1 = matching.get_recommendations(FakeConn(lambda s, p: ([], None, 0)), 1, limit=10)
    recs2 = matching.get_recommendations(FakeConn(lambda s, p: ([], None, 0)), 1, limit=10)
    assert recs1 == recs2
    assert recs1[0]["username"] == "bob"
    assert 0 <= recs1[0]["compatibility"] <= 100
    assert recs1[0]["profile_url"].endswith("/profile/@bob")
    assert "email" not in recs1[0]
    assert "password" not in recs1[0]
    assert "session" not in recs1[0]


def test_candidate_query_applies_hard_exclusions():
    executed = []

    def handler(sql, params):
        executed.append((sql, params))
        if "SELECT U.ID" in sql.upper():
            return [(2,)], [("id",)], 1
        return [], None, 0

    matching._candidate_ids(FakeConn(handler), 1, limit=5)
    sql = executed[0][0].upper()
    assert "PROFILE_BLOCKED" in sql
    assert "PROFILE_MODERATION" in sql
    assert "PROFILE_PRIVACY" in sql
    assert "MATCHES" in sql
    assert "SWIPES" in sql
    assert "DISCOVERABLE" in sql
    assert "LEAST" in sql and "GREATEST" in sql


def test_like_is_idempotent_and_match_pair_canonical(monkeypatch):
    seen = []
    def handler(sql, params):
        seen.append((sql, params))
        eligible = _eligible_account_fixture(sql)
        if eligible is not None:
            return eligible
        sql_upper = sql.upper()
        if "INSERT INTO SWIPES" in sql_upper:
            return [(1,)], [("id",)], 1
        if "SELECT 1" in sql_upper and "FROM SWIPES" in sql_upper:
            return [(1,)], [("exists",)], 1
        if "INSERT INTO MATCHES" in sql_upper:
            return [(9,)], [("id",)], 1
        if "FROM MATCHES" in sql_upper and "SELECT ID" in sql_upper:
            return [], [("id",)], 0
        return [], None, 0
    conn = FakeConn(handler)
    result = matching.like_user(conn, 11, 22)
    assert result["liked"] is True
    assert result["match_created"] is True
    assert any("LEAST" in sql.upper() and "GREATEST" in sql.upper() for sql, _ in seen if "INSERT INTO MATCHES" in sql.upper())


def test_recommendation_batch_is_bounded(monkeypatch):
    executed = []
    class BatchCursor(FakeCursor):
        def execute(self, sql, params=None):
            executed.append(sql)
            super().execute(sql, params)
    class BatchConn(FakeConn):
        def cursor(self):
            return BatchCursor(lambda s, p: ([], None, 0))
    bundle = _batch_bundle()
    monkeypatch.setattr(matching, "_candidate_ids", lambda conn, user_id, limit=24: [2])
    monkeypatch.setattr(matching, "_batch_profile_data", lambda conn, ids: bundle)
    matching.get_recommendations(BatchConn(lambda s, p: ([], None, 0)), 1, limit=10)
    assert len(executed) <= 5


def _mutation_handler(sql, params):
    eligible = _eligible_account_fixture(sql)
    if eligible is not None:
        return eligible
    sql_upper = sql.upper()
    if "INSERT INTO SWIPES" in sql_upper:
        return ([(1,)] if "RETURNING" in sql_upper else []), [("id",)] if "RETURNING" in sql_upper else None, 1
    if "SELECT 1" in sql_upper and "FROM SWIPES" in sql_upper:
        return [(1,)], [("exists",)], 1
    if "INSERT INTO MATCHES" in sql_upper:
        return [(9,)], [("id",)], 1
    if "DELETE FROM SWIPES" in sql_upper or "DELETE FROM MATCHES" in sql_upper:
        return [(1,)], [("id",)], 1
    return [], None, 0


def test_like_creates_match_when_reciprocal_like_exists():
    conn = FakeConn(_mutation_handler)
    result = matching.like_user(conn, 1, 2)
    assert result["liked"] is True
    assert result["match_created"] is True


def test_pass_and_undo_pass_are_idempotent():
    conn = FakeConn(_mutation_handler)
    passed = matching.pass_user(conn, 1, 2)
    undone = matching.undo_pass(conn, 1, 2)
    assert passed["passed"] is True
    assert undone["undone"] is True


def test_unmatch_removes_match():
    conn = FakeConn(_mutation_handler)
    assert matching.unmatch(conn, 1, 2) is True


def test_like_fails_closed_when_account_eligibility_is_absent():
    result = matching.like_user(FakeConn(lambda sql, params: ([], None, 0)), 1, 2)
    assert result["liked"] is False
    assert result["match_created"] is False
