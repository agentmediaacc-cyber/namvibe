"""Short signup can connect with friends without acquiring privileged status."""
import uuid
from app import app, _db
from services.authz_service import member_access
from services.call_service import _user_can_call
from services.messaging_service import _user_can_message
from services.registration_service import create_account


def test_short_signup_friend_communication():
    members = []
    try:
        for n in range(2):
            name = 'nvsocial_'+uuid.uuid4().hex[:12]
            with _db() as db:
                ok,uid,errors=create_account(db,dict(username=name,email=name+'@example.test',
                    dob='1996-04-17',password=uuid.uuid4().hex),defer_profile=True)
                assert ok,errors
            c=app.test_client()
            members.append((uid,name,c))
            with c.session_transaction() as s:
                s.update(user_id=uid,username=name,_csrf_token='local-test')
        (a,an,ac),(b,bn,bc)=members
        headers={'X-CSRF-Token':'local-test','Accept':'application/json'}
        with _db() as db:
            assert not member_access(db,a)[0]
            assert not _user_can_call(db,a,b)[0]
            assert not _user_can_message(db,b,a)[0]
        for uid,name,c in members:
            peer,pname,_=members[uid==a]
            assert c.get('/profile/@'+pname).status_code==200
            assert c.get('/api/calls/active').status_code==200
            home = c.get('/').text
            assert 'data-story-setup' in home and 'data-story-create' not in home
            assert c.get('/api/stories').status_code == 403
            assert c.post('/profile/action/follow',data={'target_id':peer},headers=headers).status_code==200
        req=ac.post('/api/friends/request',json={'receiver_id':b},headers=headers)
        assert req.status_code==200,req.data
        assert bc.post('/api/friends/accept',json={'request_id':req.json['request_id']},headers=headers).status_code==200
        for uid,name,c in members:
            peer,pname,_=members[uid==a]
            for mode in ['friends','following']:
                assert f'data-person="{peer}"' in c.get('/?feed='+mode).text
                assert f'data-member-id="{peer}"' in c.get('/profile/connections?tab='+mode).text
            assert c.get('/messages/'+pname).status_code==200
            with _db() as db:
                assert _user_can_call(db,uid,peer)[0]
                assert _user_can_message(db,uid,peer)[0]
                assert not member_access(db,uid)[0]
        with _db() as db:
            db.execute("UPDATE users SET account_status='suspended' WHERE id=%s",(b,))
        assert bc.get('/api/calls/active').status_code==403
        with _db() as db:
            assert not _user_can_call(db,a,b)[0]
            assert not _user_can_message(db,b,a)[0]
    finally:
        with _db() as db:
            db.execute("DELETE FROM users WHERE id=ANY(%s)",([u[0] for u in members],))
