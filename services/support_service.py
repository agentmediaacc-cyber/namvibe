"""Real support-request service.

Members can contact the moderation/support team through a first-class form
(/help) instead of a dead "coming soon" page.  Each request is stored with a
public confirmation reference; moderators triage via the admin review queue.

All values are server-normalized.  The table is created idempotently by both
the migration file (sql/migrations/20260914_add_support_requests.sql) and the
startup ensure_db DDL in app.py.
"""
import logging
import secrets

logger = logging.getLogger("namvibe.support")

SUPPORT_CATEGORIES = (
    "account",
    "billing",
    "privacy",
    "report-misconduct",
    "technical",
    "safety",
    "other",
)

SUPPORT_STATUSES = ("open", "in_progress", "resolved", "dismissed")


def _safe_text(value, limit: int) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _new_reference():
    return "NV-" + secrets.token_hex(4).upper()


def create_request(conn, user_id: int, subject: str, category: str, message: str, priority: str = "normal"):
    """Insert a support request and return a (reference, request_id) tuple, or (None, None)."""
    reference = None
    request_id = None
    for _ in range(3):
        candidate = _new_reference()
        with conn.cursor() as cur:
            try:
                cur.execute(
                    """
                    INSERT INTO support_requests (user_id, subject, category, message, priority, reference)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, reference
                    """,
                    (user_id, subject, category, message, priority, candidate),
                )
                request_id = cur.fetchone()[0]
                reference = candidate
                break
            except Exception as exc:  # unique collision or transient
                conn.rollback()
                logger.warning("support request insert collision (%s); retrying", exc)
    return reference, request_id


def get_request(conn, request_id: int):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id, subject, category, message, status, priority,
                   reference, created_at, resolved_at, resolved_by
            FROM support_requests
            WHERE id = %s
            """,
            (request_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def list_open_requests(conn, limit: int = 100):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.id, s.reference, s.subject, s.category, s.priority, s.status,
                   s.message, s.created_at, s.user_id, u.username
            FROM support_requests s
            JOIN users u ON u.id = s.user_id
            WHERE s.status IN ('open', 'in_progress')
            ORDER BY s.created_at DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in rows]


def set_status(conn, request_id: int, status: str, admin_id: int):
    if status not in SUPPORT_STATUSES:
        return False
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE support_requests
            SET status = %s,
                updated_at = NOW(),
                resolved_at = CASE WHEN %s = 'resolved' THEN NOW() ELSE resolved_at END,
                resolved_by = CASE WHEN %s = 'resolved' THEN %s ELSE resolved_by END
            WHERE id = %s
            RETURNING id
            """,
            (status, status, status, admin_id, request_id),
        )
        return cur.fetchone() is not None