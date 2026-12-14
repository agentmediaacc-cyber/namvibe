"""Admin campaign management and privacy-conscious ad tracking."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from services import advertising_service as ads
import services.staff_authz_service as staff_authz


advertising_bp = Blueprint("ads_bp", __name__)
_app = None


def _get_app():
    global _app
    if _app is None:
        import app as module
        _app = module
    return _app


def _db():
    return _get_app()._db()


def _invalidate_homepage_metadata():
    """Make campaign changes visible without waiting for the homepage TTL."""
    _get_app()._cache_invalidate("home:")


def _require_admin():
    if not session.get("user_id"):
        return redirect(url_for("login", next=request.path)), False
    with _db() as conn:
        _context, status = staff_authz.require_capability(conn, session["user_id"], "ads.manage")
    if status:
        abort(status)
    return None, True


def _media_url_from_upload(admin_id):
    upload = request.files.get("media_file")
    if not upload or not upload.filename:
        return None
    content_type = (upload.mimetype or "").lower()
    content = upload.read()
    ok, error = _media_validate(upload.filename, content_type, len(content))
    if not ok:
        raise ValueError(error)
    from services.media_service import generate_storage_path, get_media_category_from_mime, upload_to_storage
    category = get_media_category_from_mime(content_type)
    path = generate_storage_path(admin_id, category, f"ad-{secrets.token_hex(8)}-{upload.filename}")
    ok, result = upload_to_storage(_get_app().SUPABASE_BUCKET, path, content, content_type)
    if not ok:
        raise ValueError(result)
    return result


def _media_validate(filename, content_type, size):
    from services.media_service import validate_media_file
    return validate_media_file(filename, content_type, size)


def _campaign_form(campaign=None):
    return render_template(
        "ads/form.html",
        campaign=campaign or {},
        placements=ads.PLACEMENTS,
        statuses=ads.STATUSES,
        media_types=ads.MEDIA_TYPES,
    )


@advertising_bp.route("/admin/ads")
def dashboard():
    denied, _ = _require_admin()
    if denied:
        return denied
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    page_size = 50
    with _db() as conn:
        campaigns = ads.list_campaigns(conn, limit=page_size, offset=(page - 1) * page_size)
        totals = conn.execute("""SELECT
            (SELECT COUNT(*) FROM ad_campaigns),
            (SELECT COUNT(*) FROM ad_campaigns WHERE status IN ('active','scheduled') AND starts_at <= NOW() AND (ends_at IS NULL OR ends_at > NOW())),
            (SELECT COUNT(*) FROM ad_impressions),
            (SELECT COUNT(*) FROM ad_clicks)""").fetchone()
    return render_template(
        "ads/dashboard.html",
        campaigns=campaigns, totals=totals,
        page=page,
        has_next=len(campaigns) == page_size,
    )


@advertising_bp.route("/admin/ads/new", methods=["GET", "POST"])
def create():
    denied, _ = _require_admin()
    if denied:
        return denied
    if request.method == "GET":
        return _campaign_form()
    try:
        values = ads.validate_campaign_fields(request.form, allow_upload=bool(request.files.get("media_file") and request.files["media_file"].filename))
        uploaded_url = _media_url_from_upload(session["user_id"])
        if uploaded_url:
            values["media_url"] = uploaded_url
        with _db() as conn:
            conn.execute(
                """
                INSERT INTO ad_campaigns
                (internal_name, advertiser_name, title, body, media_type, media_url,
                 destination_url, placement, status, priority, starts_at, ends_at, created_by)
                VALUES (%(internal_name)s, %(advertiser_name)s, %(title)s, %(body)s,
                        %(media_type)s, %(media_url)s, %(destination_url)s, %(placement)s,
                        %(status)s, %(priority)s, %(starts_at)s, %(ends_at)s, %(created_by)s)
                """,
                {**values, "created_by": session["user_id"]},
            )
            conn.commit()
        _invalidate_homepage_metadata()
        flash("Advertising campaign created.", "success")
        return redirect(url_for("ads_bp.dashboard"))
    except (ValueError, TypeError) as exc:
        flash(str(exc), "error")
        return _campaign_form(request.form)


@advertising_bp.route("/admin/ads/<int:campaign_id>/edit", methods=["GET", "POST"])
def edit(campaign_id):
    denied, _ = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute("SELECT * FROM ad_campaigns WHERE id = %s", (campaign_id,)).fetchone()
        if not row:
            abort(404)
        columns = ["id", "internal_name", "advertiser_name", "title", "body", "media_type",
                   "media_url", "destination_url", "placement", "status", "priority", "starts_at",
                   "ends_at", "created_by", "created_at", "updated_at"]
        campaign = dict(zip(columns, row))
        if request.method == "GET":
            return _campaign_form(campaign)
        try:
            values = ads.validate_campaign_fields(request.form, allow_upload=bool(request.files.get("media_file") and request.files["media_file"].filename))
            if not ads.transition_allowed(campaign["status"], values["status"]):
                raise ValueError("That campaign state transition is not allowed.")
            uploaded_url = _media_url_from_upload(session["user_id"])
            if uploaded_url:
                values["media_url"] = uploaded_url
            conn.execute(
                """
                UPDATE ad_campaigns SET internal_name=%(internal_name)s,
                  advertiser_name=%(advertiser_name)s, title=%(title)s, body=%(body)s,
                  media_type=%(media_type)s, media_url=%(media_url)s,
                  destination_url=%(destination_url)s, placement=%(placement)s,
                  status=%(status)s, priority=%(priority)s, starts_at=%(starts_at)s,
                  ends_at=%(ends_at)s, updated_at=NOW() WHERE id=%(id)s
                """,
                {**values, "id": campaign_id},
            )
            conn.commit()
            _invalidate_homepage_metadata()
            flash("Advertising campaign updated.", "success")
            return redirect(url_for("ads_bp.dashboard"))
        except (ValueError, TypeError) as exc:
            conn.rollback()
            flash(str(exc), "error")
            return _campaign_form({**campaign, **request.form})


@advertising_bp.route("/admin/ads/<int:campaign_id>/preview")
def preview(campaign_id):
    denied, _ = _require_admin()
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute(
            "SELECT id, advertiser_name, title, body, media_type, media_url, destination_url, placement "
            "FROM ad_campaigns WHERE id = %s", (campaign_id,)
        ).fetchone()
    if not row:
        abort(404)
    fields = ["id", "advertiser_name", "title", "body", "media_type", "media_url", "destination_url", "placement"]
    try:
        # Preview must never expose an unsafe legacy destination, even though
        # new campaign writes validate it before storage.
        validated_destination = ads.validate_destination(row[6])
    except (TypeError, ValueError):
        abort(400, description="Campaign destination is invalid.")
    row = (*row[:6], validated_destination, row[7])
    return render_template(
        "ads/preview.html",
        campaign=dict(zip(fields, row)),
        preview_mode=True,
    )


@advertising_bp.route("/admin/ads/<int:campaign_id>/state", methods=["POST"])
def set_state(campaign_id):
    denied, _ = _require_admin()
    if denied:
        return denied
    status = (request.form.get("status") or "").strip()
    if status not in ads.STATUSES:
        abort(400)
    with _db() as conn:
        current = conn.execute("SELECT status FROM ad_campaigns WHERE id=%s FOR UPDATE", (campaign_id,)).fetchone()
        if not current:
            abort(404)
        if not ads.transition_allowed(current[0], status):
            abort(400)
        conn.execute("UPDATE ad_campaigns SET status=%s, updated_at=NOW() WHERE id=%s", (status, campaign_id))
        conn.commit()
    _invalidate_homepage_metadata()
    flash("Campaign state updated.", "success")
    return redirect(url_for("ads_bp.dashboard"))


@advertising_bp.route("/ads/<int:campaign_id>/impression", methods=["POST"])
def impression(campaign_id):
    placement = (request.form.get("placement") or "").strip()
    if placement not in ads.PLACEMENTS:
        return jsonify({"error": "invalid placement"}), 400
    seen = session.setdefault("_ad_impressions", {})
    now = datetime.now(timezone.utc).timestamp()
    seen = {key: value for key, value in seen.items() if now - value < 86400}
    key = f"{campaign_id}:{placement}"
    if key not in seen:
        with _db() as conn:
            ads.record_impression(conn, campaign_id, placement, session.get("user_id"))
            conn.commit()
        seen[key] = now
        session["_ad_impressions"] = seen
    return jsonify({"ok": True})


@advertising_bp.route("/ads/<int:campaign_id>/click")
def click(campaign_id):
    placement = (request.args.get("placement") or "").strip()
    if placement not in ads.PLACEMENTS:
        abort(400)
    with _db() as conn:
        destination = ads.record_click(conn, campaign_id, placement, session.get("user_id"))
        if not destination:
            conn.rollback()
            abort(404)
        conn.commit()
    return redirect(destination)

# Attach staff-managed Spotlight pages before blueprint registration.
from api_routes import promo_routes as _promo_routes
