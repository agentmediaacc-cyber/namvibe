"""Durable staff authorization for Phase 16B.

Staff access is resolved from PostgreSQL on every privileged request.  A
legacy role value held by a client session is intentionally not an
authorization source.
"""

from __future__ import annotations

import logging

logger = logging.getLogger("namvibe.staff_authz")

CAPABILITIES = {
    "admin.access",
    "staff.manage",
    "users.view",
    "users.moderate",
    "registrations.review",
    "reports.review",
    "media.moderate",
    "reels.moderate",
    "support.manage",
    "ads.manage",
    "engagement.manage",
    "audit.view",
    "finance.view",
    "finance.request",
    "finance.approve",
}


def get_staff_context(conn, user_id):
    """Return a fresh staff context, or ``None`` when access is unavailable."""
    if not user_id:
        return None
    try:
        row = conn.execute(
            """
            SELECT s.id, s.user_id, s.role_code, s.status, s.is_platform_owner, r.name,
                   COALESCE(array_agg(rc.capability_code)
                            FILTER (WHERE rc.capability_code IS NOT NULL), '{}')
            FROM staff_accounts s
            JOIN staff_roles r ON r.code = s.role_code
            LEFT JOIN staff_role_capabilities rc ON rc.role_code = s.role_code
            WHERE s.user_id = %s AND s.status = 'active'
            GROUP BY s.id, s.user_id, s.role_code, s.status, s.is_platform_owner, r.name
            """,
            (user_id,),
        ).fetchone()
    except Exception:
        # Missing/unavailable RBAC schema must fail closed, not turn a public
        # route into a 500 or accidentally preserve legacy admin access.
        logger.exception("staff authorization lookup failed")
        return None
    if not row:
        return None
    return {
        "staff_id": row[0],
        "user_id": row[1],
        "role_code": row[2],
        "role_name": "Platform Owner" if row[4] else row[5],
        "status": row[3],
        "is_platform_owner": bool(row[4]),
        # Owner authority is an authorization-layer override. Explicit role
        # mappings remain for auditability and delegated-role behavior, while
        # future administrative capabilities cannot accidentally lock out the
        # sole protected Owner.
        "capabilities": frozenset(CAPABILITIES if row[4] else (row[6] or ())),
    }


def has_capability(conn, user_id, capability):
    if capability not in CAPABILITIES:
        return False
    context = get_staff_context(conn, user_id)
    return bool(context and capability in context["capabilities"])


def require_capability(conn, user_id, capability):
    """Return ``(context, None)`` or ``(None, response_status)``.

    Route modules use this small adapter so JSON and HTML routes can preserve
    their existing denial shape while sharing one server-side policy.
    """
    if not user_id:
        return None, 401
    context = get_staff_context(conn, user_id)
    if not context or capability not in context["capabilities"]:
        return None, 403
    return context, None
