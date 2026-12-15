"""Member claims and owner reconciliation of payments made outside NamVibe."""
import hashlib
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, make_response, redirect, render_template, request, session
from psycopg.errors import UniqueViolation

from api_routes import staff_admin_routes as staff
from services.authz_service import resolve_user_state
from services.wallet_service import credit_wallet

bp = Blueprint("topups", __name__)
ZONE = ZoneInfo("Africa/Windhoek")
METHODS = {"ewallet": "eWallet", "fnb": "FNB Pay to Cell", "blue": "Blue Wallet", "maris": "MTC Maris"}
REASONS = ("Payment not found", "Amount does not match", "Sender details do not match", "Payment already credited")
FIELDS = """SELECT t.id,u.username,t.amount_nad,t.coins,t.method,t.sender_suffix,
            to_char(t.paid_at AT TIME ZONE 'Africa/Windhoek','DD Mon YYYY HH24:MI'),
            t.status,t.reason FROM wallet_topups t JOIN users u ON t.user_id=u.id """


def page(**values):
    response = make_response(render_template("topups.html", methods=METHODS, reasons=REASONS,
                                             now=datetime.now(ZONE).strftime("%Y-%m-%dT%H:%M"), **values))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def eligible(db, uid):
    if resolve_user_state(db, uid)["state"] == "RESTRICTED":
        abort(403)


@bp.route("/wallet/top-up", methods=["GET", "POST"])
def member():
    uid = session.get("user_id")
    if not uid:
        return redirect("/auth/login?next=/wallet/top-up")
    with staff._db() as db:
        eligible(db, uid)
        if db.execute("SELECT 1 FROM staff_accounts WHERE user_id=%s AND is_platform_owner AND status='active'",
                      (uid,)).fetchone():
            return redirect("/admin/finance/topups")
        if request.method == "POST":
            method = request.form.get("method")
            suffix = request.form.get("suffix", "")
            amount = request.form.get("amount", "")
            try:
                paid = datetime.strptime(request.form.get("paid", ""), "%Y-%m-%dT%H:%M").replace(tzinfo=ZONE)
            except ValueError:
                paid = None
            if (method not in METHODS or not re.fullmatch("[0-9]{4}", suffix)
                    or not re.fullmatch("[1-9][0-9]{0,7}0", amount)
                    or not paid or paid > datetime.now(ZONE)):
                flash("Check the payment time, method and last four digits. Enter a multiple of N$10.")
            else:
                row = db.execute("""INSERT INTO wallet_topups(user_id,method,amount_nad,sender_suffix,paid_at)
                                    VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                                 (uid, method, int(amount), suffix, paid)).fetchone()
                flash(f"Request #{row[0]} is pending. Your balance will update after approval." if row
                      else "You already have a pending request. Please wait for review.")
            return redirect(request.path, 303)
        rows = db.execute(FIELDS + "WHERE t.user_id=%s ORDER BY t.id DESC LIMIT 30", (uid,)).fetchall()
    return page(rows=rows, owner=False, pending=bool(rows and rows[0][7] == "pending"))


@bp.get("/admin/finance/topups")
def queue():
    _, denied = staff._require_owner()
    if denied:
        return denied
    with staff._db() as db:
        rows = db.execute(FIELDS + "WHERE t.status='pending' ORDER BY t.id LIMIT 50").fetchall()
        rows += db.execute(FIELDS + "WHERE t.status<>'pending' ORDER BY t.reviewed_at DESC LIMIT 20").fetchall()
    return page(rows=rows, owner=True)


def decide(db, context, key):
    row = db.execute("SELECT user_id,coins,status,amount_nad FROM wallet_topups WHERE id=%s FOR UPDATE",
                     (key,)).fetchone()
    if not row:
        abort(404)
    uid, coins, status, amount = row
    actor = int(context["user_id"])
    if uid == actor:
        abort(403)
    if status != "pending":
        return "Already reviewed. No change made."
    action = request.form.get("action")
    reason = digest = txn = None
    if action == "approve":
        eligible(db, uid)
        receipt = request.form.get("receipt", "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9 ./_-]{4,80}", receipt):
            return "Enter the transaction ID from your own payment record."
        normalized = re.sub("[^A-Z0-9]", "", receipt.upper())
        if len(normalized) < 4 or request.form.get("confirmed") != "yes" or request.form.get("received") != str(amount):
            return "Check the received amount and confirm the sender and settled payment before approving."
        digest = hashlib.sha256(normalized.encode()).hexdigest()
        txn = credit_wallet(db, uid, coins, f"Top-up #{key} · N${amount}", "wallet_topup", str(key))
        status = "approved"
    elif action == "reject":
        reason = request.form.get("reason")
        if reason not in REASONS:
            abort(400)
        status = "rejected"
    else:
        abort(400)
    db.execute("""UPDATE wallet_topups SET status=%s,reviewed_at=now(),reviewed_by=%s,
                  receipt_hash=%s,transaction_id=%s,reason=%s WHERE id=%s""",
               (status, actor, digest, txn, reason, key))
    staff.audit.write_event(db, actor_staff_id=context.get("staff_id"), actor_user_id=actor,
                            action="wallet.topup." + status, target_type="wallet_topup", target_id=key,
                            new_state={"status": status, "transaction_id": txn}, reason=reason,
                            request_ip=request.remote_addr)
    return f"Request #{key} {status}."


@bp.post("/admin/finance/topups/<int:key>")
def review(key):
    context, denied = staff._require_owner()
    if denied:
        return denied
    try:
        with staff._db() as db:
            message = decide(db, context, key)
    except UniqueViolation as exc:
        if exc.diag.constraint_name != "wallet_topups_receipt_hash_key":
            raise
        message = "This payment has already been credited. No coins added."
    flash(message)
    return redirect("/admin/finance/topups", 303)
