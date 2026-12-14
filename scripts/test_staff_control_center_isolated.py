"""Rollback-only Staff Control Center integration checks on isolated Neon."""

from contextlib import contextmanager
import os
import sys
import uuid
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    dsn = os.environ["DATABASE_URL"]
    if "ep-lucky-sunset-ap27vysx" in dsn:
        raise SystemExit("refusing to mutate production endpoint")
    with psycopg.connect(dsn) as conn:
        identity = conn.execute(
            "SELECT current_setting('neon.branch_id',true), current_setting('neon.endpoint_id',true)"
        ).fetchone()
        assert identity == ("br-fancy-sky-ap1eunmw", "ep-long-pine-ap913s1q")
        with conn.transaction(force_rollback=True):
            suffix = uuid.uuid4().hex[:10]
            def user(username):
                return conn.execute(
                    "INSERT INTO users (username,email,password_hash,account_status) VALUES (%s,%s,'test-only','verified') RETURNING id",
                    (username, f"{username}_{suffix}@example.invalid"),
                ).fetchone()[0]

            owner_user = user(f"iso_owner_{suffix}")
            target_user = user(f"iso_candidate_{suffix}")
            owner_staff = conn.execute(
                "INSERT INTO staff_accounts (user_id,role_code,status,is_platform_owner) VALUES (%s,'super_admin','active',true) RETURNING id",
                (owner_user,),
            ).fetchone()[0]
            role_users = {}
            for role in ("super_admin", "admin", "moderator", "support", "content_manager", "finance"):
                uid = user(f"iso_{role}_{suffix}")
                role_users[role] = uid
                conn.execute("INSERT INTO staff_accounts (user_id,role_code,status) VALUES (%s,%s,'active')", (uid, role))

            os.environ.setdefault("APP_ENV", "test")
            os.environ.setdefault("FLASK_ENV", "test")
            os.environ.setdefault("GUNICORN_WORKER", "1")
            import app as app_module

            @contextmanager
            def shared_db():
                yield conn

            app_module._db = shared_db
            app_module.app._schema_readiness_state = "READY"
            client = app_module.app.test_client()

            def login(uid, legacy_role="admin"):
                with client.session_transaction() as session:
                    session["user_id"] = uid
                    session["role"] = legacy_role
                    session["_csrf_token"] = "isolated-csrf"

            def post(path, **values):
                return client.post(path, data={"_csrf_token": "isolated-csrf", **values})

            login(owner_user, "admin")
            assert client.get("/admin/staff").status_code == 200
            search = client.get(f"/admin/staff/search?q=iso_candidate_{suffix}", headers={"Accept": "application/json"})
            assert search.status_code == 200 and search.json["results"][0]["user_id"] == target_user
            assert "test-only" not in search.get_data(as_text=True)
            assert post("/admin/staff/assign", user_id=target_user, role_code="moderator").status_code == 201
            target_staff = conn.execute("SELECT id FROM staff_accounts WHERE user_id=%s", (target_user,)).fetchone()[0]
            assert client.get(f"/admin/staff/{target_staff}").status_code == 200
            assert post(f"/admin/staff/{target_staff}/role", role_code="admin").status_code == 200
            assert post(f"/admin/staff/{target_staff}/disable").status_code == 200
            assert conn.execute("SELECT account_status FROM users WHERE id=%s", (target_user,)).fetchone()[0] == "verified"
            assert post(f"/admin/staff/{target_staff}/enable").status_code == 200
            print("owner_dashboard_search_detail=PASS")
            print("owner_assign_role_change_disable_enable=PASS")
            print("account_preservation=PASS")

            # Owner can appoint every delegated role, but no generic endpoint can create Owner.
            for role in ("super_admin", "admin", "moderator", "support", "content_manager", "finance"):
                uid = user(f"iso_assign_{role}_{suffix}")
                assert post("/admin/staff/assign", user_id=uid, role_code=role).status_code == 201
            forged = user(f"iso_forged_owner_{suffix}")
            assert post("/admin/staff/assign", user_id=forged, role_code="admin", is_platform_owner="true").status_code == 403
            print("owner_assign_all_roles=PASS")
            print("generic_owner_creation_rejected=PASS")

            # Explicitly protected historical fixture name.
            fixture = conn.execute("SELECT id FROM users WHERE lower(username)='star' LIMIT 1").fetchone()
            fixture_id = fixture[0] if fixture else user("star")
            assert post("/admin/staff/assign", user_id=fixture_id, role_code="moderator").status_code == 403
            print("known_fixture_refused=PASS")

            for role, uid in role_users.items():
                login(uid, role)
                assert post(f"/admin/staff/{owner_staff}/role", role_code="admin").status_code == 403
                assert post(f"/admin/staff/{owner_staff}/disable").status_code == 403
                assert post("/admin/staff/assign", user_id=uid, role_code="admin").status_code == 403
            login(owner_user)
            assert client.post(f"/admin/staff/{owner_staff}/role", data={"role_code": "admin", "_csrf_token": ""}).status_code == 403
            login(target_user, "admin")
            assert client.get("/admin/staff").status_code == 403
            login(owner_user)
            assert client.post("/api/wallet/refund", json={"transaction_id": 1}, headers={"X-CSRF-Token": "isolated-csrf"}).status_code == 403
            print("lower_role_owner_protection=PASS")
            print("self_escalation_legacy_session_and_csrf=PASS")
            print("refund_403=PASS")

            actions = {r[0] for r in conn.execute("SELECT DISTINCT action FROM admin_audit_log WHERE actor_user_id=%s", (owner_user,)).fetchall()}
            assert {"staff.assigned", "staff.role_changed", "staff.disabled", "staff.enabled"}.issubset(actions)
            print("audit_assignment_change_disable_enable=PASS")
            print("staff_control_center_isolated=PASS")


if __name__ == "__main__":
    main()
