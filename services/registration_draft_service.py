"""Server-side registration drafts.

Before M6 the registration wizard's legal PII (first/surname, DOB,
telephone, …) lived inside the client-readable Flask signed session cookie.
That allowed anyone holding the cookie to read legal identity data.

M6 moves the draft to PostgreSQL. The browser cookie now holds ONLY a random
opaque token (256-bit, secrets.token_hex). The draft is stored keyed by the
SHA-256 hash of that token, so even a database leak does not map tokens to a
usable draft identifier (and the token itself is never stored).

Lifecycle:
  * created lazily on the first wizard step
  * updated on every successful step
  * destroyed when the account is created
  * expired rows are removed opportunistically and are rejected on load

No draft data is ever logged; this module never receives or returns PII from
log statements and only uses parameterized SQL.
"""

import hashlib
import json
import secrets

from datetime import datetime, timedelta, timezone

DRAFT_TTL_DAYS = 7
DRAFT_MAX_TOKEN_LEN = 128


def _now():
    return datetime.now(timezone.utc)


def new_token():
    """Return a fresh 256-bit opaque draft token (never stored raw)."""
    return secrets.token_hex(32)


def _hash_token(token):
    if not token or not isinstance(token, str):
        return None
    if len(token) > DRAFT_MAX_TOKEN_LEN:
        return None
    if len(token) != 64 or not all(c in "0123456789abcdef" for c in token):
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_draft(conn, token, data):
    """Insert (or upsert) a draft for ``token``. Token is hashed at rest."""
    token_hash = _hash_token(token)
    if token_hash is None:
        return False
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO registration_draft (token_hash, data) VALUES (%s, %s::jsonb) "
            "ON CONFLICT (token_hash) DO UPDATE SET data = EXCLUDED.data, updated_at = NOW()",
            (token_hash, json.dumps(data or {})),
        )
    return True


def load_draft(conn, token):
    """Return the draft stored under ``token`` or {} when absent/invalid/expired.

    Expired drafts are deleted on access so they can never be resurrected.
    Missing, invalid and expired all return {} — no existence oracle.
    """
    token_hash = _hash_token(token)
    if token_hash is None:
        return {}
    cutoff = _now() - timedelta(days=DRAFT_TTL_DAYS)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT data, updated_at FROM registration_draft WHERE token_hash = %s",
            (token_hash,),
        )
        row = cur.fetchone()
    if row is None:
        return {}
    data, updated_at = row
    if updated_at < cutoff:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM registration_draft WHERE token_hash = %s", (token_hash,))
        return {}
    return dict(data or {})


def save_draft(conn, token, data):
    """Persist ``data`` under ``token``, guaranteeing the row exists."""
    return create_draft(conn, token, data)


def destroy_draft(conn, token):
    """Remove the draft under ``token`` (used when registration completes)."""
    token_hash = _hash_token(token)
    if token_hash is None:
        return
    with conn.cursor() as cur:
        cur.execute("DELETE FROM registration_draft WHERE token_hash = %s", (token_hash,))


def purge_expired(conn):
    """Delete drafts older than the TTL. Returns the number removed."""
    cutoff = _now() - timedelta(days=DRAFT_TTL_DAYS)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM registration_draft WHERE updated_at < %s", (cutoff,))
        return cur.rowcount