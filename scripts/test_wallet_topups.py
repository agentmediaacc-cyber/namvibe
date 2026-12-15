import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import app, _db
from services.wallet_service import get_balance


def client(uid):
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(user_id=uid, _csrf_token="wallet-test")
    return c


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
    try:
        yield owner, users
    finally:
        with _db() as db:
            db.execute("DELETE FROM wallet_topups WHERE user_id=ANY(%s)", (users,))
            db.execute("DELETE FROM users WHERE id=ANY(%s)", (users,))


def test_external_payments(accounts):
    owner, users = accounts
    url = "/wallet/top-up"
    admin = "/admin/finance/topups"
    member = client(users[0])
    assert member.get(admin).status_code == 403
    assert client(owner).get(admin).status_code == 200
    form = dict(method="fnb", amount="50", suffix="0123", paid="2026-01-01T09:00")
    assert member.post(url, data=form).status_code in (400, 403)
    form["_csrf_token"] = "wallet-test"
    for amount in ("15", "-10", "10.5", "0"):
        member.post(url, data=dict(form, amount=amount))
    with _db() as db:
        assert not db.execute("SELECT id FROM wallet_topups WHERE user_id=%s", (users[0],)).fetchone()
    paths = []
    for user in users:
        for _ in range(2):
            assert client(user).post(url, data=form).status_code == 303
        with _db() as db:
            assert get_balance(db, user)["coins"] == 0
            rows = db.execute("SELECT id,coins FROM wallet_topups WHERE user_id=%s", (user,)).fetchall()
            assert len(rows) == 1 and rows[0][1] == 5
            paths.append(f"{admin}/{rows[0][0]}")
    data = dict(_csrf_token="wallet-test", action="approve", receipt=uuid.uuid4().hex, received="50", confirmed="yes")
    assert member.post(paths[0], data=data).status_code == 403
    for invalid in (dict(data, received="10"), dict(data, confirmed="no")):
        client(owner).post(paths[0], data=invalid)
    with _db() as db:
        assert get_balance(db, users[0])["coins"] == 0
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(lambda path: client(owner).post(path, data=data).status_code, [paths[0]]*2)) == [303, 303]
    replay = dict(data, receipt="-" + data["receipt"].upper())
    assert client(owner).post(paths[1], data=replay).status_code == 303
    assert client(owner).post(paths[1], data=dict(data, action="reject", reason="Payment already credited")).status_code == 303
    with _db() as db:
        assert [get_balance(db, u)["coins"] for u in users] == [5, 0]
        assert db.execute("SELECT count(*) FROM wallet_transactions WHERE user_id=ANY(%s)", (users,)).fetchone()[0] == 1
    assert b"Approved" in member.get(url).data
    assert b"Payment already credited" in client(users[1]).get(url).data
