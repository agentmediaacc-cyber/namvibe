import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import app, _db
from services.wallet_service import get_balance


from scripts.vault_fixture import verify, unlock, PIN, CSRF, client
from services.wallet_service import credit_wallet, debit_wallet
from services.wallet_vault import available


@pytest.fixture
def accounts():
    with _db() as db:
        assert db.info.host in ("localhost", "127.0.0.1") and db.info.dbname.endswith("_test")

        def create():
            name = "wc" + uuid.uuid4().hex[:10]
            return db.execute("INSERT INTO users(username,email,password_hash) VALUES (%s,%s,'test') RETURNING id",
                              (name, name + "@example.test")).fetchone()[0]

        # Audit actors must persist in this isolated test database.
        actor = db.execute("SELECT user_id FROM staff_accounts WHERE status='active' AND is_platform_owner").fetchone()
        if actor:
            owner = actor[0]
        else:
            owner = create()
            db.execute("INSERT INTO staff_accounts(user_id,role_code,is_platform_owner) VALUES (%s,'super_admin',true)", (owner,))
        users = [create(), create()]
        for user in users:
            verify(db, user, owner)
    try:
        yield owner, users
    finally:
        with _db() as db:
            db.execute("DELETE FROM wallet_requests WHERE user_id=ANY(%s)", (users,))
            db.execute("DELETE FROM wallet_topups WHERE user_id=ANY(%s)", (users,))
            db.execute("DELETE FROM users WHERE id=ANY(%s)", (users,))


def test_external_payments(accounts):
    owner, users = accounts
    url = "/wallet/top-up"
    admin = "/admin/finance/topups"
    member = unlock(users[0])
    assert member.get(admin).status_code == 403
    assert client(owner).get(admin).status_code == 200
    form = dict(method="fnb", amount="50", name="QA Example", phone="0810000000", pin=PIN, terms="yes")
    assert member.post(url, data=form).status_code in (400, 403)
    form["_csrf_token"] = "wallet-test"
    for amount in ("15", "-10", "10.5", "0"):
        member.post(url, data=dict(form, amount=amount))
    with _db() as db:
        assert not db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s", (users[0],)).fetchone()
    paths = []
    refs = []
    for user in users:
        c = member if user==users[0] else unlock(user)
        for _ in range(2):
            assert c.post(url, data=form).status_code == 303
        with _db() as db:
            ref = db.execute('SELECT ref FROM wallet_requests WHERE user_id=%s',(user,)).fetchone()[0]
        refs.append(ref)
        path = '/wallet/deposit/'+ref
        assert c.get(path+'.pdf').data.startswith(b'%PDF')
        assert unlock(next(u for u in users if u!=user)).get(path+'.pdf').status_code==404
        member=unlock(users[0]) if user!=users[0] else member
        assert c.post(path, data=dict(CSRF,action='sent')).status_code==303
        assert c.post(path, data=dict(CSRF,action='sent')).status_code==409
        with _db() as db:
            assert get_balance(db, user)["coins"] == 0
            rows = db.execute("SELECT id,coins FROM wallet_topups WHERE user_id=%s", (user,)).fetchall()
            assert len(rows) == 1 and rows[0][1] == 5
            paths.append(f"{admin}/{rows[0][0]}")
    data = dict(reference=refs[0],_csrf_token="wallet-test", action="approve", receipt=uuid.uuid4().hex, received="50", confirmed="yes")
    assert member.post(paths[0], data=data).status_code == 403
    for invalid in (dict(data, reference="INVALID"), dict(data, received="10"), dict(data, confirmed="no")):
        client(owner).post(paths[0], data=invalid)
    with _db() as db:
        assert get_balance(db, users[0])["coins"] == 0
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda path: client(owner).post(path, data=data).status_code, [paths[0]]*2)) == [303, 303]
    replay = dict(data, reference=refs[1], receipt="-" + data["receipt"].upper())
    assert client(owner).post(paths[1], data=replay).status_code == 303
    assert client(owner).post(paths[1], data=dict(data, action="reject", reason="Payment already credited")).status_code == 303
    with _db() as db:
        assert [get_balance(db, u)["coins"] for u in users] == [5, 0]
        assert db.execute("SELECT count(*) FROM wallet_transactions WHERE user_id=ANY(%s)", (users,)).fetchone()[0] == 1
    dashboard = client(owner).get(admin).data
    assert refs[0].encode() in dashboard and b"Verified" in dashboard
    assert b"Approved" in member.get(url).data
    assert b"Payment already credited" in unlock(users[1]).get(url).data


def test_secure_withdrawals(accounts):
    owner, (uid, other) = accounts
    url = "/wallet/withdraw"
    admin = "/admin/finance/payouts"
    c = unlock(uid)
    a = client(owner)
    assert c.get(admin).status_code == 403
    assert a.get(admin).status_code == 200
    form = dict(CSRF, pin=PIN, name="Example Member", phone="0810000098", terms="yes", coins="10", quote="ewallet:10:90")
    with _db() as db:
        credit_wallet(db, uid, 20, "Gift", "gift_received")
    c.post(url, data=form)
    with _db() as db:
        assert get_balance(db,uid)["coins"] == 20
        credit_wallet(db,uid,2)
    c.post(url,data=dict(form,quote="ewallet:10:100"))
    with _db() as db:
        assert get_balance(db,uid)["coins"] == 22
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda _:c.post(url,data=form).status_code,range(2))) == [303,303]
    with _db() as db:
        assert get_balance(db,uid)["coins"] == 12 and available(db,uid)==10
        ref=db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s",(uid,)).fetchone()[0]
    reject=dict(CSRF,ref=ref,action="rejected",unpaid="yes")
    assert a.post(admin,data=reject).status_code==303
    assert a.post(admin,data=reject).status_code==409
    with _db() as db:
        assert available(db,uid)==20
    bank=dict(form,coins="11",quote="bank:11:99",bank="QA Bank",branch="123456",account_type="Current",account="00009098")
    assert c.post(url,data=bank).status_code==303
    with _db() as db:
        ref=db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s AND state='held'",(uid,)).fetchone()[0]
    paid=dict(CSRF,ref=ref,action="paid",net="99",receipt=uuid.uuid4().hex,confirmed="yes")
    assert a.post(admin,data=paid).status_code==409
    assert a.post(admin,data=dict(CSRF,ref=ref,action="processing")).status_code==303
    assert b"00009098" in a.get(admin).data
    assert a.post(admin,data=paid).status_code==303
    assert a.post(admin,data=paid).status_code==409
    with _db() as db:
        assert available(db,uid)==9
        debit_wallet(db,uid,11)
        credit_wallet(db,uid,50)
        assert available(db,uid)==0
    c.post(url,data=form)
    with _db() as db:
        assert get_balance(db,uid)["coins"]==50


def test_vault_lock(accounts):
    owner, (uid, other) = accounts
    c=client(uid)
    assert c.get('/api/wallet').status_code==403
    c=unlock(uid)
    assert c.get('/api/wallet').status_code==200
    for _ in range(5):
        c.post('/wallet/vault',data=dict(CSRF,pin='98765'))
    assert c.get('/api/wallet').status_code==403
    assert c.post('/wallet/vault',data=dict(CSRF,pin=PIN)).status_code==200
    c=unlock(other)
    with _db() as db:
        db.execute("UPDATE profile_verification SET expires_at=now() WHERE user_id=%s",(other,))
    assert c.get('/api/wallet').status_code==403
    assert c.get('/wallet/vault').status_code==403
    assert c.post('/api/live/1/gifts',data=CSRF).status_code==403


pytestmark = pytest.mark.usefixtures("wallet_test_credits")


def payment(users):
    with _db() as db:
        name = db.execute("SELECT username FROM users WHERE id=%s",(users[1],)).fetchone()[0]
    return dict(pin=PIN, username=name, receiver_id=users[1], amount=12, request_id=str(uuid.uuid4()))


def test_coin_delivery(accounts):
    owner, users = accounts
    a,b = users
    sender,receiver,finance = unlock(a),unlock(b),client(owner)
    with _db() as db:
        credit_wallet(db,a,200)
        code = db.execute("SELECT i.code FROM wallet_serials s JOIN wallet_issues i ON s.issue=i.id WHERE holder=%s",(a,)).fetchone()[0]
    path = "/api/wallet/transfer"
    registry = "/admin/finance/coins"
    payload = payment(users)
    def send(body):
        return sender.post(path,json=body,headers={"X-CSRF-Token":"wallet-test"})
    assert sender.post(path,json=payload).status_code==403
    for change in (dict(amount=1.5),dict(amount=-1),dict(receiver_id=a),dict(code="forged"),dict(amount=201)):
        assert send(dict(payload,**change)).status_code in (400,409)
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(send,[payload,payload]))
    assert [r.status_code for r in results]==[200,200]
    assert sum(r.json['replayed'] for r in results)==1
    ref=results[0].json["reference"]
    assert results[1].json["reference"]==ref
    assert send(dict(payload,amount=1)).status_code==409
    assert receiver.get(registry).status_code==403
    page=finance.get(registry)
    assert ref.encode() in page.data and code.encode() in page.data
    for c,expected in [(sender,188),(receiver,12)]:
        r=c.get('/api/wallet')
        assert code.encode() not in r.data and ref.encode() in r.data and r.json["balance"]["coins"]==expected
    with _db() as db:
        assert available(db,b)==0
        assert db.execute("SELECT count(*) FROM wallet_movements WHERE sender=%s",(a,)).fetchone()[0]==1
    assert finance.post(registry,data=dict(CSRF,ref=ref,action="hold")).status_code==303
    assert send(dict(payload,request_id=str(uuid.uuid4()))).status_code==409
    with _db() as db:
        alerts = db.execute("SELECT ref FROM wallet_incidents WHERE holder=ANY(%s)",(users,)).fetchall()
    assert len(alerts)==2
    for item in alerts:
        assert finance.post(registry,data=dict(CSRF,ref=item[0],action="clear",reviewed="yes")).status_code==303
    assert sender.get("/api/wallet").status_code==200


@pytest.mark.parametrize("bad",["balance","signature","recipient","missing"])
def test_fake_coins_rollback(accounts,bad):
    owner, users=accounts
    a,b=users
    c=unlock(a)
    with _db() as db:
        credit_wallet(db,a,100)
        credit_wallet(db,b,5)
        if bad=="balance":
            db.execute("UPDATE wallet SET coins=999 WHERE user_id=%s",(a,))
        elif bad=="missing":
            db.execute("DELETE FROM wallet_serials WHERE holder=%s",(a,))
        else:
            db.execute("UPDATE wallet_serials SET signature='fake' WHERE holder=%s",(b if bad=="recipient" else a,))
    response=c.post("/api/wallet/transfer",json=payment(users),headers={"X-CSRF-Token":"wallet-test"})
    assert response.status_code==409
    with _db() as db:
        assert get_balance(db,b)["coins"]==5
        assert get_balance(db,a)["coins"]==(999 if bad=="balance" else 100)
        assert not db.execute("SELECT 1 FROM wallet_movements WHERE sender=%s",(a,)).fetchone()
        alert=db.execute("SELECT ref FROM wallet_incidents WHERE holder=%s",(b if bad=="recipient" else a,)).fetchone()
    assert alert
    assert client(owner).post("/admin/finance/coins",data=dict(CSRF,action="clear",ref=alert[0],reviewed="yes")).status_code==409


def test_spend_gifts_and_transfer(accounts):
    owner,users=accounts
    a,b=users
    from services.wallet_service import purchase_gift,transfer_between_users
    with _db() as db:
        credit_wallet(db,a,140)
        purchase_gift(db,a,b,"rose")
        assert available(db,b)==100
        transfer_between_users(db,b,a,25)
        assert available(db,b)==75 and available(db,a)==0
        assert get_balance(db,a)["coins"]==65
        assert db.execute("SELECT sum(last_no-first_no+1) FROM wallet_serials WHERE holder=ANY(%s)",(users,)).fetchone()[0]==140


def test_returned_funding_is_spendable_only(accounts):
    owner,(a,b) = accounts
    from services.wallet_service import purchase_gift, transfer_between_users
    with _db() as db:
        credit_wallet(db,a,120)
        transfer_between_users(db,a,b,100)
        purchase_gift(db,b,a,"rose")
        assert get_balance(db,a)["coins"]==120
        assert available(db,a)==0


def test_shared_destination_and_expired_identity(accounts):
    owner,users=accounts
    path="/admin/finance/payouts"
    a=client(owner)
    refs=[]
    for i,uid in enumerate(users):
        with _db() as db:
            credit_wallet(db,uid,50,"Gift","gift_received")
        c=unlock(uid)
        c.post("/wallet/withdraw",data=dict(CSRF,pin=PIN,name="Example Member",
               phone=("0810000001","+264 81 000 0001")[i],terms="yes",coins="10",quote="ewallet:10:90"))
        with _db() as db:
            refs.append(db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s",(uid,)).fetchone()[0])
    assert b"Shared payout destination" in a.get(path).data
    review=dict(CSRF,ref=refs[0],action="processing")
    a.post(path,data=review)
    with _db() as db:
        assert db.execute("SELECT state FROM wallet_requests WHERE ref=%s",(refs[0],)).fetchone()[0]=="held"
    review.update(reviewed_destination="yes",matched_ref=refs[1])
    a.post(path,data=review)
    assert b"+264810000001" in a.get(path).data
    with _db() as db:
        assert db.execute("SELECT reviewer FROM wallet_risk_reviews WHERE ref=%s",(refs[0],)).fetchone()[0]==owner
        db.execute("UPDATE profile_verification SET expires_at=now() WHERE user_id=%s",(users[0],))
    assert b"+264810000001" not in a.get(path).data
    a.post(path,data=dict(review,action="paid",net="90",receipt=uuid.uuid4().hex,confirmed="yes"))
    with _db() as db:
        assert db.execute("SELECT state FROM wallet_requests WHERE ref=%s",(refs[0],)).fetchone()[0]=="processing"


def test_old_deposit_and_reused_receipts(accounts):
    owner,(uid,other)=accounts
    a=client(owner)
    with _db() as db:
        key=db.execute("""INSERT INTO wallet_topups(user_id,method,amount_nad,sender_suffix,paid_at)
                    VALUES(%s,'ewallet',100,'0001',now()) RETURNING id""",(uid,)).fetchone()[0]
    url=f"/admin/finance/topups/{key}"
    receipt=uuid.uuid4().hex
    form=dict(CSRF,action="approve",receipt=receipt,received="100",confirmed="yes")
    a.post(url,data=form)
    a.post(url,data=dict(form,legacy_confirmed="yes",receipt="D"+"0"*16))
    with _db() as db:
        assert get_balance(db,uid)["coins"]==0
    a.post(url,data=dict(form,legacy_confirmed="yes"))
    with _db() as db:
        assert get_balance(db,uid)["coins"]==10
        from services.wallet_risk import receipt_digest
        with pytest.raises(ValueError,match="already recorded"):
            receipt_digest(db,receipt[:8]+"-"+receipt[8:].upper())


def test_destination_key_integrity(accounts):
    owner,(uid,other)=accounts
    with _db() as db:
        credit_wallet(db,uid,30,"Gift","gift_received")
    c=unlock(uid)
    c.post("/wallet/withdraw",data=dict(CSRF,pin=PIN,name="Example Recipient",phone="0810000002",
                                      terms="yes",coins="10",quote="ewallet:10:90"))
    with _db() as db:
        ref=db.execute("UPDATE wallet_requests SET payout_key=%s WHERE user_id=%s RETURNING ref",("a"*64,uid)).fetchone()[0]
    result=client(owner).post("/admin/finance/payouts",data=dict(CSRF,ref=ref,action="processing"))
    assert result.status_code==409
    with _db() as db:
        assert db.execute("SELECT 1 FROM wallet_incidents WHERE holder=%s",(uid,)).fetchone()


def test_deadlines_and_restart(accounts):
    owner,(uid,other)=accounts
    c=unlock(uid)
    a=client(owner)
    form=dict(CSRF,pin=PIN,terms="yes",method="ewallet",amount="100",name="Example Sender",phone="0810000000")
    def issue():
        assert c.post("/wallet/top-up", data=form).status_code==303
        with _db() as db:
            return db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s AND state='issued'", (uid,)).fetchone()[0]
    def age(ref):
        with _db() as db:
            db.execute("UPDATE wallet_requests SET created_at=clock_timestamp()-interval '5 minutes' WHERE ref=%s",(ref,))
    ref=issue()
    page=c.get("/wallet/top-up")
    assert b'data-deposit-time' in page.data
    age(ref)
    assert c.post("/wallet/deposit/"+ref,data=dict(CSRF,action="sent")).status_code==409
    assert c.get("/wallet/deposit/"+ref+".pdf").status_code==410
    second=issue()
    assert second!=ref
    assert c.post("/wallet/deposit/"+second,data=dict(CSRF,action="sent")).status_code==303
    age(second)
    with _db() as db:
        key=db.execute("SELECT topup_id FROM wallet_requests WHERE ref=%s",(second,)).fetchone()[0]
    import psycopg
    with pytest.raises(psycopg.Error) as caught:
        with _db() as db:
            db.execute("UPDATE wallet_topups SET status='rejected',reason='test',reviewed_at=now(),reviewed_by=%s WHERE id=%s",(owner,key))
    assert caught.value.sqlstate=='NV005'
    a.post(f'/admin/finance/topups/{key}',data=dict(CSRF,action="approve",reference=second,
           receipt=uuid.uuid4().hex,received="100",confirmed="yes"))
    with _db() as db:
        assert db.execute("SELECT status,transaction_id,reviewed_by FROM wallet_topups WHERE id=%s",(key,)).fetchone()==("cancelled",None,None)
        assert get_balance(db,uid)["coins"]==0
    assert issue() not in (ref,second)


def test_legacy_expiry_uses_submission_time(accounts):
    owner,(uid,other)=accounts
    with _db() as db:
        db.execute("""INSERT INTO wallet_topups(user_id,method,amount_nad,sender_suffix,paid_at,created_at)
                   VALUES(%s,'ewallet',100,'0000',now(),now()-interval '6 minutes')""",(uid,))
        db.execute("SELECT expire_wallet_deposits()")
        assert db.execute("SELECT status,reviewed_at-created_at=interval '5 minutes',transaction_id FROM wallet_topups WHERE user_id=%s",(uid,)).fetchone()==("cancelled",True,None)
        assert db.execute("SELECT expire_wallet_deposits()").fetchone()[0]==0
