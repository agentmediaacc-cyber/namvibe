"""
NamVibe Registration Routes — Phase 12 (registration verification redesign)

Multi-step registration wizard, verification hub (professional live-camera
human verification + WhatsApp one-time verification, email deferred), review/
consent submission, and account status page.

The old registration OTP (SMS + email token) surface is gone. WhatsApp and
email are optional post-signup profile actions. Primary signup collects one
front profile photo for private moderation; the stronger live-camera human
challenge remains available separately.

Security notes:
  * Every mutation flow re-validates server-side (no client-only checks).
  * CSRF is enforced globally by app.before_request.
  * The one-time WhatsApp code is shown exactly once (on the instruction
    page rendered by ``registration_whatsapp_start``); it is never persisted,
    never logged and never returned from any subsequent API response.
  * ``I've sent the message`` never verifies anything — it only flips a local
    UI flag.  Only a signed provider callback can mark WhatsApp ``passed``.
  * Primary signup collects one bounded front profile photo for private admin
    review. The advanced live-camera challenge remains a separate route and
    never uploads continuous video.
  * Email verification stays deferred; no email is sent and it never blocks.
"""
import logging
import json
import urllib.parse
import hashlib
import secrets
import os
from pathlib import Path
from io import BytesIO

from flask import (
    Blueprint, render_template, request, redirect, url_for,
    session, jsonify, flash, abort,
)

logger = logging.getLogger("namvibe.registration")

registration_bp = Blueprint("registration_bp", __name__, url_prefix="/auth")

_app = None


def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app


def _db():
    return _get_app()._db()


def _uid():
    return session.get("user_id")


def _rate(key, limit, window):
    from services.rate_limit_service import rate_check
    return rate_check(key, limit, window)


WIZARD_STEPS = [
    {"key": "identity", "label": "Identity"},
    {"key": "personal", "label": "Personal"},
    {"key": "contact", "label": "Contact"},
    {"key": "verify", "label": "Verify"},
    {"key": "review", "label": "Review"},
    {"key": "status", "label": "Verified"},
]

DRAFT_TOKEN_KEY = "reg_draft_id"
MAX_STEP_KEY = "reg_max_step"
CREATED_KEY = "reg_account_created"


def _render_wizard(step, errors=None, values=None, general_error=None):
    mod = _get_app()
    draft = _load_draft()
    if step >= 2 and not all(draft.get(k) for k in ("username", "first_name", "last_name")):
        step = 1
    elif step == 3 and not all(draft.get(k) for k in ("dob", "gender")):
        step = 2
    values = values or draft
    merged = dict(values)
    # Always surface the latest validated draft values when re-rendering.
    if step >= 2 and DRAFT_TOKEN_KEY in session:
        merged["legal_first_name"] = merged.get("legal_first_name") or draft.get("legal_first_name", "")
        merged["legal_last_name"] = merged.get("legal_last_name") or draft.get("legal_last_name", "")
        merged["username"] = merged.get("username") or draft.get("username", "")

    progress = []
    current_idx = min(step, len(WIZARD_STEPS)) - 1
    for i, item in enumerate(WIZARD_STEPS):
        entry = dict(item)
        entry["state"] = "current" if i == current_idx else ("done" if i < current_idx else "todo")
        progress.append(entry)

    return render_template(
        "register.html",
        step=step,
        draft=merged,
        errors=errors or {},
        general_error=general_error,
        wizard_progress=progress,
        max_step=session.get(MAX_STEP_KEY, 1),
        is_registration=True,
    )


def _reg_account(conn, user_id):
    from services.registration_service import get_registration_account
    return get_registration_account(conn, user_id)


def _photo_signup_needed(conn, user_id):
    """Return whether the member should resume the first-photo stage."""
    with conn.cursor() as cur:
        cur.execute("SELECT review_status FROM profile_media "
                    "WHERE user_id=%s AND media_type='profile_photo' AND NOT business_logo "
                    "ORDER BY created_at DESC LIMIT 1", (user_id,))
        row = cur.fetchone()
    return not row or row[0] in ("retake_required", "rejected")


# ---------------------------------------------------------------------------
# Wizard
# ---------------------------------------------------------------------------

@registration_bp.route("/register", methods=["GET", "POST"], endpoint="register")
def register():
    mod = _get_app()
    client_ip = mod.get_client_ip()

    if request.method == "GET":
        uid = _uid()
        if uid:
            return redirect(url_for("profile_bp.profile_view"))

        if "step" not in request.args or not session.get(DRAFT_TOKEN_KEY):
            return render_template("signup.html", values=_load_draft(), errors={})
        step = request.args.get("step", type=int) or 1
        step = max(1, min(step, 3))
        max_step = session.get(MAX_STEP_KEY, 1)
        if step > max_step:
            step = max_step
        return _render_wizard(step)

    # ---- POST ----
    if _uid():
        return redirect(url_for("profile_bp.profile_view"))
    if not _rate(f"wizard:{client_ip}", 120, 60):
        if request.form.get("flow") == "short":
            return render_template("signup.html", values={}, errors={"_general": "Too many attempts. Try again shortly."}), 429
        return _render_wizard(session.get(MAX_STEP_KEY, 1), general_error="Too many requests. Slow down and try again.")

    body = request.form
    if body.get("flow") == "short":
        from services.registration_service import create_account, REGISTRATION_PER_IP_HOUR
        values = {k: body.get(k, "").strip() for k in ("username", "email", "dob", "account_type", "business_name")}
        values["account_type"] = body.get("account_type","personal")
        if not _rate(f"register:{client_ip}", REGISTRATION_PER_IP_HOUR, 3600):
            return render_template("signup.html", values=values,
                                   errors={"_general": "Too many attempts. Please try again later."}), 429
        with _db() as conn:
            ok, uid, errors = create_account(conn, {**values, "password": body.get("password", "")},
                ip=client_ip, user_agent=request.headers.get("User-Agent", "")[:512], defer_profile=True)
        if not ok:
            return render_template("signup.html", values=values, errors=errors)
        session["user_id"] = uid
        session["username"] = values["username"]
        _discard_draft()
        session.pop(MAX_STEP_KEY, None)
        session.permanent = True
        session[CREATED_KEY] = True
        from services.guest_tour import converted
        converted()
        mod.generate_csrf_token()
        return redirect(url_for("profile_bp.profile_view"))
    step = body.get("step", "1")
    try:
        step = int(step)
    except (TypeError, ValueError):
        step = 1

    if step == 1:
        return _submit_identity(mod, body, client_ip)
    if step == 2:
        if not _load_draft().get("username"):
            return redirect(url_for("registration_bp.register"))
        return _submit_personal(mod, body, client_ip)
    if step == 3:
        return _submit_contact(mod, body, client_ip)
    return redirect(url_for("registration_bp.register"))


def _load_draft():
    """Server-side draft bound to the opaque token in this session (M6).

    Returns an empty dict when there is no token, the token is unknown, or
    the draft has expired — all indistinguishable, so no existence oracle.
    """
    from services.registration_draft_service import load_draft
    token = session.get(DRAFT_TOKEN_KEY)
    if not token:
        return {}
    with _db() as conn:
        return load_draft(conn, token)


def _ensure_draft_token():
    from services.registration_draft_service import new_token
    token = session.get(DRAFT_TOKEN_KEY)
    if token:
        return token
    token = new_token()
    session[DRAFT_TOKEN_KEY] = token
    session.modified = True
    with _db() as conn:
        from services.registration_draft_service import purge_expired
        purge_expired(conn)
    return token


def _discard_draft():
    """Destroy the server-side draft and drop its token (completion)."""
    token = session.get(DRAFT_TOKEN_KEY)
    if token:
        with _db() as conn:
            from services.registration_draft_service import destroy_draft
            destroy_draft(conn, token)
    session.pop(DRAFT_TOKEN_KEY, None)


def _save_draft(partial):
    from services.registration_draft_service import save_draft
    token = _ensure_draft_token()
    draft = dict(_load_draft())
    draft.update({k: v for k, v in partial.items() if v is not None})
    with _db() as conn:
        save_draft(conn, token, draft)
    session.modified = True


def _submit_identity(mod, body, client_ip):
    from services.registration_service import (
        validate_username, validate_legal_name,
    )
    username = body.get("username", "").strip()
    first_name = body.get("first_name", "").strip()
    last_name = body.get("last_name", "").strip()

    errors = {}
    ok, msg = validate_legal_name(first_name, "First name")
    if not ok:
        errors["first_name"] = msg
    ok, msg = validate_legal_name(last_name, "Surname / last name")
    if not ok:
        errors["last_name"] = msg
    with _db() as conn:
        ok, msg = validate_username(username, conn)
    if not ok:
        errors["username"] = msg

    if errors:
        return _render_wizard(1, errors=errors, values={
            "username": username, "first_name": first_name, "last_name": last_name,
        })

    _save_draft({
        "username": username,
        "first_name": first_name,
        "last_name": last_name,
    })
    session[MAX_STEP_KEY] = max(session.get(MAX_STEP_KEY, 1), 2)
    session.modified = True
    return redirect(url_for("registration_bp.register") + "?step=2")


def _submit_personal(mod, body, client_ip):
    from services.registration_service import validate_dob, validate_gender
    dob = (body.get("dob") or "").strip()
    gender = (body.get("gender") or "").strip()
    preferred_genders = [v.strip() for v in body.getlist("preferred_genders") if v.strip()]
    relationship_types = [v.strip() for v in body.getlist("relationship_types") if v.strip()]
    min_age = body.get("min_age", "").strip()
    max_age = body.get("max_age", "").strip()
    country = (body.get("country") or "").strip()[:80]
    region = (body.get("region") or "").strip()[:80]
    city = (body.get("city") or "").strip()[:80]

    errors = {}
    ok, dob_value, msg = validate_dob(dob)
    if not ok:
        errors["dob"] = msg
    ok, gender_value = validate_gender(gender)
    if not ok:
        errors["gender"] = "Please select an applicable gender option."
    try:
        min_age_value = int(min_age) if min_age else 18
        max_age_value = int(max_age) if max_age else 99
        if min_age_value < 18 or max_age_value > 120 or min_age_value > max_age_value:
            raise ValueError
    except ValueError:
        errors["age_preferences"] = "Choose a valid preferred age range from 18 to 120."

    if errors:
        return _render_wizard(2, errors=errors, values={
            "dob": dob, "gender": gender, "preferred_genders": preferred_genders,
            "relationship_types": relationship_types, "min_age": min_age,
            "max_age": max_age, "country": country, "region": region, "city": city,
        })

    _save_draft({"dob": dob, "gender": gender, "preferred_genders": preferred_genders,
                 "relationship_types": relationship_types, "min_age": min_age_value,
                 "max_age": max_age_value, "country": country, "region": region, "city": city})
    session[MAX_STEP_KEY] = max(session.get(MAX_STEP_KEY, 1), 3)
    session.modified = True
    return redirect(url_for("registration_bp.register") + "?step=3")


def _submit_contact(mod, body, client_ip):
    from services.registration_service import (
        validate_email, validate_phone, validate_password,
        validate_dob, validate_gender, create_account, REGISTRATION_PER_IP_HOUR,
    )
    draft = _load_draft()
    if not draft.get("username"):
        return redirect(url_for("registration_bp.register"))
    if not draft.get("dob") or not draft.get("gender"):
        return redirect(url_for("registration_bp.register", step=2))

    email = (body.get("email") or "").strip().lower()
    phone = (body.get("phone") or "").strip()
    password = body.get("password", "")
    confirm = body.get("confirm_password", "")

    errors = {}
    ok, email_value, msg = validate_email(email)
    if not ok:
        errors["email"] = msg
    ok, phone_value, msg = validate_phone(phone)
    if not ok:
        errors["phone"] = msg
    ok, msg = validate_password(password)
    if not ok:
        errors["password"] = msg
    elif password != confirm:
        errors["confirm_password"] = "Passwords do not match."

    if errors:
        # L1: never echo the typed password back into the re-rendered form.
        return _render_wizard(3, errors=errors, values={
            "email": email, "phone": phone,
            "password": "", "confirm_password": "",
        })

    if not _rate(f"register:{client_ip}", REGISTRATION_PER_IP_HOUR, 3600):
        return _render_wizard(3, values={
            "email": email, "phone": phone, "password": "", "confirm_password": "",
        }, general_error="Too many accounts created from this device. Try again later.")

    payload = {
        "username": draft.get("username", ""),
        "legal_first_name": draft.get("first_name", ""),
        "legal_last_name": draft.get("last_name", ""),
        "dob": draft.get("dob", ""),
        "gender": draft.get("gender", ""),
        "phone_e164": phone_value,
        "email": email_value,
        "password": password,
        "preferred_genders": draft.get("preferred_genders", []),
        "relationship_types": draft.get("relationship_types", []),
        "min_age": draft.get("min_age"), "max_age": draft.get("max_age"),
        "country": draft.get("country"), "region": draft.get("region"), "city": draft.get("city"),
    }

    with _db() as conn:
        ok, user_id, create_errors = create_account(
            conn, payload, ip=client_ip,
            user_agent=request.headers.get("User-Agent", "")[:512],
        )

    if not ok:
        if "username" in create_errors:
            return _render_wizard(1, errors=create_errors, values=draft)
        if "_general" in create_errors:
            return _render_wizard(3, values={
                "email": email, "phone": phone, "password": "", "confirm_password": "",
            }, general_error=create_errors["_general"])
        return _render_wizard(3, errors=create_errors, values={
            "email": email, "phone": phone, "password": "", "confirm_password": "",
        })

    session["user_id"] = user_id
    session["username"] = payload["username"]
    session.permanent = True
    session[CREATED_KEY] = True
    from services.guest_tour import converted
    converted()
    _discard_draft()
    session.pop(MAX_STEP_KEY, None)
    session.modified = True
    mod.generate_csrf_token()

    return redirect(url_for("profile_bp.profile_view"))


def _photo_storage_root():
    return Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()


@registration_bp.route("/register/photo", methods=["GET", "POST"], endpoint="registration_photo")
def registration_photo():
    """Capture the first profile photo for private admin moderation.

    The browser previews locally and uploads only after the member explicitly
    accepts the image.  The stored object is private until an admin approves
    the review; it is never a public/static upload.
    """
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        reg = _reg_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        if not reg.get("legal_first_name"):
            return redirect(url_for("profile_bp.setup_details"))
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, review_status, review_reason FROM profile_media "
                "WHERE user_id=%s AND media_type='profile_photo' AND NOT business_logo "
                "ORDER BY created_at DESC LIMIT 1", (uid,))
            previous = cur.fetchone()

    if request.method == "GET":
        return render_template("register_photo.html", previous=previous)

    if not _rate(f"photo:{uid}", 8, 3600):
        return render_template("register_photo.html", previous=previous,
                               error="You have reached the photo retry limit. Please try again later."), 429
    if request.form.get("accept_photo") != "1":
        return render_template("register_photo.html", previous=previous,
                               error="Please choose and accept a profile photo before continuing."), 400
    upload = request.files.get("photo")
    if not upload or not upload.filename:
        return render_template("register_photo.html", previous=previous,
                               error="Choose a clear front-facing photo to continue."), 400
    raw = upload.stream.read(10 * 1024 * 1024 + 1)
    if len(raw) > 10 * 1024 * 1024:
        return render_template("register_photo.html", previous=previous,
                               error="That photo is too large. Choose an image under 10 MB."), 400
    try:
        from PIL import Image, ImageOps
        source = Image.open(BytesIO(raw))
        source.verify()
        image = Image.open(BytesIO(raw))
        if image.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("unsupported format")
        if not (160 <= image.width <= 5000 and 160 <= image.height <= 5000):
            raise ValueError("unsupported dimensions")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="JPEG", quality=88, optimize=True)
        data = output.getvalue()
    except Exception:
        return render_template("register_photo.html", previous=previous,
                               error="That file is not a usable photo. Choose a JPEG, PNG, or WebP image."), 400
    if not data or len(data) > 1 * 1024 * 1024:
        return render_template("register_photo.html", previous=previous,
                               error="Please choose a smaller photo with a clear face."), 400

    root = _photo_storage_root()
    relative = f"profile_photos/{uid}/{secrets.token_urlsafe(18)}.jpg"
    path = (root / relative).resolve()
    if root not in path.parents:
        return render_template("register_photo.html", previous=previous,
                               error="Photo storage is unavailable."), 503
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        with _db() as conn:
            with conn.cursor() as cur:
                # A replacement is permitted only after moderation explicitly
                # requested one. Approved history is never overwritten.
                if previous and previous[1] not in ("retake_required", "rejected"):
                    path.unlink(missing_ok=True)
                    return render_template("register_photo.html", previous=previous,
                                           error="Your current photo is already awaiting review."), 409
                cur.execute("SELECT id FROM users WHERE id=%s FOR UPDATE",(uid,))
                cur.execute("SELECT EXISTS(SELECT 1 FROM profile_media WHERE user_id=%s AND business_logo AND is_primary AND moderation_status='approved')",(uid,))
                keep_logo = cur.fetchone()[0]
                if not keep_logo:
                    cur.execute("UPDATE profile_media SET is_primary=FALSE WHERE user_id=%s AND media_type='profile_photo'", (uid,))
                cur.execute(
                    "INSERT INTO profile_media "
                    "(user_id,file_url,media_type,media_category,storage_provider,storage_bucket,storage_path,"
                    "mime_type,file_size_bytes,file_extension,is_primary,is_visible,moderation_status,"
                    "visibility_level,verification_status,review_status,review_reason,width,height) "
                    "VALUES (%s,'','profile_photo','private','local','namvibe_private',%s,"
                    "'image/jpeg',%s,'jpg',%s,TRUE,'pending','members','unverified','pending',NULL,%s,%s) RETURNING id",
                    (uid, relative, len(data), not keep_logo, image.width, image.height),
                )
                media_id = cur.fetchone()[0]
                if not keep_logo:
                    cur.execute("UPDATE users SET avatar=%s WHERE id=%s", (f"/profile/photo/{media_id}", uid))
            from services.registration_service import submit_for_review
            accepted = {key for key in ("terms", "privacy", "safety", "verification_disclosure")
                        if request.form.get(key) == "1"}
            ok, message, _errors = submit_for_review(
                conn, uid, accepted, ip=_get_app().get_client_ip(),
                user_agent=request.headers.get("User-Agent", "")[:512],
                allow_photo_review=True,
            )
            if not ok:
                conn.rollback()
                path.unlink(missing_ok=True)
                return render_template("register_photo.html", previous=previous, error=message), 400
            conn.commit()
        session[CREATED_KEY] = False
        flash("Your photo has been submitted for review.", "success")
        return redirect(url_for("profile_bp.profile_view"))
    except Exception:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        logger.exception("initial profile photo submission failed")
        return render_template("register_photo.html", previous=previous,
                               error="We could not save that photo. Please try again."), 500


# ---------------------------------------------------------------------------
# Verification hub
# ---------------------------------------------------------------------------

@registration_bp.route("/verify", methods=["GET"], endpoint="registration_verify")
def registration_verify():
    mod = _get_app()
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))

    with _db() as conn:
        from services.registration_service import (
            get_pipeline_status, get_registration_account, mask_email, mask_phone,
        )
        reg = get_registration_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        pipeline = get_pipeline_status(conn, uid)
        row = _query_one(conn, "SELECT email FROM users WHERE id = %s", (uid,))
        email = row[0] if row else ""

    status = pipeline["account_status"]
    if status == "pending_admin_review" or status == "verified":
        return redirect(url_for("registration_bp.registration_status"))
    if status in ("rejected", "suspended", "blocked"):
        return redirect(url_for("registration_bp.registration_status"))

    from services import registration_service as rs
    from services import whatsapp_verification_service as wvs
    providers = rs.verification_provider_status()
    with _db() as conn:
        wa = wvs.whatsapp_verification_summary(conn, uid)

    return render_template(
        "verify.html",
        pipeline=pipeline,
        email_masked=mask_email(email) if email else "",
        email=email,
        phone_masked=mask_phone(reg["phone_e164"]),
        providers=providers,
        wa=wa or {},
        resend_cooldown=rs.RESEND_COOLDOWN_SECONDS,
        wa_ttl=int(__import__("os").getenv("WHATSAPP_CODE_TTL_SECONDS", "600")),
        reg=reg,
    )


def _query_one(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _json_require_login():
    if not _uid():
        return jsonify({"ok": False, "error": "Not authenticated"}), 401
    return None


def _active_pipeline(conn, uid):
    from services.registration_service import get_account_status, ACTIVE_PIPELINE_STATES
    return get_account_status(conn, uid) in ACTIVE_PIPELINE_STATES


# ---------------------------------------------------------------------------
# Human (professional live-camera) verification
# ---------------------------------------------------------------------------

@registration_bp.route("/register/human/start", methods=["POST"], endpoint="registration_human_start")
def registration_human_start():
    """Begins the professional live-camera human verification stage."""
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        if not _active_pipeline(conn, uid):
            conn.rollback()
            return redirect(url_for("registration_bp.registration_status"))
        from services.registration_service import get_pipeline_status
        pipe = get_pipeline_status(conn, uid)
        if pipe["human_passed"]:
            conn.rollback()
            return redirect(url_for("registration_bp.registration_whatsapp_page"))
        from services.human_verification_service import begin_human_verification, get_provider
        if not get_provider().is_configured():
            conn.rollback()
            flash("Live-camera human verification is unavailable on this deployment right now. "
                  "Please check back soon.", "error")
            return redirect(url_for("registration_bp.registration_verify"))
        ok, resp = begin_human_verification(conn, uid)
        if ok:
            conn.commit()
        else:
            conn.rollback()
    if ok:
        return redirect(url_for("registration_bp.registration_verify_human"))
    flash(resp.get("error", "Could not start human verification."), "error")
    return redirect(url_for("registration_bp.registration_verify"))


@registration_bp.route("/verify/human", methods=["GET"], endpoint="registration_verify_human")
def registration_verify_human():
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        from services.registration_service import get_pipeline_status, get_registration_account
        reg = get_registration_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        pipeline = get_pipeline_status(conn, uid)
        from services.human_verification_service import get_provider
        human_configured = bool(get_provider().is_configured())
    if pipeline["human_passed"]:
        return redirect(url_for("registration_bp.registration_whatsapp_page"))
    return render_template(
        "verify_camera.html",
        pipeline=pipeline,
        human_provider={"configured": human_configured},
        configured=human_configured,
    )


@registration_bp.route("/register/human/submit", methods=["POST"], endpoint="registration_human_submit")
def registration_human_submit():
    blocked = _json_require_login()
    if blocked:
        return blocked
    uid = _uid()
    with _db() as conn:
        from services.registration_service import get_registration_account
        reg = get_registration_account(conn, uid)
        if not reg:
            conn.rollback()
            return jsonify({"ok": False, "error": "Registration data not found."}), 404
        from services.human_verification_service import (
            submit_human_verification, get_provider, namvibe_human_challenge_status,
        )
        if not get_provider().is_configured():
            conn.rollback()
            return jsonify({"ok": False, "error": "Live-camera human verification is unavailable right now."}), 503
        ok, resp = submit_human_verification(conn, uid, ip=_get_app().get_client_ip())
        if ok:
            conn.commit()
        else:
            conn.rollback()
    if ok:
        body = {"ok": True, "state": resp.get("state"),
                "next": "/auth/verify/whatsapp",
                "launch_url": resp.get("launch_url")}
        if get_provider().name == "namvibe_human":
            with _db() as status_conn:
                body["challenge"] = namvibe_human_challenge_status(status_conn, uid)
        return jsonify(body)
    return jsonify(resp), 400


@registration_bp.route("/register/human/status", methods=["GET"], endpoint="registration_human_status")
def registration_human_status():
    blocked = _json_require_login()
    if blocked:
        return blocked
    uid = _uid()
    with _db() as conn:
        from services.human_verification_service import human_verification_status, namvibe_human_challenge_status
        status = human_verification_status(conn, uid)
        from services.registration_service import get_pipeline_status
        pipe = get_pipeline_status(conn, uid)
    return jsonify({
        "ok": True,
        "state": status.get("state"),
        "human_passed": pipe["human_passed"],
        "account_status": pipe["account_status"],
        "challenge": namvibe_human_challenge_status(conn, uid),
    })


@registration_bp.route("/register/human/challenge", methods=["POST"],
                       endpoint="registration_human_challenge")
def registration_human_challenge():
    """Consume one server-owned first-party challenge step."""
    blocked = _json_require_login()
    if blocked:
        return blocked
    uid = _uid()
    if not _rate(f"namvibe-human:{uid}", 30, 60):
        return jsonify({"ok": False, "error": "Too many camera challenge attempts."}), 429
    data = request.get_json(silent=True) or {}
    action = str(data.get("action") or "")[:32]
    challenge_nonce = str(data.get("challenge_nonce") or "")[:160]
    step_index = data.get("step_index")
    evidence = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
    if len(json.dumps(evidence, separators=(",", ":"))) > 4096:
        return jsonify({"ok": False, "error": "Camera evidence is too large."}), 413
    from services.human_verification_service import submit_namvibe_human_action, get_provider
    if get_provider().name != "namvibe_human":
        return jsonify({"ok": False, "error": "First-party human verification is not active."}), 503
    with _db() as conn:
        ok, result = submit_namvibe_human_action(
            conn, uid, action, evidence,
            challenge_nonce=challenge_nonce, step_index=step_index)
        if ok:
            conn.commit()
        else:
            conn.commit()
    return jsonify({"ok": ok, **result}), (200 if ok else 400)


@registration_bp.route("/register/human/evidence", methods=["POST"],
                       endpoint="registration_human_evidence")
def registration_human_evidence():
    """Store exactly one server-authorized private security snapshot."""
    blocked = _json_require_login()
    if blocked:
        return blocked
    uid = _uid()
    evidence_type = (request.form.get("evidence_type") or "").strip().lower()
    nonce = (request.form.get("challenge_nonce") or "").strip()
    upload = request.files.get("snapshot")
    if not upload:
        return jsonify({"ok": False, "error": "Security snapshot is required."}), 400
    raw = upload.stream.read(1_048_577)
    if len(raw) > 1_048_576:
        return jsonify({"ok": False, "error": "Security snapshot is too large."}), 413
    with _db() as conn:
        from services.human_verification_service import store_namvibe_human_evidence
        ok, result = store_namvibe_human_evidence(
            conn, uid, evidence_type, nonce, raw, upload.mimetype or "",
        )
        if ok:
            conn.commit()
        else:
            conn.rollback()
    return jsonify({"ok": ok, **(result if isinstance(result, dict) else {"error": result})}), (200 if ok else 400)


# ---------------------------------------------------------------------------
# WhatsApp one-time verification
# ---------------------------------------------------------------------------

def _wa_digest(phone):
    return "".join(ch for ch in (phone or "") if ch.isdigit())


def _wa_link(message, destination):
    digits = _wa_digest(destination)
    return f"https://wa.me/{digits}?text={urllib.parse.quote(message)}"


@registration_bp.route("/register/whatsapp/start", methods=["POST"], endpoint="registration_whatsapp_start")
def registration_whatsapp_start():
    """Issues a one-time WhatsApp code and renders the instruction page.

    The plaintext code appears in the response of THIS route exactly once and
    nowhere else.  A repeat of the same POST issues a NEW code that supersedes
    the previous one.
    """
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        if not _active_pipeline(conn, uid):
            conn.rollback()
            return redirect(url_for("registration_bp.registration_status"))
        from services.registration_service import get_pipeline_status
        pipe = get_pipeline_status(conn, uid)
        if pipe["whatsapp_passed"]:
            conn.rollback()
            return redirect(url_for("registration_bp.registration_review"))
        if pipe["human_required"] and not pipe["human_passed"]:
            conn.rollback()
            flash("Complete human verification before WhatsApp verification.", "error")
            return redirect(url_for("registration_bp.registration_verify_human"))
        from services.whatsapp_verification_service import (
            start_whatsapp_verification, whatsapp_active,
        )
        if not whatsapp_active():
            conn.rollback()
            flash("WhatsApp verification is not active on this deployment yet.", "error")
            return redirect(url_for("registration_bp.registration_verify"))
        ok, resp = start_whatsapp_verification(conn, uid, ip=_get_app().get_client_ip())
        if ok:
            conn.commit()
        else:
            conn.rollback()
    if not ok:
        flash(resp.get("error", "Could not start WhatsApp verification."), "error")
        return redirect(url_for("registration_bp.registration_verify"))

    code = resp["code"]
    message = resp["message"]
    destination = resp["destination"]
    return render_template(
        "verify_whatsapp.html",
        code=code,
        message=message,
        destination_display=resp["destination_display"],
        wa_link=_wa_link(message, destination),
        expires_at=resp["expires_at"],
        resend_after=resp["resend_after"],
        account_status=pipe["account_status"],
    ), 200


@registration_bp.route("/verify/whatsapp", methods=["GET"], endpoint="registration_whatsapp_page")
def registration_whatsapp_page():
    """Instruction/waiting page.  Does NOT re-show the one-time code."""
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        from services.registration_service import get_pipeline_status, get_registration_account
        reg = get_registration_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        pipe = get_pipeline_status(conn, uid)
        if pipe["human_required"] and not pipe["human_passed"]:
            return redirect(url_for("registration_bp.registration_verify_human"))
        if pipe["whatsapp_passed"]:
            return redirect(url_for("registration_bp.registration_review"))
        from services.whatsapp_verification_service import (
            whatsapp_active, destination_number, format_verification_number,
        )
    return render_template(
        "verify_whatsapp_waiting.html",
        pipeline=pipe,
        active=whatsapp_active(),
        destination_display=format_verification_number(destination_number()),
    )


@registration_bp.route("/register/whatsapp/status", methods=["GET"], endpoint="registration_whatsapp_status")
def registration_whatsapp_status():
    blocked = _json_require_login()
    if blocked:
        return blocked
    uid = _uid()
    with _db() as conn:
        from services.registration_service import get_pipeline_status
        pipe = get_pipeline_status(conn, uid)
        from services.whatsapp_verification_service import whatsapp_verification_summary
        wa = whatsapp_verification_summary(conn, uid) or {}
    return jsonify({
        "ok": True,
        "state": wa.get("state"),
        "required": wa.get("required"),
        "passed": pipe["whatsapp_passed"],
        "account_status": pipe["account_status"],
        "verified_at": wa.get("verified_at"),
    })


# ---------------------------------------------------------------------------
# Review + consent submission
# ---------------------------------------------------------------------------

@registration_bp.route("/register/review", methods=["GET", "POST"], endpoint="registration_review")
def registration_review():
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))

    from services.registration_service import (
        get_pipeline_status, get_registration_account, mask_email, mask_phone,
    )
    with _db() as conn:
        reg = get_registration_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        pipeline = get_pipeline_status(conn, uid)
        row = _query_one(conn, "SELECT email FROM users WHERE id = %s", (uid,))
        email = row[0] if row else ""
        age_row = _query_one(conn, "SELECT age FROM users WHERE id = %s", (uid,))
        username_row = _query_one(conn, "SELECT username FROM users WHERE id = %s", (uid,))

    if not pipeline["verification_ready"]:
        flash("Complete the required human verification before reviewing.", "error")
        return redirect(url_for("registration_bp.registration_verify"))
    if pipeline["review_submitted"] or pipeline["is_verified"]:
        return redirect(url_for("registration_bp.registration_status"))
    if pipeline["account_status"] in ("rejected", "suspended", "blocked"):
        return redirect(url_for("registration_bp.registration_status"))

    if request.method == "GET":
        from services.registration_service import (
            TERMS_VERSION, PRIVACY_VERSION, SAFETY_VERSION,
            VERIFICATION_DISCLOSURE_VERSION,
        )
        return render_template(
            "review.html",
            reg=reg,
            email_masked=mask_email(email),
            phone_masked=mask_phone(reg["phone_e164"]),
            age=age_row[0] if age_row else None,
            username=username_row[0] if username_row else "",
            gender=reg.get("gender"),
            TERMS_VERSION=TERMS_VERSION,
            PRIVACY_VERSION=PRIVACY_VERSION,
            SAFETY_VERSION=SAFETY_VERSION,
            VERIFICATION_DISCLOSURE_VERSION=VERIFICATION_DISCLOSURE_VERSION,
        )

    from services.registration_service import submit_for_review
    accepted = set()
    for key in ("terms", "privacy", "safety", "verification_disclosure"):
        if request.form.get(key) == "1":
            accepted.add(key)

    with _db() as conn:
        ok, message, errs = submit_for_review(
            conn, uid, accepted,
            ip=_get_app().get_client_ip(),
            user_agent=request.headers.get("User-Agent", "")[:512],
        )
    if ok:
        flash("Your registration is complete. Welcome to NamVibe.", "success")
        session[CREATED_KEY] = False
        return redirect(url_for("profile_bp.profile_view"))
    flash(message or "Could not submit for review.", "error")
    return redirect(url_for("registration_bp.registration_review"))


@registration_bp.route("/register/status", methods=["GET"], endpoint="registration_status")
def registration_status():
    uid = _uid()
    if not uid:
        return redirect(url_for("login", next=request.url))
    with _db() as conn:
        from services.registration_service import get_pipeline_status, get_registration_account
        reg = get_registration_account(conn, uid)
        if not reg:
            return redirect(url_for("homepage"))
        pipeline = get_pipeline_status(conn, uid)

    return render_template(
        "registration_status.html",
        pipeline=pipeline,
        username=session.get("username", ""),
    )


# ---------------------------------------------------------------------------
# Test-only token retrieval.
#
# NOT registered in production. app.py conditionally adds this route to the
# blueprint only when ``ALLOW_TEST_VERIFICATION_ENDPOINT`` is enabled (an
# explicit test-environment flag: ``ENABLE_TEST_ENDPOINTS`` or testing mode).
# Even then the handler double-checks the flag and requires a loopback client,
# so no token/code can ever be read over a real network.
#
# Phase 12: ``whatsapp`` channel reads the single-use code; legacy ``phone``
# and ``email`` channels remain for backwards-compatible hardening tests.
# ---------------------------------------------------------------------------

def registration_test_token(channel):
    flask_app = getattr(_get_app(), "app", None)
    if flask_app is None or not flask_app.config.get("ALLOW_TEST_VERIFICATION_ENDPOINT"):
        abort(404)
    addr = request.remote_addr or ""
    if addr not in ("127.0.0.1", "::1"):
        abort(404)
    if channel not in ("whatsapp", "phone", "email"):
        return jsonify({"ok": False, "error": "bad channel"}), 400
    uid = _uid()
    if not uid:
        return jsonify({"ok": False, "error": "Not authenticated"}), 401
    from services.registration_service import _test_take_token
    token = _test_take_token(uid, channel)
    if not token:
        return jsonify({"ok": False, "error": "no pending token"}), 404
    return jsonify({"ok": True, "channel": channel, "token": token})
