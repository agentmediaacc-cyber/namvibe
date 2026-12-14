"""Operator-run bootstrap of the protected Platform Owner."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import psycopg
from dotenv import dotenv_values


CONFIRMATION = "BOOTSTRAP-NAMVIBE-PLATFORM-OWNER"
ROOT = Path(__file__).resolve().parents[1]


def parse_args():
    parser = argparse.ArgumentParser(description="Bootstrap the existing NamVibe Platform Owner")
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--platform-owner", action="store_true", required=True)
    parser.add_argument("--confirm", required=True)
    return parser.parse_args()


def main():
    args = parse_args()
    if args.confirm != CONFIRMATION:
        raise SystemExit("Refusing bootstrap: confirmation phrase did not match.")
    env = dotenv_values(ROOT / ".env")
    dsn = os.environ.get("DATABASE_URL") or env.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("DATABASE_URL is required.")
    with psycopg.connect(dsn) as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(782341907)")
            user = conn.execute(
                """
                SELECT u.id, u.username, u.account_status,
                       EXISTS (SELECT 1 FROM registration_account r WHERE r.user_id = u.id)
                FROM users u WHERE u.id = %s
                """, (args.user_id,),
            ).fetchone()
            if not user or user[1].lower() != "tkchain":
                raise SystemExit("Refusing bootstrap: exact production TKchain was not found.")
            user_id, username, account_status, has_pipeline = user
            if account_status in {"suspended", "blocked", "rejected", "deactivated", "deleted"}:
                raise SystemExit("Refusing bootstrap: target account is not active.")
            if has_pipeline and account_status != "verified":
                raise SystemExit("Refusing bootstrap: target registration is not approved.")
            existing = conn.execute(
                "SELECT id, role_code, status, is_platform_owner FROM staff_accounts WHERE user_id = %s FOR UPDATE",
                (user_id,),
            ).fetchone()
            if existing:
                if existing[3] and existing[2] == "active":
                    print("Platform Owner bootstrap already satisfied.")
                    return
                raise SystemExit("Refusing bootstrap: target already has a conflicting staff assignment.")
            owner = conn.execute(
                "SELECT id FROM staff_accounts WHERE is_platform_owner = TRUE AND status = 'active' FOR UPDATE"
            ).fetchone()
            if owner:
                raise SystemExit("Refusing bootstrap: an active Platform Owner already exists.")
            staff_id = conn.execute(
                """
                INSERT INTO staff_accounts (user_id, role_code, status, is_platform_owner)
                VALUES (%s, 'super_admin', 'active', TRUE) RETURNING id
                """, (user_id,),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO admin_audit_log
                    (actor_staff_id, actor_user_id, action, target_type, target_id,
                     new_state, reason)
                VALUES (NULL, NULL, 'staff.bootstrap_platform_owner', 'staff', %s,
                        %s::jsonb, 'operator bootstrap')
                """,
                (staff_id, '{"role_code":"super_admin","status":"active","is_platform_owner":true}'),
            )
    print("Platform Owner bootstrap completed for TKchain.")


if __name__ == "__main__":
    main()
