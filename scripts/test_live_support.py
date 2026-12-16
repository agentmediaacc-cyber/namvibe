import uuid
import pytest
from app import _db
from test_wallet_topups import accounts
from scripts.vault_fixture import unlock, PIN, CSRF, client
from services.wallet_service import credit_wallet, get_balance
from services.wallet_vault import available
from services import live_stream_service as live

def test_live_earnings(accounts, wallet_test_credits):
    owner,(host,viewer)=accounts
    h,c=unlock(host),unlock(viewer)
    with _db() as db:
        credit_wallet(db,viewer,30)
        sid=live.start_stream(db,host,"Music")["stream_id"]
    url=f"/api/live/{sid}"
    def send(session=c,**overrides):
        data=dict(pin=PIN,gift_id="tip",amount=21,recipient=host,request_id=str(uuid.uuid4()))
        data.update(overrides)
        return session.post(url+"/gifts",json=data,headers={"X-CSRF-Token":"wallet-test"})
    try:
        assert send().status_code==400
        for _ in range(2):
            assert c.post(url+"/join",data=CSRF).status_code==200
        snap=c.get(url+"/support").json
        assert snap['viewers']==1 and snap['people'][0]['id']==host
        assert send(pin='11111').status_code==403
        for change in [dict(amount=-1),dict(amount=1.2),dict(gift_id="sun",amount=1),dict(recipient=viewer),dict(amount=35),dict(recipient=owner)]:
            assert send(**change).status_code==400
        k=str(uuid.uuid4())
        one=send(request_id=k)
        assert one.status_code==201,one.json
        assert send(request_id=k).json['replayed']
        assert send(request_id=k,amount=2).status_code==400
        assert h.get(url+'/support').json['received']==21
        with _db() as db:
            assert get_balance(db,viewer)['coins']==9 and available(db,host)==21
            assert db.execute('select count(*) from live_gifts where stream_id=%s',(sid,)).fetchone()[0]==1
        form=dict(CSRF,pin=PIN,name="Example Member",phone="0810000098",terms="yes",coins="10",quote="ewallet:10:90")
        assert h.post('/wallet/withdraw',data=form).status_code==303
        with _db() as db:
            assert available(db,host)==11
            assert db.execute("SELECT coins FROM wallet_requests WHERE user_id=%s AND state='held'",(host,)).fetchone()==(10,)
        assert send(h,recipient=viewer,gift_id="clap",amount=2).status_code==201
        with _db() as db:
            assert available(db,viewer)==0 and available(db,host)==9
            assert db.execute("SELECT earnings_coins FROM live_streams WHERE id=%s",(sid,)).fetchone()[0]==21
            live.leave_stream(db,viewer,sid)
            live.leave_stream(db,viewer,sid)
        assert send(amount=1).status_code==400
        with _db() as db:
            live.end_stream(db,host,sid)
        assert send(amount=1).status_code==400
    finally:
        with _db() as db:
            db.execute("DELETE FROM live_streams WHERE id=%s",(sid,))

def test_two_viewers_and_concurrent_confirmation(accounts, wallet_test_credits):
    from concurrent.futures import ThreadPoolExecutor
    from scripts.vault_fixture import verify
    owner,(viewer,receiver)=accounts
    with _db() as db:
        name="host"+uuid.uuid4().hex[:10]
        host=db.execute("INSERT INTO users(username,email,password_hash) VALUES (%s,%s,'test') RETURNING id",(name,name+"@example.test")).fetchone()[0]
        verify(db,host,owner)
        credit_wallet(db,viewer,12)
        sid=live.start_stream(db,host,"Two viewers")["stream_id"]
        for uid in (viewer, receiver):
            assert live.join_stream(db,uid,sid)['ok']
    try:
        key=uuid.uuid4()
        def deliver(_):
            with _db() as db:
                return live.send_gift(db,viewer,sid,'beat',request_id=key,amount=5,recipient=receiver)
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(deliver,range(2)))
        assert all(r['ok'] for r in results)
        assert sum(bool(r.get('replayed')) for r in results)==1
        with _db() as db:
            assert get_balance(db,viewer)['coins']==7 and available(db,receiver)==5
            assert get_balance(db,host)['coins']==0
            db.execute("UPDATE users SET account_status='suspended' WHERE id=%s",(receiver,))
            assert not live.send_gift(db,viewer,sid,'tip',request_id=uuid.uuid4(),amount=1,recipient=receiver)['ok']
            assert get_balance(db,viewer)['coins']==7
    finally:
        with _db() as db:
            db.execute("DELETE FROM live_streams WHERE id=%s",(sid,))
            db.execute("DELETE FROM users WHERE id=%s",(host,))

def test_stage_approval_requires_active_request(accounts):
    _,(host,viewer)=accounts
    with _db() as db:
        sid=live.start_stream(db,host,"Guest approval")["stream_id"]
        try:
            assert live.join_stream(db,viewer,sid)["ok"]
            assert not live.approve_guest(db,host,sid,viewer)["ok"]
            assert live.request_guest(db,viewer,sid)["ok"]
            assert live.approve_guest(db,host,sid,viewer)["ok"]
            assert not live.approve_guest(db,host,sid,viewer)["ok"]
            assert live.leave_stream(db,viewer,sid)["ok"]
            assert live.join_stream(db,viewer,sid)["ok"]
            assert live.get_stream(db,sid,viewer)["my_role"]=="viewer"
            assert not live.approve_guest(db,host,sid,viewer)["ok"]
        finally:
            db.execute("DELETE FROM live_streams WHERE id=%s",(sid,))
