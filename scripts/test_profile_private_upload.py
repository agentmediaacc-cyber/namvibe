"""Real local database/profile routes; only Supabase transport is simulated.

The test DB guard in conftest requires an explicit disposable PostgreSQL DSN.
No provider credentials, real member data, or physical camera is used here.
"""
import io
import json
import secrets
from urllib.parse import unquote
from uuid import uuid4

import pytest
from PIL import Image

from conftest import _ensure_test_user
from services import profile_storage_service as storage


def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (24, 20), (34, 120, 165)).save(output, format="PNG")
    return output.getvalue()


class PrivateProvider:
    def __init__(self):
        self.objects = {}
        self.deleted = []
        self.signed = []
        self.public = False
        self.fail_delete = False
        self.lose_upload_response = False

    def request(self, method, endpoint, *, data=None, content_type=None, limit=None):
        bucket = storage.PROFILE_BUCKET
        if method == "GET" and endpoint == "bucket/" + bucket:
            return json.dumps({"id": bucket, "public": self.public}).encode()
        if method == "POST" and endpoint.startswith("object/sign/" + bucket + "/"):
            path = unquote(endpoint[len("object/sign/" + bucket + "/"):])
            if path not in self.objects:
                raise storage.StorageUnavailable("Media is temporarily unavailable.")
            self.signed.append(path)
            return json.dumps({"signedURL": "/object/sign/" + bucket + "/" + path + "?token=disposable-test-capability"}).encode()
        if method == "POST" and endpoint.startswith("object/" + bucket + "/"):
            path = unquote(endpoint[len("object/" + bucket + "/"):])
            assert path not in self.objects
            self.objects[path] = {"data": data, "mime": content_type}
            if self.lose_upload_response:
                raise storage.StorageUnavailable("The provider response was lost.")
            return b"{}"
        if method == "DELETE" and endpoint == "object/" + bucket:
            if self.fail_delete:
                raise storage.StorageUnavailable("Media storage is temporarily unavailable.")
            for path in data["prefixes"]:
                self.objects.pop(path, None)
                self.deleted.append(path)
            return b"[]"
        raise AssertionError("Unexpected storage operation")


@pytest.fixture
def private_env(monkeypatch):
    import app as app_module
    suffix = uuid4().hex[:8]
    users = []
    for prefix in ("audit_upload_owner_", "audit_upload_viewer_"):
        username = prefix + suffix
        uid = _ensure_test_user(username)
        app_module._execute("UPDATE users SET account_status='verified' WHERE id=%s", (uid,))
        app_module._execute(
            "INSERT INTO profile_core (user_id,display_name,full_name,profile_status) "
            "VALUES (%s,%s,%s,'active') ON CONFLICT (user_id) DO UPDATE SET profile_status='active'",
            (uid, username, username))
        app_module._execute(
            "INSERT INTO profile_privacy_v2 (user_id,profile_visibility,photos_vis,videos_vis,voice_intro_vis) "
            "VALUES (%s,'public','public','public','public') ON CONFLICT (user_id) DO UPDATE "
            "SET profile_visibility='public',photos_vis='public',videos_vis='public',voice_intro_vis='public'", (uid,))
        users.append((uid, username))
    provider = PrivateProvider()
    monkeypatch.setenv("SUPABASE_URL", "https://audit.supabase.invalid")
    monkeypatch.setattr(storage, "_request", provider.request)
    storage._checked_private.clear()

    def client_for(user=None):
        client = app_module.app.test_client()
        token = secrets.token_hex(24)
        with client.session_transaction() as session:
            session["_csrf_token"] = token
            if user is not None:
                session["user_id"], session["username"] = user
        return client, token

    owner, owner_token = client_for(users[0])
    viewer, viewer_token = client_for(users[1])
    guest, guest_token = client_for()
    env = {"app":app_module, "provider":provider, "owner_id":users[0][0],
           "viewer_id":users[1][0], "owner":owner, "owner_token":owner_token,
           "viewer":viewer, "viewer_token":viewer_token, "guest":guest, "guest_token":guest_token}
    yield env
    app_module._execute("DELETE FROM users WHERE id IN (%s,%s)", (users[0][0], users[1][0]))
    storage._checked_private.clear()


def upload(env, audience="public", media_type="photo", **extra):
    data = {"media_file":(io.BytesIO(png_bytes()), "audit.png", "image/png"),
            "media_type":media_type, "visibility":audience, "_csrf_token":env["owner_token"]}
    data.update(extra)
    return env["owner"].post("/profile/media/upload", data=data,
                             content_type="multipart/form-data", headers={"Accept":"application/json"})


def stored_row(env, media_id):
    with env["app"]._db() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM profile_media WHERE id=%s", (media_id,))
            row = cursor.fetchone()
            return dict(zip([column[0] for column in cursor.description], row)) if row else None


def update(env, media_id, body, viewer=False, csrf=True):
    client = env["viewer"] if viewer else env["owner"]
    token = env["viewer_token"] if viewer else env["owner_token"]
    headers = {"Accept":"application/json"}
    if csrf:
        headers["X-CSRF-Token"] = token
    return client.post("/profile/media/api/" + media_id + "/update", json=body, headers=headers)


def approve(env, media_id):
    env["app"]._execute("UPDATE profile_media SET moderation_status='approved' WHERE id=%s", (media_id,))


@pytest.mark.parametrize("audience", ["public","members","friends","matches","nobody"])
def test_private_upload_persists_audience_and_server_generated_path(private_env, audience):
    env = private_env
    response = upload(env, audience, storage_path="profiles/999/other.png", storage_bucket="public")
    assert response.status_code == 200
    row = stored_row(env, response.json["id"])
    assert row["user_id"] == env["owner_id"]
    assert row["storage_bucket"] == storage.PROFILE_BUCKET
    assert storage.owned_path(env["owner_id"], row["storage_path"])
    assert row["visibility_level"] == audience
    assert row["moderation_status"] == "pending"
    assert row["is_visible"] is True and row["is_primary"] is False
    assert row["width"] == 24 and row["height"] == 20
    assert row["file_url"] == "/profile/media/file/" + str(row["id"])
    assert env["provider"].objects[row["storage_path"]]["data"] == png_bytes()
    assert env["guest"].get(row["file_url"]).status_code == 404
    assert env["viewer"].get(row["file_url"]).status_code == 404
    owner_response = env["owner"].get(row["file_url"])
    assert owner_response.status_code == 302
    assert "no-store" in owner_response.headers["Cache-Control"]
    assert "Cookie" in owner_response.headers["Vary"]
    assert owner_response.headers["Referrer-Policy"] == "no-referrer"


def test_upload_auth_csrf_and_payload_validation(private_env):
    env = private_env
    missing_csrf = env["owner"].post("/profile/media/upload",
        data={"media_file":(io.BytesIO(png_bytes()),"audit.png","image/png")})
    assert missing_csrf.status_code == 403
    guest_upload = env["guest"].post("/profile/media/upload",
        data={"media_file":(io.BytesIO(png_bytes()),"audit.png","image/png"),
              "_csrf_token":env["guest_token"]})
    assert guest_upload.status_code in (302,401,403)
    bad_image = upload(env, media_file=(io.BytesIO(b"not an image"),"audit.png","image/png"))
    assert bad_image.status_code == 400
    wrong_type = upload(env, media_type="profile_photo",
                       media_file=(io.BytesIO(b"\x00\x00\x00\x18ftypmp42"),"audit.mp4","video/mp4"))
    assert wrong_type.status_code == 400
    bad_audience = upload(env, "invented")
    assert bad_audience.status_code == 400
    assert not env["provider"].objects
    count = env["app"]._query_one("SELECT COUNT(*) FROM profile_media WHERE user_id=%s", (env["owner_id"],))[0]
    assert count == 0


def test_audience_updates_enforce_owner_csrf_and_immediate_reauthorization(private_env):
    env = private_env
    media_id = upload(env).json["id"]
    approve(env, media_id)
    path = "/profile/media/file/" + media_id
    assert env["guest"].get(path).status_code == 302
    assert update(env, media_id, {"visibility_level":"nobody"}, viewer=True).status_code == 404
    assert update(env, media_id, {"visibility_level":"nobody"}, csrf=False).status_code == 403
    assert stored_row(env, media_id)["visibility_level"] == "public"
    assert update(env, media_id, {"visibility_level":"members"}).status_code == 200
    assert stored_row(env, media_id)["visibility_level"] == "members"
    assert env["guest"].get(path).status_code == 404
    assert env["viewer"].get(path).status_code == 302
    assert update(env, media_id, {"visibility_level":"nobody"}).status_code == 200
    assert env["viewer"].get(path).status_code == 404
    assert env["owner"].get(path).status_code == 302
    assert update(env, media_id, {"visibility_level":"invalid"}).status_code == 404
    assert stored_row(env, media_id)["visibility_level"] == "nobody"
    assert len(env["provider"].objects) == 1


def test_hiding_clears_primary_and_avatar_then_show_keeps_role_unselected(private_env):
    env = private_env
    media_id = upload(env, media_type="profile_photo").json["id"]
    approve(env, media_id)
    env["app"]._execute("UPDATE profile_media SET is_primary=TRUE WHERE id=%s", (media_id,))
    env["app"]._execute("UPDATE users SET avatar=%s WHERE id=%s", ("/profile/media/file/"+media_id, env["owner_id"]))
    headers = {"Accept":"application/json", "X-CSRF-Token":env["owner_token"]}
    response = env["owner"].post("/profile/media/api/"+media_id+"/toggle-visibility", headers=headers)
    assert response.status_code == 200 and response.json["visible"] is False
    row = stored_row(env, media_id)
    assert row["is_visible"] is False and row["is_primary"] is False
    avatar = env["app"]._query_one("SELECT avatar FROM users WHERE id=%s", (env["owner_id"],))[0]
    assert avatar in ("", None)
    assert env["guest"].get(row["file_url"]).status_code == 404
    assert env["owner"].get(row["file_url"]).status_code == 302
    response = env["owner"].post("/profile/media/api/"+media_id+"/toggle-visibility", headers=headers)
    assert response.status_code == 200 and response.json["visible"] is True
    assert stored_row(env, media_id)["is_primary"] is False


def test_block_and_profile_media_privacy_protect_stable_file_urls(private_env):
    env = private_env
    media_id = upload(env).json["id"]
    approve(env, media_id)
    path = "/profile/media/file/" + media_id
    assert env["viewer"].get(path).status_code == 302
    env["app"]._execute("INSERT INTO profile_blocked (blocker_id,blocked_id) VALUES (%s,%s)",
                        (env["owner_id"],env["viewer_id"]))
    assert env["viewer"].get(path).status_code == 404
    env["app"]._execute("UPDATE profile_privacy_v2 SET photos_vis='members' WHERE user_id=%s", (env["owner_id"],))
    assert env["guest"].get(path).status_code == 404
    assert env["owner"].get(path).status_code == 302


def test_delete_preserves_row_on_provider_failure_and_clears_new_avatar_on_success(private_env):
    env = private_env
    media_id = upload(env, media_type="profile_photo").json["id"]
    path = "/profile/media/api/"+media_id+"/delete"
    env["app"]._execute("UPDATE users SET avatar=%s WHERE id=%s", ("/profile/media/file/"+media_id,env["owner_id"]))
    assert env["viewer"].delete(path,headers={"X-CSRF-Token":env["viewer_token"]}).status_code == 404
    assert env["owner"].delete(path).status_code == 403
    env["provider"].fail_delete = True
    assert env["owner"].delete(path,headers={"X-CSRF-Token":env["owner_token"]}).status_code == 404
    assert stored_row(env, media_id) is not None
    assert len(env["provider"].objects) == 1
    env["provider"].fail_delete = False
    assert env["owner"].delete(path,headers={"X-CSRF-Token":env["owner_token"]}).status_code == 200
    assert stored_row(env, media_id) is None
    assert not env["provider"].objects
    avatar = env["app"]._query_one("SELECT avatar FROM users WHERE id=%s", (env["owner_id"],))[0]
    assert avatar in ("",None)


def test_lost_upload_acknowledgment_cleans_up_unconfirmed_object(private_env):
    env = private_env
    env["provider"].lose_upload_response = True
    response = upload(env)
    assert response.status_code == 502
    assert not env["provider"].objects
    assert len(env["provider"].deleted) == 1
    count = env["app"]._query_one("SELECT COUNT(*) FROM profile_media WHERE user_id=%s", (env["owner_id"],))[0]
    assert count == 0


def test_commit_failure_rolls_back_row_and_removes_uploaded_object(private_env):
    env = private_env
    owner = env["owner_id"]
    function = "audit_upload_fail_" + str(owner)
    trigger = "audit_upload_commit_" + str(owner)
    env["app"]._execute(
        f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ "
        f"BEGIN IF NEW.user_id={int(owner)} THEN RAISE EXCEPTION 'Disposable commit failure'; "
        "END IF; RETURN NEW; END $$")
    env["app"]._execute(
        f"CREATE CONSTRAINT TRIGGER {trigger} AFTER INSERT ON profile_media "
        f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {function}()")
    try:
        response = upload(env)
        assert response.status_code == 502
        assert not env["provider"].objects
        assert len(env["provider"].deleted) == 1
        count = env["app"]._query_one("SELECT COUNT(*) FROM profile_media WHERE user_id=%s",(owner,))[0]
        assert count == 0
    finally:
        env["app"]._execute(f"DROP TRIGGER IF EXISTS {trigger} ON profile_media")
        env["app"]._execute(f"DROP FUNCTION IF EXISTS {function}()")


def test_public_bucket_is_rejected_before_upload(private_env):
    env = private_env
    env["provider"].public = True
    response = upload(env)
    assert response.status_code == 502
    assert not env["provider"].objects


@pytest.mark.parametrize("payload", [b"null",b"[]",b"true",b"{not json}",b'{"public":true}'])
def test_bucket_metadata_fails_closed_for_bad_shape(monkeypatch, payload):
    storage._checked_private.clear()
    monkeypatch.setattr(storage,"_request",lambda *args,**kwargs:payload)
    with pytest.raises(storage.StorageUnavailable):
        storage.ensure_private_bucket()


@pytest.mark.parametrize("payload", [
    b"null", b"[]", b"false", b"not json",
    b'{"signedURL":"https://external.invalid/file?token=test"}',
    b'{"signedURL":"/object/public/namvibe_profile_media/file"}',
    b'{"signedURL":"/object/sign/namvibe_profile_media/profiles/7/photos/test.png"}',
])
def test_signing_rejects_malformed_or_wrong_capabilities(monkeypatch, payload):
    storage._checked_private.clear()
    monkeypatch.setenv("SUPABASE_URL","https://audit.supabase.invalid")
    def request(method, endpoint, **kwargs):
        return b'{"public":false}' if endpoint.startswith("bucket/") else payload
    monkeypatch.setattr(storage,"_request",request)
    with pytest.raises(storage.StorageUnavailable):
        storage.sign_private_object("profiles/7/photos/test.png")


@pytest.mark.parametrize("uid,path", [
    (None,"profiles/7/photos/a.png"), (7,"profiles/70/photos/a.png"),
    (7,"profiles/7/../8/photos/a.png"), (7,"profiles/7//photos/a.png"),
    (7,"profiles/7/./photos/a.png"), (7,"profiles/7/photos/a\n.png"),
    (7,"profiles/7/photos/"), (-1,"profiles/-1/photos/a.png"),
])
def test_owned_paths_reject_cross_owner_or_noncanonical_values(uid,path):
    assert storage.owned_path(uid,path) is False


def test_real_media_rate_limit_is_scoped_to_the_owner(private_env):
    env = private_env
    request = {"_csrf_token":env["owner_token"]}
    for _ in range(20):
        response = env["owner"].post("/profile/media/upload",data=request,headers={"Accept":"application/json"})
        assert response.status_code == 400
    response = env["owner"].post("/profile/media/upload",data=request,headers={"Accept":"application/json"})
    assert response.status_code == 429
    other = env["viewer"].post("/profile/media/upload",
        data={"_csrf_token":env["viewer_token"]},headers={"Accept":"application/json"})
    assert other.status_code == 400
    assert not env["provider"].objects


def test_file_route_never_signs_another_owners_storage_path(private_env):
    env = private_env
    media_id = upload(env).json["id"]
    env["app"]._execute("UPDATE profile_media SET storage_path=%s WHERE id=%s",
        (f"profiles/{env['viewer_id']}/photos/other.png",media_id))
    response = env["owner"].get("/profile/media/file/"+media_id)
    assert response.status_code == 404
    assert not env["provider"].signed


@pytest.mark.parametrize("origin,key", [
    ("http://audit.supabase.invalid","test-only-key"),
    ("https://audit.supabase.invalid",""),
    ("","test-only-key"),
])
def test_transport_rejects_unconfigured_or_insecure_origin(monkeypatch,origin,key):
    monkeypatch.setenv("SUPABASE_URL",origin)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY",key)
    with pytest.raises(storage.StorageUnavailable):
        storage._request("GET","bucket/test")


def test_transport_errors_do_not_echo_provider_body_or_credentials(monkeypatch,caplog):
    from urllib.error import HTTPError
    monkeypatch.setenv("SUPABASE_URL","https://audit.supabase.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY","disposable-credential-marker")
    def rejected(*args,**kwargs):
        raise HTTPError("https://audit.supabase.invalid",500,"provider-body-marker",
                        {},io.BytesIO(b"private-provider-body-marker"))
    monkeypatch.setattr(storage,"urlopen",rejected)
    with pytest.raises(storage.StorageUnavailable) as error:
        storage._request("GET","bucket/test")
    safe_message = str(error.value)
    assert "marker" not in safe_message
    assert "marker" not in caplog.text


def test_media_json_endpoints_reject_non_objects(private_env):
    env = private_env
    identifier = str(uuid4())
    endpoints = [
        ("POST","/profile/media/api/upload-config"),
        ("POST","/profile/media/api/upload-confirm"),
        ("POST","/profile/media/api/"+identifier+"/update"),
        ("POST","/profile/media/api/reorder"),
        ("POST","/profile/media/api/albums"),
        ("PUT","/profile/media/api/albums/"+identifier),
        ("POST","/profile/media/api/albums/"+identifier+"/move"),
        ("POST","/profile/media/api/media/"+identifier+"/album"),
    ]
    for method, path in endpoints:
        for value in (["unexpected"],"unexpected",42,True,None):
            response = env["owner"].open(path,method=method,json=value,
                headers={"Accept":"application/json","X-CSRF-Token":env["owner_token"]})
            assert response.status_code == 400, (method,path,type(value).__name__)
    assert not env["provider"].objects


def test_invalid_media_ids_lists_and_fields_leave_existing_media_unchanged(private_env):
    from services.media_service import CATEGORY_LIMITS
    env = private_env
    media_id = upload(env).json["id"]
    headers = {"Accept":"application/json","X-CSRF-Token":env["owner_token"]}
    for method, suffix in (("POST","primary"),("POST","toggle-visibility"),("POST","update"),("DELETE","delete")):
        response = env["owner"].open("/profile/media/api/not-a-uuid/"+suffix,
            method=method,json={"caption":"bad"},headers=headers)
        assert response.status_code == 400
    for value in (media_id, [], ["bad-id"], [media_id,media_id], [media_id,None],
                  [str(uuid4()) for _ in range(sum(CATEGORY_LIMITS.values())+1)]):
        response = env["owner"].post("/profile/media/api/reorder",json={"media_ids":value},headers=headers)
        assert response.status_code == 400
    for value in ({"caption":{}},{"alt_text":[]},{"display_order":True},{"display_order":-1},
                  {"is_visible":"false"},{"visibility_level":[]},{"caption":"x"*501}):
        assert update(env,media_id,value).status_code == 400
    for value in ({"name":{}},{"name":"valid","visibility":"invented"},{"name":"x"*101}):
        response = env["owner"].post("/profile/media/api/albums",json=value,headers=headers)
        assert response.status_code == 400
    row = stored_row(env,media_id)
    assert row["visibility_level"] == "public"
    assert row["is_visible"] is True
    assert row["display_order"] == 0
    assert len(env["provider"].objects) == 1


def test_reorder_is_bounded_atomic_and_owner_scoped(private_env):
    env = private_env
    first = upload(env).json["id"]
    second = upload(env).json["id"]
    other = dict(env,owner=env["viewer"],owner_token=env["viewer_token"])
    foreign = upload(other).json["id"]
    headers = {"Accept":"application/json","X-CSRF-Token":env["owner_token"]}
    rejected = env["owner"].post("/profile/media/api/reorder",
        json={"media_ids":[first,foreign]},headers=headers)
    assert rejected.status_code == 404
    assert stored_row(env,first)["display_order"] == 0
    accepted = env["owner"].post("/profile/media/api/reorder",
        json={"media_ids":[second,first]},headers=headers)
    assert accepted.status_code == 200
    assert stored_row(env,second)["display_order"] == 0
    assert stored_row(env,first)["display_order"] == 1
    assert stored_row(env,foreign)["display_order"] == 0


def test_album_input_guards_preserve_valid_create_move_update_delete(private_env):
    env = private_env
    media_id = upload(env).json["id"]
    headers = {"Accept":"application/json","X-CSRF-Token":env["owner_token"]}
    created = env["owner"].post("/profile/media/api/albums",
        json={"name":"Audit album","visibility":"friends"},headers=headers)
    assert created.status_code == 200
    album_id = created.json["id"]
    assigned = env["owner"].post("/profile/media/api/media/"+media_id+"/album",
        json={"album_id":album_id},headers=headers)
    assert assigned.status_code == 200
    assert str(stored_row(env,media_id)["album_id"]) == album_id
    for value in ({},{"album_id":[]},{"album_id":"invalid"}):
        response = env["owner"].post("/profile/media/api/media/"+media_id+"/album",
            json=value,headers=headers)
        assert response.status_code == 400
    assert str(stored_row(env,media_id)["album_id"]) == album_id
    invalid_cover = env["owner"].put("/profile/media/api/albums/"+album_id,
        json={"cover_media_id":"invalid"},headers=headers)
    assert invalid_cover.status_code == 400
    edited = env["owner"].put("/profile/media/api/albums/"+album_id,
        json={"description":"Updated audit album","visibility_level":"nobody","cover_media_id":None},
        headers=headers)
    assert edited.status_code == 200
    row = env["app"]._query_one("SELECT description,visibility_level FROM profile_albums WHERE id=%s",(album_id,))
    assert row == ("Updated audit album","nobody")
    deleted = env["owner"].delete("/profile/media/api/albums/"+album_id,headers=headers)
    assert deleted.status_code == 200
    assert stored_row(env,media_id)["album_id"] is None
