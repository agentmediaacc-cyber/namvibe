import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
from app import app,_db
from services.wallet_service import credit_wallet,get_balance


from scripts.vault_fixture import verify, unlock, PIN
@pytest.fixture
def members():
    ids=[]
    with _db() as db:
        assert db.info.host in ('localhost','127.0.0.1') and db.info.dbname.endswith('_test')
        for _ in range(2):
            name='wc'+uuid.uuid4().hex[:10]
            uid=db.execute("INSERT INTO users(username,email,password_hash) VALUES (%s,%s,'test') RETURNING id",
                           (name,name+'@example.test')).fetchone()[0]
            ids.append((uid,name))
        for i in range(2):
            verify(db,ids[i][0],ids[1-i][0])
        credit_wallet(db,ids[0][0],500)
    try:
        yield ids
    finally:
        with _db() as db:
            db.execute('DELETE FROM profile_verification WHERE user_id=ANY(%s)',([u[0] for u in ids],))
            db.execute('DELETE FROM users WHERE id=ANY(%s)',([u[0] for u in ids],))


headers={'X-CSRF-Token':'wallet-test'}


def test_wallet_controls(members):
    (a,_),(b,name)=members
    c=unlock(a)
    assert app.test_client().get('/api/wallet').status_code==401
    assert c.get('/wallet').status_code==200
    assert c.get('/api/wallet').json['balance']['coins']==500
    assert c.post('/api/wallet/subscribe',headers=headers,json={'plan_type':'annual'}).status_code==403
    assert c.get('/api/wallet').json['subscription'] is None
    assert c.get('/api/wallet/people?q='+name).json['people'][0]['id']==b
    data=dict(pin=PIN,request_id=str(uuid.uuid4()),receiver_id=b,username=name,gift_id='rose',price=100)
    assert c.post('/api/wallet/gift',json=data).status_code==403
    for changes in [dict(price=1),dict(receiver_id=a),dict(receiver_id='x'),dict(message='x'*201),dict(request_id='')]:
        assert c.post('/api/wallet/gift',headers=headers,json={**data,**changes}).status_code in (400,409)
    assert c.post('/api/wallet/gift',headers=headers,json={**data,'price':2500,'gift_id':'crown'}).status_code==400
    with _db() as db:
        db.execute("INSERT INTO profile_blocked(blocker_id,blocked_id) VALUES(%s,%s)",(b,a))
    assert c.post('/api/wallet/gift',headers=headers,json=data).status_code==404
    assert c.get('/api/wallet').json['balance']['coins']==500


def test_repeated_gift(members):
    (a,_),(b,name)=members
    data=dict(pin=PIN,request_id=str(uuid.uuid4()),receiver_id=b,username=name,gift_id='rose',price=100)
    c=unlock(a)
    def send(_):
        return c.post('/api/wallet/gift',headers=headers,json=data)
    with ThreadPoolExecutor(2) as pool:
        responses=list(pool.map(send,range(2)))
    assert [r.status_code for r in responses]==[200,200]
    assert sum(bool(r.json['result'].get('replayed')) for r in responses)==1
    with _db() as db:
        assert get_balance(db,a)['coins']==400
        assert get_balance(db,b)['coins']==100
        assert db.execute('SELECT count(*) FROM gift_transactions WHERE sender_id=%s',(a,)).fetchone()[0]==1
    assert unlock(b).get('/api/wallet').json['transactions'][0]['reference_type']=='gift_received'
    page=c.get('/api/wallet/history?limit=1').json
    assert page['transactions'][0]['counterpart']==name
    assert page['more']
    prev=c.get('/api/wallet/history?before='+str(page['transactions'][0]['id'])).json
    assert prev['transactions'][0]['balance_after']==500 and not prev['more']


pytestmark = pytest.mark.usefixtures("wallet_test_credits")
