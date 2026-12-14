"""Rollback-only login destination and member-gate tests on isolated Neon."""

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
        assert conn.execute("SELECT current_setting('neon.branch_id',true), current_setting('neon.endpoint_id',true)").fetchone() == (
            "br-fancy-sky-ap1eunmw", "ep-long-pine-ap913s1q"
        )
        with conn.transaction(force_rollback=True):
            suffix = uuid.uuid4().hex[:10]

            def create_user(label):
                return conn.execute(
                    "INSERT INTO users (username,email,password_hash,account_status) VALUES (%s,%s,%s,'verified') RETURNING id",
                    (f"iso_login_{label}_{suffix}", f"iso_login_{label}_{suffix}@example.invalid", password_hash),
                ).fetchone()[0]

            def incomplete_profile(uid):
                conn.execute(
                    """INSERT INTO registration_account
                       (user_id,legal_first_name,legal_last_name,date_of_birth,age_at_registration,
                        phone_e164,phone_verified,email_verified,human_verification_state,
                        whatsapp_verification_state,email_verification_state)
                       VALUES (%s,'Test','User','1990-01-01',36,%s,false,false,'passed','not_started','deferred')""",
                    (uid, f"+26481{uid:07d}"),
                )
                for policy in ("terms", "privacy", "safety", "verification_disclosure"):
                    conn.execute(
                        "INSERT INTO registration_consent (user_id,policy_key,policy_version) VALUES (%s,%s,'test')",
                        (uid, policy),
                    )
                conn.execute("INSERT INTO profile_onboarding (user_id,completed) VALUES (%s,false)", (uid,))

            def completed_profile(uid):
                incomplete_profile(uid)
                conn.execute("UPDATE profile_onboarding SET completed=true WHERE user_id=%s", (uid,))

            from services.password_service import hash_password
            password_hash = hash_password("isolated-owner-password")
            owner = create_user("owner")
            incomplete_profile(owner)
            owner_staff = conn.execute(
                "INSERT INTO staff_accounts (user_id,role_code,status,is_platform_owner) VALUES (%s,'super_admin','active',true) RETURNING id",
                (owner,),
            ).fetchone()[0]
            ordinary_incomplete = create_user("incomplete")
            incomplete_profile(ordinary_incomplete)
            ordinary_complete = create_user("complete")
            completed_profile(ordinary_complete)
            disabled_staff_user = create_user("disabled")
            disabled_staff = conn.execute(
                "INSERT INTO staff_accounts (user_id,role_code,status) VALUES (%s,'admin','disabled') RETURNING id",
                (disabled_staff_user,),
            ).fetchone()[0]

            os.environ.setdefault("APP_ENV", "test")
            os.environ.setdefault("FLASK_ENV", "test")
            os.environ.setdefault("GUNICORN_WORKER", "1")
            os.environ.setdefault("SECRET_KEY", "isolated-routing-secret")
            import app as app_module

            @contextmanager
            def shared_db():
                yield conn

            app_module._db = shared_db
            app_module.app._schema_readiness_state = "READY"
            client = app_module.app.test_client()

            def login(uid, email, next_url=""):
                page = client.get("/auth/login")
                with client.session_transaction() as session:
                    csrf = session["_csrf_token"]
                return client.post("/auth/login", data={
                    "email": email, "password": "isolated-owner-password",
                    "_csrf_token": csrf, "next": next_url,
                })

            owner_email = f"iso_login_owner_{suffix}@example.invalid"
            response = login(owner, owner_email)
            assert response.status_code == 302 and response.headers["Location"].endswith("/admin")
            assert client.get("/admin").status_code == 200
            assert client.get("/admin/staff").status_code == 200
            assert client.get("/admin/audit").status_code == 200
            assert client.get("/profile").status_code == 302
            assert "/profile/onboarding" in client.get("/profile").headers["Location"]
            print("owner_incomplete_profile_admin_access=PASS")
            print("owner_default_destination_admin=PASS")
            print("owner_admin_routes=PASS")

            response = login(owner, owner_email, "/admin/staff")
            assert response.status_code == 302 and response.headers["Location"].endswith("/admin/staff")
            response = login(owner, owner_email, "https://evil.example/path")
            assert response.status_code == 302 and response.headers["Location"].endswith("/admin")
            print("safe_internal_next_and_external_rejection=PASS")

            incomplete_email = f"iso_login_incomplete_{suffix}@example.invalid"
            response = login(ordinary_incomplete, incomplete_email)
            assert response.status_code == 302 and response.headers["Location"].endswith("/profile")
            onboarding = client.get(response.headers["Location"])
            assert onboarding.status_code == 302 and "/profile/onboarding" in onboarding.headers["Location"]
            print("ordinary_incomplete_member_onboarding=PASS")

            complete_email = f"iso_login_complete_{suffix}@example.invalid"
            response = login(ordinary_complete, complete_email)
            assert response.status_code == 302 and response.headers["Location"].endswith("/profile")
            assert client.get("/admin").status_code == 403
            with client.session_transaction() as session:
                session["role"] = "admin"
            assert client.get("/admin").status_code == 403
            print("ordinary_complete_member_destination=PASS")
            print("ordinary_admin_rejected_and_legacy_role_spoof=PASS")

            with client.session_transaction() as session:
                session["user_id"] = disabled_staff_user
                session["role"] = "admin"
            assert client.get("/admin").status_code == 403
            print("disabled_staff_rejected=PASS")
            print(f"owner_staff_id_used={owner_staff}")
            print(f"disabled_staff_id_used={disabled_staff}")
            print("owner_login_routing_isolated=PASS")


if __name__ == "__main__":
    main()
