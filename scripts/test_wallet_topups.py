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
    form = dict(CSRF, pin=PIN, name="Example Member", phone="0810000000", terms="yes", coins="10", quote="ewallet:10:90")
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
    bank=dict(form,coins="11",quote="bank:11:99",bank="QA Bank",branch="123456",account_type="Current",account="00009000")
    assert c.post(url,data=bank).status_code==303
    with _db() as db:
        ref=db.execute("SELECT ref FROM wallet_requests WHERE user_id=%s AND state='held'",(uid,)).fetchone()[0]
    paid=dict(CSRF,ref=ref,action="paid",net="99",receipt=uuid.uuid4().hex,confirmed="yes")
    assert a.post(admin,data=paid).status_code==409
    assert a.post(admin,data=dict(CSRF,ref=ref,action="processing")).status_code==303
    assert b"00009000" in a.get(admin).data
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
