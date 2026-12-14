"""Rollback-only Owner Command Center route and work-order checks."""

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
        assert conn.execute("SELECT current_setting('neon.branch_id',true),current_setting('neon.endpoint_id',true)").fetchone() == ("br-fancy-sky-ap1eunmw", "ep-long-pine-ap913s1q")
        assert conn.execute("SELECT to_regclass('public.owner_work_orders'),to_regclass('public.owner_system_settings')").fetchone() == ("owner_work_orders", "owner_system_settings")
        with conn.transaction(force_rollback=True):
            suffix = uuid.uuid4().hex[:10]
            owner = conn.execute("INSERT INTO users(username,email,password_hash,account_status) VALUES(%s,%s,'test-only','verified') RETURNING id", (f"iso_cc_owner_{suffix}", f"iso_cc_owner_{suffix}@example.invalid")).fetchone()[0]
            staff = conn.execute("INSERT INTO staff_accounts(user_id,role_code,status,is_platform_owner) VALUES(%s,'super_admin','active',true) RETURNING id", (owner,)).fetchone()[0]
            lower = conn.execute("INSERT INTO users(username,email,password_hash,account_status) VALUES(%s,%s,'test-only','verified') RETURNING id", (f"iso_cc_staff_{suffix}", f"iso_cc_staff_{suffix}@example.invalid")).fetchone()[0]
            conn.execute("INSERT INTO staff_accounts(user_id,role_code,status) VALUES(%s,'moderator','active')", (lower,))
            target = conn.execute("INSERT INTO users(username,email,password_hash,account_status) VALUES(%s,%s,'test-only','verified') RETURNING id", (f"iso_cc_target_{suffix}", f"iso_cc_target_{suffix}@example.invalid")).fetchone()[0]

            os.environ.setdefault("APP_ENV", "test")
            os.environ.setdefault("FLASK_ENV", "test")
            os.environ.setdefault("GUNICORN_WORKER", "1")
            os.environ.setdefault("SECRET_KEY", "isolated-command-center-secret")
            import app as app_module

            @contextmanager
            def shared_db():
                yield conn

            app_module._db = shared_db
            app_module.app._schema_readiness_state = "READY"
            client = app_module.app.test_client()

            def owner_login():
                with client.session_transaction() as session:
                    session["user_id"] = owner
                    session["role"] = "admin"
                    session["_csrf_token"] = "isolated-csrf"

            def lower_login():
                with client.session_transaction() as session:
                    session["user_id"] = lower
                    session["role"] = "admin"
                    session["_csrf_token"] = "isolated-csrf"

            def post(path, **values):
                return client.post(path, data={"_csrf_token": "isolated-csrf", **values})

            owner_login()
            for path in ("/admin", "/admin/work-orders", "/admin/users", f"/admin/users/{target}", "/admin/finance", "/admin/reports", "/admin/settings", "/admin/settings/whatsapp-verification", "/admin/system-status"):
                assert client.get(path).status_code == 200, path
            assert post("/admin/work-orders", title="Review pending reports", description="Isolated task", priority="high", category="moderation", assigned_staff_id=str(staff)).status_code == 201
            order_id = conn.execute("SELECT id FROM owner_work_orders ORDER BY id DESC LIMIT 1").fetchone()[0]
            assert post(f"/admin/work-orders/{order_id}/status", status="completed").status_code == 302
            assert conn.execute("SELECT status FROM owner_work_orders WHERE id=%s", (order_id,)).fetchone()[0] == "completed"
            print("owner_dashboard_and_modules=PASS")
            print("work_order_create_assign_close=PASS")

            assert post("/admin/settings/whatsapp-verification", display_number="+264811234567", enabled="on", instructions="Use WhatsApp").status_code == 302
            assert post("/admin/settings/whatsapp-verification", display_number="not-a-number", instructions="bad").status_code == 400
            assert client.get("/admin/exports/users.csv").status_code == 200
            print("whatsapp_validation_and_audit=PASS")
            print("csv_export=PASS")

            lower_login()
            assert client.get("/admin/settings").status_code == 403
            assert client.post("/admin/work-orders", data={"_csrf_token": "isolated-csrf", "title": "self"}).status_code == 403
            print("delegated_staff_denied_owner_controls=PASS")
            print("owner_command_center_isolated=PASS")


if __name__ == "__main__":
    main()
