"""
NamVibe WhatsApp Verification Routes — Phase 12 operational surface.

Exactly ONE public route exists: the signed provider callback webhook.

Security notes:
  * It is a machine-to-machine HTTPS endpoint whose only authentication is the
    provider HMAC-SHA256 signature.  It can never set ``passed`` on its own —
    verification requires a signed event carrying a valid one-time code bound
    to the registration phone, sent to the configured NamVibe number.
  * The endpoint is deliberately exempt from the session CSRF check in
    ``app.protect_post`` (it has no browser session).  The provider signature
    is the authentication, which is strictly stronger than CSRF for
    server-to-server traffic.  Every other route keeps global CSRF protection.
  * Fail-closed: when no provider is configured the endpoint is inert and
    returns a generic error.  No internal exceptions, secrets or member PII
    are ever echoed.
  * No browser-facing route can mark WhatsApp verification ``passed``.
"""
import json
import logging

from flask import Blueprint, jsonify, request

from services import whatsapp_verification_service as wvs

logger = logging.getLogger("namvibe.whatsapp_verification")

whatsapp_verification_bp = Blueprint(
    "whatsapp_verification_bp", __name__, url_prefix="/api/whatsapp-verification")

CALLBACK_URL = "/api/whatsapp-verification/callback"

_app = None


def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app


def _db():
    return _get_app()._db()


@whatsapp_verification_bp.route("/callback", methods=["GET", "POST"])
def provider_callback():
    prov = wvs.get_provider()
    if not prov.is_configured():
        return jsonify({"status": "rejected"}), 503
    if request.method == "GET":
        verifier = getattr(prov, "verify_webhook_challenge", None)
        if not verifier:
            return jsonify({"status": "rejected"}), 405
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        if not challenge or not verifier(mode, token):
            return jsonify({"status": "rejected"}), 403
        return challenge, 200, {"Content-Type": "text/plain; charset=utf-8"}
    if request.mimetype != "application/json":
        return jsonify({"status": "rejected"}), 415
    raw = request.get_data(cache=False)
    if len(raw) > wvs.MAX_CALLBACK_BODY_BYTES:
        return jsonify({"status": "rejected"}), 413
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return jsonify({"status": "rejected"}), 400
    if not isinstance(payload, dict):
        return jsonify({"status": "rejected"}), 400

    from services.rate_limit_service import rate_check
    if not rate_check(f"wa:callback:{prov.name}", 120, 60):
        return jsonify({"status": "rejected"}), 429

    headers = {prov.signature_header: request.headers.get(prov.signature_header) or ""}
    with _db() as conn:
        try:
            ok, result = wvs.handle_whatsapp_callback(
                conn, payload, headers, provider_name=prov.name, raw_body=raw)
            # Persist expiry sweeps and failure audits written while processing
            # a rejected callback.  No consume ever happens on a rejected path,
            # so there is nothing half-done to protect.  Only unexpected
            # exceptions force a rollback.
            conn.commit()
            if ok:
                body = {"status": "ok"}
                if result.get("duplicate"):
                    body["duplicate"] = True
                if result.get("ignored"):
                    body["ignored"] = True
                return jsonify(body), 200
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("whatsapp callback failed: %s", type(exc).__name__)
            conn.rollback()
    # Generic rejection; nothing about the cause, secret or member is leaked.
    return jsonify({"status": "rejected"}), 400
