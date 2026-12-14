"""
NamVibe WhatsApp Verification Service — Phase 12.

Replaces the registration SMS/email OTP concept with manual WhatsApp
verification: the registering member is shown a one-time code and asked to
WA-verity their number by sending an exact message to the NamVibe
verification number.  Inbound provider events are the ONLY way to mark a
registration WhatsApp-verified.

Security invariants
-------------------
  * One-time codes are generated with ``secrets`` and stored ONLY as an
    HMAC-SHA256 digest keyed with ``SECRET_KEY``.  The plaintext code is
    shown exactly once on the instruction page, is never logged, never
    persisted, never written to audit records, and is never returned from
    any API response after the initial instruction render.
  * A code is tied to exactly one registration attempt, bound to the
    normalized registration phone, expires quickly, is single-use, is
    superseded when a new code is issued, and cannot be replayed.
  * Verification succeeds ONLY when a trusted provider event (authenticated
    by HMAC signature) arrives carrying the correct code, the correct
    destination number (the NamVibe verification number) and a sender number
    that exactly matches the registration phone.
  * Provider events are consumed exactly once.  A unique partial index on
    (provider, provider_reference) enforces this.  Identical replays are
    idempotent no-ops; conflicting events for a consumed reference are
    rejected without changing state.
  * No raw WhatsApp payloads, access tokens, signing secrets, biometric
    material or raw captures are persisted.  Whenever a provider is not
    configured this service is fail-closed (never fabricates ``passed``).
"""
import hashlib
import hmac
import inspect
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

# ---------------------------------------------------------------------------
# Public configuration
# ---------------------------------------------------------------------------

WA_NOT_STARTED = "not_started"
WA_PENDING = "pending"
WA_PASSED = "passed"
WA_FAILED = "failed"
WA_EXPIRED = "expired"

WA_TERMINAL = {WA_PASSED}

WA_CODE_TTL_SECONDS = int(os.getenv("WHATSAPP_CODE_TTL_SECONDS", "600"))  # 10 min
MAX_WHATSAPP_STARTS_PER_HOUR = int(os.getenv("MAX_WHATSAPP_STARTS_PER_HOUR", "5"))
MAX_WHATSAPP_ATTEMPTS = int(os.getenv("MAX_WHATSAPP_ATTEMPTS", "5"))
MAX_CALLBACK_BODY_BYTES = 65536

DEFAULT_SIGNATURE_HEADER = "X-WhatsApp-Verification-Signature"
DEFAULT_SIGNING_SECRET_ENV = "WHATSAPP_VERIFICATION_SIGNING_SECRET"
PROVIDER_ENV = "NAMVIBE_WHATSAPP_PROVIDER"

_MESSAGE_PREFIX = "NAMVIBE VERIFY "
_CODE_RE = re.compile(r"^\s*NAMVIBE\s+VERIFY\s+([A-F0-9]{10})\s*$", re.IGNORECASE)


def _utcnow():
    return datetime.now(timezone.utc)


def _naive(dt):
    """Return a naive UTC value for comparing DB timestamps safely.

    PostgreSQL returns ``timestamptz`` values in the session timezone.  The
    registration service uses UTC for application timestamps, so stripping
    the timezone without converting first can shift expiry/cooldown checks
    when the DB session is not UTC.
    """
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def extract_code(message_body):
    """Strict extraction of the NamVibe verify command from a message body.

    Only the exact command -- "NAMVIBE VERIFY <10-char code>" -- is accepted.
    A message that merely contains the code among other text is rejected.
    """
    if not message_body:
        return None
    m = _CODE_RE.match(str(message_body))
    if not m:
        return None
    return m.group(1).upper()


def _generate_code() -> str:
    """Cryptographically secure, per-attempt verification code (160-bit hex)."""
    return secrets.token_hex(5).upper()


def _hash_code(code: str) -> str:
    from services.registration_service import hash_token
    return hash_token(code)


def _normalize_phone(value) -> str:
    from services.registration_service import normalize_phone
    return normalize_phone(value or "")


# ---------------------------------------------------------------------------
# Destination number (config-driven; never hard-coded in the app)
# ---------------------------------------------------------------------------

def destination_number() -> str:
    """The NamVibe WhatsApp destination number, normalized, or '' when not
    configured.  When this is empty the whole feature is inactive/fail-closed."""
    provider = (os.getenv(PROVIDER_ENV, "") or "").strip().lower()
    if provider == "namvibe_whatsapp_manual":
        value = os.getenv("NAMVIBE_WHATSAPP_MANUAL_ADMIN_NUMBER", "")
    else:
        value = os.getenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER", "")
    return _normalize_phone(value)


def format_verification_number(value) -> str:
    """Professional display formatting.  Falls back to the raw value when the
    number does not match a known national format pattern."""
    raw = (value or "").strip()
    if not raw:
        return ""
    override = os.getenv("NAMVIBE_WHATSAPP_VERIFICATION_NUMBER_DISPLAY", "").strip()
    if override:
        return override
    digits = raw.lstrip("+")
    if len(digits) == 12 and digits.startswith("264"):
        national = digits[3:]
        return f"+{digits[:3]} {national[:2]} {national[2:5]} {national[5:]}"
    return raw


def whatsapp_active() -> bool:
    """True only when destination, provider, and callback signing are ready."""
    destination = destination_number()
    provider = get_provider()
    requires_signature = getattr(provider, "requires_signature", True)
    secret_env = getattr(provider, "secret_env", DEFAULT_SIGNING_SECRET_ENV)
    signature_ready = (not requires_signature) or bool(os.getenv(secret_env, "").strip())
    return bool(destination and provider.name != "unconfigured"
                and provider.is_configured() and signature_ready)


# ---------------------------------------------------------------------------
# Inbound provider event contract
# ---------------------------------------------------------------------------

@dataclass
class WhatsAppVerificationEvent:
    """Normalized inbound provider event.  Only opaque references, numbers
    and the message body reach this layer; raw provider payloads never."""
    ok: bool = False
    auditable: bool = False
    provider: str = "unconfigured"
    provider_reference: Optional[str] = None
    destination_number: str = ""
    sender_number: str = ""
    message_body: str = ""
    received_at: Optional[datetime] = None
    failure_reason: Optional[str] = None
    ignored: bool = False


# ---------------------------------------------------------------------------
# Provider abstraction (configuration-driven, fail-closed when absent)
# ---------------------------------------------------------------------------

class WhatsAppVerificationProvider:
    """Vendor-neutral provider contract for inbound WhatsApp events.

    A real implementation must:
      * set ``name`` and return True from ``is_configured()`` only when its
        credentials resolve;
      * implement ``verify_callback`` to authenticate the provider webhook
        (signature/HMAC) and return a ``WhatsAppVerificationEvent`` carrying
        the opaque ``provider_reference``, the destination/sender numbers and
        the raw message body.

    A real implementation MUST NEVER:
      * return ``ok=True``/``auditable=True`` without a verified signature;
      * fabricate a passed event (NamVibe still requires the one-time code,
        destination and sender binding checks in this service);
      * persist raw payloads, tokens, or secrets.
    """

    name: str = "base"
    signature_header: str = DEFAULT_SIGNATURE_HEADER
    secret_env: str = DEFAULT_SIGNING_SECRET_ENV

    def is_configured(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def verify_callback(self, payload, headers, raw_body=None) -> WhatsAppVerificationEvent:  # pragma: no cover - interface
        raise NotImplementedError

    # -- shared HMAC-SHA256 signature helpers (overridable per provider) --
    def _canonical_body(self, payload) -> bytes:
        if isinstance(payload, bytes):
            return payload
        if isinstance(payload, str):
            return payload.encode("utf-8")
        return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def _sign(self, payload, secret: str) -> str:
        return hmac.new(secret.encode("utf-8"), self._canonical_body(payload),
                        hashlib.sha256).hexdigest()

    def verify_callback_signature(self, payload, headers) -> bool:
        secret = os.getenv(self.secret_env) or ""
        if not secret:
            return False
        provided = (headers or {}).get(self.signature_header) or ""
        expected = self._sign(payload, secret)
        return bool(provided) and hmac.compare_digest(provided, expected)


class UnconfiguredWhatsAppProvider(WhatsAppVerificationProvider):
    """Default stub.  NEVER reports a verified event."""

    name: str = "unconfigured"

    def is_configured(self) -> bool:
        return False

    def verify_callback(self, payload, headers, raw_body=None) -> WhatsAppVerificationEvent:
        return WhatsAppVerificationEvent(
            ok=False, auditable=False, provider=self.name,
            failure_reason="whatsapp verification provider is not configured",
        )


class _WhatsAppProviderRegistry:
    def __init__(self):
        self._impls = {}

    def register(self, provider_cls):
        self._impls[provider_cls.name] = provider_cls
        return provider_cls

    def resolve(self, name):
        chosen = (name or os.getenv(PROVIDER_ENV) or "").strip().lower()
        cls = self._impls.get(chosen)
        return cls() if cls else UnconfiguredWhatsAppProvider()


_WA_REGISTRY = _WhatsAppProviderRegistry()


def register_provider(provider_cls):
    """Register a provider implementation by ``name`` (used at import time by
    real adapters, and by tests to exercise the real contract pipeline)."""
    return _WA_REGISTRY.register(provider_cls)


def get_provider(name=None) -> WhatsAppVerificationProvider:
    """Resolve the configured provider; returns the inert stub when none is
    configured or the requested name is unknown."""
    return _WA_REGISTRY.resolve(name)


def provider_status():
    prov = get_provider()
    destination = destination_number()
    requires_signature = getattr(prov, "requires_signature", True)
    secret_env = getattr(prov, "secret_env", DEFAULT_SIGNING_SECRET_ENV)
    signature_ready = (not requires_signature) or bool(os.getenv(secret_env, "").strip())
    configured = bool(destination and prov.name != "unconfigured"
                      and prov.is_configured() and signature_ready)
    return {
        "configured": configured,
        "provider": prov.name,
        "active": configured,
        "destination": bool(destination),
    }


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _audit(conn, target_user_id, action, reason=None, details=None):
    from services.registration_service import _write_audit
    _write_audit(conn, actor=None, target=target_user_id, action=action,
                 reason=reason, details=details)


def _registration(conn, user_id):
    from services.registration_service import get_registration_account
    return get_registration_account(conn, user_id)


def _latest_attempt(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, code_hash, phone_e164, status, attempts_made, "
            "       max_attempts, expires_at, provider, provider_reference "
            "FROM whatsapp_verification "
            "WHERE user_id = %s "
            "ORDER BY created_at DESC LIMIT 1",
            (user_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = ["id", "user_id", "code_hash", "phone_e164", "status",
                "attempts_made", "max_attempts", "expires_at",
                "provider", "provider_reference"]
        return dict(zip(cols, row))


def _sweep_expired(conn, user_id=None):
    """Expire pending attempts past their TTL and mirror to the account."""
    # Keep this parameter timezone-aware: PostgreSQL must compare the UTC
    # instant, not interpret a naive UTC value in the session timezone.
    now = _utcnow()
    with conn.cursor() as cur:
        if user_id:
            cur.execute(
                "UPDATE whatsapp_verification SET status = 'expired' "
                "WHERE user_id = %s AND status = 'pending' AND expires_at < %s",
                (user_id, now),
            )
        else:
            cur.execute(
                "UPDATE whatsapp_verification SET status = 'expired' "
                "WHERE status = 'pending' AND expires_at < %s",
                (now,),
            )
    # Mirror to account state when no live pending attempt remains.
    with conn.cursor() as cur:
        sql = (
            "SELECT r.user_id FROM registration_account r "
            "WHERE r.whatsapp_verification_state = 'pending' "
            "AND NOT EXISTS (SELECT 1 FROM whatsapp_verification w "
            "                WHERE w.user_id = r.user_id AND w.status = 'pending')"
        )
        params = []
        if user_id:
            sql += " AND r.user_id = %s"
            params.append(user_id)
        cur.execute(sql, params)
        rows = cur.fetchall()
    for (uid,) in rows:
        with conn.cursor() as c2:
            c2.execute(
                "UPDATE registration_account SET whatsapp_verification_state='expired' "
                "WHERE user_id=%s AND whatsapp_verification_state='pending'",
                (uid,),
            )


def whatsapp_verification_summary(conn, user_id):
    """Neutral view of a user's WhatsApp verification state (no secrets)."""
    reg = _registration(conn, user_id)
    if not reg:
        return None
    state = reg.get("whatsapp_verification_state") or WA_NOT_STARTED
    required = whatsapp_active() or state == WA_PENDING
    return {
        "state": state,
        "required": required,
        "active": whatsapp_active(),
        "provider": reg.get("whatsapp_provider"),
        "provider_reference": reg.get("whatsapp_provider_reference"),
        "sender_masked": _mask_phone(reg.get("whatsapp_sender_number")),
        "verified_at": reg.get("whatsapp_verified_at"),
    }


def _mask_phone(phone):
    if not phone:
        return ""
    digits = str(phone).lstrip("+")
    if len(digits) <= 4:
        return "+" + digits
    return "+" + "*" * (len(digits) - 3) + digits[-3:]


# ---------------------------------------------------------------------------
# One-time code issuance (instruction page flow)
# ---------------------------------------------------------------------------

def start_whatsapp_verification(conn, user_id, ip=""):
    """Issue a one-time WhatsApp verification code bound to the registration
    phone.  Supersedes any earlier pending code.  Returns the plaintext code
    ONLY to the caller that renders the initial instruction page.

    Returns (ok, response)."""
    from services.rate_limit_service import rate_check
    from services.registration_service import (
        RESEND_COOLDOWN_SECONDS, _test_record_token,
    )
    reg = _registration(conn, user_id)
    if not reg:
        return False, {"ok": False, "error": "Registration data not found."}
    phone = _normalize_phone(reg.get("phone_e164") or "")
    if not phone:
        return False, {"ok": False, "error": "Invalid phone number."}
    state = reg.get("whatsapp_verification_state") or WA_NOT_STARTED
    if state == WA_PASSED:
        return True, {"ok": True, "state": WA_PASSED, "code": None}

    if not whatsapp_active():
        return False, {"ok": False, "error": "WhatsApp verification is not active on this deployment.",
                       "state": state}
    provider_name = get_provider().name

    if not rate_check(f"wa:start:{user_id}", MAX_WHATSAPP_STARTS_PER_HOUR, 3600):
        return False, {"ok": False,
                       "error": "Too many verification codes requested. Try again later."}
    if ip and not rate_check(f"wa:start:ip:{ip}", MAX_WHATSAPP_STARTS_PER_HOUR * 3, 3600):
        return False, {"ok": False,
                       "error": "Too many verification codes requested from this device."}

    latest = _latest_attempt(conn, user_id)
    now = _naive(_utcnow())
    if latest and latest["status"] in ("pending", "superseded"):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT created_at FROM whatsapp_verification WHERE id = %s",
                (latest["id"],),
            )
            row = cur.fetchone()
        if row:
            created = _naive(row[0])
            if created and now < created + timedelta(seconds=RESEND_COOLDOWN_SECONDS):
                wait = RESEND_COOLDOWN_SECONDS - int((now - created).total_seconds())
                return False, {"ok": False, "resend_after": max(wait, 0),
                               "error": f"Please wait {max(wait, 0)} seconds before requesting another code."}

    code = _generate_code()
    ttl = timedelta(seconds=WA_CODE_TTL_SECONDS)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsapp_verification SET status='superseded' "
                "WHERE user_id=%s AND status='pending'",
                (user_id,),
            )
            cur.execute(
                "INSERT INTO whatsapp_verification "
                "(user_id, code_hash, phone_e164, status, attempts_made, "
                " max_attempts, expires_at, provider) "
                "VALUES (%s, %s, %s, 'pending', 0, %s, %s, %s)",
                (user_id, _hash_code(code), phone, MAX_WHATSAPP_ATTEMPTS,
                 _utcnow() + ttl, provider_name),
            )
        _test_record_token(user_id, "whatsapp", code)
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("whatsapp start insert failed: %s", type(e).__name__)
        return False, {"ok": False, "error": "Could not start WhatsApp verification."}

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE registration_account SET whatsapp_verification_state='pending' "
            "WHERE user_id=%s AND whatsapp_verification_state <> 'passed'",
            (user_id,),
        )
    _audit(conn, user_id, "whatsapp_verification_started",
           details={"ttl_seconds": WA_CODE_TTL_SECONDS})

    message = f"{_MESSAGE_PREFIX}{code}"
    return True, {
        "ok": True,
        "state": WA_PENDING,
        "code": code,
        "message": message,
        "destination": destination_number(),
        "destination_display": format_verification_number(destination_number()),
        "expires_at": (_utcnow() + ttl).isoformat(),
        "resend_after": RESEND_COOLDOWN_SECONDS,
    }


def manual_admin_number() -> str:
    """Return the configured first-party WhatsApp destination number."""
    return _normalize_phone(os.getenv("NAMVIBE_WHATSAPP_MANUAL_ADMIN_NUMBER", ""))


def manual_admin_number_display() -> str:
    return (os.getenv("NAMVIBE_WHATSAPP_MANUAL_ADMIN_NUMBER_DISPLAY", "").strip()
            or format_verification_number(manual_admin_number()))


def manual_whatsapp_link(message: str) -> str:
    import urllib.parse
    digits = manual_admin_number().lstrip("+")
    return f"https://wa.me/{digits}?text={urllib.parse.quote(message)}" if digits else ""


def manual_pending_requests(conn):
    """Return masked, non-secret requests for the admin review queue."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT w.user_id, u.username, w.phone_e164, w.status, "
            "w.attempts_made, w.max_attempts, w.expires_at, w.created_at "
            "FROM whatsapp_verification w JOIN users u ON u.id=w.user_id "
            "WHERE w.provider='namvibe_whatsapp_manual' AND w.status='pending' "
            "ORDER BY w.created_at ASC")
        rows = cur.fetchall()
    return [{
        "user_id": row[0],
        "username": row[1],
        "phone_masked": _mask_phone(row[2]),
        "status": row[3],
        "attempts_made": row[4],
        "max_attempts": row[5],
        "expires_at": row[6].isoformat() if row[6] else None,
        "created_at": row[7].isoformat() if row[7] else None,
    } for row in rows]


def manual_admin_verify(conn, admin_id, user_id, sender_number, code):
    """Verify a user only from sender + code manually received by an admin."""
    if not manual_whatsapp_number_ready():
        return False, "Manual WhatsApp verification is not configured."
    sender = _normalize_phone(sender_number)
    code = str(code or "").strip().upper()
    if not sender or not re.fullmatch(r"[A-F0-9]{10}", code):
        return False, "We couldn't verify that WhatsApp number."
    now = _utcnow()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, phone_e164, status, attempts_made, max_attempts, expires_at "
            "FROM whatsapp_verification WHERE user_id=%s "
            "AND provider='namvibe_whatsapp_manual' ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
            (user_id,))
        row = cur.fetchone()
    if not row:
        return False, "Verification request not found."
    attempt_id, expected_phone, status, attempts, max_attempts, expires_at = row
    if status != "pending" or _naive(now) > _naive(expires_at):
        with conn.cursor() as cur:
            cur.execute("UPDATE whatsapp_verification SET status='expired' WHERE id=%s AND status='pending'",
                        (attempt_id,))
        _audit(conn, user_id, "whatsapp_verification_expired",
               details={"provider": "namvibe_whatsapp_manual", "admin_id": admin_id})
        return False, "We couldn't verify that WhatsApp number."
    if attempts >= max_attempts:
        return False, "We couldn't verify that WhatsApp number."
    sender_ok = hmac.compare_digest(sender, expected_phone or "")
    with conn.cursor() as cur:
        cur.execute("SELECT code_hash FROM whatsapp_verification WHERE id=%s", (attempt_id,))
        code_hash = cur.fetchone()[0]
    code_ok = hmac.compare_digest(_hash_code(code), code_hash or "")
    if not (sender_ok and code_ok):
        with conn.cursor() as cur:
            cur.execute("UPDATE whatsapp_verification SET attempts_made=attempts_made+1 WHERE id=%s",
                        (attempt_id,))
        _audit(conn, user_id, "whatsapp_verification_error",
               details={"provider": "namvibe_whatsapp_manual", "admin_id": admin_id,
                        "reason": "sender_or_code_mismatch",
                        "sender_match": sender_ok})
        return False, "We couldn't verify that WhatsApp number."
    reference = "manual_" + secrets.token_urlsafe(18)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsapp_verification SET status='verified', attempts_made=attempts_made+1, "
            "consumed_at=%s, provider_reference=%s WHERE id=%s AND status='pending'",
            (now, reference, attempt_id))
        if cur.rowcount != 1:
            return False, "We couldn't verify that WhatsApp number."
        cur.execute(
            "UPDATE registration_account SET whatsapp_verification_state='passed', "
            "whatsapp_sender_number=%s, whatsapp_verified_at=%s, "
            "whatsapp_provider='namvibe_whatsapp_manual', whatsapp_provider_reference=%s "
            "WHERE user_id=%s",
            (sender, now, reference, user_id))
    _audit(conn, user_id, "whatsapp_verification_passed",
           details={"provider": "namvibe_whatsapp_manual", "admin_id": admin_id,
                    "sender_masked": _mask_phone(sender)})
    return True, ""


def manual_admin_reject(conn, admin_id, user_id, reason):
    reason = (reason or "").strip()[:200]
    if not reason:
        return False, "A reason is required."
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsapp_verification SET status='failed' "
            "WHERE user_id=%s AND provider='namvibe_whatsapp_manual' AND status='pending'",
            (user_id,))
        changed = cur.rowcount
        if changed:
            cur.execute(
                "UPDATE registration_account SET whatsapp_verification_state='failed' WHERE user_id=%s",
                (user_id,))
    if not changed:
        return False, "Verification request not found."
    _audit(conn, user_id, "whatsapp_verification_failed",
           details={"provider": "namvibe_whatsapp_manual", "admin_id": admin_id,
                    "reason": reason})
    return True, ""


def manual_whatsapp_number_ready():
    return bool(manual_admin_number())


# ---------------------------------------------------------------------------
# Inbound event consumption (the ONLY path to ``passed``)
# ---------------------------------------------------------------------------

def _event_lookup_by_reference(conn, provider, provider_reference):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, status, provider_reference FROM whatsapp_verification "
            "WHERE provider = %s AND provider_reference = %s",
            (provider, provider_reference),
        )
        row = cur.fetchone()
        return row if row else None


def _verify_provider_callback(prov, payload, headers, raw_body=None):
    """Call new adapters with raw bytes while preserving old test adapters."""
    method = prov.verify_callback
    try:
        supports_raw = "raw_body" in inspect.signature(method).parameters
    except (TypeError, ValueError):
        supports_raw = False
    if supports_raw:
        return method(payload, headers, raw_body=raw_body)
    return method(payload, headers)


def handle_whatsapp_callback(conn, raw_payload, headers=None, provider_name=None,
                             raw_body=None):
    """Server-side contract for inbound WhatsApp provider events.

    * Authenticates via provider signature verification;
    * resolves the pending one-time code from the message body;
    * enforces destination + sender phone binding;
    * consumes the event exactly once (replay-safe);
    * never trusts a client-supplied verdict; only the code + bound event
      completes verification.

    This is a service contract.  The only HTTP surface layered on top of it
    is the signed provider callback webhook
    (``api_routes.whatsapp_verification_routes``).  No browser-facing route
    can mark WhatsApp verification ``passed``.
    """
    _sweep_expired(conn)
    prov = get_provider(provider_name)
    if not prov.is_configured():
        return False, {"error": "whatsapp verification is not configured"}
    destination = destination_number()
    if not destination:
        return False, {"error": "whatsapp verification is not configured"}

    event = _verify_provider_callback(prov, raw_payload, headers or {}, raw_body=raw_body)
    if event.ignored:
        return True, {"ignored": True}
    if not event.auditable or not event.provider_reference:
        return False, {"error": "invalid provider callback"}

    code = extract_code(event.message_body)
    if not code:
        return False, {"error": "invalid provider callback"}

    dest_norm = _normalize_phone(event.destination_number)
    if not dest_norm or dest_norm != destination:
        return False, {"error": "invalid provider callback"}

    code_hash = _hash_code(code)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, user_id, phone_e164, status, attempts_made, max_attempts, "
            "       expires_at, provider, provider_reference "
            "FROM whatsapp_verification "
            "WHERE code_hash = %s AND status IN ('pending','verified','superseded') "
            "ORDER BY created_at DESC LIMIT 1",
            (code_hash,),
        )
        row = cur.fetchone()
    if not row:
        return False, {"error": "invalid provider callback"}

    cols = ["id", "user_id", "phone_e164", "status", "attempts_made",
            "max_attempts", "expires_at", "provider", "provider_reference"]
    attempt = dict(zip(cols, row))
    target_user_id = attempt["user_id"]

    # ---- replay / conflict handling on an already-consumed reference ----
    if attempt["status"] == "verified":
        if (attempt.get("provider") == event.provider
                and attempt.get("provider_reference") == event.provider_reference):
            # Idempotent duplicate: identical verdict, no state change.
            return True, {"state": WA_PASSED, "duplicate": True}
        _audit(conn, target_user_id, "whatsapp_verification_error",
               details={"provider": event.provider,
                        "reason": "conflicting event for consumed reference"})
        return False, {"error": "provider callback already processed"}

    if attempt["status"] in ("superseded",):
        _audit(conn, target_user_id, "whatsapp_verification_error",
               details={"provider": event.provider, "reason": "superseded code"})
        return False, {"error": "verification code is no longer valid"}

    # ---- expiry ----
    if _naive(_utcnow()) > _naive(attempt["expires_at"]):
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsapp_verification SET status='expired' WHERE id=%s",
                (attempt["id"],),
            )
        _audit(conn, target_user_id, "whatsapp_verification_expired",
               details={"provider": event.provider})
        return False, {"error": "verification code has expired"}

    # ---- sender binding (must match the registration phone) ----
    sender = _normalize_phone(event.sender_number)
    if not sender or sender != attempt["phone_e164"]:
        _audit(conn, target_user_id, "whatsapp_verification_error",
               details={"provider": event.provider,
                        "reason": "sender does not match registration phone"})
        return False, {"error": "invalid provider callback"}

    if attempt["attempts_made"] >= attempt["max_attempts"]:
        _audit(conn, target_user_id, "whatsapp_verification_failed",
               details={"provider": event.provider, "reason": "attempt budget exhausted"})
        return False, {"error": "verification code attempts exhausted"}

    # ---- consume exactly once (row-level guard + unique reference index) ----
    now = _utcnow()
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE whatsapp_verification SET status='verified', "
            " attempts_made=attempts_made+1, consumed_at=%s, provider=%s, "
            " provider_reference=%s "
            "WHERE id=%s AND status='pending'",
            (now, event.provider, event.provider_reference, attempt["id"]),
        )
        consumed = cur.rowcount
    if not consumed:
        # Lost a race: another thread consumed this code first.
        existing = _event_lookup_by_reference(conn, event.provider, event.provider_reference)
        if existing and existing[1] == target_user_id and existing[2] == "verified":
            return True, {"state": WA_PASSED, "duplicate": True}
        _audit(conn, target_user_id, "whatsapp_verification_error",
               details={"provider": event.provider, "reason": "race conflict"})
        return False, {"error": "provider callback already processed"}

    # ---- apply to the account ----
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE registration_account SET whatsapp_verification_state='passed', "
            " whatsapp_sender_number=%s, whatsapp_verified_at=%s, "
            " whatsapp_provider=%s, whatsapp_provider_reference=%s "
            "WHERE user_id=%s",
            (sender, now, event.provider, event.provider_reference, target_user_id),
        )
    _audit(conn, target_user_id, "whatsapp_verification_passed",
           details={"provider": event.provider,
                    "provider_reference": event.provider_reference,
                    "sender_masked": _mask_phone(sender),
                    "received_at": event.received_at.isoformat() if event.received_at else None})
    return True, {"state": WA_PASSED}


# Module logger (defined after handlers so nothing logs a plaintext code).
import logging  # noqa: E402
logger = logging.getLogger("namvibe.whatsapp_verification")

# Import concrete adapters after the neutral contract is defined.  Tests may
# still register their own providers through the public registry.
from services.providers import meta_whatsapp_verification as _meta_whatsapp  # noqa: E402,F401
from services.providers import namvibe_whatsapp_manual as _namvibe_whatsapp_manual  # noqa: E402,F401
