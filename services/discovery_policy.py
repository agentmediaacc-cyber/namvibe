"""Shared policy for accounts that must never appear on public discovery surfaces."""

from __future__ import annotations

import re
from typing import Any


INTERNAL_USERNAME_RE = re.compile(r"^(?:prod_smoke_|nvhome_|nvsocial_)[a-z0-9][a-z0-9_-]*$", re.I)
INTERNAL_EMAIL_RE = re.compile(r"@(?:example\.test|namvibe\.local)$", re.I)


def is_internal_account(username: Any, email: Any = "") -> bool:
    return bool(
        INTERNAL_USERNAME_RE.fullmatch(str(username or "").strip())
        or INTERNAL_EMAIL_RE.search(str(email or "").strip())
    )


def public_internal_account_sql(alias: str = "u") -> str:
    safe_alias = alias if alias.isidentifier() else "u"
    return (
        f"COALESCE({safe_alias}.email, '') NOT ILIKE '%%@namvibe.local' "
        f"AND NOT (LOWER(COALESCE({safe_alias}.username, '')) "
        f"~ '^(prod_smoke_|nvhome_|nvsocial_)[a-z0-9][a-z0-9_-]*$')"
    )


# Homepage content must not include disposable QA authors, even with ordinary usernames.
HOME_MEMBER_SQL = "COALESCE(u.email,'') NOT ILIKE '%%@example.test' AND " + public_internal_account_sql("u")


PUBLIC_ACCOUNT_STATUS_SQL = (
    "COALESCE({alias}.account_status, 'active') NOT IN "
    "('suspended', 'blocked', 'rejected', 'deactivated', 'inactive', 'deleted')"
)


def public_account_sql(alias: str = "u") -> str:
    """Return the complete predicate for public discovery candidates.

    This is deliberately limited to NamVibe's established fixture namespaces
    and terminal account states.  It is shared by set-based discovery queries;
    templates and browser code never act as the security boundary.
    """
    safe_alias = alias if alias.isidentifier() else "u"
    return f"({public_internal_account_sql(safe_alias)} AND {account_status_sql(safe_alias)})"


def account_status_sql(alias="u"):
    safe_alias = alias if alias.isidentifier() else "u"
    return (
        f"("
        f"{PUBLIC_ACCOUNT_STATUS_SQL.format(alias=safe_alias)} AND "
        f"NOT EXISTS (SELECT 1 FROM profile_moderation pm "
        f"WHERE pm.user_id = {safe_alias}.id AND "
        "COALESCE(pm.account_status, 'active') IN "
        "('suspended', 'banned', 'blocked', 'rejected', 'inactive', 'deactivated', 'deleted')))"
    )


def feed_avatar_sql(*, guest=False):
    """Omit private signup photo links pending review. The byte route still enforces audience."""
    audience = """AND av.visibility_level='public' AND av.album_id IS NULL""" if guest else "AND av.visibility_level NOT IN ('nobody','private')"
    photo = """CASE WHEN COALESCE((SELECT pv.photos_vis FROM profile_privacy_v2 pv
        WHERE pv.user_id=u.id),'public') <> 'public' THEN NULL ELSE u.avatar END""" if guest else "u.avatar"
    return f"""CASE WHEN left(u.avatar,15)='/profile/photo/' AND NOT EXISTS (
        SELECT 1 FROM profile_media av WHERE av.user_id=u.id
        AND av.id::text=substring(u.avatar from 16) AND av.media_type='profile_photo'
        AND av.is_visible AND av.moderation_status='approved' AND av.review_status='approved'
        {audience}
    ) THEN NULL ELSE {photo} END"""
