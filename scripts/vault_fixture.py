import hashlib
from app import app, _db

PIN = "60381"
CSRF = {"_csrf_token":"wallet-test"}


def client(uid):
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(user_id=uid, _csrf_token="wallet-test")
    return c


def verify(db, uid, reviewer):
    db.execute("UPDATE users SET password_hash=%s WHERE id=%s", (hashlib.sha256(b"fixture").hexdigest(),uid))
    db.execute("""INSERT INTO profile_verification(user_id,verification_type,provider,status,reviewed_by,reviewed_at)
          VALUES(%s,'government_id','namvibe_admin','approved',%s,now())""", (uid,reviewer))


def unlock(uid):
    c = client(uid)
    result = c.post("/wallet/vault", data=dict(CSRF, pin=PIN, repeat=PIN, password="fixture"))
    assert result.status_code == 303 and result.location == "/wallet"
    return c
