"""Append-only administrator audit helpers."""

from __future__ import annotations

import json


def write_event(
    conn,
    *,
    actor_staff_id,
    actor_user_id,
    action,
    target_type,
    target_id=None,
    previous_state=None,
    new_state=None,
    reason=None,
    request_ip=None,
):
    """Write a minimized audit event; never accepts credentials or payload dumps."""
    conn.execute(
        """
        INSERT INTO admin_audit_log
            (actor_staff_id, actor_user_id, action, target_type, target_id,
             previous_state, new_state, reason, request_ip)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)
        """,
        (
            actor_staff_id,
            actor_user_id,
            str(action)[:120],
            str(target_type)[:80],
            None if target_id is None else str(target_id)[:120],
            json.dumps(previous_state) if previous_state is not None else None,
            json.dumps(new_state) if new_state is not None else None,
            (reason or "")[:500] or None,
            request_ip,
        ),
    )
