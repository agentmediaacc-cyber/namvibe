"""Device opt-in and the root-scoped, network-only call worker."""
import secrets

from flask import Blueprint, current_app, jsonify, request, session
from api_routes.profile_routes import _rate_check
from services import call_push

push_bp = Blueprint("call_push", __name__)
COOKIE = "nv_call_device"


@push_bp.get("/call-worker.js")
def worker():
    res = current_app.send_static_file("js/call-worker.js")
    res.headers["Cache-Control"] = "no-cache"
    return res


@push_bp.route("/api/calls/push", methods=["GET", "POST", "DELETE"])
def device():
    uid = session.get("user_id")
    if not uid:
        return jsonify(error="Sign in first"), 401
    token = request.cookies.get(COOKIE)
    if request.method == "DELETE":
        call_push.revoke(token)
        response = jsonify(enabled=False)
        response.delete_cookie(COOKIE)
        return response
    if request.method == "GET":
        return jsonify(key=call_push.keys()["public"], enabled=call_push.enabled(uid, token))
    if not _rate_check("push_register", 10, 60):
        return jsonify(error="Try again later"), 429
    token = token or secrets.token_urlsafe(32)
    try:
        call_push.enroll(uid, token, request.get_json(silent=True))
    except ValueError:
        return jsonify(error="Invalid or unsupported subscription"), 400
    response = jsonify(enabled=True)
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="Lax",
                        max_age=365*86400)
    return response
