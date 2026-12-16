"""Member claims and owner reconciliation of payments made outside NamVibe."""
from services.wallet_risk import receipt_digest
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, make_response, redirect, render_template, request, session
from psycopg.errors import UniqueViolation

from api_routes import staff_admin_routes as staff
from services.wallet_service import credit_wallet
from services.deposit_window import expire, deadline, on_timeout

bp = Blueprint("topups", __name__)
ZONE = ZoneInfo("Africa/Windhoek")
METHODS = {"ewallet": "eWallet", "fnb": "FNB Pay to Cell", "blue": "Blue Wallet", "maris": "MTC Maris", "bank": "Bank transfer"}
REASONS = ("Payment not found", "Amount does not match", "Sender details do not match", "Payment already credited")
FIELDS = """SELECT t.id,u.username,t.amount_nad,t.coins,t.method,t.sender_suffix,
            to_char(t.paid_at AT TIME ZONE 'Africa/Windhoek','DD Mon YYYY HH24:MI'),
            t.status,t.reason,t.reviewed_at,t.created_at FROM wallet_topups t JOIN users u ON t.user_id=u.id """


def page(**values):
    response = make_response(render_template("topups.html", methods=METHODS, reasons=REASONS,
                                             now=datetime.now(ZONE).strftime("%Y-%m-%dT%H:%M"), **values))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.route("/wallet/top-up", methods=["GET", "POST"])
def member():
    from api_routes.vault_routes import flow
    return flow("deposit")


def _payment_details(ref, blob):
    from cryptography.exceptions import InvalidTag
    from services.wallet_vault import unseal
    if not blob:
        return None
    try:
        details = unseal(ref, blob)
    except (InvalidTag, ValueError, OSError, RuntimeError):
        return None
    return details if isinstance(details, dict) and details else None


@bp.get("/admin/finance/topups")
def queue():
    _, denied = staff._require_owner()
    if denied:
        return denied
    with staff._db() as db:
        expire(db)
        rows = db.execute(FIELDS + "WHERE t.status='pending' ORDER BY t.id LIMIT 50").fetchall()
        rows += db.execute(FIELDS + "WHERE t.status<>'pending' ORDER BY t.reviewed_at DESC LIMIT 20").fetchall()
        outstanding = db.execute("""SELECT r.ref,u.username,r.coins,r.method,r.created_at FROM wallet_requests r
            JOIN users u ON u.id=r.user_id WHERE r.state='issued' ORDER BY r.created_at DESC LIMIT 50""").fetchall()
        pending = {r[0] for r in rows if r[7] == 'pending'}
        refs = {key: (ref, _payment_details(ref, blob) if key in pending else None, issued, sent) for key,ref,blob,issued,sent in db.execute(
            "SELECT topup_id,ref,details,created_at,sent_at FROM wallet_requests WHERE topup_id=ANY(%s)",
            ([row[0] for row in rows],)).fetchall()}
        server_now = db.execute("SELECT clock_timestamp()").fetchone()[0]
    return page(rows=rows, owner=True, refs=refs, outstanding=outstanding, deadline=deadline, server_now=server_now)


def decide(db, context, key):
    row = db.execute("SELECT user_id,coins,status,amount_nad FROM wallet_topups WHERE id=%s FOR UPDATE",
                     (key,)).fetchone()
    if not row:
        abort(404)
    uid, coins, status, amount = row
    actor = int(context["user_id"])
    if uid == actor:
        abort(403)
    if status == "cancelled":
        return "Deposit expired. No coins credited."
    if status != "pending":
        return "Already reviewed. No change made."
    action = request.form.get("action")
    reason = digest = txn = None
    if action == "approve":
        from services.wallet_vault import verified
        if not verified(db, uid):
            return "The member needs current identity verification."
        issued = db.execute("SELECT ref,details,state FROM wallet_requests WHERE topup_id=%s", (key,)).fetchone()
        if issued and (issued[2] != "sent" or _payment_details(issued[0], issued[1]) is None):
            return "Payment details unavailable. No coins credited."
        if issued and request.form.get("reference", "").strip().upper() != issued[0]:
            return "Check the deposit reference against the original request."
        if not issued and request.form.get("legacy_confirmed")!="yes":
            return "Verify the earlier payment independently and confirm the sender before crediting."
        if request.form.get("confirmed") != "yes" or request.form.get("received") != str(amount):
            return "Check the received amount and confirm the sender and settled payment before approving."
        try:
            digest = receipt_digest(db,request.form.get("receipt","").strip())
        except ValueError as exc:
            return str(exc)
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
@on_timeout("/admin/finance/topups")
def review(key):
    context, denied = staff._require_owner()
    if denied:
        return denied
    try:
        with staff._db() as db:
            expire(db)
            message = decide(db, context, key)
    except UniqueViolation as exc:
        if exc.diag.constraint_name != "wallet_topups_receipt_hash_key":
            raise
        message = "This payment has already been credited. No coins added."
    flash(message)
    return redirect("/admin/finance/topups", 303)
