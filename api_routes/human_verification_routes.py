"""
NamVibe Human Verification Routes — Phase 11B operational surface.

Exactly ONE public route exists: the signed provider callback webhook.

Security notes:
  * It is a machine-to-machine HTTPS endpoint whose only authentication is the
    provider HMAC-SHA256 signature.  It can never set ``passed`` on its own —
    the verdict requires a signed callback carrying a ``provider_reference``
    bound to a tracked registration.
  * The endpoint is deliberately exempt from the session CSRF check in
    ``app.protect_post`` (it has no browser session).  The provider signature
    is the authentication, which is strictly stronger than CSRF for
    server-to-server traffic.  Every other route keeps global CSRF protection.
  * Fail-closed: when no provider is configured the endpoint is inert and
    returns a generic error.  No internal exceptions, secrets or member PII
    are ever echoed.
  * No browser-facing route can mark a registration ``passed``.
"""
import json
import logging

from flask import Blueprint, jsonify, request

from services import human_verification_service as hvs

logger = logging.getLogger("namvibe.human_verification")

human_verification_bp = Blueprint(
    "human_verification_bp", __name__, url_prefix="/api/human-verification")

CALLBACK_URL = "/api/human-verification/callback"
MAX_CALLBACK_BODY_BYTES = 65536

_app = None


def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app


def _db():
    return _get_app()._db()


@human_verification_bp.route("/callback", methods=["POST"])
def provider_callback():
    prov = hvs.get_provider()
    if not prov.is_configured():
        return jsonify({"status": "rejected"}), 503
    if request.mimetype != "application/json":
        return jsonify({"status": "rejected"}), 415
    raw = request.get_data(cache=False)
    if len(raw) > MAX_CALLBACK_BODY_BYTES:
        return jsonify({"status": "rejected"}), 413
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return jsonify({"status": "rejected"}), 400
    if not isinstance(payload, dict):
        return jsonify({"status": "rejected"}), 400
    headers = {
        prov.signature_header: request.headers.get(prov.signature_header) or "",
        "X-AUTH-CLIENT": request.headers.get("X-AUTH-CLIENT") or "",
    }
    with _db() as conn:
        ok, result = hvs.handle_provider_callback(
            conn, payload, headers, provider_name=prov.name, raw_body=raw)
        if ok:
            conn.commit()
            body = {"status": "ok"}
            if result.get("duplicate"):
                body["duplicate"] = True
            return jsonify(body), 200
        conn.rollback()
    # Generic rejection; nothing about the cause, secret or member is leaked.
    return jsonify({"status": "rejected"}), 400
