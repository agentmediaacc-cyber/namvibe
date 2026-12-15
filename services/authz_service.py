"""
NamVibe Central Account-Status Authorization (hardening H2)

``users.account_status`` is the single authoritative source for whether an
authenticated member may use protected network features. Explicitly *not*
used here: ``users.verified`` and ``profile_moderation.account_status``.

Policy:

  * ``blocked`` / ``suspended`` / ``rejected`` -> denied everywhere protected
    (login, status/support pages and the user's own profile management stay
    reachable so the member can still see their state and appeal).
  * Funnel users (rows in ``registration_account``) require
    ``account_status == 'verified'`` before protected features unlock.
  * Legacy users (accounts created before the funnel existed have no
    ``registration_account`` row and defaulted to ``account_status =
    'registered'``) are grandfathered and treated as normal members.

Callers receive a boolean and an internal reason; the reason is never
exposed to the client.
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

DENIED_REASONS = {"blocked", "suspended", "rejected"}

STATE_REGISTERED_UNVERIFIED = "REGISTERED_UNVERIFIED"
STATE_VERIFICATION_REQUIRED = "VERIFICATION_REQUIRED"
STATE_REVIEW_REQUIRED = "REVIEW_REQUIRED"
STATE_CONSENT_REQUIRED = "CONSENT_REQUIRED"
STATE_ONBOARDING_REQUIRED = "ONBOARDING_REQUIRED"
STATE_ACTIVE = "ACTIVE"
STATE_RESTRICTED = "RESTRICTED"


def resolve_user_state(conn, user_id: int) -> Dict[str, Any]:
    """Resolve the canonical state used by completed-member feature guards."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.account_status, r.user_id, r.human_verification_state, "
            "r.whatsapp_verification_state, "
            "(SELECT COUNT(*) FROM registration_consent rc "
            " WHERE rc.user_id=u.id AND rc.policy_key IN "
            " ('terms','privacy','safety','verification_disclosure')), "
             "COALESCE(po.completed, FALSE), r.legal_first_name IS NULL "
            "FROM users u LEFT JOIN registration_account r ON r.user_id=u.id "
            "LEFT JOIN profile_onboarding po ON po.user_id=u.id WHERE u.id=%s",
            (user_id,),
        )
        row = cur.fetchone()
    if row is None:
        return {"state": STATE_RESTRICTED, "allowed": False,
                "reason": "account_not_found", "next_path": "/auth/login"}
    account_status, registration_user_id, human_state, whatsapp_state, consent_count, onboarding_complete, missing_details = row
    if account_status in DENIED_REASONS or account_status in {"deactivated", "inactive", "deleted"}:
        return {"state": STATE_RESTRICTED, "allowed": False,
                "reason": "account_restricted", "next_path": "/auth/register/status",
                "account_status": account_status}
    if registration_user_id is None:
        return {"state": STATE_ACTIVE, "allowed": True, "reason": None,
                "next_path": None, "account_status": account_status,
                "onboarding_complete": True}
    if account_status != "verified":
        if account_status == "pending_admin_review":
            state, next_path = STATE_REVIEW_REQUIRED, "/auth/register/status"
        elif missing_details:
            state, next_path = STATE_REGISTERED_UNVERIFIED, "/profile/setup"
        else:
            state, next_path = STATE_VERIFICATION_REQUIRED, "/auth/verify"
        return {"state": state, "allowed": False, "reason": "verification_pending",
                "next_path": next_path, "account_status": account_status,
                "human_state": human_state, "whatsapp_state": whatsapp_state,
                "consent_count": consent_count,
                "onboarding_complete": bool(onboarding_complete)}
    if consent_count < 4:
        return {"state": STATE_CONSENT_REQUIRED, "allowed": False,
                "reason": "consent_required", "next_path": "/auth/register/review",
                "account_status": account_status, "consent_count": consent_count,
                "onboarding_complete": bool(onboarding_complete)}
    if not onboarding_complete:
        return {"state": STATE_ONBOARDING_REQUIRED, "allowed": False,
                "reason": "onboarding_required", "next_path": "/profile/onboarding",
                "account_status": account_status, "consent_count": consent_count,
                "onboarding_complete": False}
    return {"state": STATE_ACTIVE, "allowed": True, "reason": None,
            "next_path": None, "account_status": account_status,
            "consent_count": consent_count, "onboarding_complete": True}


def feature_access(conn, user_id: int) -> Tuple[bool, Optional[str], Dict[str, Any]]:
    """Return access, internal reason, and the canonical resolved state."""
    state = resolve_user_state(conn, user_id)
    return bool(state.get("allowed")), state.get("reason"), state


def member_access(conn, user_id: int) -> Tuple[bool, Optional[str]]:
    """Compatibility wrapper over the canonical state resolver."""
    allowed, reason, _state = feature_access(conn, user_id)
    return allowed, reason


def member_access_all(conn, user_ids):
    """Batch variant; returns a dict {user_id: (allowed, reason)} and
    drops rows whose account no longer exists (treated as denied)."""
    allowed = {}
    for uid in user_ids:
        allowed[uid] = member_access(conn, uid)
    return allowed


def basic_social(state):
    """Short signup grants social access only. It never confers verified status."""
    return (state.get('state') == STATE_REGISTERED_UNVERIFIED
            and state.get('account_status') == 'registered'
            and state.get('human_state') == 'not_configured'
            and state.get('whatsapp_state') in (None,'not_started','not_configured','deferred'))


def basic_sql(alias):
    if alias not in ('s','r','u'):
        raise ValueError('unknown member alias')
    return f"""({alias}.account_status='registered' AND EXISTS (
        SELECT FROM registration_account ba WHERE ba.user_id={alias}.id
          AND ba.legal_first_name IS NULL AND ba.human_verification_state='not_configured'
          AND COALESCE(ba.whatsapp_verification_state,'not_started')
              IN ('not_started','not_configured','deferred')))"""


def communication_access(conn, user_id):
    """Direct communication does not require completing optional profile fields."""
    allowed, reason = member_access(conn, user_id)
    if reason == 'verification_pending' and basic_social(resolve_user_state(conn,user_id)):
        return True, 'friends_only'
    if reason == "onboarding_required":
        return True, None
    return allowed, reason
