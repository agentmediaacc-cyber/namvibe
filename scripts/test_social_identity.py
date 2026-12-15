"""All records use the guarded local test database."""
from io import BytesIO
from uuid import uuid4

from PIL import Image
from conftest import _ensure_test_user


def client_for(app, uid, name):
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(user_id=uid, username=name, _csrf_token="local-test")
    client.environ_base["HTTP_X_CSRF_TOKEN"] = "local-test"
    return client


def test_private_review(monkeypatch, tmp_path):
    from app import app, _db
    from api_routes.identity_routes import identity_status
    monkeypatch.setenv("NAMVIBE_PRIVATE_STORAGE_ROOT", str(tmp_path))
    uid = _ensure_test_user("reviewtester")
    reviewer = _ensure_test_user("reviewstaff")
    with app.app_context(), _db() as db:
        db.execute("DELETE FROM profile_verification WHERE user_id=%s", (uid,))
        db.execute("UPDATE users SET account_status='verified',verified=true WHERE id IN (%s,%s)", (uid, reviewer))
        db.execute("DELETE FROM staff_accounts WHERE user_id IN (%s,%s)", (uid, reviewer))
        db.execute("INSERT INTO staff_accounts (user_id,role_code,status) VALUES (%s,'admin','active')", (reviewer,))
        assert not identity_status(db, uid)
    user = client_for(app, uid, "reviewtester")
    staff = client_for(app, reviewer, "reviewstaff")
    url = "/profile/verification"

    def upload():
        file = BytesIO()
        Image.new("RGB", (30, 40)).save(file, "PNG")
        file.seek(0)
        return user.post(url, data={"document": (file, "example.png")})

    assert user.post(url, data={"document": (BytesIO(b"bad"), "id.jpg")}).status_code == 400
    assert upload().status_code == 303
    assert upload().status_code == 409
    assert len(list(tmp_path.rglob("*.jpg"))) == 1
    with app.app_context(), _db() as db:
        assert identity_status(db, uid) == "pending"
        rid = db.execute("SELECT id FROM profile_verification WHERE user_id=%s", (uid,)).fetchone()[0]
    link = "/admin/review/documents/" + str(rid)
    assert user.get(link).status_code == 403
    assert staff.get(link).headers["Cache-Control"] == "private, no-store"
    with app.app_context(), _db() as db:
        db.execute("INSERT INTO staff_accounts (user_id,role_code,status) VALUES (%s,'admin','active')", (uid,))
    try:
        assert user.post(link, data={"decision": "approved"}).status_code == 404
        assert staff.post(link, data={"decision": "approved"}).status_code == 303
        assert staff.post(link, data={"decision": "rejected"}).status_code == 404
        assert not list(tmp_path.rglob("*.jpg"))
        with app.app_context(), _db() as db:
            assert identity_status(db, uid) == "approved"
    finally:
        with app.app_context(), _db() as db:
            db.execute("DELETE FROM staff_accounts WHERE user_id IN (%s,%s)", (uid, reviewer))


def test_friend_text_with_incomplete_profile():
    from app import app, _db
    from services.authz_service import member_access, communication_access
    from services.call_service import _user_can_call
    uid = _ensure_test_user("setupfriend")
    peer = _ensure_test_user("setupcaller")
    with app.app_context(), _db() as db:
        db.execute("UPDATE users SET account_status='verified' WHERE id IN (%s,%s)", (uid, peer))
        db.execute("DELETE FROM profile_onboarding WHERE user_id=%s", (uid,))
        db.execute("""INSERT INTO registration_account(user_id,date_of_birth,age_at_registration)
                    VALUES (%s,current_date-interval '25 years',25) ON CONFLICT DO NOTHING""", (uid,))
        db.execute("""INSERT INTO registration_consent(user_id,policy_key,policy_version)
            SELECT %s,unnest(array['terms','privacy','safety','verification_disclosure']),'test'
            ON CONFLICT DO NOTHING""", (uid,))
        db.execute("INSERT INTO friends(user_one,user_two) VALUES (%s,%s) ON CONFLICT DO NOTHING", sorted((uid, peer)))
        assert member_access(db, uid)[1] == "onboarding_required"
        assert communication_access(db, uid)[0]
        assert _user_can_call(db, peer, uid)[0]
    user = client_for(app, uid, "setupfriend")
    assert user.get("/api/home/active-friends").status_code == 200
    data = dict(recipient="setupcaller", content="local test")
    first = user.post("/messages/api/send", json=data)
    assert first.status_code == 200 and first.json["ok"]
    data.update(conversation_id=first.json["conversation_id"], idempotency_key=uuid4().hex)
    retry = user.post("/messages/api/send", json=data)
    assert retry.status_code == 200 and retry.json["ok"]
    latest = "/messages/api/" + first.json["conversation_id"] + "/latest"
    snapshot = user.get(latest)
    assert snapshot.status_code == 200
    headers = {"If-None-Match": snapshot.headers["ETag"]}
    unchanged = user.get(latest, headers=headers)
    assert unchanged.status_code == 304 and unchanged.data == b""
    data["idempotency_key"] = uuid4().hex
    assert user.post("/messages/api/send", json=data).json["ok"]
    assert user.get(latest, headers=headers).status_code == 200
    with app.app_context(), _db() as db:
        db.execute("UPDATE users SET account_status='suspended' WHERE id=%s", (peer,))
        assert not _user_can_call(db, uid, peer)[0]
    data["idempotency_key"] = uuid4().hex
    assert user.post("/messages/api/send", json=data).status_code == 400
