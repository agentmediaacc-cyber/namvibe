"""Verified transfers and owner-only finance review."""
import secrets
import uuid

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session

from api_routes import staff_admin_routes as staff
from services import coin_registry as registry
from services.wallet_service import transfer_between_users
from services.wallet_vault import verified

bp = Blueprint("coins", __name__)


@bp.app_errorhandler(registry.InvalidCoins)
def stop(exc):
    # The failed operation has rolled back. Persist the alert separately.
    with staff._db() as db:
        db.execute("""INSERT INTO wallet_incidents(ref,holder,reason) VALUES(%s,%s,%s)
            ON CONFLICT DO NOTHING""", ("F"+secrets.token_hex(10).upper(),exc.uid,exc.reason))
    if request.path.startswith("/api/"):
        return jsonify(error="Payment blocked. A wallet needs finance review."), 409
    return "Wallet operation blocked. Finance review required.", 409


@bp.post("/api/wallet/transfer")
def send():
    body = request.get_json(silent=True)
    uid = session["user_id"]
    if not isinstance(body,dict) or set(body) != {"receiver_id","username","amount","pin","request_id"}:
        return jsonify(error="Invalid transfer details."),400
    target, name, amount = body["receiver_id"],body["username"],body["amount"]
    if (type(target) is not int or not 0 < target < 2**31 or target==uid or
        type(amount) is not int or not 1 <= amount <= 99999999 or
        not isinstance(name,str) or not 1<=len(name)<=60 or chr(0) in name):
        return jsonify(error="Choose another member and a whole number of coins."),400
    try:
        token = uuid.UUID(str(body["request_id"]))
    except ValueError:
        return jsonify(error="Refresh your confirmation."),400
    try:
        with staff._db() as db:
            matches = staff._app()._find_people(db,uid,name,1)
            if not matches or matches[0][:2] != (target,name) or not verified(db,target):
                return jsonify(error="Choose a verified, available recipient."),404
            result = transfer_between_users(db,uid,target,amount,request_id=token)
    except ValueError as exc:
        return jsonify(error=str(exc)),409
    return jsonify(ok=True, **result)


@bp.route("/admin/finance/coins",methods=["GET","POST"])
def finance():
    context, denied = staff._require_owner()
    if denied:
        return denied
    with staff._db() as db:
        if request.method=="POST":
            ref = request.form.get("ref","")
            action = request.form.get("action")
            actor = context["user_id"]
            if action == "hold":
                row = db.execute("SELECT sender,recipient FROM wallet_movements WHERE ref=%s",(ref,)).fetchone()
                if not row:
                    abort(404)
                for uid in sorted(row):
                    db.execute("SELECT coins FROM wallet WHERE user_id=%s FOR UPDATE",(uid,))
                    db.execute("""INSERT INTO wallet_incidents(ref,holder,reason) VALUES(%s,%s,%s)
                        ON CONFLICT DO NOTHING""",("F"+secrets.token_hex(10).upper(),uid,"Reported movement "+ref))
            elif action=="clear":
                row = db.execute("SELECT holder FROM wallet_incidents WHERE ref=%s AND cleared_at IS NULL",(ref,)).fetchone()
                if not row or row[0]==actor or request.form.get("reviewed")!="yes":
                    abort(403)
                registry.checked(db,row[0],frozen=False)
                db.execute("UPDATE wallet_incidents SET cleared_at=now(),cleared_by=%s WHERE ref=%s",(actor,ref))
            else:
                abort(400)
            staff.audit.write_event(db,actor_staff_id=context["staff_id"],actor_user_id=actor,
                action="wallet.finance."+action,target_type="wallet_reference",target_id=ref,request_ip=request.remote_addr)
            flash("Finance review updated.")
            return redirect(request.path,303)
        term = request.args.get("ref","").strip()[:70]
        alerts = db.execute("""SELECT f.ref,u.username,f.reason,f.created_at FROM wallet_incidents f
            JOIN users u ON u.id=f.holder WHERE f.cleared_at IS NULL ORDER BY f.created_at DESC""").fetchall()
        movements = db.execute("""SELECT m.ref,s.username,r.username,m.quantity,m.category,m.codes,m.created_at
            FROM wallet_movements m JOIN users s ON s.id=m.sender JOIN users r ON r.id=m.recipient
            WHERE %s='' OR m.ref=%s ORDER BY m.created_at DESC LIMIT 100""",
            (term,term)).fetchall()
        minted = db.execute("""SELECT i.code,i.quantity,u.username,t.id FROM wallet_issues i
            JOIN wallet_transactions t ON t.id=i.origin JOIN users u ON u.id=t.user_id
            ORDER BY i.id DESC LIMIT 50""").fetchall()
    return render_template("finance_coins.html", alerts=alerts, movements=movements, minted=minted, term=term)
