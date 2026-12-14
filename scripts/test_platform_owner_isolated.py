"""Transactional Platform Owner checks against a non-production PostgreSQL URL."""

from contextlib import contextmanager
from pathlib import Path
import os
import uuid

import psycopg

import services.staff_authz_service as staff_authz


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = (ROOT / "sql/migrations/20260930_add_platform_owner.sql").read_text()


def main():
    dsn = os.environ["DATABASE_URL"]
    if "ep-lucky-sunset-ap27vysx" in dsn:
        raise SystemExit("refusing to mutate production endpoint")
    with psycopg.connect(dsn) as conn:
        with conn.transaction(force_rollback=True):
            # The branch contains old validation residue. Clear only inside the
            # transaction; the final rollback restores the branch unchanged.
            conn.execute("DELETE FROM staff_accounts")
            conn.execute(MIGRATION)
            conn.execute(MIGRATION)  # replay/idempotence check
            conn.execute("DELETE FROM staff_accounts")
            suffix = "owner16b3r_" + uuid.uuid4().hex[:10]
            users = {}
            for label in ("owner", "super", "admin", "moderator", "support", "content", "finance"):
                row = conn.execute(
                    """
                    INSERT INTO users (username, email, password_hash, account_status)
                    VALUES (%s, %s, %s, 'verified') RETURNING id
                    """,
                    (f"iso_{label}_{suffix}", f"iso_{label}_{suffix}@example.invalid", "test-only"),
                ).fetchone()
                users[label] = row[0]
            conn.execute(
                "INSERT INTO staff_accounts (user_id, role_code, status, is_platform_owner) VALUES (%s, 'super_admin', 'active', TRUE)",
                (users["owner"],),
            )
            for label, role in (("super", "super_admin"), ("admin", "admin"),
                                ("moderator", "moderator"), ("support", "support"),
                                ("content", "content_manager"), ("finance", "finance")):
                conn.execute(
                    "INSERT INTO staff_accounts (user_id, role_code, status) VALUES (%s, %s, 'active')",
                    (users[label], role),
                )

            owner = staff_authz.get_staff_context(conn, users["owner"])
            assert owner["is_platform_owner"]
            assert owner["role_name"] == "Platform Owner"
            assert owner["capabilities"] == staff_authz.CAPABILITIES
            for capability in staff_authz.CAPABILITIES:
                assert staff_authz.has_capability(conn, users["owner"], capability)

            for label in ("super", "admin", "moderator", "support", "content", "finance"):
                assert staff_authz.get_staff_context(conn, users[label])

            # Database-level uniqueness: a second active owner is refused.
            try:
                with conn.transaction():
                    conn.execute(
                        "INSERT INTO staff_accounts (user_id, role_code, status, is_platform_owner) VALUES (%s, 'admin', 'active', TRUE)",
                        (users["admin"],),
                    )
            except psycopg.errors.UniqueViolation:
                pass
            else:
                raise AssertionError("second active owner was accepted")

            conn.execute("UPDATE staff_accounts SET status='disabled' WHERE user_id=%s", (users["admin"],))
            assert staff_authz.get_staff_context(conn, users["admin"]) is None
            conn.execute("UPDATE staff_accounts SET status='active' WHERE user_id=%s", (users["admin"],))

            conn.execute(
                "INSERT INTO admin_audit_log (action, target_type, target_id, reason) VALUES ('isolated.test', 'test', 'rollback', 'isolated validation')"
            )
            audit_count = conn.execute("SELECT count(*) FROM admin_audit_log").fetchone()[0]
            try:
                with conn.transaction():
                    conn.execute("DELETE FROM admin_audit_log")
            except psycopg.errors.RaiseException:
                pass
            else:
                raise AssertionError("audit history was mutable")
            assert conn.execute("SELECT count(*) FROM admin_audit_log").fetchone()[0] == audit_count

            # Exercise the actual Flask staff endpoints against this same
            # transaction, with the database context pinned to the isolated
            # connection so the entire request suite rolls back.
            os.environ.setdefault("APP_ENV", "test")
            os.environ.setdefault("FLASK_ENV", "test")
            os.environ.setdefault("GUNICORN_WORKER", "1")
            import app as app_module
            from contextlib import contextmanager

            @contextmanager
            def shared_db():
                yield conn

            app_module._db = shared_db
            app_module.app._schema_readiness_state = "READY"
            client = app_module.app.test_client()

            def login_as(user_id, role="legacy"):
                with client.session_transaction() as session:
                    session["user_id"] = user_id
                    session["role"] = role
                    session["_csrf_token"] = "isolated-csrf"

            def post(path, **values):
                return client.post(path, data={"_csrf_token": "isolated-csrf", **values})

            login_as(users["owner"], "admin")
            assert client.get("/admin/staff").status_code == 200
            target = conn.execute(
                "INSERT INTO users (username,email,password_hash,account_status) VALUES (%s,%s,'test-only','verified') RETURNING id",
                (f"iso_target_{suffix}", f"iso_target_{suffix}@example.invalid"),
            ).fetchone()[0]
            assert post("/admin/staff/assign", user_id=str(target), role_code="admin").status_code == 201
            target_staff = conn.execute("SELECT id FROM staff_accounts WHERE user_id=%s", (target,)).fetchone()[0]
            assert post(f"/admin/staff/{target_staff}/role", role_code="moderator").status_code == 200
            assert post(f"/admin/staff/{target_staff}/disable").status_code == 200
            assert post(f"/admin/staff/{target_staff}/enable").status_code == 200
            for role in ("super_admin", "admin", "moderator", "support", "content_manager", "finance"):
                role_user = conn.execute(
                    "INSERT INTO users (username,email,password_hash,account_status) VALUES (%s,%s,'test-only','verified') RETURNING id",
                    (f"iso_role_{role}_{suffix}", f"iso_role_{role}_{suffix}@example.invalid"),
                ).fetchone()[0]
                assert post("/admin/staff/assign", user_id=str(role_user), role_code=role).status_code == 201
                role_staff = conn.execute("SELECT id FROM staff_accounts WHERE user_id=%s", (role_user,)).fetchone()[0]
                assert post(f"/admin/staff/{role_staff}/disable").status_code == 200
                assert post(f"/admin/staff/{role_staff}/enable").status_code == 200
            print("owner_assign_all_roles=PASS")
            print("owner_revoke_all_roles=PASS")
            owner_staff = conn.execute("SELECT id FROM staff_accounts WHERE user_id=%s", (users["owner"],)).fetchone()[0]
            for label in ("super", "admin", "moderator", "support", "content", "finance"):
                login_as(users[label], label)
                assert post(f"/admin/staff/{owner_staff}/role", role_code="admin").status_code == 403
                assert post(f"/admin/staff/{owner_staff}/disable").status_code == 403
            login_as(users["super"], "admin")
            assert post("/admin/staff/assign", user_id=str(users["super"]), role_code="admin").status_code == 403
            assert post(f"/admin/staff/{owner_staff}/role", role_code="admin").status_code == 403
            login_as(users["owner"], "admin")
            assert post(f"/admin/staff/{owner_staff}/disable").status_code == 403
            assert client.post("/api/wallet/refund", json={"transaction_id": 1}, headers={"X-CSRF-Token": "isolated-csrf"}).status_code == 403
            legacy = conn.execute(
                "INSERT INTO users (username,email,password_hash,account_status) VALUES (%s,%s,'test-only','verified') RETURNING id",
                (f"iso_legacy_{suffix}", f"iso_legacy_{suffix}@example.invalid"),
            ).fetchone()[0]
            login_as(legacy, "admin")
            assert client.get("/admin/staff").status_code == 403
            print("owner_protection_routes=PASS")
            print("legacy_session_spoof=PASS")
            print("refund_403=PASS")
            print("isolated_platform_owner_tests=PASS")
            print("owner_capabilities=15")
            print("role_matrix=PASS")
            print("owner_uniqueness=PASS")
            print("disabled_staff_revocation=PASS")
            print("audit_append_only=PASS")
            print("transaction_rollback=REQUIRED")


if __name__ == "__main__":
    main()
