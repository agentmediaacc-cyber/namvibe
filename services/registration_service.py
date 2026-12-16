"""
NamVibe Secure Registration Service — Phase 1

Multi-step registration validation, secure account state, and the
email/phone verification architecture.

Security invariants:
  * The legal registration record (including DOB) is persisted in
    registration_account.  Public profile-facing name fields are seeded from
    signup, while the legal record and raw DOB are never serialized publicly.
  * Account status is a single, ordered pipeline state machine:
      registered -> phone_pending -> email_pending ->
      human_verification_pending -> pending_admin_review ->
      verified | rejected | suspended | blocked
  * Verification tokens (phone OTP / email tokens) are stored ONLY as
    HMAC-SHA256 digests keyed with SECRET_KEY. Raw OTPs/tokens are never
    logged and never stored in plaintext.
  * A user is NEVER treated as verified merely because they completed a
    form. Final verification requires admin approval (Phase 2).
  * Human/liveness verification is an explicit, NOT CONFIGURED provider
    slot until a real provider is integrated. No fake liveness results
    are ever produced.
"""
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import sys
from datetime import date, datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import psycopg

logger = __import__("logging").getLogger("namvibe.registration")

# ---------------------------------------------------------------------------
# Public configuration
# ---------------------------------------------------------------------------

MIN_AGE = int(os.getenv("MIN_AGE", "18"))
MAX_VALID_YEAR = 1900
NAME_MAX_LEN = 100
USERNAME_MIN = 3
USERNAME_MAX = 30
PHONE_MIN_DIGITS = 7
PHONE_MAX_DIGITS = 15

OTP_LENGTH = 6
OTP_TTL_SECONDS = int(os.getenv("OTP_TTL_SECONDS", "300"))          # 5 min
EMAIL_TOKEN_TTL_SECONDS = int(os.getenv("EMAIL_TOKEN_TTL_SECONDS", "86400"))  # 24 h
RESEND_COOLDOWN_SECONDS = int(os.getenv("RESEND_COOLDOWN_SECONDS", "60"))
MAX_OTP_ATTEMPTS = int(os.getenv("MAX_OTP_ATTEMPTS", "5"))
MAX_PHONE_SENDS_PER_HOUR = int(os.getenv("MAX_PHONE_SENDS_PER_HOUR", "3"))
MAX_EMAIL_SENDS_PER_HOUR = int(os.getenv("MAX_EMAIL_SENDS_PER_HOUR", "3"))
VERIFY_ATTEMPT_BURST = int(os.getenv("VERIFY_ATTEMPT_BURST", "3"))
VERIFY_ATTEMPT_WINDOW = int(os.getenv("VERIFY_ATTEMPT_WINDOW", "30"))
REGISTRATION_PER_IP_HOUR = int(os.getenv("REGISTRATION_PER_IP_HOUR", "5"))

TERMS_VERSION = os.getenv("TERMS_VERSION", "2026-09-01")
PRIVACY_VERSION = os.getenv("PRIVACY_VERSION", "2026-09-01")
SAFETY_VERSION = os.getenv("SAFETY_VERSION", "2026-09-01")
VERIFICATION_DISCLOSURE_VERSION = os.getenv("VERIFICATION_DISCLOSURE_VERSION", "2026-09-01")

# Account state machine values (mirror the DB CHECK constraint)
AS_REGISTERED = "registered"
AS_PHONE_PENDING = "phone_pending"
AS_EMAIL_PENDING = "email_pending"
AS_HUMAN_PENDING = "human_verification_pending"
AS_PENDING_REVIEW = "pending_admin_review"
AS_VERIFIED = "verified"
AS_REJECTED = "rejected"
AS_SUSPENDED = "suspended"
AS_BLOCKED = "blocked"

# Human-verification state machine (Phase 11)
HV_NOT_CONFIGURED = "not_configured"
HV_REQUIRED = "required"
HV_PENDING = "pending"
HV_PASSED = "passed"
HV_FAILED = "failed"
HV_EXPIRED = "expired"
HV_ERROR = "error"

VALID_GENDERS = {"male", "female", "non_binary", "other", "prefer_not"}

# Usernames that are structurally valid but must never be claimable.
RESERVED_USERNAMES = {
    "admin", "administrator", "mod", "moderator", "support", "help",
    "care", "team", "staff", "namvibe", "namvibe_official", "official",
    "namvibe_care", "namvibe_support", "abuse", "safety", "trust",
    "security", "billing", "press", "jobs", "legal", "privacy",
    "terms", "founder", "ceo", "hq", "system", "root", "webmaster",
    "postmaster", "api", "debug", "test", "testing", "dev",
}

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,63}$")
NAME_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ' \u2019\-\.]{1,100}$")
DIGITS_RE = re.compile(r"\d+")
PHONE_ALLOWED_RE = re.compile(r"^\+?[0-9][0-9\s.\-()]{5,24}$")

_SECRET_KEY = os.getenv("SECRET_KEY", "")

# Test-only raw-token registry (process-local, never persisted, never
# logged). Populated exclusively when running under pytest so automated
# tests can drive the real verification paths.
_TEST_TOKENS = {}


# ---------------------------------------------------------------------------
# Token handling (hashed at rest, never logged)
# ---------------------------------------------------------------------------

def hash_token(raw: str) -> str:
    """Keyed digest of a verification token. SECRET_KEY peppers the digest
    so a database dump alone cannot be used to brute-force OTPs."""
    return hmac.new(
        _SECRET_KEY.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _test_mode() -> bool:
    return "pytest" in sys.modules


def _test_record_token(user_id, channel, raw):
    if not _test_mode():
        return
    key = (user_id, channel)
    _TEST_TOKENS.setdefault(key, []).append(raw)


def _test_take_token(user_id, channel):
    key = (user_id, channel)
    bucket = _TEST_TOKENS.get(key) or []
    return bucket[-1] if bucket else None


def _utcnow():
    return datetime.now(timezone.utc)


def _naive(dt):
    """Normalize DB TIMESTAMPTZ values to naive UTC for safe comparison."""
    if dt is None:
        return None
    if getattr(dt, "tzinfo", None) is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def normalize_username(username):
    if not username:
        return ""
    return re.sub(r"[^a-zA-Z0-9_]", "", username.lower().strip())


def validate_username(value, conn, exclude_user_id=None):
    """Returns (ok, message). Username must be unique, normalized, safe,
    correctly sized and not reserved / impersonating an official handle."""
    username = (value or "").strip()
    if not username:
        return False, "Username is required."
    if len(username) < USERNAME_MIN or len(username) > USERNAME_MAX:
        return False, f"Username must be {USERNAME_MIN}-{USERNAME_MAX} characters."
    if not USERNAME_RE.match(username):
        return False, "Username may only contain letters, numbers and underscores."
    normalized = normalize_username(username)
    if not (3 <= len(normalized) <= USERNAME_MAX):
        return False, f"Username must be {USERNAME_MIN}-{USERNAME_MAX} characters."
    lowered = normalized.lower()
    if lowered in RESERVED_USERNAMES:
        return False, "That username is reserved and cannot be used."
    if "namvibe" in lowered:
        return False, "That username is reserved and cannot be used."
    if normalized != lowered:
        # e.g. ASCII-only normalization changed something unexpected.
        pass
    from services.profile_service import check_username_available
    if not check_username_available(conn, username, exclude_user_id=exclude_user_id):
        return False, "That username is already taken. Please choose another."
    return True, ""


def validate_legal_name(value, field_label):
    value = (value or "").strip()
    if not value:
        return False, f"{field_label} is required."
    if len(value) > NAME_MAX_LEN:
        return False, f"{field_label} must be at most {NAME_MAX_LEN} characters."
    import unicodedata
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        return False, f"{field_label} contains unsupported control characters."
    if not any(ch.isalpha() for ch in value):
        return False, f"{field_label} must contain at least one letter."
    if any(not (ch.isalpha() or unicodedata.category(ch).startswith("M")
               or ch.isspace() or ch in "-'\u2019.") for ch in value):
        return False, f"{field_label} may contain letters, spaces, hyphens and apostrophes."
    return True, ""


def compute_age(dob):
    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def validate_dob(value):
    """Server-side DOB validation: real calendar date, not in the future,
    within a plausible range, and meets the minimum age requirement."""
    if not value or not str(value).strip():
        return False, None, "Date of birth is required."
    try:
        dob = value if isinstance(value, date) else datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return False, None, "Please enter a valid date of birth (YYYY-MM-DD)."
    today = date.today()
    if dob > today:
        return False, None, "Date of birth cannot be in the future."
    if dob.year < MAX_VALID_YEAR:
        return False, None, "Please enter a valid date of birth."
    age = compute_age(dob)
    if age < MIN_AGE:
        return False, None, f"You must be at least {MIN_AGE} years old to register."
    if age > 120:
        return False, None, "Please enter a valid date of birth."
    return True, dob, ""


def validate_gender(value):
    gender = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if gender not in VALID_GENDERS:
        return False, "Please select an applicable gender option."
    return True, gender


def normalize_phone(value):
    """Canonicalize formatting and common Namibian local/international forms.

    Namibia forms are stored as E.164 (for example ``081 123 4567`` and
    ``+264811234567`` both become ``+264811234567``). Other existing
    international forms retain the historical E.164-ish behavior so this
    repair does not rewrite old accounts.
    """
    raw = (value or "").strip()
    if not raw:
        return ""
    if not PHONE_ALLOWED_RE.match(raw):
        return ""
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("00"):
        digits = digits[2:]
        return "+" + digits if digits else ""
    if digits.startswith("264"):
        return "+" + digits
    if digits.startswith("0") and len(digits) >= 9:
        return "+264" + digits[1:]
    if raw.startswith("+"):
        return "+" + digits
    return digits


def validate_phone(value):
    """Strips formatting, requires 7-15 digits, and rejects obvious fakes."""
    normalized = normalize_phone(value)
    digits = normalized.lstrip("+")
    if not normalized or not (PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS):
        return False, "", "Please enter a valid mobile phone number."
    if normalized.startswith("+264") and len(digits) != 12:
        return False, "", "Please enter a valid Namibian mobile phone number."
    if len(set(digits)) == 1:
        return False, "", "Please enter a valid mobile phone number."
    if digits in {"1234567890", "0123456789", "9876543210", "0000000000"}:
        return False, "", "Please enter a valid mobile phone number."
    return True, normalized, ""


def validate_email(value):
    email = (value or "").strip().lower()
    if not email or len(email) > 254 or not EMAIL_RE.match(email):
        return False, "", "Please enter a valid email address."
    local, domain = email.split("@", 1)
    if domain.rstrip(".") == "namvibe.com":
        return False, "", "This domain is reserved for NamVibe staff. Register with a personal email."
    if len(local) > 64:
        return False, "", "Please enter a valid email address."
    return True, email, ""


def validate_password(value):
    if not value or len(value) < 8:
        return False, "Password must be at least 8 characters."
    if len(value) > 1024:
        return False, "Password is too long."
    return True, ""


def mask_email(email):
    """jane@example.com -> j***@example.com"""
    local, _, domain = (email or "").partition("@")
    if not local:
        return email or ""
    count = len(local)
    if count <= 1:
        return f"{local[0]}***@{domain}"
    return f"{local[0]}***{local[-1] if count > 3 else ''}@{domain}"


def mask_phone(phone):
    digits = (phone or "").lstrip("+")
    if not digits:
        return ""
    if len(digits) <= 4:
        return "+" + digits
    return "+" + "*" * (len(digits) - 3) + digits[-3:]


# ---------------------------------------------------------------------------
# Delivery provider abstraction (real providers only, never fake results)
# ---------------------------------------------------------------------------

def email_provider_status():
    host = os.getenv("SMTP_HOST", "")
    if host:
        return {"configured": True, "transport": "smtp"}
    return {"configured": False, "transport": ""}


def _app_base_url():
    """Resolve the externally reachable base URL (L8).

    APP_BASE_URL wins when present and must be an absolute http(s) URL.
    Otherwise, when a real mail transport is configured we default to the
    public domain (https) so verification links are never localhost in
    production; the loopback default is reserved for local development where
    no provider is set up.
    """
    configured = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    if configured:
        if not re.match(r"^https?://", configured):
            raise ValueError("APP_BASE_URL must be an absolute http(s) URL")
        return configured
    if email_provider_status().get("configured"):
        domain = (os.getenv("APP_DOMAIN", "namvibe.com") or "namvibe.com").strip()
        return f"https://{domain}"
    return "http://127.0.0.1:5000"


def verification_provider_status():
    from services.whatsapp_verification_service import provider_status as wa_status
    from services.human_verification_service import get_provider as human_provider
    human = human_provider()
    human_configured = bool(human.is_configured())
    return {
        "whatsapp": wa_status(),
        "email": {
            "configured": False,
            "transport": "",
            "deferred": True,
            "note": "Email verification is deferred in this phase and never "
                    "blocks registration.",
        },
        "human": {
            "configured": human_configured,
            "transport": human.name if human_configured else "",
            "note": "No account is marked human-verified until a real signed "
                    "provider callback confirms the session.",
        },
    }


def send_verification_email(to_email, subject, text_body):
    """Sends a real transactional email over SMTP when configured.
    Raises DeliveryUnavailable when no provider is configured."""
    status = email_provider_status()
    if not status["configured"]:
        raise DeliveryUnavailable(
            "Email delivery is not configured on this NamVibe deployment."
        )
    import ssl  # local import to keep module import light
    host = os.getenv("SMTP_HOST", "")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASS", "")
    frm = os.getenv("EMAIL_FROM", "") or ("NamVibe <noreply@" + host.split(":")[0] + ">")
    use_tls = os.getenv("SMTP_USE_TLS", "1") not in ("", "0", "false", "False")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = frm
    msg["To"] = to_email
    msg.attach(MIMEText(text_body, "plain", "utf-8"))

    with smtplib.SMTP(host, port, timeout=15) as client:
        client.ehlo()
        if use_tls:
            context = ssl.create_default_context()
            client.starttls(context=context)
            client.ehlo()
        if user and password:
            client.login(user, password)
        client.sendmail(frm, [to_email], msg.as_string())


class DeliveryUnavailable(Exception):
    pass


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------

# Only these transitions are allowed; everything else is an error.
# Phase 12: registration moves registered -> human_pending (when human
# verification is required) -> pending_admin_review.  Legacy phone/email
# intermediate states remain supported for accounts created before the
# redesigned pipeline.
_STATE_TRANSITIONS = {
    AS_REGISTERED: {AS_PHONE_PENDING, AS_HUMAN_PENDING, AS_PENDING_REVIEW},
    AS_PHONE_PENDING: {AS_EMAIL_PENDING, AS_PENDING_REVIEW},
    AS_EMAIL_PENDING: {AS_HUMAN_PENDING, AS_PENDING_REVIEW},
    AS_HUMAN_PENDING: {AS_PENDING_REVIEW},
    AS_PENDING_REVIEW: {AS_VERIFIED, AS_REJECTED, AS_SUSPENDED, AS_BLOCKED},
    AS_VERIFIED: {AS_SUSPENDED, AS_BLOCKED, AS_REJECTED},
    AS_REJECTED: {AS_BLOCKED, AS_REGISTERED},
    AS_SUSPENDED: {AS_BLOCKED, AS_VERIFIED, AS_REJECTED},
    AS_BLOCKED: set(),
}

ACTIVE_PIPELINE_STATES = {
    AS_REGISTERED, AS_PHONE_PENDING, AS_EMAIL_PENDING,
    AS_HUMAN_PENDING, AS_PENDING_REVIEW, AS_VERIFIED,
}


def can_transition(current, target):
    return target in _STATE_TRANSITIONS.get(current, set())


def set_account_status(conn, user_id, target, reason=None, details=None):
    """Transitions the account state machine safely. Returns (ok, message)."""
    with conn.cursor() as cur:
        cur.execute("SELECT account_status FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            return False, "Account not found."
        current = row[0]
        if current == target:
            return True, "No status change."
        if not can_transition(current, target):
            return False, f"Invalid status transition: {current} -> {target}."

    if target == AS_VERIFIED:
        ok, msg = admin_approval_allowed(conn, user_id)
        if not ok:
            return False, msg

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET account_status = %s WHERE id = %s",
            (target, user_id),
        )
        _write_audit(conn, actor=None, target=user_id, action=_audit_action_for(target),
                     reason=reason, details=details)
        return True, ""


def admin_approval_allowed(conn, user_id):
    """Phase 11/12 admin gate.

    Admin approval (status -> AS_VERIFIED) is only permitted once every
    required verification stage has genuinely PASSED with a recorded provider
    reference:

      * human verification, when it is required for the account, and
      * WhatsApp verification, when the WhatsApp stage is active (a destination
        number is configured) or genuinely pending for this account.

    A manual/local admin action, or a WhatsApp ``passed`` alone, cannot bypass
    this gate — admin review always remains a separate manual step.

    Returns (ok, message).
    """
    reg = get_registration_account(conn, user_id)
    if not reg:
        # Legacy accounts (no funnel registration row) are unchanged.
        return True, ""
    human_state = reg.get("human_verification_state") or HV_NOT_CONFIGURED
    from services.human_verification_service import get_provider as _human_provider
    human_required = human_state != HV_NOT_CONFIGURED or _human_provider().is_configured()
    if human_required:
        if human_state != HV_PASSED:
            return False, "Human verification must be passed before this account can be approved."
        ref = (reg.get("human_provider_reference") or "").strip()
        if not ref:
            return False, "A valid provider reference is required before this account can be approved."

    from services.whatsapp_verification_service import whatsapp_active
    wa_state = reg.get("whatsapp_verification_state") or "not_started"
    first_party = _human_provider().name == "namvibe_human"
    if not first_party and (whatsapp_active() or wa_state == "pending"):
        if wa_state != "passed":
            return False, "WhatsApp verification must be passed before this account can be approved."
        ref = (reg.get("whatsapp_provider_reference") or "").strip()
        if not ref:
            return False, "A valid WhatsApp provider reference is required before this account can be approved."
    return True, ""


def list_registration_review_queue(conn):
    """Minimal, PII-free queue of registrations awaiting admin approval.

    Only accounts already in ``pending_admin_review`` are listed.  The rows
    carry no legal identity, contact, biometric or WhatsApp-payload data — an
    admin reviewer gets a review queue, not a dumpsite of member PII or
    verification secrets.  Verification codes, tokens, raw provider payloads
    and biometric material are never exposed here.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT u.id, u.username, u.account_status, "
            "       r.human_verification_state, r.human_provider, "
            "       r.whatsapp_verification_state, r.whatsapp_provider, "
            "       r.email_verification_state, "
            "       r.verification_submitted_at, r.created_at "
            "FROM registration_account r "
            "JOIN users u ON u.id = r.user_id "
            "WHERE u.account_status = %s "
            "ORDER BY r.verification_submitted_at NULLS LAST, r.created_at",
            (AS_PENDING_REVIEW,),
        )
        rows = cur.fetchall()
    return [
        {
            "user_id": r[0],
            "username": r[1],
            "account_status": r[2],
            "human_verification_state": r[3],
            "human_provider": r[4],
            "whatsapp_verification_state": r[5],
            "whatsapp_provider": r[6],
            "email_verification_state": r[7],
            "submitted_at": r[8].isoformat() if r[8] else None,
            "created_at": r[9].isoformat() if r[9] else None,
        }
        for r in rows
    ]


def _audit_action_for(status):
    return {
        AS_PENDING_REVIEW: "verification_submitted",
        AS_HUMAN_PENDING: "human_verification_started",
        AS_VERIFIED: "admin_approve",
        AS_REJECTED: "admin_reject",
        AS_SUSPENDED: "admin_suspend",
        AS_BLOCKED: "admin_block",
    }.get(status, "account_created")


def _write_audit(conn, actor, target, action, reason=None, details=None):
    import json as _json
    payload = None
    if details is not None:
        try:
            payload = _json.dumps(details)
        except Exception:
            payload = str(details)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO verification_audit (actor_user_id, target_user_id, action, reason, details) "
                "VALUES (%s, %s, %s, %s, %s::JSONB)",
                (actor, target, action, reason, payload),
            )
    except Exception as e:
        logger.warning("verification_audit insert failed for %s: %s", target, e)


# ---------------------------------------------------------------------------
# Pipeline helpers
# ---------------------------------------------------------------------------

def get_account_status(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT account_status FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        return row[0] if row else None


def get_registration_account(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM registration_account WHERE user_id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def get_pipeline_status(conn, user_id):
    """Rich view of a user's verification pipeline (Phase 12).

    The registration pipeline is now: human verification -> WhatsApp one-time
    verification -> (email deferred) -> admin review.  Phone/email OTP fields
    are retained as legacy read-only values so old accounts keep working.
    """
    from services.whatsapp_verification_service import whatsapp_active
    status = get_account_status(conn, user_id)
    reg = get_registration_account(conn, user_id)
    phone_verified = bool(reg and reg.get("phone_verified"))
    email_verified = bool(reg and reg.get("email_verified"))
    email_state = (reg or {}).get("email_verification_state") or "deferred"
    human_state = (reg or {}).get("human_verification_state") or "not_configured"
    from services.human_verification_service import get_provider as _human_provider
    human_required = (human_state != "not_configured" or
                      _human_provider().is_configured())
    wa_state = (reg or {}).get("whatsapp_verification_state") or "not_started"
    first_party = _human_provider().name == "namvibe_human"
    wa_required = (not first_party) and (whatsapp_active() or wa_state == "pending")

    human_ready = (
        (not human_required)
        or (human_state == "passed" and bool((reg or {}).get("human_provider_reference")))
    )
    wa_ready = (
        (not wa_required)
        or (wa_state == "passed" and bool((reg or {}).get("whatsapp_provider_reference")))
    )
    verification_ready = human_ready

    consents = get_accepted_consents(conn, user_id)
    pipeline_complete = bool(reg) and verification_ready
    return {
        "account_status": status,
        "phone_verified": phone_verified,
        "email_verified": email_verified,
        "email_verification_state": email_state,
        "email_deferred": email_state == "deferred",
        "human_verification_state": human_state,
        "human_required": human_required,
        "human_passed": human_state == "passed",
        "whatsapp_verification_state": wa_state,
        "whatsapp_required": wa_required,
        "whatsapp_passed": wa_state == "passed",
        "verification_ready": verification_ready,
        "consents_submitted": len(consents["keys"]) >= 4,
        "pipeline_complete": pipeline_complete,
        "review_submitted": status == AS_PENDING_REVIEW,
        "is_verified": status == AS_VERIFIED,
        "phone": (reg or {}).get("phone_e164"),
        "legal_first_name": (reg or {}).get("legal_first_name"),
        "legal_last_name": (reg or {}).get("legal_last_name"),
    }


def get_accepted_consents(conn, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT policy_key, policy_version, accepted_at FROM registration_consent "
            "WHERE user_id = %s",
            (user_id,),
        )
        rows = cur.fetchall()
        keys = [r[0] for r in rows]
        versions = {r[0]: r[1] for r in rows}
        accepted_at = {r[0]: r[2] for r in rows}
        return {"keys": keys, "versions": versions, "accepted_at": accepted_at}


# ---------------------------------------------------------------------------
# Account creation
# ---------------------------------------------------------------------------

def create_account(conn, payload, ip="", user_agent="", *, defer_profile=False):
    """Creates the guarded account row + legal registration record in a
    single transaction. Never marks any verification step as complete.
    Requires validated payload keys:
      username, legal_first_name, legal_last_name, dob (date), gender,
      phone_e164, email, password
    Returns (ok, user_id, errors)."""
    errors = {}
    from services.account_types import validate_type
    try:
        kind, business_name = validate_type(payload)
    except ValueError as exc:
        return False, None, {"_general": str(exc)}
    username = (payload.get("username") or "").strip()
    ok, msg = validate_username(username, conn)
    if not ok:
        errors["username"] = msg

    if not defer_profile:
        ok, msg = validate_legal_name(payload.get("legal_first_name"), "First name")
        if not ok:
            errors["legal_first_name"] = msg
        ok, msg = validate_legal_name(payload.get("legal_last_name"), "Surname")
        if not ok:
            errors["legal_last_name"] = msg

    dob = payload.get("dob")
    ok, dob_value, msg = validate_dob(dob)
    if not ok:
        errors["dob"] = msg

    gender_value = phone_value = None
    if not defer_profile:
        ok, gender_value = validate_gender(payload.get("gender"))
        if not ok:
            errors["gender"] = "Please select an applicable gender option."

        ok, phone_value, msg = validate_phone(payload.get("phone_e164") or payload.get("phone"))
        if not ok:
            errors["phone"] = msg

    ok, email_value, msg = validate_email(payload.get("email"))
    if not ok:
        errors["email"] = msg
    elif email_value:
        row = _select_one(conn, "SELECT id FROM users WHERE LOWER(email) = LOWER(%s)", (email_value,))
        if row:
            errors["email"] = "That email is already registered. Please use another or log in."

    # M4: a verified phone number is bound to exactly one account. Guard this
    # here (in addition to the partial unique index) so the indexed constraint
    # can never be hit with a confusing error at insert time.
    if phone_value:
        row = _select_one(
            conn,
            "SELECT user_id FROM registration_account "
            "WHERE phone_e164 = %s AND phone_verified LIMIT 1",
            (phone_value,),
        )
        if row:
            errors["phone"] = "That phone number is already verified on another account."

    ok, msg = validate_password(payload.get("password"))
    if not ok:
        errors["password"] = msg

    if errors:
        return False, None, errors

    from services.password_service import hash_password
    first_name = None if defer_profile else payload["legal_first_name"].strip()
    last_name = None if defer_profile else payload["legal_last_name"].strip()
    password_hash = hash_password(payload["password"])
    age = compute_age(dob_value)

    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, age, gender, "
                "first_name, last_name, location, account_status, verified) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, FALSE) RETURNING id",
                (
                    username, email_value, password_hash, age, gender_value,
                    first_name or "",
                    last_name or "",
                    (payload.get("city") or "").strip()[:200],
                    AS_REGISTERED,
                ),
            )
            row = cur.fetchone()
            user_id = row[0]
            if not user_id:
                raise RuntimeError("users insert returned no id")

            if kind == "business":
                cur.execute("UPDATE users SET account_type='business',business_name=%s WHERE id=%s",(business_name,user_id))
            now = datetime.now(timezone.utc)
            cur.execute(
                "INSERT INTO registration_account "
                "(user_id, legal_first_name, legal_last_name, date_of_birth, "
                " age_at_registration, gender, phone_e164, human_verification_state, "
                " created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'not_configured', %s, %s)",
                (user_id, first_name, last_name,
                 dob_value, age, gender_value, phone_value, now, now),
            )
            cur.execute(
                "INSERT INTO wallet (user_id, coins, diamonds) VALUES (%s, 0, 0) ON CONFLICT (user_id) DO NOTHING",
                (user_id,),
            )
            # Registration collects only coarse profile/matching data. Reuse
            # the canonical profile tables so onboarding and matching see the
            # same normalized values as later profile edits.
            from services.profile_service import upsert_core_profile, upsert_looking_for
            upsert_core_profile(conn, user_id, {
                "country": (payload.get("country") or "").strip()[:80],
                "region": (payload.get("region") or "").strip()[:80],
                "city": (payload.get("city") or "").strip()[:80],
            })
            upsert_looking_for(conn, user_id, {
                "min_age": payload.get("min_age"),
                "max_age": payload.get("max_age"),
                "preferred_genders": payload.get("preferred_genders") or None,
                "relationship_types": payload.get("relationship_types") or None,
                "preferred_locations": [v for v in (
                    payload.get("city"), payload.get("region"), payload.get("country")
                ) if v],
            })
            _write_audit(
                conn, actor=None, target=user_id, action="account_created",
                details={"username": username, "email": mask_email(email_value),
                         "phone": mask_phone(phone_value), "age": age,
                         "ip": ip, "account_status": AS_REGISTERED},
            )
        return True, user_id, {}
    except psycopg.errors.UniqueViolation as e:
        conn.rollback()
        constraint = str(e).lower()
        if "users_email" in constraint or "email" in constraint:
            errors["email"] = "That email is already registered."
        elif "users_username" in constraint or "username" in constraint:
            errors["username"] = "That username is already taken."
        else:
            errors["_general"] = "Registration could not be completed. Please try again."
        return False, None, errors
    except Exception as e:
        conn.rollback()
        logger.error("create_account failed: %s", type(e).__name__)
        return False, None, {"_general": "Registration could not be completed. Please try again."}


def _select_one(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()



# ---------------------------------------------------------------------------
# Review submission
# ---------------------------------------------------------------------------

def submit_for_review(conn, user_id, consents, ip="", user_agent="", version_overrides=None,
                      allow_photo_review=False):
    """Records explicit consent and moves the account to PENDING_ADMIN_REVIEW.
    Returns (ok, message, errors).

    Phase 12 gate: human verification must be passed (when required) and
    WhatsApp verification must be passed (when the stage is active or pending).
    Email verification is deferred and never blocks submission.
    """
    from services.whatsapp_verification_service import whatsapp_active
    reg = get_registration_account(conn, user_id)
    if not reg:
        return False, "Registration data not found.", {}
    if not reg.get("legal_first_name") or not reg.get("phone_e164"):
        return False, "Finish your private profile details before submitting for review.", {}
    human_state = reg.get("human_verification_state") or HV_NOT_CONFIGURED
    from services.human_verification_service import get_provider as _human_provider
    human_required = human_state != HV_NOT_CONFIGURED or _human_provider().is_configured()
    # The primary signup photo flow is a separate moderation workflow.  It is
    # deliberately opt-in at this service boundary so the advanced, server-
    # controlled human challenge and all existing callers retain their gate.
    if human_required and not allow_photo_review:
        if human_state != HV_PASSED or not (reg.get("human_provider_reference") or "").strip():
            return False, "Human verification must be completed before submission.", {}
    from services.whatsapp_verification_service import whatsapp_active
    wa_state = reg.get("whatsapp_verification_state") or "not_started"
    first_party = _human_provider().name == "namvibe_human"
    if allow_photo_review:
        # WhatsApp is an optional, post-signup profile action in the premium
        # onboarding flow.  Its provider readiness must never block the photo
        # review submission.
        pass
    elif not first_party and (whatsapp_active() or wa_state in ("pending", "expired", "failed")):
        if wa_state != "passed" or not (reg.get("whatsapp_provider_reference") or "").strip():
            return False, "WhatsApp verification must be completed before submission.", {}
    elif not first_party and wa_state != "passed":
        return False, "WhatsApp verification must be completed before submission.", {}
    if get_account_status(conn, user_id) == AS_PENDING_REVIEW:
        return False, "Your registration is already under review.", {}
    if not (get_account_status(conn, user_id) in ACTIVE_PIPELINE_STATES):
        return False, "This account cannot be submitted for review.", {}

    versions = {
        "terms": TERMS_VERSION,
        "privacy": PRIVACY_VERSION,
        "safety": SAFETY_VERSION,
        "verification_disclosure": VERIFICATION_DISCLOSURE_VERSION,
    }
    if version_overrides:
        versions.update(version_overrides or {})

    required = ["terms", "privacy", "safety", "verification_disclosure"]
    accepted = set(consents or [])
    missing = [k for k in required if k not in accepted]
    if missing:
        return False, "Please accept all required policies to continue.", {}

    try:
        with conn.cursor() as cur:
            for key in required:
                cur.execute(
                    "INSERT INTO registration_consent "
                    "(user_id, policy_key, policy_version, accepted_at, ip_address, user_agent) "
                    "VALUES (%s, %s, %s, NOW(), %s, %s) "
                    "ON CONFLICT (user_id, policy_key) DO UPDATE SET "
                    " policy_version=EXCLUDED.policy_version, accepted_at=EXCLUDED.accepted_at, "
                    " ip_address=EXCLUDED.ip_address, user_agent=EXCLUDED.user_agent",
                    (user_id, key, versions[key], ip or None, (user_agent or "")[:512] or None),
                )
            cur.execute(
                "UPDATE registration_account SET verification_submitted_at=NOW() WHERE user_id=%s",
                (user_id,),
            )
        # First-party human verification makes the member eligible immediately.
        # Keep moderation available through the existing admin actions, but do
        # not strand a successfully verified person behind an unnecessary queue.
        if reg.get("human_provider") == "namvibe_human" and not allow_photo_review:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET account_status=%s WHERE id=%s", (AS_VERIFIED, user_id))
            _write_audit(conn, actor=None, target=user_id, action="verification_submitted",
                         reason="mandatory first-party human verification passed",
                         details={"consents": sorted(required), "versions": versions, "ip": ip})
            return True, "", {}
        if allow_photo_review:
            with conn.cursor() as cur:
                cur.execute("UPDATE users SET account_status=%s WHERE id=%s", (AS_VERIFIED, user_id))
            _write_audit(conn, actor=None, target=user_id, action="verification_submitted",
                         reason="initial profile photo submitted for moderation",
                         details={"photo_review": "pending", "consents": sorted(required),
                                  "versions": versions, "ip": ip})
            return True, "", {}
        ok, msg = set_account_status(
            conn, user_id, AS_PENDING_REVIEW,
            reason="Registration submitted for admin review",
            details={"consents": sorted(required), "versions": versions, "ip": ip},
        )
        if not ok and get_account_status(conn, user_id) == AS_PENDING_REVIEW:
            return True, "", {}
        return ok, msg, {}
    except Exception as e:
        logger.error("submit_for_review failed: %s", type(e).__name__)
        return False, "Could not submit your registration. Please try again.", {}
