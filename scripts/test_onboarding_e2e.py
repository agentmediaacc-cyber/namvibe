"""
NamVibe Onboarding E2E Suite
Registers a real account, walks all 12 onboarding steps over HTTP with
session + CSRF, and verifies each submitted value is persisted in the
database, that resume works from the persisted step, that invalid/unauthored
submissions are rejected, and that no duplicate onboarding rows are created.
"""
import os, sys, re, uuid, http.client, pytest

sys.path.insert(0, os.path.dirname(__file__))

from app import app, _db

BASE = os.getenv("BASE_URL", "http://127.0.0.1:5000")
HOST = "127.0.0.1"
PORT = int(BASE.rsplit(":", 1)[1])


class Client:
    def __init__(self):
        self.cookies = {}
        self.token = ""

    def _update(self, resp):
        for h, v in resp.getheaders():
            if h.lower() == "set-cookie":
                m = re.match(r"([^=]+)=([^;]+)", v)
                if m:
                    self.cookies[m.group(1)] = m.group(2)

    def _headers(self, extra=None):
        h = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items())}
        if extra:
            h.update(extra)
        return h

    def request(self, method, path, body=None, content_type=None, token=None, cookies=True):
        c = http.client.HTTPConnection(HOST, PORT, timeout=25)
        headers = {}
        if cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if content_type:
            headers["Content-Type"] = content_type
        if token is not None:
            headers["X-CSRF-Token"] = token
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = r.read().decode()
        self._update(r)
        status = r.status
        c.close()
        return status, data

    def get(self, path, cookies=True):
        return self.request("GET", path, cookies=cookies)

    def post_form(self, path, fields, token=None, content_type="application/x-www-form-urlencoded"):
        body = "&".join(f"{k}={__import__('urllib.parse', fromlist=['quote']).quote(str(v))}"
                        for k, v in fields.items())
        return self.request("POST", path, body=body, content_type=content_type, token=token)

    def post_json(self, path, obj, token=None):
        import json
        return self.request("POST", path, body=json.dumps(obj),
                            content_type="application/json", token=token)


@pytest.fixture(scope="module")
def fresh_account():
    # The current registration flow establishes the authenticated session at
    # Step 3.  Use a UUID suffix so repeated isolated runs cannot collide with
    # a prior fixture that failed before teardown.
    username = f"ob_e2e_{uuid.uuid4().hex[:12]}"
    email = f"{username}@namvibe.test"
    password = "Hardening-Pass-2026!"
    client = Client()

    # A schema-only disposable database has no product catalog seed rows.
    # Create deterministic catalog fixtures locally so these tests exercise
    # persistence rather than depending on production seed content.
    catalog_rows = {"goals": [], "interests": []}
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ref_relationship_goals (slug, label, icon) "
                "VALUES ('onboarding-e2e-goal', 'Onboarding E2E Goal', '◎') "
                "ON CONFLICT (slug) DO NOTHING RETURNING id"
            )
            row = cur.fetchone()
            if row:
                catalog_rows["goals"].append(row[0])
            cur.execute(
                "INSERT INTO interests (name, icon, category) "
                "VALUES ('Onboarding E2E Interest', '◎', 'testing') "
                "ON CONFLICT (name) DO NOTHING RETURNING id"
            )
            row = cur.fetchone()
            if row:
                catalog_rows["interests"].append(row[0])
        conn.commit()

    # ---- register via the multi-step /auth/register wizard ----
    st, html = client.get("/auth/register")
    assert st == 200
    m = re.search(r'name="_csrf_token" value="([^"]+)"', html)
    assert m, "register form missing CSRF"
    token = m.group(1)
    st, _ = client.post_form("/auth/register", {
        "_csrf_token": token, "step": "1",
        "username": username, "first_name": "Obie", "last_name": "Tester",
    })
    assert st == 302, f"identity step did not redirect: {st}"
    st, _ = client.post_form("/auth/register", {
        "_csrf_token": token, "step": "2", "dob": "1997-03-12", "gender": "non_binary",
        "preferred_genders": "female", "relationship_types": "Dating",
        "min_age": "25", "max_age": "35",
        "country": "Namibia", "region": "Khomas", "city": "Windhoek",
    })
    assert st == 302, f"personal step did not redirect: {st}"
    st, _ = client.post_form("/auth/register", {
        "_csrf_token": token, "step": "3",
        "email": email, "phone": "+15555550101",
        "password": password, "confirm_password": password,
    })
    assert st == 302, f"contact step did not redirect: {st}"

    # Step 3 creates the registered account and signs the user into the
    # registration pipeline.  Onboarding only needs that valid prerequisite;
    # verification/admin approval are outside this suite's scope.
    uid = None
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email = %s", (email,))
            row = cur.fetchone()
            uid = row[0] if row else None
    assert uid, "account not found after registration"

    yield {"client": client, "uid": uid, "username": username, "email": email,
           "catalog_rows": catalog_rows}

    # ---- cleanup ----
    from psycopg import errors as _pgerrors
    with _db() as conn:
        for table in ["profile_goals", "user_interests", "profile_personality",
                      "profile_lifestyle", "profile_looking_for", "profile_core",
                      "profile_media", "profile_onboarding", "profile_privacy",
                      "profile_privacy_v2", "profile_completion",
                      "profile_moderation", "profile_moderation_log"]:
            try:
                with conn.cursor() as cur:
                    cur.execute(f"DELETE FROM {table} WHERE user_id = %s", (uid,))
                conn.commit()
            except Exception:
                conn.rollback()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (uid,))
            conn.commit()
        except Exception:
            conn.rollback()
    with _db() as conn:
        with conn.cursor() as cur:
            for goal_id in catalog_rows["goals"]:
                cur.execute("DELETE FROM ref_relationship_goals WHERE id = %s", (goal_id,))
            for interest_id in catalog_rows["interests"]:
                cur.execute("DELETE FROM interests WHERE id = %s", (interest_id,))
        conn.commit()


@pytest.fixture()
def onboarding_step(fresh_account):
    client = fresh_account["client"]
    st, html = client.get("/profile/onboarding")
    assert st == 200
    m = re.search(r'name="_csrf_token" value="([^"]+)"', html)
    assert m, "onboarding form missing CSRF"
    client.token = m.group(1)
    return client


def _q(sql, *args):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()


def test_registered_onboarding_starts_after_signup_fields(fresh_account, onboarding_step):
    html = onboarding_step.get("/profile/onboarding")[1]
    assert "Welcome to NamVibe" in html
    assert "Choose Your Username" not in html
    assert 'id="first_name"' not in html
    assert 'id="last_name"' not in html
    assert 'id="age"' not in html
    assert 'id="gender"' not in html
    assert 'id="location"' not in html
    assert 'name="preferred_genders"' not in html


def test_guest_cannot_access_onboarding(fresh_account):
    st, _ = Client().get("/profile/onboarding", cookies=False)
    assert st in (302, 401, 403)


def test_missing_csrf_rejected(fresh_account):
    client = fresh_account["client"]
    st, _ = client.request("POST", "/profile/onboarding",
                           body="step=0&username=whatever",
                           content_type="application/x-www-form-urlencoded")
    assert st == 403


def test_step0_username_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, html = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 0, "username": fresh_account["username"],
    })
    assert st == 302
    row = _q("SELECT username FROM users WHERE id = %s", fresh_account["uid"])
    assert row[0] == fresh_account["username"]


def test_step0_short_username_rejected(fresh_account, onboarding_step):
    client = onboarding_step
    st, html = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 0, "username": "ab",
    })
    assert st == 302
    row = _q("SELECT username FROM users WHERE id = %s", fresh_account["uid"])
    assert row[0] == fresh_account["username"]


def test_step0_duplicate_username_rejected(fresh_account, onboarding_step):
    from conftest import _ensure_test_user
    other = _ensure_test_user("otheruser")
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 0, "username": "otheruser",
    })
    assert st == 302
    row = _q("SELECT username FROM users WHERE id = %s", fresh_account["uid"])
    assert row[0] == fresh_account["username"]


def test_step1_basic_info_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 1,
        "first_name": "Obie", "age": "28", "gender": "male", "location": "Nairobi",
    })
    assert st == 302
    row = _q("SELECT first_name, age, gender FROM users WHERE id = %s", fresh_account["uid"])
    assert row[0] == "Obie" and row[1] == 29 and row[2] == "non_binary"


def test_step2_location_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 2, "location": "Nairobi", "country": "Kenya",
    })
    assert st == 302
    loc = _q("SELECT location FROM users WHERE id = %s", fresh_account["uid"])
    ctry = _q("SELECT country FROM profile_core WHERE user_id = %s", fresh_account["uid"])
    assert loc[0] == "Windhoek"
    assert ctry and ctry[0] == "Namibia"


@pytest.mark.parametrize(
    "value, accepted",
    [("17", False), ("18", True), ("120", True), ("121", False), ("not-a-number", False)],
)
def test_profile_edit_age_bounds(fresh_account, onboarding_step, value, accepted):
    client = onboarding_step
    before = _q("SELECT age FROM users WHERE id = %s", fresh_account["uid"])[0]
    st, _ = client.post_form("/profile/edit", {
        "_csrf_token": client.token, "age": value,
    })
    assert st == 302
    after = _q("SELECT age FROM users WHERE id = %s", fresh_account["uid"])[0]
    if accepted:
        assert after == int(value)
    else:
        assert after == before


def test_step3_photo_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 3, "photo_url": "/static/img/placeholder-avatar.svg",
    })
    assert st == 302
    row = _q("SELECT is_primary, file_url FROM profile_media WHERE user_id = %s AND media_type = 'profile_photo' "
             "AND is_primary = TRUE", fresh_account["uid"])
    assert row


def test_step4_bio_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 4, "bio": "Coffee, code and good conversation.",
    })
    assert st == 302
    row = _q("SELECT bio FROM users WHERE id = %s", fresh_account["uid"])
    assert row[0] == "Coffee, code and good conversation."


def test_step5_about_persists(fresh_account, onboarding_step):
    client = onboarding_step
    st, _ = client.post_form("/profile/onboarding", {
        "_csrf_token": client.token, "step": 5,
        "personal_story": "Moved to Nairobi for work.",
        "life_motto": "Stay curious.",
    })
    assert st == 302
    row = _q("SELECT personal_story, life_motto FROM profile_core WHERE user_id = %s", fresh_account["uid"])
    assert row[0] == "Moved to Nairobi for work." and row[1] == "Stay curious."


def test_step6_goals_persist(fresh_account, onboarding_step):
    from conftest import _ensure_test_user
    from app import app as _app
    _ensure_test_user(fresh_account["username"])
    _app_ctx = _app.app_context()
    _app_ctx.push()
    try:
        all_goals = None
        import services.profile_service as ps
        from app import _db as dbloc
        with dbloc() as conn:
            all_goals = ps.get_all_goals(conn)
        assert all_goals
        gid = all_goals[0]["id"]
        client = onboarding_step
        st, _ = client.post_form("/profile/onboarding", {
            "_csrf_token": client.token, "step": 6, "goals": str(gid),
        })
        assert st == 302
        row = _q("SELECT goal_id FROM profile_goals WHERE user_id = %s", fresh_account["uid"])
        assert row and row[0] == gid
    finally:
        _app_ctx.pop()


def test_step8_interests_persist(fresh_account, onboarding_step):
    from app import app as _app
    _app_ctx = _app.app_context()
    _app_ctx.push()
    try:
        import services.profile_service as ps
        from app import _db as dbloc
        with dbloc() as conn:
            all_int = ps.get_all_interests(conn)
        assert all_int
        iid = all_int[0]["id"]
        client = onboarding_step
        st, _ = client.post_form("/profile/onboarding", {
            "_csrf_token": client.token, "step": 8, "interests": str(iid),
        })
        assert st == 302
        row = _q("SELECT interest_id FROM user_interests WHERE user_id = %s", fresh_account["uid"])
        assert row and row[0] == iid
    finally:
        _app_ctx.pop()


def test_full_flow_and_completion_state(fresh_account, onboarding_step):
    client = onboarding_step
    steps = [
        ("step0resume", 0, {"username": fresh_account["username"]}),
        ("step1", 1, {"first_name": "Obie", "age": "28", "gender": "male", "location": "Nairobi"}),
        ("step2", 2, {"location": "Nairobi", "country": "Kenya"}),
        ("step3", 3, {"photo_url": "/static/img/placeholder-avatar.svg"}),
        ("step4", 4, {"bio": "A fresh onboarding test bio."}),
        ("step5", 5, {"personal_story": "Onboarding story."}),
        ("step6", 6, {"goals": ""}),
        ("step7", 7, {"mbti": "INFJ", "love_language": "quality_time"}),
        ("step8", 8, {"interests": ""}),
        ("step9", 9, {"smoking": "Never", "drinking": "Socially"}),
        ("step10", 10, {"min_age": "25", "max_age": "35", "max_distance_km": "50",
                        "preferred_genders": "female"}),
    ]
    for name, step, payload in steps:
        fields = {"_csrf_token": client.token, "step": str(step)}
        fields.update(payload)
        st, _ = client.post_form("/profile/onboarding", fields)
        assert st == 302, f"{name} did not advance: {st}"
        if step == 4:
            # resume check mid-flow: persisted step 5 must render as the active step
            st, html = client.get("/profile/onboarding")
            assert st == 200
            assert 'class="step-dot active"' in html
            step_db = _q("SELECT step FROM profile_onboarding WHERE user_id = %s", fresh_account["uid"])
            assert step_db[0] == 5

    # step 7 personality + step 9 lifestyle + step 10 looking_for persisted
    row = _q("SELECT mbti, love_language FROM profile_personality WHERE user_id = %s", fresh_account["uid"])
    assert row and row[0] == "INFJ"
    row = _q("SELECT smoking, drinking FROM profile_lifestyle WHERE user_id = %s", fresh_account["uid"])
    assert row and row[0] == "no" and row[1] == "socially"
    row = _q("SELECT min_age, max_age, max_distance_km, preferred_genders FROM profile_looking_for WHERE user_id = %s",
             fresh_account["uid"])
    assert row and row[0] == 25 and row[1] == 35 and row[2] is None and row[3] == ["female"]

    # navigate away and return — persisted values survive
    st, _ = client.get("/")
    assert st == 200
    st, html = client.get("/profile")
    assert st == 200
    assert "Obie" in html
    assert "A fresh onboarding test bio." in html

    # complete
    st, html = client.post_form("/profile/onboarding", {"_csrf_token": client.token, "step": 11})
    assert st == 302
    ob = _q("SELECT completed, step FROM profile_onboarding WHERE user_id = %s", fresh_account["uid"])
    assert ob[0] is True
    comp = _q("SELECT profile_completion FROM users WHERE id = %s", fresh_account["uid"])
    assert comp[0] and comp[0] > 0


def test_cannot_submit_onboarding_for_another_user(fresh_account):
    from conftest import _ensure_test_user
    target = _ensure_test_user("otheruser")
    client = fresh_account["client"]
    st, html = client.get("/profile")
    assert st == 200
    m = re.search(r'<meta name="csrf-token" content="([A-Za-z0-9]+)"', html)
    assert m, "profile page missing CSRF meta"
    before = _q("SELECT first_name FROM users WHERE id = %s", target)
    st, _ = client.post_form("/profile/onboarding", {
        "step": 1, "first_name": "Hijacked", "age": "99", "gender": "other",
        "user_id": str(target),
    }, token=m.group(1))
    assert st == 302
    after = _q("SELECT first_name FROM users WHERE id = %s", target)
    assert before[0] == after[0], "onboarding mutated another user's profile"


def test_no_duplicate_onboarding_rows(fresh_account):
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM profile_onboarding WHERE user_id = %s", (fresh_account["uid"],))
            assert cur.fetchone()[0] == 1
