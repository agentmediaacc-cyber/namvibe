"""Regression contracts for the public discovery account policy."""

from pathlib import Path

from services.discovery_policy import is_internal_account, public_account_sql


ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text()
MATCHING = (ROOT / "services/matching_service.py").read_text()
FRIENDS = (ROOT / "services/friend_service.py").read_text()
POSTS = (ROOT / "services/post_service.py").read_text()


def test_established_internal_namespaces_and_states_are_precise():
    for username, email in (
        ("prod_smoke_alpha", "member@example.com"),
        ("nvhome_deadbeef", "member@example.com"),
        ("nvsocial_example", "member@example.com"),
        ("normal_member", "user@namvibe.local"),
    ):
        assert is_internal_account(username, email)

    # Do not turn this into a broad substring filter.
    assert not is_internal_account("contestant", "member@example.com")
    assert not is_internal_account("testing_the_waters", "member@example.com")


def test_canonical_sql_contains_only_approved_fixture_and_state_rules():
    sql = public_account_sql("u").lower()
    assert "prod_smoke_" in sql
    assert "nvhome_" in sql
    assert "nvsocial_" in sql
    assert "@namvibe.local" in sql
    for state in ("suspended", "blocked", "rejected", "deactivated", "inactive", "deleted", "banned"):
        assert state in sql


def test_homepage_member_queries_use_the_canonical_policy():
    # The query is rendered from the shared policy at import time; these
    # assertions guard against a future live-lineage replacement with a
    # fixture-specific expression.
    assert "public_account_sql(\"u\")" in APP
    assert "public_account_sql('users')" in APP
    # The live homepage reads directly, without the retired discovery cache.
    home = APP.split("def homepage():", 1)[1].split("def login():", 1)[0]
    search = APP.split("def api_friend_find():", 1)[1].split("def api_explore_communities", 1)[0]
    assert 'public_account_sql("u")' in home
    assert "public_account_sql('u')" in search
    for query in (home, search):
        assert "profile_blocked" in query
        assert "discoverable" in query
        assert "profile_visibility" in query


def test_all_public_discovery_services_share_the_policy():
    assert "public_account_sql('u')" in MATCHING
    assert "public_account_sql('u')" in FRIENDS
    assert "public_account_sql('u')" in POSTS
    assert "NOT LIKE '%%test%%'" not in MATCHING
