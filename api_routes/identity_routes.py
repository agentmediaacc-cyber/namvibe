"""Optional profile identity review. Never changes login or network privileges."""
import os
from pathlib import Path
from uuid import uuid4, UUID

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, session
from PIL import Image, ImageOps

from services.authz_service import communication_access
from services.profile_service import is_account_active
from services.staff_authz_service import require_capability
from api_routes.profile_routes import _db

identity_bp = Blueprint("identity", __name__)


def identity_status(conn, uid):
    row = conn.execute("""
        SELECT CASE WHEN expires_at <= now() THEN 'expired'
                    WHEN status='approved' AND (reviewed_by IS NULL OR reviewed_by=user_id
                         OR reviewed_at IS NULL) THEN 'unconfirmed'
                    ELSE status END
        FROM profile_verification WHERE user_id=%s AND verification_type='government_id'
          AND provider='namvibe_admin'""", (uid,)).fetchone()
    return row[0] if row else None


def _path(ref):
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    folder = root / "identity_reviews"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder / (UUID(ref).hex + ".jpg")


def _upload():
    upload = request.files.get("document")
    if not upload:
        abort(400)
    if upload.stream.seek(0, 2) > 8 * 1024 * 1024:
        abort(413)
    upload.stream.seek(0)
    try:
        with Image.open(upload.stream, formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > 24000000 or getattr(image, "is_animated", False):
                abort(400)
            image.thumbnail((2200, 2200))
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.info.clear()
            return clean
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        abort(400)


@identity_bp.before_request
def protect():
    uid = session.get("user_id")
    if not uid:
        return redirect("/auth/login?next=/profile/verification")
    with _db() as conn:
        if not communication_access(conn, uid)[0] or not is_account_active(conn, uid):
            if request.endpoint == "identity.owner" and request.method == "GET":
                return redirect("/auth/register/status")
            abort(403)
        if request.endpoint != "identity.owner":
            _, denied = require_capability(conn, uid, "registrations.review")
            if denied:
                abort(denied)


@identity_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@identity_bp.route("/profile/verification", methods=["GET", "POST"])
def owner():
    uid = session["user_id"]
    if request.method == "GET":
        with _db() as conn:
            status = identity_status(conn, uid)
            row = conn.execute("""SELECT id, rejection_reason FROM profile_verification
                WHERE user_id=%s AND verification_type='government_id' AND provider='namvibe_admin'""",
                (uid,)).fetchone()
        return render_template("profile/identity.html", status=status, record=row)
    if request.form.get("withdraw"):
        with _db() as conn:
            row = conn.execute("""DELETE FROM profile_verification WHERE user_id=%s
                AND verification_type='government_id' AND provider='namvibe_admin'
                AND id::text=%s AND status='pending' RETURNING provider_ref""",
                (uid, request.form["withdraw"])).fetchone()
            if not row:
                abort(409)
        _path(row[0]).unlink(missing_ok=True)
    else:
        clean = _upload()
        ref = uuid4().hex
        path = _path(ref)
        try:
            with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as dest:
                clean.save(dest, "JPEG", quality=90)
            with _db() as conn:
                if not conn.execute("""
                    INSERT INTO profile_verification AS v (user_id,verification_type,provider,provider_ref,status)
                    VALUES (%s,'government_id','namvibe_admin',%s,'pending')
                    ON CONFLICT (user_id,verification_type) DO UPDATE SET
                      id=excluded.id,provider_ref=excluded.provider_ref,status='pending',
                      reviewed_at=NULL,reviewed_by=NULL,rejection_reason=NULL,expires_at=NULL,
                      created_at=now(),updated_at=now()
                    WHERE v.provider='namvibe_admin' AND (v.status IN ('rejected','expired')
                          OR (v.status='approved' AND v.expires_at<=now())) RETURNING id
                """, (uid, ref)).fetchone():
                    abort(409)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return redirect("/profile/verification", 303)


@identity_bp.get("/admin/review/documents")
def queue():
    with _db() as conn:
        rows = conn.execute("""SELECT v.id,u.username,v.created_at FROM profile_verification v
            JOIN users u ON u.id=v.user_id WHERE v.verification_type='government_id'
            AND v.provider='namvibe_admin' AND v.status='pending' AND v.user_id<>%s
            ORDER BY v.created_at LIMIT 30""", (session["user_id"],)).fetchall()
    return render_template("profile/identity.html", reviews=rows)


@identity_bp.route("/admin/review/documents/<uuid:rid>", methods=["GET", "POST"])
def review(rid):
    uid = session["user_id"]
    with _db() as conn:
        row = conn.execute("""SELECT provider_ref FROM profile_verification
            WHERE id=%s AND verification_type='government_id' AND provider='namvibe_admin'
            AND status='pending' AND user_id<>%s FOR UPDATE""", (rid, uid)).fetchone()
        if not row:
            abort(404)
        path = _path(row[0])
        if request.method == "GET":
            if not path.is_file():
                abort(404)
            return send_file(path, mimetype="image/jpeg", download_name="review.jpg",
                             etag=False, conditional=False)
        decision = request.form.get("decision")
        if decision not in ("approved", "rejected") or (decision == "approved" and not path.is_file()):
            abort(400)
        reason = request.form.get("reason", "").strip()[:240] if decision == "rejected" else None
        conn.execute("""UPDATE profile_verification SET status=%s, reviewed_by=%s, reviewed_at=now(),
            updated_at=now(),rejection_reason=%s,provider_ref=NULL WHERE id=%s""",
            (decision, uid, reason, rid))
    path.unlink(missing_ok=True)
    flash("Review saved.", "success")
    return redirect("/admin/review/documents", 303)
