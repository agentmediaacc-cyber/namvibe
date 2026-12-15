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


def test_avatar_requires_access(monkeypatch):
    client = app.test_client()
    assert client.get('/api/explore/avatar/1').status_code == 403
    with client.session_transaction() as state:
        state['user_id'] = 1
    monkeypatch.setattr('app._explore_allowed', lambda uid: False)
    assert client.get('/api/explore/avatar/2').status_code == 403


def test_member_cards_expose_only_public_labels():
    from services.explore_service import member_cards

    class Labels:
        def execute(self, sql, args):
            assert args == ([1,2],)
            return self

        def fetchall(self):
            return [(1, True, True, False,'personal',None), (2, False, False, True,'personal',None)]

    cards = member_cards(Labels(), [(1,'one','One',None),(2,'two','Two',None)])
    assert cards[0]['member_type'] == 'Support' and not cards[0]['verified']
    assert cards[1]['member_type'] == 'Public' and cards[1]['verified']
    assert cards[0]['avatar'] == '/api/explore/avatar/1'
    assert cards[1]['avatar'] is None
