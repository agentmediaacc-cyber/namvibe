import pytest
from app import _db
from test_wallet_topups import accounts
from scripts.vault_fixture import unlock, PIN, CSRF
from services import live_rewards as r, live_stream_service as live
from services.wallet_service import get_balance
from services.wallet_vault import available


def run(n, audience, state=(0,0,0)):
    for _ in range(n):
        state = r.advance(*state,10000,audience)
    return state


def test_schedule():
    assert run(180,2)==(0,0,0)
    assert run(179,3)[2]==0
    assert run(180,3)==(r.BASE,0,2)
    assert run(360,3)==(r.BASE,0,2)
    assert run(60,99)[2]==0
    assert run(59,100)[2]==0
    assert run(60,100)[2]==1
    assert run(180,100)==(r.BASE,0,5)
    assert run(360,101)==(r.BASE,0,8)
    assert run(1,99,run(59,100))==(600000,0,0)
    assert run(1,2,run(179,3))==(0,0,0)
    assert r.advance(1000,1000,2,26000,100)==(0,0,2)
    assert r.advance(r.BASE,5000,6,10000,0)==(r.BASE,0,6)


def test_evidence_and_claim(accounts,monkeypatch):
    owner,(host,viewer)=accounts
    h,v=unlock(host),unlock(viewer)
    headers={"X-CSRF-Token":"wallet-test"}
    with _db() as db:
        sid=live.start_stream(db,host,"Rewards")["stream_id"]
        name=db.execute("select username from users where id=%s",(viewer,)).fetchone()[0]
        live.join_stream(db,viewer,sid)
    url=f"/api/live/{sid}/progress"
    try:
        monkeypatch.setattr(r,'evidence',lambda room,user:(True,[user,name,name]))
        assert v.post(url,json={},headers=headers).status_code==403
        data=h.post(url,json={"audience":120,"points":200},headers=headers).json
        assert data['audience']==1 and data['points']==0
        with _db() as db:
            db.execute("UPDATE live_host_progress SET points=159 WHERE stream_id=%s",(sid,))
        route='/wallet/live-rewards'
        form=dict(CSRF,pin=PIN,used="0")
        assert h.post(route,data=form).status_code==303
        with _db() as db:
            assert available(db,host)==0
            db.execute("UPDATE live_host_progress SET points=160 WHERE stream_id=%s",(sid,))
        assert h.post(route,data=dict(form,pin="11111")).status_code==303
        with _db() as db:
            assert available(db,host)==0
        assert h.post(route,data=form).status_code==303
        assert h.post(route,data=form).status_code==303
        with _db() as db:
            assert available(db,host)==40 and get_balance(db,host)['coins']==40
            assert r.summary(db,host)['available']==0
            assert r.summary(db,viewer)['available']==0
        assert h.get('/live/analytics').status_code==200
        hold=dict(CSRF,pin=PIN,name="Example Member",phone="0810000098",terms="yes",coins="40",bank="Example Bank",branch="123456",account_type="Savings",account="123456789",quote="bank:40:360")
        assert h.post('/wallet/withdraw',data=hold).status_code==303
        with _db() as db:
            assert available(db,host)==0
            assert db.execute("SELECT coins,method,state FROM wallet_requests WHERE user_id=%s",(host,)).fetchone()==(40,"bank","held")
    finally:
        with _db() as db:
            db.execute("DELETE FROM live_host_conversions WHERE host_id=%s",(host,))
            db.execute("DELETE FROM live_host_progress WHERE stream_id=%s",(sid,))
            db.execute("DELETE FROM live_streams WHERE id=%s",(sid,))
