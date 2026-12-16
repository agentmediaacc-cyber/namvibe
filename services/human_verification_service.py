"""
NamVibe Human/Liveness Verification — Provider Abstraction (Phase 11).

ARCHITECTURE + SERVER-SIDE FOUNDATION ONLY.

Design contracts
----------------
* The application must never depend on a single vendor's SDK/API across the
  registration code.  This module is the single seam to a real camera/liveness
  provider; registration code talks to ``HumanVerificationProvider`` objects
  and the neutral result/session contracts below.
* An UNCONFIGURED provider (the default ``UnconfiguredProvider`` stub) NEVER
  returns PASSED.  It reports ``not_configured`` / ``pending``-equivalent
  states and refuses to create a session or accept a callback.
* Human verification can only move to ``passed`` from a REAL provider result
  that carries a ``provider_reference``, produced by a provider whose
  ``is_configured()`` is true and whose callback signature verifies.  A
  browser/client parameter can never set the state.
* Capture is CAMERA-ONLY through the provider's liveness flow.  Gallery
  images, previously uploaded profile images, image URLs and arbitrary
  multipart uploads are NEVER accepted as proof of liveness — there is no
  server code path for them.
* Continuous video, face embeddings, biometric templates and identity
  documents are never persisted or logged. First-party verification retains
  exactly one re-encoded private frontal security snapshot in the dedicated
  evidence table; left/right movement is measured only in browser memory.
* Provider "metadata" is filtered through an allowlist at the write boundary
  (``sanitize_metadata``).  Raw biometric material, provider credentials
  (signing secrets, access/refresh tokens) and vendor internals can never be
  persisted or logged through the callback path.
* Provider callbacks are one-time.  A signed result for a
  (provider, provider_reference) is applied exactly once.  Replays of the
  same verdict are idempotent duplicates; a conflicting verdict for an
  already-consumed reference is rejected without changing state.
* No fake liveness detection exists.  The provider seam is deliberately inert
  until a real provider is integrated.
"""
import hashlib
import hmac
import inspect
import json
import os
import random
import secrets
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

# ---------------------------------------------------------------------------
# Normalized human-verification state machine
#
# Mirrors the DB CHECK constraint (registration_account.human_verification_state).
# Legacy values ('unattempted','attempted','rejected') remain valid in the DB
# for existing rows and are mapped to the normalized set for all new writes.
# ---------------------------------------------------------------------------
HV_NOT_CONFIGURED = "not_configured"
HV_REQUIRED = "required"
HV_PENDING = "pending"
HV_PASSED = "passed"
HV_FAILED = "failed"
HV_EXPIRED = "expired"
HV_ERROR = "error"

HV_TERMINAL = {HV_PASSED}

_LEGACY_TO_NORMAL = {
    "unattempted": HV_REQUIRED,
    "attempted": HV_PENDING,
    "rejected": HV_FAILED,
}

# Legal transitions.  PASSED is terminal for onboarding; FAILED/EXPIRED/ERROR
# may be retried by creating a fresh provider session.
HV_TRANSITIONS = {
    HV_NOT_CONFIGURED: {HV_REQUIRED},
    HV_REQUIRED: {HV_PENDING},
    HV_PENDING: {HV_PASSED, HV_FAILED, HV_EXPIRED, HV_ERROR},
    HV_FAILED: {HV_REQUIRED, HV_PENDING},
    HV_EXPIRED: {HV_REQUIRED, HV_PENDING},
    HV_ERROR: {HV_REQUIRED, HV_PENDING},
    HV_PASSED: set(),
}


def normalize_human_state(state):
    """Map a stored (possibly legacy) state to the normalized set."""
    if state in (HV_NOT_CONFIGURED, HV_REQUIRED, HV_PENDING, HV_PASSED,
                 HV_FAILED, HV_EXPIRED, HV_ERROR):
        return state
    return _LEGACY_TO_NORMAL.get(state, HV_NOT_CONFIGURED)


def human_verification_required(state):
    """True when a user's pipeline requires human verification."""
    return normalize_human_state(state) not in (HV_NOT_CONFIGURED,)


def human_state_transition_allowed(current, target):
    return target in HV_TRANSITIONS.get(normalize_human_state(current), set())


# ---------------------------------------------------------------------------
# Neutral contracts (only metadata NamVibe needs; never biometric material)
# ---------------------------------------------------------------------------

@dataclass
class ProviderSession:
    """Result of asking the provider to start a camera/liveness session."""
    ok: bool = False
    state: str = HV_NOT_CONFIGURED
    provider: str = "unconfigured"
    session_id: Optional[str] = None
    provider_reference: Optional[str] = None
    launch_url: Optional[str] = None
    expires_at: Optional[datetime] = None
    failure_reason: Optional[str] = None


@dataclass
class HumanVerificationResult:
    """Final provider verdict mapped into NamVibe's neutral result contract."""
    ok: bool = False
    state: str = HV_ERROR
    provider: str = "unconfigured"
    provider_reference: Optional[str] = None
    session_id: Optional[str] = None
    captured_at: Optional[datetime] = None
    confidence: Optional[float] = None
    risk_flags: tuple = ()
    failure_reason: Optional[str] = None
    metadata: dict = field(default_factory=dict)
    auditable: bool = True


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------

class HumanVerificationProvider:
    """Vendor-neutral provider contract.  Subclass for a real provider.

    A real implementation must:
      * set ``name`` and return True from ``is_configured()`` only when its
        credentials resolve;
      * implement ``create_session`` to start the provider's camera flow and
        return a ``ProviderSession``;
      * implement ``verify_callback`` to authenticate an async provider
        callback (signature/HMAC) and translate it to a
        ``HumanVerificationResult``.  It must never fabricate ``passed``.

    A real implementation MUST NEVER:
      * store raw capture (selfie/photo, video, face template/embedding,
        government ID / identity document) — only the callback-ledger row
        written by ``consume_provider_callback`` is persisted;
      * persist the provider signing secret, an access token or a refresh
        token (``sanitize_metadata`` drops any such vendor keys at the write
        boundary anyway);
      * return ``passed`` from any path other than a verified live callback
        carrying a ``provider_reference``.
    """

    name: str = "base"
    signature_header: str = "X-Human-Verification-Signature"
    secret_env: str = "HUMAN_VERIFICATION_SIGNING_SECRET"

    def is_configured(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def create_session(self, *, user_id, purpose="member_registration", ip="",
                       **kwargs) -> ProviderSession:  # pragma: no cover - interface
        raise NotImplementedError

    def verify_callback(self, payload, headers, raw_body=None) -> HumanVerificationResult:  # pragma: no cover - interface
        raise NotImplementedError

    # -- shared HMAC-SHA256 signature helpers (overridable per provider) ------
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


class UnconfiguredProvider(HumanVerificationProvider):
    """Default stub.  NEVER reports PASSED.  Periodic results are inert."""

    name: str = "unconfigured"

    def is_configured(self) -> bool:
        return False

    def create_session(self, *, user_id, purpose="member_registration", ip="",
                       **kwargs) -> ProviderSession:
        return ProviderSession(
            ok=False,
            state=HV_NOT_CONFIGURED,
            provider=self.name,
            failure_reason="human verification provider is not configured",
        )

    def verify_callback(self, payload, headers, raw_body=None) -> HumanVerificationResult:
        return HumanVerificationResult(
            ok=False,
            state=HV_NOT_CONFIGURED,
            provider=self.name,
            auditable=False,
            failure_reason="human verification provider is not configured",
        )


class _ProviderRegistry:
    def __init__(self):
        self._impls = {}

    def register(self, provider_cls):
        self._impls[provider_cls.name] = provider_cls
        return provider_cls

    def resolve(self, name):
        chosen = (name or os.getenv("HUMAN_VERIFICATION_PROVIDER") or "").strip().lower()
        cls = self._impls.get(chosen)
        return cls() if cls else UnconfiguredProvider()


_REGISTRY = _ProviderRegistry()


def register_provider(provider_cls):
    """Register a provider implementation by ``name`` (used at import time by
    real adapters, and by tests to exercise the real contract pipeline)."""
    return _REGISTRY.register(provider_cls)


def get_provider(name=None) -> HumanVerificationProvider:
    """Resolve the configured provider; returns the inert stub when none is
    configured or the requested name is unknown."""
    return _REGISTRY.resolve(name)


# ---------------------------------------------------------------------------
# Write-boundary metadata allowlist (Phase 11B)
#
# Providers are untrusted for any field beyond the typed result contract.
# Only a fixed set of safe operational keys may be persisted as part of
# ``human_metadata``; raw biometric material and provider credentials are
# dropped here regardless of what an adapter surfaces.
# ---------------------------------------------------------------------------
METADATA_ALLOWLIST = {
    "session_id",
    "confidence",
    "risk_flags",
    "provider_region",
    "client_ip",
    "attempt_seconds",
    "provider_event_id",
}

_MAX_METADATA_STR = 256
_MAX_METADATA_KEYS = 32
_MAX_METADATA_LIST = 16


def sanitize_metadata(value):
    """Return a JSON-safe subset of a provider's metadata dict.

    Non-dict input becomes {}.  Keys outside the allowlist, non-scalar values
    and oversized strings are dropped.  Biometric payloads and credentials can
    never be persisted through this path.
    """
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, val in value.items():
        if key not in METADATA_ALLOWLIST:
            continue
        if len(out) >= _MAX_METADATA_KEYS:
            break
        if val is None or isinstance(val, bool):
            out[key] = val
        elif isinstance(val, (int, float)):
            out[key] = val
        elif isinstance(val, str):
            out[key] = val[:_MAX_METADATA_STR]
        elif isinstance(val, (list, tuple)) and len(val) <= _MAX_METADATA_LIST:
            items = []
            for item in val:
                if len(items) >= _MAX_METADATA_LIST:
                    break
                if item is None or isinstance(item, bool):
                    items.append(item)
                elif isinstance(item, (int, float)):
                    items.append(item)
                elif isinstance(item, str):
                    items.append(item[:_MAX_METADATA_STR])
            out[key] = items
    return out


# ---------------------------------------------------------------------------
# Server-side persistence (all writes use parameterized SQL)
# ---------------------------------------------------------------------------

def _audit(conn, target_user_id, action, reason=None, details=None):
    """Write a verification_audit row using the existing single audit system."""
    from services.registration_service import _write_audit
    _write_audit(conn, actor=None, target=target_user_id, action=action,
                 reason=reason, details=details)


def _utcnow():
    return datetime.now(timezone.utc)


def _naive(value):
    """Normalize aware/naive timestamps to naive UTC for safe comparison."""
    if value is None:
        return None
    if getattr(value, "tzinfo", None) is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _registration(conn, user_id):
    from services.registration_service import get_registration_account
    return get_registration_account(conn, user_id)


def _set_state(conn, user_id, *, state, provider, provider_reference=None,
               captured_at=None, expires_at=None, failure_reason=None,
               metadata=None):
    from services.registration_service import get_registration_account
    reg = get_registration_account(conn, user_id)
    if not reg:
        return False, "registration record not found"
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE registration_account SET "
            " human_verification_state = %s, human_provider = %s, "
            " human_provider_reference = %s, human_captured_at = %s, "
            " human_expires_at = %s, human_failure_reason = %s, "
            " human_metadata = %s::jsonb "
            "WHERE user_id = %s",
            (state, provider, provider_reference, captured_at, expires_at,
             failure_reason, json.dumps(sanitize_metadata(metadata)), user_id),
        )
    return True, ""


_AUDIT_ACTION = {
    HV_PASSED: "human_verification_passed",
    HV_FAILED: "human_verification_failed",
    HV_EXPIRED: "human_verification_expired",
    HV_ERROR: "human_verification_error",
}

_NOT_CONFIGURED_MSG = "Human verification is not configured."


def expire_stale_human_sessions(conn):
    """Move pending sessions past their expiry to EXPIRED. Returns count."""
    now = _utcnow()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, human_provider FROM registration_account "
            "WHERE human_verification_state = %s AND human_expires_at IS NOT NULL "
            "AND human_expires_at < %s",
            (HV_PENDING, now),
        )
        rows = cur.fetchall()
        for user_id, provider in rows:
            _set_state(conn, user_id, state=HV_EXPIRED,
                       provider=provider or "none",
                       failure_reason="provider session expired")
            _audit(conn, user_id, _AUDIT_ACTION[HV_EXPIRED],
                   details={"provider": provider or "none", "reason": "session expired"})
    return len(rows)


def begin_human_verification(conn, user_id, provider=None):
    """Move a user from NOT_CONFIGURED to REQUIRED.

    Only possible when a real provider is configured.  Never marks anything
    as passed.
    """
    expire_stale_human_sessions(conn)
    prov = get_provider(provider)
    if not prov.is_configured():
        return False, {"error": _NOT_CONFIGURED_MSG}
    reg = _registration(conn, user_id)
    if not reg:
        return False, {"error": "registration record not found"}
    current = normalize_human_state(reg.get("human_verification_state"))
    if current in (HV_REQUIRED, HV_PENDING):
        return True, {"state": current}
    if not human_state_transition_allowed(current, HV_REQUIRED):
        return False, {"error": "Human verification cannot be started right now. Please try again."}
    ok, err = _set_state(conn, user_id, state=HV_REQUIRED, provider=prov.name)
    if not ok:
        return False, {"error": err}
    _audit(conn, user_id, "human_verification_started",
           details={"provider": prov.name})
    return True, {"state": HV_REQUIRED}


def submit_human_verification(conn, user_id, provider=None, ip=""):
    """Create a provider camera session and move the user to PENDING.

    The provider session reference and expiry are recorded server-side; the
    raw capture never transits this layer.
    """
    expire_stale_human_sessions(conn)
    prov = get_provider(provider)
    if not prov.is_configured():
        return False, {"error": _NOT_CONFIGURED_MSG}
    reg = _registration(conn, user_id)
    if not reg:
        return False, {"error": "registration record not found"}
    current = normalize_human_state(reg.get("human_verification_state"))
    if current == HV_PASSED:
        return True, {"state": HV_PASSED, "provider_reference": reg.get("human_provider_reference")}

    # The browser's "start my review" action is also a resume action.  The
    # first-party provider creates its challenge in this function, so an
    # active pending challenge must be returned rather than attempting the
    # invalid generic transition PENDING -> PENDING again.  This keeps double
    # clicks and page refreshes idempotent without weakening the global state
    # machine.
    if current == HV_PENDING and prov.name == "namvibe_human":
        challenge = _challenge_row(conn, user_id, for_update=True)
        now = _utcnow()
        # A turn cannot be submitted outside its server timing window.
        # On resume, replace a timed-out turn instead of returning a dead step.
        turn_expired = False
        if challenge and challenge["status"] == "pending" and not challenge.get("pending_evidence_type"):
            sequence = challenge["challenge_sequence"]
            index = challenge["current_step"]
            if index < len(sequence) and sequence[index] in ("TURN_LEFT","TURN_RIGHT"):
                turn_expired = (_naive(now)-_naive(challenge["step_started_at"])).total_seconds() > 10
        if (challenge and not turn_expired and challenge["status"] == "pending"
                and challenge["expires_at"]
                and _naive(now) <= _naive(challenge["expires_at"])
                and (reg.get("human_provider_reference") or "")
                == challenge["provider_reference"]):
            return True, {
                "state": HV_PENDING,
                "provider_reference": challenge["provider_reference"],
            }

        # A pending account without a live matching challenge cannot be
        # resumed. Close that attempt through the allowed transition, then
        # continue below so the normal EXPIRED -> PENDING retry path creates
        # exactly one fresh challenge.
        _set_state(conn, user_id, state=HV_EXPIRED, provider=prov.name,
                   provider_reference=reg.get("human_provider_reference"),
                   expires_at=reg.get("human_expires_at"),
                   failure_reason="first-party challenge expired or unavailable")
        _audit(conn, user_id, _AUDIT_ACTION[HV_EXPIRED],
               details={"provider": prov.name, "reason": "challenge unavailable"})
        current = HV_EXPIRED
    if not human_state_transition_allowed(current, HV_PENDING):
        return False, {"error": "Human verification cannot be started right now. Please try again."}

    session = prov.create_session(user_id=user_id, purpose="member_registration", ip=ip)
    if not session.ok:
        _set_state(conn, user_id, state=HV_ERROR, provider=prov.name,
                   failure_reason=session.failure_reason or "provider session could not be created")
        _audit(conn, user_id, _AUDIT_ACTION[HV_ERROR],
               details={"provider": prov.name,
                        "reason": session.failure_reason or "session creation failed"})
        return False, {"error": session.failure_reason or "could not start verification session"}

    metadata = {"session_id": session.session_id} if session.session_id else {}
    ok, err = _set_state(conn, user_id, state=HV_PENDING, provider=prov.name,
                         provider_reference=session.provider_reference,
                         expires_at=session.expires_at, metadata=metadata)
    if not ok:
        return False, {"error": err}
    if prov.name == "namvibe_human":
        ok, err = _create_namvibe_challenge(
            conn, user_id, session.provider_reference, session.expires_at)
        if not ok:
            return False, {"error": err}
    _audit(conn, user_id, "human_verification_pending",
           details={"provider": prov.name,
                    "reference_present": bool(session.provider_reference),
                    "expires_at": session.expires_at.isoformat() if session.expires_at else None})
    response = {
        "state": HV_PENDING,
        "provider_reference": session.provider_reference,
    }
    launch_url = (session.launch_url or "").strip()
    if launch_url.startswith("https://"):
        response["launch_url"] = launch_url
    return True, response


# ---------------------------------------------------------------------------
# First-party NamVibe challenge state
# ---------------------------------------------------------------------------

_NAMVIBE_STEPS = ("CENTER", "TURN_LEFT", "RECENTER", "TURN_RIGHT", "OBJECT")
_NAMVIBE_OBJECTS = ("circle", "triangle", "square", "star", "diamond",
                    "heart", "hexagon", "pentagon")
_NAMVIBE_MAX_FRAME_BYTES = 750_000
_NAMVIBE_MIN_CONFIDENCE = 0.70
_NAMVIBE_YAW_THRESHOLD = 0.22
_NAMVIBE_MAX_YAW_DELTA = 1.25
_NAMVIBE_MIN_MOTION_FRAMES = 4


def _create_namvibe_challenge(conn, user_id, provider_reference, expires_at):
    """Create server-owned challenge state; no camera evidence is stored."""
    directions = ["TURN_LEFT", "TURN_RIGHT"]
    random.SystemRandom().shuffle(directions)
    sequence = ["CENTER", directions[0], "RECENTER", directions[1], "OBJECT"]
    target = secrets.choice(_NAMVIBE_OBJECTS)
    nonce = secrets.token_urlsafe(24)
    ttl = expires_at or (_utcnow() + timedelta(seconds=180))
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE namvibe_human_challenge SET status='expired', "
                "failure_reason='superseded by a new attempt' "
                "WHERE user_id=%s AND status='pending'",
                (user_id,),
            )
            cur.execute(
                "INSERT INTO namvibe_human_challenge "
                "(user_id, provider_reference, challenge_nonce, "
                "challenge_sequence, object_target, expires_at) "
                "VALUES (%s,%s,%s,%s::jsonb,%s,%s)",
                (user_id, provider_reference, nonce, json.dumps(sequence), target, ttl),
            )
    except Exception:
        return False, "Could not create the human verification challenge."
    return True, ""


def _challenge_row(conn, user_id, for_update=False):
    suffix = " FOR UPDATE" if for_update else ""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, provider_reference, challenge_nonce, challenge_sequence, "
            "object_target, current_step, step_started_at, status, attempt_count, "
            "max_attempts, expires_at, pending_evidence_type FROM namvibe_human_challenge "
            "WHERE user_id=%s ORDER BY started_at DESC LIMIT 1" + suffix,
            (user_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        cols = ("id", "provider_reference", "challenge_nonce", "challenge_sequence",
                "object_target", "current_step", "step_started_at", "status",
                "attempt_count", "max_attempts", "expires_at", "pending_evidence_type")
        return dict(zip(cols, row))


def namvibe_human_challenge_status(conn, user_id):
    row = _challenge_row(conn, user_id)
    if not row:
        return None
    if _naive(_utcnow()) > _naive(row["expires_at"]) and row["status"] == "pending":
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE namvibe_human_challenge SET status='expired', "
                "failure_reason='challenge expired' WHERE id=%s AND status='pending'",
                (row["id"],),
            )
        row["status"] = "expired"
    sequence = row["challenge_sequence"] or []
    current = sequence[row["current_step"]] if row["current_step"] < len(sequence) else None
    instruction = {
        "CENTER": "Look straight at the camera",
        "TURN_LEFT": "Turn your head left",
        "TURN_RIGHT": "Turn your head right",
        "RECENTER": "Return your face to the center",
        "OBJECT": f"Tap the {row['object_target']}",
    }.get(current, "Verification complete")
    return {
        "status": row["status"],
        "challenge_nonce": row["challenge_nonce"],
        "step": current,
        "step_index": row["current_step"],
        "step_count": len(sequence),
        "instruction": instruction,
        "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
        "attempts_remaining": max(0, row["max_attempts"] - row["attempt_count"]),
        "pending_evidence_type": row.get("pending_evidence_type"),
        "object_target": row["object_target"] if current == "OBJECT" else None,
    }


def submit_namvibe_human_action(conn, user_id, action, evidence=None,
                                 challenge_nonce=None, step_index=None):
    """Advance exactly one server-owned challenge step.

    ``evidence`` is a bounded detector result, never an image. A production
    browser must provide results from the bundled local landmark engine; test
    doubles may provide deterministic equivalent evidence.
    """
    evidence = evidence if isinstance(evidence, dict) else {}
    row = _challenge_row(conn, user_id, for_update=True)
    if not row or row["status"] != "pending":
        return False, {"error": "Human verification challenge is not active."}
    if not challenge_nonce or not hmac.compare_digest(
            str(challenge_nonce), str(row["challenge_nonce"])):
        return False, {"error": "This challenge token is invalid."}
    try:
        supplied_step = int(step_index)
    except (TypeError, ValueError):
        supplied_step = -1
    if supplied_step != row["current_step"]:
        return False, {"error": "This challenge step is no longer current."}
    if _naive(_utcnow()) > _naive(row["expires_at"]):
        with conn.cursor() as cur:
            cur.execute("UPDATE namvibe_human_challenge SET status='expired' WHERE id=%s", (row["id"],))
        return False, {"error": "Human verification challenge expired."}
    server_step_started = _naive(row.get("step_started_at"))
    server_step_elapsed = max(0.0, (_naive(_utcnow()) - server_step_started).total_seconds()) if server_step_started else 0.0
    if row["attempt_count"] >= row["max_attempts"]:
        with conn.cursor() as cur:
            cur.execute("UPDATE namvibe_human_challenge SET status='failed', failure_reason=%s WHERE id=%s",
                        ("attempt budget exhausted", row["id"]))
        return False, {"error": "Too many challenge attempts."}
    sequence = row["challenge_sequence"] or []
    expected = sequence[row["current_step"]] if row["current_step"] < len(sequence) else None
    if action != expected:
        return False, {"error": "That challenge step is not currently expected."}
    if row.get("pending_evidence_type"):
        return False, {"error": "Please wait for the security snapshot to finish uploading."}

    detector = str(evidence.get("detector") or "")
    face_count = evidence.get("face_count")
    landmarks = evidence.get("landmarks_present") is True
    confidence = evidence.get("confidence")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.0
    valid_face = face_count == 1 and landmarks and confidence >= _NAMVIBE_MIN_CONFIDENCE
    valid = False
    if detector != "local_landmarker":
        return False, {"error": "A supported local camera detector is required."}
    if action == "CENTER":
        try:
            frontal_yaw = abs(float(evidence.get("yaw", 0)))
            center_frames = int(evidence.get("consecutive_frames", 0))
        except (TypeError, ValueError):
            frontal_yaw, center_frames = 999.0, 0
        valid = (valid_face and evidence.get("centered") is True
                 and frontal_yaw <= 0.14
                 and center_frames >= 5)
    elif action in ("TURN_LEFT", "TURN_RIGHT"):
        try:
            delta = float(evidence.get("peak_yaw_delta"))
            baseline = float(evidence.get("baseline_yaw"))
            frames = int(evidence.get("valid_frame_count", 0))
            duration_ms = int(evidence.get("duration_ms", 0))
            supporting = int(evidence.get("supporting_signals", 0))
        except (TypeError, ValueError):
            delta, baseline, frames, duration_ms, supporting = 0.0, 0.0, 0, 0, 0
        direction = -1 if action == "TURN_LEFT" else 1
        valid = (valid_face and frames >= _NAMVIBE_MIN_MOTION_FRAMES
                 and 250 <= duration_ms <= 2500
                 and 0.15 <= server_step_elapsed <= 10.0
                 and 2 <= supporting <= 4
                 and abs(baseline) <= 1.0
                 and abs(delta) <= _NAMVIBE_MAX_YAW_DELTA
                 and direction * delta >= _NAMVIBE_YAW_THRESHOLD)
    elif action == "RECENTER":
        try:
            delta = abs(float(evidence.get("delta_yaw")))
            frames = int(evidence.get("consecutive_frames", 0))
        except (TypeError, ValueError):
            delta, frames = 999.0, 0
        valid = valid_face and evidence.get("centered") is True and delta <= 0.14 and frames >= 4
    elif action == "OBJECT":
        valid = str(evidence.get("object") or "") == row["object_target"]

    with conn.cursor() as cur:
        cur.execute("UPDATE namvibe_human_challenge SET attempt_count=attempt_count+1 WHERE id=%s",
                    (row["id"],))
    if not valid:
        _audit(conn, user_id, "human_verification_failed",
               details={"provider": "namvibe_human", "reason": "challenge evidence rejected"})
        return False, {"error": "The camera evidence did not satisfy this step."}

    next_step = row["current_step"] + 1
    if next_step < len(sequence):
        with conn.cursor() as cur:
            evidence_type = "center" if action == "CENTER" else None
            cur.execute(
                "UPDATE namvibe_human_challenge SET current_step=%s, step_started_at=NOW(), "
                "pending_evidence_type=%s WHERE id=%s",
                (next_step, evidence_type, row["id"]),
            )
        return True, namvibe_human_challenge_status(conn, user_id)

    # A challenge may only complete after the single frontal security image
    # has been accepted.  Movement is intentionally never stored as imagery.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM namvibe_human_evidence "
            "WHERE challenge_id=%s AND evidence_type='center' AND status='active' LIMIT 1",
            (row["id"],),
        )
        if cur.fetchone() is None:
            return False, {"error": "The frontal security snapshot is not complete."}

    now = _utcnow()
    with conn.cursor() as cur:
        cur.execute("UPDATE namvibe_human_challenge SET status='passed', passed_at=%s, current_step=%s WHERE id=%s",
                    (now, next_step, row["id"]))
    ok, err = _set_state(conn, user_id, state=HV_PASSED, provider="namvibe_human",
                         provider_reference=row["provider_reference"], captured_at=now,
                         expires_at=row["expires_at"],
                         metadata={"challenge_steps": len(sequence), "face_count": 1})
    if not ok:
        return False, {"error": err}
    _audit(conn, user_id, "human_verification_passed",
           details={"provider": "namvibe_human", "challenge_id": str(row["id"])})
    return True, {"status": "passed", "human_passed": True}


def store_namvibe_human_evidence(conn, user_id, evidence_type, challenge_nonce, raw_bytes,
                                 mime_type):
    """Validate and lock one successful challenge snapshot in private storage."""
    from io import BytesIO
    from PIL import Image, ImageOps

    # The table remains compatible with historical rows, but the active
    # first-party flow can only create one locked frontal snapshot.
    if evidence_type != "center":
        return False, "Invalid security snapshot."
    if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes or len(raw_bytes) > 1_048_576:
        return False, "Security snapshot is too large."
    if mime_type not in ("image/jpeg", "image/webp"):
        return False, "Only JPEG or WebP security snapshots are accepted."
    row = _challenge_row(conn, user_id, for_update=True)
    if not row or row["status"] != "pending":
        return False, "Human verification challenge is not active."
    if not challenge_nonce or not hmac.compare_digest(str(challenge_nonce), str(row["challenge_nonce"])):
        return False, "This challenge token is invalid."
    if row.get("pending_evidence_type") != evidence_type:
        return False, "This security snapshot is not currently expected."
    if _naive(_utcnow()) > _naive(row["expires_at"]):
        return False, "Human verification challenge expired."
    try:
        source = Image.open(BytesIO(bytes(raw_bytes)))
        source.verify()
        image = Image.open(BytesIO(bytes(raw_bytes)))
        if image.format not in ("JPEG", "WEBP"):
            return False, "Unsupported security snapshot format."
        if not (160 <= image.width <= 2400 and 120 <= image.height <= 2400):
            return False, "Security snapshot dimensions are not supported."
        image = ImageOps.exif_transpose(image).convert("RGB")
        output = BytesIO()
        if mime_type == "image/webp":
            image.save(output, format="WEBP", quality=82, method=6)
            stored_mime, suffix = "image/webp", "webp"
        else:
            image.save(output, format="JPEG", quality=84, optimize=True)
            stored_mime, suffix = "image/jpeg", "jpg"
        data = output.getvalue()
    except Exception:
        return False, "Security snapshot could not be decoded."
    if not data or len(data) > 1_048_576:
        return False, "Security snapshot is too large."

    digest = hashlib.sha256(data).hexdigest()
    relative = f"human_verification/{user_id}/{row['id']}/{secrets.token_urlsafe(18)}.{suffix}"
    path = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")) / relative
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO namvibe_human_evidence "
                "(challenge_id,user_id,evidence_type,storage_key,mime_type,byte_size,sha256) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (row["id"], user_id, evidence_type, relative, stored_mime, len(data), digest),
            )
            cur.execute("UPDATE namvibe_human_challenge SET pending_evidence_type=NULL, step_started_at=clock_timestamp() WHERE id=%s", (row["id"],))
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        return False, "Security snapshot could not be saved."
    return True, {"evidence_type": evidence_type, "sha256": digest}


def list_namvibe_human_evidence(conn, user_id=None):
    sql = "SELECT e.*, (SELECT status FROM namvibe_human_challenge WHERE id=e.challenge_id) AS challenge_status FROM namvibe_human_evidence e"
    params = ()
    if user_id is not None:
        sql += " WHERE user_id=%s"
        params = (user_id,)
    sql += " ORDER BY captured_at DESC"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in rows]


def get_namvibe_human_evidence(conn, evidence_id):
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM namvibe_human_evidence WHERE id=%s", (evidence_id,))
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row)) if row else None


def purge_expired_namvibe_human_evidence(conn, retention_days=None):
    """Delete ordinary evidence beyond the configurable retention window.

    A moderation/security hold is represented by a non-active status and is
    therefore not selected. Deployments should call this from their existing
    maintenance job; no request path performs destructive cleanup.
    """
    days = int(retention_days or os.getenv("NAMVIBE_HUMAN_EVIDENCE_RETENTION_DAYS", "30"))
    days = max(1, min(days, 3650))
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, storage_key FROM namvibe_human_evidence "
            "WHERE status='active' AND captured_at < NOW() - (%s * INTERVAL '1 day')",
            (days,),
        )
        rows = cur.fetchall()
        for evidence_id, storage_key in rows:
            path = (root / storage_key).resolve()
            if root in path.parents:
                path.unlink(missing_ok=True)
            cur.execute("UPDATE namvibe_human_evidence SET status='deleted' WHERE id=%s", (evidence_id,))
    return len(rows)


# ---------------------------------------------------------------------------
# Callback replay ledger (Phase 11B)
#
# A signed callback for a (provider, provider_reference) is applied exactly
# once.  ``human_verification_callback`` is the DB-backed one-time consumption
# marker.  An identical replay is an idempotent duplicate; a conflicting
# verdict for an already-consumed reference is rejected without changing
# state.
# ---------------------------------------------------------------------------
_CB_ACTIONS = {HV_PASSED, HV_FAILED, HV_EXPIRED, HV_ERROR}


def consume_provider_callback(conn, user_id, provider, provider_reference,
                              action, session_id=None):
    """Record one callback verdict for a (provider, provider_reference).

    Returns (status, detail):
      * ``"fresh"``    - first time this reference is consumed; the caller
                         may apply the verdict;
      * ``"duplicate"``- an identical verdict for this reference was already
                         consumed; the caller must not change state;
      * ``"conflict"`` - a different verdict was already consumed for this
                         reference; the caller must not change state.

    A missing/blank reference is not tracked (returns ``"fresh"``); no real
    callback reaches ``_apply_result`` without one.
    """
    if action not in _CB_ACTIONS:
        action = HV_ERROR
    if not (provider_reference or "").strip():
        return "fresh", "no reference tracked"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO human_verification_callback "
            "(user_id, provider, provider_reference, action, session_id) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (provider, provider_reference) DO NOTHING "
            "RETURNING id",
            (user_id, provider, provider_reference, action, session_id),
        )
        inserted = cur.fetchone()
    if inserted:
        return "fresh", "inserted"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT action, user_id FROM human_verification_callback "
            "WHERE provider = %s AND provider_reference = %s",
            (provider, provider_reference),
        )
        existing = cur.fetchone()
    if existing and existing[0] == action and existing[1] == user_id:
        return "duplicate", "already processed"
    return "conflict", "conflicting verdict for consumed reference"


def _apply_result(conn, user_id, result, provider_name):
    """Validate and persist a provider verdict.  Idempotent for repeats.

    Defense in depth: a claimed PASSED with no provider reference (or a
    non-ok result) is treated as an error and can never set the state.
    """
    reg = _registration(conn, user_id)
    if not reg:
        return False, {"error": "registration record not found"}
    current = normalize_human_state(reg.get("human_verification_state"))
    target = normalize_human_state(result.state)

    if target == HV_PASSED and not (result.ok and (result.provider_reference or "").strip()):
        target = HV_ERROR
        result = HumanVerificationResult(
            ok=False, state=HV_ERROR, provider=result.provider,
            failure_reason="parent provider result missing reference",
            metadata=result.metadata,
        )

    if current == target:
        return True, {"state": target, "duplicate": True}

    if not human_state_transition_allowed(current, target):
        _audit(conn, user_id, _AUDIT_ACTION[HV_ERROR],
               details={"provider": provider_name,
                        "invalid_transition": f"{current} -> {target}"})
        return False, {"error": f"invalid human-verification transition: {current} -> {target}"}

    consume_status, consume_detail = consume_provider_callback(
        conn, user_id, provider_name, result.provider_reference,
        target, session_id=result.session_id,
    )
    if consume_status == "conflict":
        _audit(conn, user_id, _AUDIT_ACTION[HV_ERROR],
               details={"provider": provider_name,
                        "provider_reference": result.provider_reference,
                        "callback_status": "conflict",
                        "detail": consume_detail})
        return False, {"error": "provider callback already processed"}
    if consume_status == "duplicate":
        return True, {"state": current, "duplicate": True}

    captured_at = result.captured_at or _utcnow()
    ok, err = _set_state(
        conn, user_id, state=target, provider=provider_name,
        provider_reference=result.provider_reference,
        captured_at=captured_at if target in (HV_PASSED, HV_FAILED) else None,
        expires_at=None,
        failure_reason=result.failure_reason,
        metadata={"confidence": result.confidence, "risk_flags": list(result.risk_flags),
                  "session_id": result.session_id, **(result.metadata or {})},
    )
    if not ok:
        return False, {"error": err}

    _audit(conn, user_id, _AUDIT_ACTION[target],
           details={
               "provider": provider_name,
               "provider_reference": result.provider_reference,
               "captured_at": captured_at.isoformat() if captured_at else None,
               "confidence": result.confidence,
               "risk_flags": list(result.risk_flags),
               "failure_reason": result.failure_reason,
           })
    return True, {"state": target}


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


def handle_provider_callback(conn, raw_payload, headers=None, provider_name=None,
                             raw_body=None):
    """Server-side contract for async provider results.

    * Authenticates the callback with the provider's signature verification;
    * resolves the user by the opaque provider reference only;
    * is idempotent (repeated callbacks are harmless);
    * never trusts a client-supplied "passed".

    This is a service contract.  The only HTTP surface layered on top of it is
    the signed provider callback webhook (``api_routes/human_verification_routes``).
    No browser-facing route can mark a registration ``passed``.
    """
    expire_stale_human_sessions(conn)
    prov = get_provider(provider_name)
    if not prov.is_configured():
        return False, {"error": _NOT_CONFIGURED_MSG}
    headers = headers or {}
    result = _verify_provider_callback(prov, raw_payload, headers, raw_body=raw_body)
    if not result.auditable or not result.provider_reference:
        return False, {"error": "invalid provider callback"}

    from services.registration_service import get_registration_account
    with conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, human_provider FROM registration_account "
            "WHERE human_provider_reference = %s AND human_provider = %s",
            (result.provider_reference, result.provider),
        )
        matches = cur.fetchall()
    if not matches:
        return False, {"error": "unknown provider reference"}
    if len(matches) > 1:
        return False, {"error": "ambiguous provider reference"}

    user_id = matches[0][0]
    return _apply_result(conn, user_id, result, result.provider)


def human_verification_status(conn, user_id):
    """Neutral view of a user's human-verification state (metadata only)."""
    reg = _registration(conn, user_id)
    if not reg:
        return None
    state = reg.get("human_verification_state")
    return {
        "state": normalize_human_state(state),
        "required": human_verification_required(state),
        "provider": reg.get("human_provider"),
        "provider_reference": reg.get("human_provider_reference"),
        "captured_at": reg.get("human_captured_at"),
        "expires_at": reg.get("human_expires_at"),
        "failure_reason": reg.get("human_failure_reason"),
        "metadata": reg.get("human_metadata") or {},
    }


# ---------------------------------------------------------------------------
# Convenience TTL used by provider adapters when creating sessions.
# ---------------------------------------------------------------------------
HUMAN_SESSION_TTL = timedelta(
    minutes=int(os.getenv("HUMAN_SESSION_TTL_MINUTES", "10")))

# Import concrete adapters after the neutral contract is defined.  Tests may
# still register their own providers through the public registry.
from services.providers import veriff_human_verification as _veriff_human  # noqa: E402,F401
from services.providers import namvibe_human_verification as _namvibe_human  # noqa: E402,F401
