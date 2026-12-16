"""Owner-controlled staff management, safe search, and audit viewer."""

from __future__ import annotations

import csv
import io
import json
import re
from functools import wraps

from flask import (
    Blueprint, Response, abort, jsonify, redirect, render_template, request, session,
    url_for,
)

from services import admin_audit_service as audit
from services import authz_service as member_authz
from services import staff_authz_service as staff_authz


staff_admin_bp = Blueprint("staff_admin_bp", __name__)
ROLE_CODES = {"super_admin", "admin", "moderator", "support", "content_manager", "finance"}
PROTECTED_FIXTURE_USERNAMES = frozenset({"star", "chain", "brn01", "memory"})
ROLE_DESCRIPTIONS = {
    "super_admin": "Broad administrative access across NamVibe. Cannot modify the Platform Owner.",
    "admin": "General platform and user administration.",
    "moderator": "Reviews reports and moderates user-generated content.",
    "support": "Handles support cases and limited member assistance.",
    "content_manager": "Manages advertising, engagement content and platform programming.",
    "finance": "Financial administration role. High-risk money actions require separate authorization.",
}


def _app():
    import app
    return app


def _db():
    return _app()._db()


def _request_ip():
    return request.remote_addr if request.remote_addr else None


def _audit_denial(conn, context, action, target_type="staff", target_id=None, reason=None):
    audit.write_event(
        conn, actor_staff_id=context.get("staff_id"), actor_user_id=context.get("user_id"),
        action=action, target_type=target_type, target_id=target_id,
        reason=reason, request_ip=_request_ip(),
    )


def _protected_target(row):
    return bool(row[4])


def _require(capability, *, json_denial=False):
    user_id = session.get("user_id")
    if not user_id:
        if json_denial:
            return None, (jsonify({"error": "Not authenticated"}), 401)
        return None, redirect(url_for("login", next=request.path))
    with _db() as conn:
        context, status = staff_authz.require_capability(conn, user_id, capability)
    if status:
        if json_denial:
            return None, (jsonify({"error": "Staff capability required"}), status)
        abort(status)
    return context, None


def _mutating_staff_action(capability, *, owner_only=True):
    """Require a fresh durable staff context for every mutation."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            context, denied = _require(capability, json_denial=True)
            if denied:
                return denied
            if owner_only and not context.get("is_platform_owner"):
                with _db() as conn:
                    _audit_denial(conn, context, "staff.escalation_denied",
                                  reason="Only the Platform Owner may manage staff in this release")
                return jsonify({"error": "Only the Platform Owner may manage staff."}), 403
            return view(context, *args, **kwargs)
        return wrapped
    return decorator


@staff_admin_bp.get("/admin")
def admin_home():
    context, denied = _require("admin.access")
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM users WHERE account_status NOT IN ('deleted','deactivated','blocked')),
              (SELECT COUNT(*) FROM users WHERE created_at >= CURRENT_DATE),
              (SELECT COUNT(*) FROM users WHERE account_status = 'pending_admin_review'),
              (SELECT COUNT(*) FROM users WHERE account_status = 'verified'),
              (SELECT COUNT(*) FROM users WHERE account_status = 'suspended'),
              (SELECT COUNT(*) FROM staff_accounts WHERE status = 'active'),
              (SELECT COUNT(*) FROM profile_media WHERE COALESCE(review_status, moderation_status) = 'pending'),
              (SELECT COUNT(*) FROM profile_reports WHERE status IN ('pending','open')) +
              (SELECT COUNT(*) FROM post_reports WHERE status IN ('pending','open')) +
              (SELECT COUNT(*) FROM live_reports WHERE status IN ('pending','open')) +
              (SELECT COUNT(*) FROM reel_reports WHERE status IN ('pending','open')),
              (SELECT COUNT(*) FROM support_requests WHERE status IN ('open', 'in_progress')),
              (SELECT COUNT(*) FROM ad_campaigns WHERE status IN ('active', 'scheduled')),
              (SELECT COUNT(*) FROM ad_campaigns WHERE status IN ('pending','pending_review')),
              (SELECT COUNT(*) FROM wallet_transactions WHERE created_at >= CURRENT_DATE AND type ILIKE '%coin%'),
              (SELECT COUNT(*) FROM subscriptions WHERE status = 'active')
            """
        ).fetchone()
        activity = conn.execute(
            """
            SELECT a.created_at, a.action, a.target_type, a.target_id, u.username
            FROM admin_audit_log a LEFT JOIN users u ON u.id=a.actor_user_id
            ORDER BY a.created_at DESC, a.id DESC LIMIT 12
            """
        ).fetchall()
    counters = {
        "eligible_users": row[0], "registrations_today": row[1],
        "pending_registrations": row[2], "active_users": row[3],
        "suspended_users": row[4], "active_staff": row[5],
        "pending_media": row[6], "pending_reports": row[7],
        "open_support": row[8], "active_ads": row[9],
        "pending_ad_approvals": row[10], "coin_purchases_today": row[11],
        "active_premium": row[12],
    }
    nav = _owner_navigation(context)
    return render_template(
        "admin/home.html", context=context, counters=counters, activity=activity,
        navigation=nav, app_name=_app().APP_NAME,
    )


def _owner_navigation(context):
    """Only expose routes that exist and are authorized in this release."""
    capabilities = context.get("capabilities", set())
    definitions = (
        ("Operations", (("Dashboard", "/admin", "admin.access"), ("Work Orders", "/admin/work-orders", "staff.manage"), ("Staff", "/admin/staff", "staff.manage"), ("Users", "/admin/users", "users.view"), ("Registrations", "/admin/registrations", "registrations.review"), ("Verification", "/admin/verification", "registrations.review"), ("Moderation", "/admin/media", "media.moderate"), ("Support", "/admin/support", "support.manage"))),
        ("Content", (("Marketing & story review", "/admin/marketing", "ads.manage" if "ads.manage" in capabilities else "media.moderate"), ("Posts", "/admin/posts", "users.view"), ("Reels", "/admin/reels", "reels.moderate"), ("View live shows", "/admin/live", "admin.access"), ("Advertising", "/admin/advertising", "ads.manage"), ("Engagement", "/admin/engagement", "engagement.manage"))),
        ("Business", (("Finance", "/admin/finance", "admin.access"), ("Reports", "/admin/reports", "audit.view"), ("Exports", "/admin/exports/users.csv", "audit.view"), ("Audit Log", "/admin/audit", "audit.view"))),
        ("System", (("System Settings", "/admin/settings", "admin.access"), ("WhatsApp Verification", "/admin/settings/whatsapp-verification", "admin.access"), ("System Status", "/admin/system-status", "admin.access"))),
    )
    return [{"section": section, "items": [{"label": label, "href": href} for label, href, capability in items if capability in capabilities]}
            for section, items in definitions]


def _require_owner():
    context, denied = _require("admin.access", json_denial=True)
    if denied:
        return None, denied
    if not context.get("is_platform_owner"):
        return None, (jsonify({"error": "Platform Owner authorization required."}), 403)
    return context, None


def _authorized_redirect(path, capability):
    context, denied = _require(capability)
    if denied:
        return denied
    return redirect(path)


@staff_admin_bp.get("/admin/registrations")
def registration_control():
    return _review_page("registrations", "registrations.review")


def _review_page(kind, capability):
    context, denied = _require(capability)
    if denied:
        return denied
    if "admin.access" not in context["capabilities"]:
        abort(403)
    with _db() as conn:
        if kind == "registrations":
            from services.registration_service import list_registration_review_queue
            rows = list_registration_review_queue(conn)
        elif kind == "support":
            from services.support_service import list_open_requests
            rows = list_open_requests(conn)
        else:
            from services.reel_service import _media_delivery_url
            rows = conn.execute("""SELECT r.id,u.username,r.caption,m.storage_path,m.media_type
                FROM reels r JOIN users u ON u.id=r.user_id
                LEFT JOIN LATERAL (SELECT storage_path,media_type FROM reel_media
                    WHERE reel_id=r.id ORDER BY id LIMIT 1) m ON true
                WHERE r.visibility='private' AND r.moderation_status='pending'
                AND r.is_draft AND NOT r.is_archived AND r.deleted_at IS NULL
                AND EXISTS (SELECT 1 FROM legacy_reels_conversion_audit a
                  WHERE a.legacy_reel_id=r.id AND a.status='converted')
                ORDER BY r.created_at LIMIT 50""").fetchall()
            rows = [dict(id=i,username=user,caption=caption,media_type=typ,
                         url=_media_delivery_url({"visibility":"private"},path))
                    for i,user,caption,path,typ in rows]
    response=Response(render_template("admin/review_queue.html",kind=kind,rows=rows))
    response.headers["Cache-Control"]="private, no-store"
    return response


@staff_admin_bp.get("/admin/verification")
def verification_control():
    return _authorized_redirect("/admin/review/human/page", "registrations.review")


@staff_admin_bp.get("/admin/media")
def media_control():
    return _authorized_redirect("/admin/review/photos/page", "media.moderate")


@staff_admin_bp.get("/admin/posts")
def posts_control():
    context, denied = _require("users.view")
    if denied:
        return denied
    page = max(1, request.args.get("page", 1, type=int) or 1)
    with _db() as conn:
        rows = conn.execute(
            """SELECT p.id,p.user_id,u.username,p.visibility,p.moderation_status,p.created_at,
                      left(regexp_replace(COALESCE(p.content,''), '\\s+', ' ', 'g'), 140)
               FROM posts p JOIN users u ON u.id=p.user_id
               WHERE p.deleted_at IS NULL ORDER BY p.created_at DESC,p.id DESC LIMIT 50 OFFSET %s""",
            ((page - 1) * 50,),
        ).fetchall()
    return render_template("admin/posts.html", context=context, rows=rows, page=page,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/reels")
def reels_control():
    return _review_page("reels","reels.moderate")


@staff_admin_bp.get("/admin/live")
def live_control():
    return _authorized_redirect("/live", "admin.access")


@staff_admin_bp.get("/admin/support")
def support_control():
    return _review_page("support","support.manage")


@staff_admin_bp.get("/admin/advertising")
def advertising_control():
    return _authorized_redirect("/admin/ads", "ads.manage")


@staff_admin_bp.route("/admin/work-orders", methods=["GET", "POST"])
def work_orders():
    context, denied = _require_owner()
    if denied:
        return denied
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()[:160]
        description = (request.form.get("description") or "").strip()[:4000]
        priority = (request.form.get("priority") or "normal").strip()
        category = (request.form.get("category") or "other").strip()
        assigned = request.form.get("assigned_staff_id", type=int)
        due_at = (request.form.get("due_at") or "").strip() or None
        if not title or priority not in {"low", "normal", "high", "urgent"} or category not in {"moderation", "support", "finance", "advertising", "content", "verification", "technical", "other"}:
            return jsonify({"error": "Valid title, priority, and category are required."}), 400
        with _db() as conn:
            if assigned:
                eligible = conn.execute("SELECT id FROM staff_accounts WHERE id=%s AND status='active'", (assigned,)).fetchone()
                if not eligible:
                    return jsonify({"error": "Assigned staff member is not active."}), 400
            row = conn.execute(
                """INSERT INTO owner_work_orders
                   (title,description,priority,category,assigned_staff_id,due_at,status,created_by_staff_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (title, description, priority, category, assigned, due_at, "assigned" if assigned else "open", context["staff_id"]),
            ).fetchone()
            audit.write_event(conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"],
                              action="work_order.created", target_type="work_order", target_id=row[0],
                              new_state={"title": title, "priority": priority, "category": category, "assigned_staff_id": assigned},
                              request_ip=_request_ip())
        return jsonify({"ok": True, "work_order_id": row[0]}), 201
    with _db() as conn:
        rows = conn.execute(
            """SELECT w.id,w.title,w.priority,w.category,w.status,w.due_at,w.created_at,
                      u.username, s.id
               FROM owner_work_orders w
               LEFT JOIN staff_accounts s ON s.id=w.assigned_staff_id
               LEFT JOIN users u ON u.id=s.user_id
               ORDER BY CASE w.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,
                        w.updated_at DESC LIMIT 100"""
        ).fetchall()
        staff = conn.execute("SELECT s.id,u.username,s.role_code FROM staff_accounts s JOIN users u ON u.id=s.user_id WHERE s.status='active' ORDER BY u.username").fetchall()
    return render_template("admin/work_orders.html", context=context, rows=rows, staff=staff,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.post("/admin/work-orders/<int:work_order_id>/status")
def work_order_status(work_order_id):
    context, denied = _require_owner()
    if denied:
        return denied
    status = (request.form.get("status") or "").strip()
    if status not in {"open", "assigned", "in_progress", "waiting", "completed", "cancelled"}:
        return jsonify({"error": "Invalid work order status."}), 400
    with _db() as conn:
        row = conn.execute("SELECT status FROM owner_work_orders WHERE id=%s FOR UPDATE", (work_order_id,)).fetchone()
        if not row:
            return jsonify({"error": "Work order not found."}), 404
        conn.execute("UPDATE owner_work_orders SET status=%s,updated_at=NOW() WHERE id=%s", (status, work_order_id))
        audit.write_event(conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"],
                          action="work_order.status_changed", target_type="work_order", target_id=work_order_id,
                          previous_state={"status": row[0]}, new_state={"status": status}, request_ip=_request_ip())
    return redirect(url_for("staff_admin_bp.work_orders"))


@staff_admin_bp.get("/admin/users")
def user_directory():
    context, denied = _require("users.view")
    if denied:
        return denied
    query = (request.args.get("q") or "").strip()[:80]
    status = (request.args.get("status") or "").strip()[:40]
    page = max(1, request.args.get("page", 1, type=int) or 1)
    where = ["1=1"]
    params = []
    if query:
        where.append("(lower(u.username) LIKE %s OR u.id::text = %s)")
        params.extend([f"%{query.lower()}%", query])
    if status:
        where.append("u.account_status = %s")
        params.append(status)
    params.extend([50, (page - 1) * 50])
    with _db() as conn:
        rows = conn.execute(
            f"""SELECT u.id,u.username,u.account_status,u.verified,u.premium,u.created_at,
                       COALESCE(po.completed,false),ra.human_verification_state,ra.whatsapp_verification_state,
                       ra.email_verification_state
                FROM users u LEFT JOIN profile_onboarding po ON po.user_id=u.id
                LEFT JOIN registration_account ra ON ra.user_id=u.id
                WHERE {' AND '.join(where)} ORDER BY u.created_at DESC,u.id DESC LIMIT %s OFFSET %s""", params,
        ).fetchall()
    return render_template("admin/users.html", context=context, rows=rows, query=query, status=status, page=page,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/users/<int:user_id>")
def user_detail(user_id):
    context, denied = _require("users.view")
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute(
            """SELECT u.id,u.username,u.account_status,u.verified,u.premium,u.created_at,u.profile_completion,
                      po.completed,ra.human_verification_state,ra.whatsapp_verification_state,ra.email_verification_state,
                      (SELECT count(*) FROM posts p WHERE p.user_id=u.id AND p.deleted_at IS NULL),
                      (SELECT count(*) FROM reels r WHERE r.user_id=u.id AND r.deleted_at IS NULL),
                      (SELECT count(*) FROM profile_media m WHERE m.user_id=u.id)
               FROM users u LEFT JOIN profile_onboarding po ON po.user_id=u.id
               LEFT JOIN registration_account ra ON ra.user_id=u.id WHERE u.id=%s""", (user_id,),
        ).fetchone()
        if not row:
            abort(404)
        staff = conn.execute("SELECT s.id,s.role_code,s.status,s.is_platform_owner FROM staff_accounts s WHERE s.user_id=%s", (user_id,)).fetchone()
        events = conn.execute("SELECT created_at,action,target_type,reason FROM admin_audit_log WHERE target_id=%s OR target_id=%s ORDER BY created_at DESC,id DESC LIMIT 30", (str(user_id), str(row[0]))).fetchall()
    return render_template("admin/user_detail.html", context=context, row=row, staff=staff, events=events,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/finance")
def finance_dashboard():
    context, denied = _require_owner()
    if denied:
        return denied
    with _db() as conn:
        metrics = conn.execute(
            """SELECT
              (SELECT count(*) FROM wallet_transactions WHERE created_at >= CURRENT_DATE),
              (SELECT count(*) FROM wallet_transactions WHERE status NOT IN ('completed','success','succeeded')),
              (SELECT count(*) FROM subscriptions WHERE status='active'),
              (SELECT COALESCE(sum(coins),0) FROM wallet),
              (SELECT count(*) FROM ad_campaigns WHERE status IN ('pending','pending_review'))"""
        ).fetchone()
        transactions = conn.execute("SELECT id,user_id,type,amount,currency,status,reference_type,created_at FROM wallet_transactions ORDER BY created_at DESC,id DESC LIMIT 50").fetchall()
    return render_template("admin/finance.html", context=context, metrics=metrics, transactions=transactions,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/reports")
def owner_reports():
    context, denied = _require("audit.view")
    if denied:
        return denied
    with _db() as conn:
        metrics = conn.execute(
            """SELECT
              (SELECT count(*) FROM users WHERE created_at >= CURRENT_DATE - INTERVAL '30 days'),
              (SELECT count(*) FROM users WHERE created_at >= CURRENT_DATE - INTERVAL '7 days'),
              (SELECT count(*) FROM admin_audit_log WHERE created_at >= CURRENT_DATE - INTERVAL '30 days'),
              (SELECT count(*) FROM support_requests WHERE created_at >= CURRENT_DATE - INTERVAL '30 days'),
              (SELECT count(*) FROM wallet_transactions WHERE created_at >= CURRENT_DATE - INTERVAL '30 days')"""
        ).fetchone()
    return render_template("admin/reports.html", context=context, metrics=metrics,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


def _csv_cell(value):
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in {"=", "+", "-", "@"} else text


@staff_admin_bp.get("/admin/exports/users.csv")
def export_users():
    context, denied = _require("audit.view")
    if denied:
        return denied
    with _db() as conn:
        rows = conn.execute("SELECT id,username,account_status,verified,premium,created_at FROM users ORDER BY id").fetchall()
        audit.write_event(conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"], action="export.users_generated", target_type="export", new_state={"rows": len(rows)}, request_ip=_request_ip())
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["user_id", "username", "account_status", "verified", "premium", "created_at"])
    writer.writerows([[_csv_cell(value) for value in row] for row in rows])
    return Response(stream.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=namvibe-users.csv", "Cache-Control": "private, no-store"})


@staff_admin_bp.route("/admin/settings", methods=["GET"])
def system_settings():
    context, denied = _require_owner()
    if denied:
        return denied
    with _db() as conn:
        settings = conn.execute("SELECT setting_key,value_json,is_public,updated_at FROM owner_system_settings ORDER BY setting_key").fetchall()
    return render_template("admin/settings.html", context=context, settings=settings,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.route("/admin/settings/whatsapp-verification", methods=["GET", "POST"])
def whatsapp_settings():
    context, denied = _require_owner()
    if denied:
        return denied
    if request.method == "POST":
        number = (request.form.get("display_number") or "").strip()
        enabled = request.form.get("enabled") == "on"
        instructions = (request.form.get("instructions") or "").strip()[:2000]
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
            return jsonify({"error": "Use an international number such as +264..."}), 400
        values = {
            "display_number": number, "enabled": enabled, "instructions": instructions,
        }
        with _db() as conn:
            conn.execute("""INSERT INTO owner_system_settings(setting_key,value_json,is_public,updated_by_staff_id)
                         VALUES ('whatsapp_verification',%s::jsonb,true,%s)
                         ON CONFLICT (setting_key) DO UPDATE SET value_json=EXCLUDED.value_json,is_public=true,updated_by_staff_id=EXCLUDED.updated_by_staff_id,updated_at=NOW()""",
                         (json.dumps(values), context["staff_id"]))
            audit.write_event(conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"], action="system.whatsapp_settings_changed", target_type="system_setting", target_id="whatsapp_verification", new_state={"enabled": enabled}, request_ip=_request_ip())
        return redirect(url_for("staff_admin_bp.whatsapp_settings"))
    with _db() as conn:
        row = conn.execute("SELECT value_json FROM owner_system_settings WHERE setting_key='whatsapp_verification'").fetchone()
    value = row[0] if row else {}
    return render_template("admin/whatsapp_settings.html", context=context, value=value,
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/system-status")
def system_status():
    context, denied = _require_owner()
    if denied:
        return denied
    with _db() as conn:
        db_ok = conn.execute("SELECT 1").fetchone() is not None
        setting = conn.execute("SELECT 1 FROM owner_system_settings WHERE setting_key='whatsapp_verification'").fetchone()
    integrations = {
        "Database": "Configured" if db_ok else "Unavailable",
        "Media storage": "Configured" if _app().SUPABASE_SERVICE_ROLE_KEY else "Not configured",
        "WhatsApp verification": "Configured" if setting else "Not configured",
        "Human verification": "Configured" if getattr(_app(), "HUMAN_VERIFICATION_ENABLED", False) else "Not configured",
        "Payment provider": "Configured" if getattr(_app(), "PAYMENT_PROVIDER_ENABLED", False) else "Not configured",
        "Live infrastructure": "Configured" if getattr(_app(), "LIVEKIT_URL", "") else "Not configured",
    }
    return render_template("admin/system_status.html", context=context, integrations=integrations,
                           release=_app().RELEASE_SHA if hasattr(_app(), "RELEASE_SHA") else "See runtime release",
                           navigation=_owner_navigation(context), app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/staff")
def staff_list():
    context, denied = _require("staff.manage")
    if denied:
        return denied
    with _db() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.user_id, u.username, s.role_code, r.name, s.status,
                   s.created_at, s.updated_at, s.is_platform_owner, creator.username,
                   COALESCE((SELECT a.created_at FROM admin_audit_log a
                             WHERE a.target_type = 'staff' AND a.target_id = s.id::text
                             ORDER BY a.created_at DESC, a.id DESC LIMIT 1), s.updated_at)
            FROM staff_accounts s
            JOIN users u ON u.id = s.user_id
            JOIN staff_roles r ON r.code = s.role_code
            LEFT JOIN users creator ON creator.id = s.created_by
            ORDER BY s.created_at ASC, s.id ASC
            LIMIT 100
            """
        ).fetchall()
        roles = conn.execute(
            "SELECT code, name FROM staff_roles ORDER BY CASE WHEN code='super_admin' THEN 0 ELSE 1 END, name"
        ).fetchall()
    return render_template(
        "admin/staff.html", context=context, rows=rows, roles=roles,
        role_descriptions=ROLE_DESCRIPTIONS,
        app_name=_app().APP_NAME,
    )


@staff_admin_bp.get("/admin/staff/search")
def staff_search():
    context, denied = _require("staff.manage", json_denial=True)
    if denied:
        return denied
    query = (request.args.get("q") or "").strip()[:80]
    if not query:
        return jsonify({"results": []})
    params = [f"%{query.lower()}%"]
    id_clause = ""
    if query.isdigit():
        id_clause = " OR u.id = %s"
        params.append(int(query))
    with _db() as conn:
        rows = conn.execute(
            f"""
            SELECT u.id, u.username, u.account_status, u.created_at,
                   s.id, s.role_code, s.status, s.is_platform_owner
            FROM users u
            LEFT JOIN staff_accounts s ON s.user_id = u.id
            WHERE lower(u.username) LIKE %s{id_clause}
            ORDER BY lower(u.username), u.id
            LIMIT 25
            """, params,
        ).fetchall()
    results = [
        {"user_id": row[0], "username": row[1], "account_status": row[2],
         "created_at": row[3].isoformat() if row[3] else None,
         "staff_id": row[4], "role_code": row[5], "staff_status": row[6],
         "is_platform_owner": bool(row[7])}
        for row in rows
    ]
    if request.accept_mimetypes.best == "application/json":
        return jsonify({"results": results})
    with _db() as conn:
        roles = conn.execute(
            "SELECT code, name FROM staff_roles ORDER BY CASE WHEN code='super_admin' THEN 0 ELSE 1 END, name"
        ).fetchall()
    return render_template("admin/staff_search.html", context=context, results=results,
                           roles=roles, role_descriptions=ROLE_DESCRIPTIONS,
                           query=query, app_name=_app().APP_NAME)


@staff_admin_bp.get("/admin/staff/<int:staff_id>")
def staff_detail(staff_id):
    context, denied = _require("staff.manage")
    if denied:
        return denied
    with _db() as conn:
        row = conn.execute(
            """
            SELECT s.id, s.user_id, u.username, u.account_status, s.role_code,
                   r.name, s.status, s.created_at, s.updated_at, s.is_platform_owner,
                   creator.username
            FROM staff_accounts s
            JOIN users u ON u.id = s.user_id
            JOIN staff_roles r ON r.code = s.role_code
            LEFT JOIN users creator ON creator.id = s.created_by
            WHERE s.id = %s
            """, (staff_id,),
        ).fetchone()
        if not row:
            abort(404)
        capabilities = conn.execute(
            """
            SELECT c.code, c.description FROM staff_capabilities c
            JOIN staff_role_capabilities rc ON rc.capability_code = c.code
            WHERE rc.role_code = %s ORDER BY c.code
            """, (row[4],),
        ).fetchall()
        events = conn.execute(
            """
            SELECT a.created_at, a.action, actor.username, a.reason,
                   a.previous_state, a.new_state
            FROM admin_audit_log a
            LEFT JOIN users actor ON actor.id = a.actor_user_id
            WHERE a.target_type = 'staff' AND a.target_id = %s
            ORDER BY a.created_at DESC, a.id DESC LIMIT 30
            """, (str(staff_id),),
        ).fetchall()
    return render_template("admin/staff_detail.html", context=context, row=row,
                           capabilities=capabilities, events=events,
                           role_descriptions=ROLE_DESCRIPTIONS,
                           app_name=_app().APP_NAME)


def _validate_role(role_code):
    return role_code if role_code in ROLE_CODES else None


def _lock_and_check_last_super_admin(conn, target_staff_id, target_role, target_status):
    rows = conn.execute(
        "SELECT id FROM staff_accounts WHERE role_code = 'super_admin' AND status = 'active' FOR UPDATE"
    ).fetchall()
    if target_role == "super_admin" and target_status != "active":
        return len(rows) > 1 or (rows and rows[0][0] != target_staff_id)
    return True


@staff_admin_bp.post("/admin/staff/assign")
@_mutating_staff_action("staff.manage")
def assign_staff(context):
    target_user_id = request.form.get("user_id", type=int)
    role_code = _validate_role((request.form.get("role_code") or "").strip())
    if not target_user_id or not role_code:
        return jsonify({"error": "A valid user_id and role_code are required."}), 400
    if target_user_id == context["user_id"]:
        with _db() as conn:
            _audit_denial(conn, context, "staff.escalation_denied", target_id=target_user_id,
                          reason="staff cannot assign themselves")
        return jsonify({"error": "Staff cannot assign themselves."}), 403
    if request.form.get("is_platform_owner") or request.form.get("platform_owner"):
        with _db() as conn:
            _audit_denial(conn, context, "staff.owner_modification_denied", target_id=target_user_id,
                          reason="Platform Owner cannot be created through generic staff assignment")
        return jsonify({"error": "Platform Owner is not assignable through this endpoint."}), 403
    with _db() as conn:
        user = conn.execute(
            "SELECT id, username, account_status FROM users WHERE id = %s",
            (target_user_id,),
        ).fetchone()
        if not user:
            return jsonify({"error": "User not found."}), 404
        if user[1].casefold() in PROTECTED_FIXTURE_USERNAMES:
            _audit_denial(conn, context, "staff.fixture_assignment_denied", target_id=target_user_id,
                          reason="Known development fixture account")
            return jsonify({"error": "This account is not eligible for staff assignment."}), 403
        if str(user[2]).lower() in {"deleted", "suspended", "deactivated", "rejected", "blocked"}:
            return jsonify({"error": "Only an active NamVibe account may receive staff access."}), 400
        allowed, _reason = member_authz.member_access(conn, target_user_id)
        if not allowed:
            return jsonify({"error": "Staff target must be an active member."}), 400
        exists = conn.execute("SELECT id FROM staff_accounts WHERE user_id = %s", (target_user_id,)).fetchone()
        if exists:
            return jsonify({"error": "User is already staff."}), 409
        row = conn.execute(
            """
            INSERT INTO staff_accounts (user_id, role_code, created_by)
            VALUES (%s, %s, %s) RETURNING id
            """, (target_user_id, role_code, context["user_id"]),
        ).fetchone()
        audit.write_event(
            conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"],
            action="staff.assigned", target_type="staff", target_id=row[0],
            new_state={"user_id": target_user_id, "role_code": role_code},
            request_ip=_request_ip(),
        )
    return jsonify({"ok": True, "staff_id": row[0], "role_code": role_code}), 201


@staff_admin_bp.post("/admin/staff/<int:staff_id>/role")
@_mutating_staff_action("staff.manage")
def change_staff_role(context, staff_id):
    role_code = _validate_role((request.form.get("role_code") or "").strip())
    if not role_code:
        return jsonify({"error": "Unsupported role."}), 400
    with _db() as conn:
        row = conn.execute(
            "SELECT id, user_id, role_code, status, is_platform_owner FROM staff_accounts WHERE id = %s FOR UPDATE",
            (staff_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Staff account not found."}), 404
        if _protected_target(row):
            _audit_denial(conn, context, "staff.owner_modification_denied", target_id=staff_id,
                          reason="Platform Owner is protected from role changes")
            return jsonify({"error": "Platform Owner cannot be modified through staff management."}), 403
        if row[2] == "super_admin" and role_code != "super_admin":
            if not _lock_and_check_last_super_admin(conn, staff_id, row[2], "disabled"):
                return jsonify({"error": "The last active Super Admin cannot be demoted."}), 409
        conn.execute(
            "UPDATE staff_accounts SET role_code = %s, updated_at = NOW() WHERE id = %s",
            (role_code, staff_id),
        )
        audit.write_event(
            conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"],
            action="staff.role_changed", target_type="staff", target_id=staff_id,
            previous_state={"role_code": row[2]}, new_state={"role_code": role_code},
            request_ip=_request_ip(),
        )
    return jsonify({"ok": True, "staff_id": staff_id, "role_code": role_code})


def _set_staff_status(context, staff_id, status):
    with _db() as conn:
        row = conn.execute(
            "SELECT id, user_id, role_code, status, is_platform_owner FROM staff_accounts WHERE id = %s FOR UPDATE",
            (staff_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": "Staff account not found."}), 404
        if _protected_target(row):
            _audit_denial(conn, context, "staff.owner_modification_denied", target_id=staff_id,
                          reason="Platform Owner cannot be disabled or re-enabled")
            return jsonify({"error": "Platform Owner cannot be modified through staff management."}), 403
        if row[3] == status:
            return jsonify({"ok": True, "staff_id": staff_id, "status": status})
        if row[2] == "super_admin" and status == "disabled":
            if not _lock_and_check_last_super_admin(conn, staff_id, row[2], status):
                return jsonify({"error": "The last active Super Admin cannot be disabled."}), 409
        conn.execute(
            "UPDATE staff_accounts SET status = %s, updated_at = NOW() WHERE id = %s",
            (status, staff_id),
        )
        audit.write_event(
            conn, actor_staff_id=context["staff_id"], actor_user_id=context["user_id"],
            action="staff.disabled" if status == "disabled" else "staff.enabled",
            target_type="staff", target_id=staff_id,
            previous_state={"status": row[3]}, new_state={"status": status},
            request_ip=_request_ip(),
        )
    return jsonify({"ok": True, "staff_id": staff_id, "status": status})


@staff_admin_bp.post("/admin/staff/<int:staff_id>/disable")
@_mutating_staff_action("staff.manage")
def disable_staff(context, staff_id):
    return _set_staff_status(context, staff_id, "disabled")


@staff_admin_bp.post("/admin/staff/<int:staff_id>/enable")
@_mutating_staff_action("staff.manage")
def enable_staff(context, staff_id):
    return _set_staff_status(context, staff_id, "active")


@staff_admin_bp.get("/admin/audit")
def audit_log():
    context, denied = _require("audit.view")
    if denied:
        return denied
    page = max(1, min(request.args.get("page", 1, type=int) or 1, 100000))
    page_size = 50
    action = (request.args.get("action") or "").strip()[:120]
    where = ""
    params = []
    if action:
        where = "WHERE a.action = %s"
        params.append(action)
    params.extend([page_size, (page - 1) * page_size])
    with _db() as conn:
        rows = conn.execute(
            f"""
            SELECT a.id, a.action, a.target_type, a.target_id, a.reason,
                   a.created_at, u.username
            FROM admin_audit_log a
            LEFT JOIN users u ON u.id = a.actor_user_id
            {where}
            ORDER BY a.created_at DESC, a.id DESC
            LIMIT %s OFFSET %s
            """, params,
        ).fetchall()
    return render_template(
        "admin/audit.html", context=context, rows=rows, page=page,
        action=action, has_next=len(rows) == page_size, app_name=_app().APP_NAME,
    )

@staff_admin_bp.route('/admin/dating/finance',methods=['GET','POST'])
def dating_finance():
    context,denied=_require('admin.access')
    if denied: return denied
    if not context.get('is_platform_owner'): abort(403)
    with _db() as conn:
        from services.dating_gifts import current_catalog
        if request.method=='POST' and request.form.get('action')=='price':
            key=request.form.get('gift_key')
            price=request.form.get('coin_price',type=int)
            old=conn.execute('SELECT coin_price FROM dating_gift_prices WHERE gift_key=%s FOR UPDATE',(key,)).fetchone()
            if not old or price is None or not 1<=price<=1000000: abort(400)
            conn.execute('UPDATE dating_gift_prices SET coin_price=%s,updated_at=NOW() WHERE gift_key=%s',(price,key))
            audit.write_event(conn,actor_staff_id=context.get('staff_id'),actor_user_id=context.get('user_id'),action='dating.gift.price_updated',target_type='dating_gift',target_id=key,previous_state={'price':old[0]},new_state={'price':price},request_ip=_request_ip())
            return redirect(url_for('staff_admin_bp.dating_finance'),code=303)
        if request.method=='POST':
            values=[request.form.get(k,type=int) for k in ('recipient_percent','minimum_minor','hold_days')]
            if any(v is None for v in values) or not (0<=values[0]<=100 and 100<=values[1]<=10000000 and 1<=values[2]<=90): abort(400)
            old=conn.execute('SELECT recipient_percent,minimum_minor,hold_days FROM dating_finance_policy WHERE id=1 FOR UPDATE').fetchone()
            conn.execute('UPDATE dating_finance_policy SET recipient_percent=%s,minimum_minor=%s,hold_days=%s,updated_at=NOW() WHERE id=1',values)
            audit.write_event(conn,actor_staff_id=context.get('staff_id'),actor_user_id=context.get('user_id'),action='dating.finance.policy_updated',target_type='dating_finance_policy',target_id=1,previous_state=list(old),new_state=values,reason='Owner updated proposed payout policy',request_ip=_request_ip())
            return redirect(url_for('staff_admin_bp.dating_finance'),code=303)
        catalog=current_catalog(conn)
        policy=conn.execute('SELECT recipient_percent,minimum_minor,hold_days FROM dating_finance_policy WHERE id=1').fetchone()
        totals=conn.execute('SELECT COUNT(*),COALESCE(SUM(coin_price),0),COALESCE(SUM(redeemable_minor),0) FROM dating_gift_ledger').fetchone()
        rows=conn.execute('SELECT id,gift_key,coin_price,redeemable_minor,created_at FROM dating_gift_ledger ORDER BY created_at DESC LIMIT 50').fetchall()
    from flask import make_response
    response=make_response(render_template('admin/dating_finance.html',policy=policy,totals=totals,rows=rows,catalog=catalog))
    response.headers['Cache-Control']='private, no-store'
    return response
