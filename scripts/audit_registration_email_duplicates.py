"""Read-only audit for future case-insensitive email uniqueness migration.

Requires an explicit ``NAMVIBE_AUDIT_DATABASE_URL``.  It never falls back to
DATABASE_URL, and sets the transaction read-only before querying.
"""
import os
import sys

import psycopg


def main():
    url = os.getenv("NAMVIBE_AUDIT_DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("NAMVIBE_AUDIT_DATABASE_URL is required; no fallback is allowed")
    with psycopg.connect(url, connect_timeout=8, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(
                "SELECT COUNT(*) FROM ("
                " SELECT LOWER(TRIM(email)), COUNT(*) AS n FROM users"
                " WHERE email IS NOT NULL AND TRIM(email) <> ''"
                " GROUP BY 1 HAVING COUNT(*) > 1"
                ") duplicate_groups"
            )
            groups = cur.fetchone()[0]
            cur.execute(
                "SELECT COALESCE(SUM(n), 0) FROM ("
                " SELECT COUNT(*) AS n FROM users"
                " WHERE email IS NOT NULL AND TRIM(email) <> ''"
                " GROUP BY LOWER(TRIM(email)) HAVING COUNT(*) > 1"
                ") duplicate_rows"
            )
            rows = cur.fetchone()[0]
        conn.rollback()
    print(f"case_insensitive_duplicate_groups={groups}")
    print(f"case_insensitive_affected_rows={rows}")
    return 0 if groups == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
