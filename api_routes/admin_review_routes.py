"""
NamVibe Admin Review Routes — Phase 11B.

Minimal, fail-closed admin surface to review funnel registrations waiting for
human verification + admin approval, and to approve them.

Authorization is resolved from durable PostgreSQL staff assignments on every
request. Legacy session role values are not an authorization source.

Approval is ONLY reachable through ``set_account_status(..., 'verified')`` —
the Phase 11 admin gate — so the human-verification contract cannot be
bypassed, and this route introduces no second approval mechanism.  Browser
mutations keep the global CSRF protection.
"""
import logging
import os

from flask import Blueprint, jsonify, render_template, request, session, send_file
from pathlib import Path

from services import registration_service as rs
import services.staff_authz_service as staff_authz

logger = logging.getLogger("namvibe.admin_review")

admin_review_bp = Blueprint("admin_review_bp", __name__, url_prefix="/admin/review")

_app = None
_ADMIN_APPROVAL_REASON = "admin approved after human verification"


def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app


def _db():
    return _get_app()._db()


def _require_admin():
    """(admin_user_id, denied_response).  denied_response is None when admin."""
    user_id = session.get("user_id")
    if not user_id:
        return None, (jsonify({"error": "Not authenticated"}), 401)
    with _db() as conn:
        _context, status = staff_authz.require_capability(conn, user_id, "admin.access")
    if status:
        return None, (jsonify({"error": "Staff capability required"}), status)
    return user_id, None


@admin_review_bp.route("/registrations", methods=["GET"])
def registration_review_queue():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        rows = rs.list_registration_review_queue(conn)
    return jsonify({"registrations": rows})


@admin_review_bp.route("/registrations/<int:user_id>/approve", methods=["POST"])
def approve_registration(user_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if admin_id == user_id:
        return jsonify({"error": "Admins cannot self-approve."}), 400
    with _db() as conn:
        ok, msg = rs.set_account_status(
            conn, user_id, rs.AS_VERIFIED, reason=_ADMIN_APPROVAL_REASON)
        if not ok:
            conn.rollback()
            logger.warning("admin approval refused for user %s: %s", user_id, msg)
            return jsonify({"error": "Approval refused."}), 400
        conn.commit()
    return jsonify({"ok": True})


@admin_review_bp.route("/registrations/<int:user_id>/reject", methods=["POST"])
def reject_registration(user_id):
    """Reject a pending registration through the central state machine."""
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if admin_id == user_id:
        return jsonify({"error": "Admins cannot reject themselves."}), 400
    reason = (request.form.get("reason") or "").strip()[:500]
    if not reason:
        return jsonify({"error": "A rejection reason is required."}), 400
    with _db() as conn:
        if rs.get_account_status(conn, user_id) != rs.AS_PENDING_REVIEW:
            conn.rollback()
            return jsonify({"error": "Only pending registrations can be rejected."}), 400
        ok, msg = rs.set_account_status(
            conn, user_id, rs.AS_REJECTED,
            reason=reason, details={"review_action": "reject"})
        if not ok:
            conn.rollback()
            logger.warning("admin rejection refused for user %s: %s", user_id, msg)
            return jsonify({"error": "Rejection refused."}), 400
        conn.commit()
    return jsonify({"ok": True})


@admin_review_bp.route("/human", methods=["GET"])
def human_review_queue():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services.human_verification_service import list_namvibe_human_evidence
    with _db() as conn:
        items = [item for item in list_namvibe_human_evidence(conn)
                 if item.get("evidence_type") == "center"]
    return jsonify({"evidence": [
        {k: (v.isoformat() if hasattr(v, "isoformat") else str(v) if k in {"id", "challenge_id"} and v is not None else v)
         for k, v in item.items() if k != "storage_key"}
        for item in items
    ]})


@admin_review_bp.route("/human/page", methods=["GET"])
def human_review_page():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services.human_verification_service import list_namvibe_human_evidence
    with _db() as conn:
        items = [item for item in list_namvibe_human_evidence(conn)
                 if item.get("evidence_type") == "center"]
    return render_template("admin/human_review.html", evidence=items)


@admin_review_bp.route("/human/evidence/<uuid:evidence_id>", methods=["GET"])
def human_evidence(evidence_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services.human_verification_service import get_namvibe_human_evidence
    with _db() as conn:
        item = get_namvibe_human_evidence(conn, evidence_id)
    if not item or item.get("evidence_type") != "center":
        return jsonify({"error": "Evidence not found."}), 404
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    path = (root / item["storage_key"]).resolve()
    if root not in path.parents or not path.is_file():
        return jsonify({"error": "Evidence unavailable."}), 404
    response = send_file(path, mimetype=item["mime_type"], as_attachment=False,
                         download_name=f"human-{item['evidence_type']}.{item['mime_type'].split('/')[-1]}")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@admin_review_bp.route("/human/evidence/<uuid:evidence_id>/<action>", methods=["POST"])
def human_evidence_action(evidence_id, action):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if action not in {"accept", "flag", "reject"}:
        return jsonify({"error": "Unsupported evidence action."}), 400
    reason = (request.form.get("reason") or "").strip()[:300]
    from services.human_verification_service import get_namvibe_human_evidence
    with _db() as conn:
        item = get_namvibe_human_evidence(conn, evidence_id)
        if not item or item.get("evidence_type") != "center":
            conn.rollback()
            return jsonify({"error": "Evidence not found."}), 404
        status = "active" if action == "accept" else "expired"
        with conn.cursor() as cur:
            cur.execute("UPDATE namvibe_human_evidence SET status=%s WHERE id=%s", (status, evidence_id))
        rs._write_audit(conn, actor=admin_id, target=item["user_id"],
                        action="admin_approve" if action == "accept" else "admin_reject",
                        reason=reason or action,
                        details={"evidence_id": str(evidence_id), "evidence_action": action})
        conn.commit()
    return jsonify({"ok": True, "status": status})


@admin_review_bp.route("/whatsapp", methods=["GET"])
def manual_whatsapp_queue():
    """List first-party WhatsApp requests without revealing codes."""
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services import whatsapp_verification_service as wvs
    with _db() as conn:
        items = wvs.manual_pending_requests(conn)
    return jsonify({"requests": items})


@admin_review_bp.route("/whatsapp/page", methods=["GET"])
def manual_whatsapp_page():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services import whatsapp_verification_service as wvs
    with _db() as conn:
        items = wvs.manual_pending_requests(conn)
    return render_template("admin/manual_whatsapp.html", requests=items)


def _photo_review_row(conn, media_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pm.id, pm.user_id, pm.storage_path, pm.storage_bucket, pm.mime_type, "
            "pm.file_size_bytes, pm.review_status, pm.review_reason, pm.created_at, "
            "u.username, u.account_status, pc.city, pc.region, pm.business_logo "
            "FROM profile_media pm JOIN users u ON u.id=pm.user_id "
            "LEFT JOIN profile_core pc ON pc.user_id=pm.user_id "
            "WHERE pm.id=%s AND pm.media_type='profile_photo'", (media_id,))
        row = cur.fetchone()
        if not row:
            return None
        cols = ["id", "user_id", "storage_path", "storage_bucket", "mime_type",
                "file_size_bytes", "review_status", "review_reason", "created_at",
                "username", "account_status", "city", "region", "business_logo"]
        return dict(zip(cols, row))


@admin_review_bp.route("/photos", methods=["GET"])
def photo_review_queue():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pm.id, pm.user_id, u.username, pm.review_status, pm.review_reason, "
                "pm.created_at, pc.city, pc.region, pm.business_logo, u.business_name "
                "FROM profile_media pm JOIN users u ON u.id=pm.user_id "
                "LEFT JOIN profile_core pc ON pc.user_id=pm.user_id "
                "WHERE pm.media_type='profile_photo' AND pm.review_status IN "
                "('pending','retake_required','flagged') ORDER BY pm.created_at ASC")
            rows = cur.fetchall()
    return jsonify({"photos": [
        {"id": str(r[0]), "user_id": r[1], "username": r[2], "review_status": r[3],
         "review_reason": r[4], "created_at": r[5].isoformat() if r[5] else None,
         "city": r[6], "region": r[7], "business_logo": r[8], "business_name": r[9]} for r in rows
    ]})


@admin_review_bp.route("/photos/page", methods=["GET"])
def photo_review_page():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pm.id, pm.user_id, u.username, pm.review_status, pm.review_reason, "
                "pm.created_at, pc.city, pc.region, pm.business_logo, u.business_name FROM profile_media pm "
                "JOIN users u ON u.id=pm.user_id LEFT JOIN profile_core pc ON pc.user_id=pm.user_id "
                "WHERE pm.media_type='profile_photo' AND pm.review_status IN "
                "('pending','retake_required','flagged') ORDER BY pm.created_at ASC")
            photos = [{"id": r[0], "user_id": r[1], "username": r[2], "review_status": r[3],
                       "review_reason": r[4], "created_at": r[5], "city": r[6], "region": r[7], "business_logo": r[8], "business_name": r[9]}
                      for r in cur.fetchall()]
    return render_template("admin/photo_review.html", photos=photos)


@admin_review_bp.route("/photos/<uuid:media_id>/image", methods=["GET"])
def photo_review_image(media_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        item = _photo_review_row(conn, media_id)
    if not item:
        return jsonify({"error": "Photo not found."}), 404
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    path = (root / item["storage_path"]).resolve()
    if root not in path.parents or not path.is_file():
        return jsonify({"error": "Photo unavailable."}), 404
    response = send_file(path, mimetype=item["mime_type"], as_attachment=False,
                         download_name="profile-review.jpg")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@admin_review_bp.route("/photos/<uuid:media_id>/<action>", methods=["POST"])
def photo_review_action(media_id, action):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if action not in {"approve", "retake", "flag", "reject"}:
        return jsonify({"error": "Unsupported photo action."}), 400
    reason = (request.form.get("reason") or "").strip()[:240]
    with _db() as conn:
        item = _photo_review_row(conn, media_id)
        if not item:
            return jsonify({"error": "Photo not found."}), 404
        if action == "approve":
            if item["business_logo"]:
                from services.account_types import activate_logo
                if not activate_logo(conn,item["user_id"],media_id):
                    return jsonify(error="This logo is no longer pending for this business."),409
            review_status, moderation = "approved", "approved"
        elif action == "retake":
            review_status, moderation = "retake_required", "rejected"
        elif action == "flag":
            review_status, moderation = "flagged", "flagged"
        else:
            review_status, moderation = "rejected", "rejected"
        with conn.cursor() as cur:
            # Moderation must preserve the audience selected by the member.
            cur.execute("UPDATE profile_media SET review_status=%s, review_reason=%s, "
                        "moderation_status=%s, updated_at=NOW() WHERE id=%s",
                        (review_status, reason or None, moderation, media_id))
        if action == "retake":
            from services.notification_service import create_notification
            create_notification(conn, item["user_id"], "system",
                                "Please update your profile photo",
                                "Please submit an updated business logo." if item["business_logo"] else "Your first profile photo needs an update. Please submit a clear, recent photo.",
                                reference_type="profile_photo", reference_id=media_id,
                                reference_kind="uuid",
                                link_url="/profile/account-type" if item["business_logo"] else "/auth/register/photo")
        rs._write_audit(conn, actor=admin_id, target=item["user_id"],
                        action="admin_approve" if action == "approve" else "admin_reject",
                        reason=reason or action,
                        details={"photo_review_action": action, "media_id": str(media_id)})
        conn.commit()
    return jsonify({"ok": True, "review_status": review_status})


@admin_review_bp.route("/whatsapp/<int:user_id>/verify", methods=["POST"])
def verify_manual_whatsapp(user_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if admin_id == user_id:
        return jsonify({"error": "Admins cannot verify themselves."}), 400
    sender = (request.form.get("sender_phone") or "").strip()
    code = (request.form.get("code") or "").strip()
    from services import whatsapp_verification_service as wvs
    with _db() as conn:
        ok, message = wvs.manual_admin_verify(conn, admin_id, user_id, sender, code)
        if ok:
            conn.commit()
        else:
            conn.commit()
    if not ok:
        return jsonify({"error": message}), 400
    return jsonify({"ok": True})


@admin_review_bp.route("/whatsapp/<int:user_id>/reject", methods=["POST"])
def reject_manual_whatsapp(user_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    if admin_id == user_id:
        return jsonify({"error": "Admins cannot reject themselves."}), 400
    reason = (request.form.get("reason") or "").strip()[:200]
    from services import whatsapp_verification_service as wvs
    with _db() as conn:
        ok, message = wvs.manual_admin_reject(conn, admin_id, user_id, reason)
        if ok:
            conn.commit()
        else:
            conn.commit()
    if not ok:
        return jsonify({"error": message}), 400
    return jsonify({"ok": True})


@admin_review_bp.route("/support", methods=["GET"])
def support_review_queue():
    admin_id, denied = _require_admin()
    if denied:
        return denied
    from services.support_service import list_open_requests
    with _db() as conn:
        items = list_open_requests(conn)
    return jsonify({"support_requests": items})


@admin_review_bp.route("/support/<int:request_id>/resolve", methods=["POST"])
def resolve_support_request(request_id):
    admin_id, denied = _require_admin()
    if denied:
        return denied
    status = request.form.get("status", "resolved")
    from services.support_service import SUPPORT_STATUSES, set_status
    if status not in SUPPORT_STATUSES:
        return jsonify({"error": "Invalid status."}), 400
    with _db() as conn:
        ok = set_status(conn, request_id, status, admin_id)
        if not ok:
            conn.rollback()
            return jsonify({"error": "Support request not found."}), 404
        conn.commit()
    return jsonify({"ok": True})


def _require_reel_reviewer():
    user_id = session.get("user_id")
    if not user_id:
        return None, (jsonify({"error": "Not authenticated"}), 401)
    with _db() as conn:
        _context, status = staff_authz.require_capability(conn, user_id, "reels.moderate")
    if status:
        return None, (jsonify({"error": "Reel moderation access required"}), status)
    return user_id, None


@admin_review_bp.route("/reels", methods=["GET"])
def reel_review_queue():
    reviewer_id, denied = _require_reel_reviewer()
    if denied:
        return denied
    with _db() as conn:
        rows = conn.execute(
            """
            SELECT r.id, r.user_id, r.caption, r.created_at,
                   u.username, u.avatar
            FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE r.visibility = 'private' AND r.moderation_status = 'pending'
              AND r.is_draft = TRUE AND r.is_archived = FALSE
              AND r.deleted_at IS NULL
              AND EXISTS (
                  SELECT 1 FROM legacy_reels_conversion_audit a
                  WHERE a.legacy_reel_id = r.id AND a.status = 'converted'
              )
            ORDER BY r.created_at ASC
            """
        ).fetchall()
    return jsonify({"reels": [
        {"id": row[0], "user_id": row[1], "caption": row[2],
         "created_at": row[3].isoformat() if row[3] else None,
         "username": row[4], "avatar": row[5]}
        for row in rows
    ]})


@admin_review_bp.route("/reels/<int:reel_id>", methods=["GET"])
def reel_review_detail(reel_id):
    reviewer_id, denied = _require_reel_reviewer()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute(
            """
            SELECT r.id, r.user_id, r.caption, r.visibility,
                   r.moderation_status, r.is_draft, r.created_at,
                   u.username, u.avatar,
                   rm.media_type, rm.storage_path, rm.mime_type,
                   rm.width, rm.height, rm.duration_ms
            FROM reels r JOIN users u ON u.id = r.user_id
            LEFT JOIN reel_media rm ON rm.reel_id = r.id
            WHERE r.id = %s AND EXISTS (
                SELECT 1 FROM legacy_reels_conversion_audit a
                WHERE a.legacy_reel_id = r.id AND a.status = 'converted'
            )
            """, (reel_id,)
        ).fetchone()
    if not row:
        return jsonify({"error": "not_found"}), 404
    return jsonify({
        "id": row[0], "user_id": row[1], "caption": row[2],
        "visibility": row[3], "moderation_status": row[4],
        "is_draft": row[5], "created_at": row[6].isoformat() if row[6] else None,
        "username": row[7], "avatar": row[8],
        "media": {"media_type": row[9], "storage_path": row[10],
                   "mime_type": row[11], "width": row[12],
                   "height": row[13], "duration_ms": row[14]},
    })


def _review_reel(reel_id, action):
    reviewer_id, denied = _require_reel_reviewer()
    if denied:
        return denied
    reason = (request.form.get("reason") or "").strip()[:500]
    if not reason and request.is_json:
        reason = ((request.get_json(silent=True) or {}).get("reason") or "").strip()[:500]
    with _db() as conn:
        row = conn.execute(
            "SELECT user_id, visibility, moderation_status, is_draft, "
            "is_archived, deleted_at, EXISTS (SELECT 1 "
            "FROM legacy_reels_conversion_audit a "
            "WHERE a.legacy_reel_id = reels.id AND a.status = 'converted') "
            "FROM reels WHERE id = %s FOR UPDATE",
            (reel_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "not_found"}), 404
        if not (
            row[1] == "private"
            and row[2] == "pending"
            and row[3] is True
            and row[4] is False
            and row[5] is None
            and row[6] is True
        ):
            return jsonify({"error": "already_reviewed"}), 409
        if str(row[0]) == str(reviewer_id):
            return jsonify({"error": "self_review_forbidden"}), 403
        status = "approved" if action == "approve" else "rejected"
        updated = conn.execute(
            "UPDATE reels SET moderation_status = %s, moderation_reason = %s, updated_at = NOW() "
            "WHERE id = %s AND visibility = 'private' "
            "AND moderation_status = 'pending' AND is_draft = TRUE "
            "AND is_archived = FALSE AND deleted_at IS NULL",
            (status, reason or None, reel_id),
        ).rowcount
        if updated != 1:
            return jsonify({"error": "already_reviewed"}), 409
        conn.execute(
            "INSERT INTO reel_moderation_audit (reel_id, reviewer_id, action, reason) "
            "VALUES (%s, %s, %s, %s)", (reel_id, reviewer_id, action, reason or None)
        )
    return jsonify({"ok": True, "moderation_status": status,
                    "visibility": "private", "is_draft": True})


@admin_review_bp.route("/reels/<int:reel_id>/approve", methods=["POST"])
def approve_reel(reel_id):
    return _review_reel(reel_id, "approve")


@admin_review_bp.route("/reels/<int:reel_id>/reject", methods=["POST"])
def reject_reel(reel_id):
    return _review_reel(reel_id, "reject")

@admin_review_bp.get("/group-reports")
def group_report_queue():
    uid,denied=_require_admin()
    if denied: return denied
    with _db() as conn,conn.cursor() as cur:
        cur.execute("SELECT r.id,r.group_id,g.name,r.reason,r.details,r.created_at,r.message_id FROM chat_group_reports r JOIN chat_groups g ON g.id=r.group_id WHERE r.status='pending' ORDER BY r.id LIMIT 100")
        rows=cur.fetchall()
    response=jsonify(reports=[dict(id=r[0],group_id=r[1],group_name=r[2],reason=r[3],details=r[4],created_at=r[5].isoformat(),message_id=r[6]) for r in rows])
    response.headers["Cache-Control"]="private, no-store"
    return response

@admin_review_bp.post("/group-reports/<int:rid>/resolve")
def resolve_group_report(rid):
    uid,denied=_require_admin()
    if denied: return denied
    status=request.form.get("status")
    if status not in ("reviewed","dismissed"): return jsonify(error="Invalid status"),400
    with _db() as conn,conn.cursor() as cur:
        cur.execute("UPDATE chat_group_reports SET status=%s,reviewed_by=%s,reviewed_at=now() WHERE id=%s AND status='pending'",(status,uid,rid))
        if not cur.rowcount: return jsonify(error="Pending report not found"),404
    if request.form.get("dashboard")=="1":
        from flask import redirect,url_for
        return redirect(url_for("admin_review_bp.group_moderation_dashboard"))
    return jsonify(ok=True)

@admin_review_bp.get("/group-moderation")
def group_moderation_dashboard():
    uid,denied=_require_admin()
    if denied: return denied
    with _db() as conn,conn.cursor() as cur:
        cur.execute("SELECT r.id,g.name,r.reason,r.details,r.created_at,r.message_id FROM chat_group_reports r JOIN chat_groups g ON g.id=r.group_id WHERE r.status='pending' ORDER BY r.id LIMIT 100")
        rows=cur.fetchall()
    from flask import make_response
    response=make_response(render_template("admin/group_moderation.html",reports=rows))
    response.headers["Cache-Control"]="private, no-store"
    return response
