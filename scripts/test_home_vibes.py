from datetime import date
import pytest
from services.home_vibes import question_for, rank_home_posts, vote, suggestions, trending

def test_rank_is_bounded_and_preserves_chronological_modes():
    rows = [{"id":1,"home_affinity":0},{"id":2,"home_affinity":4},{"id":3,"home_affinity":0}]
    assert [r["id"] for r in rank_home_posts(rows, "discover")] == [2,1,3]
    assert rank_home_posts(rows,"friends") == rows
    assert rank_home_posts(rows,"following") == rows
    assert [r["id"] for r in rows] == [1,2,3]

def test_question_rotation():
    assert len(question_for(date(2026,12,17))[1]) == 4
    assert question_for(date(2026,12,17)) != question_for(date(2026,12,18))

@pytest.mark.parametrize("bad", [[],None,{},{"choice":True},{"choice":-1},{"choice":4},{"choice":0,"day":"2020-01-01"}])
def test_invalid_vote_never_writes(bad):
    with pytest.raises(ValueError):
        vote(None,1,bad)

class Empty:
    def execute(self, sql, params):
        assert sql.count("%s") == len(params)
        assert "profile_blocked" in sql
        assert "profile_privacy" in sql
        return self
    def fetchall(self): return []

def test_suggestion_and_trending_predicates():
    assert suggestions(Empty(),1) == []
    assert trending(Empty(),1) == []
