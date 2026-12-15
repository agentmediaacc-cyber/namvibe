"""Check the Explore boundary independently of stored member content."""
from app import app


def test_explore_guest():
    client = app.test_client()
    assert client.get('/explore').status_code == 302
    assert client.get('/api/explore/results').status_code == 401


def test_explore_setup(monkeypatch):
    client = app.test_client()
    with client.session_transaction() as state:
        state['user_id'] = 1
    monkeypatch.setattr('app._member_access_for', lambda uid: (
        False, 'verification_pending', {'state':'REGISTERED_UNVERIFIED', 'next_path':'/profile/setup'}))
    assert client.get('/explore').location == '/profile/setup'
    for category in ('posts','people','hashtags','reels','communities'):
        assert client.get('/api/explore/results?type=' + category).status_code == 403
