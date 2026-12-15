"""Verified-member wallet. All payments settle externally."""
import re
import secrets
from io import BytesIO

from flask import (Blueprint, abort, flash, jsonify, redirect, render_template,
                   request, send_file, session)
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from api_routes import staff_admin_routes as staff
from api_routes.topup_routes import METHODS
from services import wallet_vault as vault, wallet_risk as risk
from services.wallet_service import credit_wallet, debit_wallet
from services.deposit_window import expire, deadline, on_timeout

bp = Blueprint("vault", __name__)
PHONE = "+264 81 261 3261"
FIELDS = """SELECT r.*,u.username,t.status,t.reason,t.reviewed_at AS checked
    FROM wallet_requests r JOIN users u ON u.id=r.user_id
    LEFT JOIN wallet_topups t ON t.id=r.topup_id """
PATHS = ("/wallet", "/api/wallet", "/admin/finance/topups", "/admin/finance/payouts", "/admin/finance/coins")


def protected():
    return request.path.startswith(PATHS) or request.endpoint == "api_live_gift"


@bp.after_app_request
def private(response):
    if protected():
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


@bp.before_app_request
def guard():
    if not protected() or request.path.startswith("/admin/") or request.endpoint in ("vault.entry", "vault.lock"):
        return
    uid = session.get("user_id")
    api = request.path.startswith("/api/")
    if not uid:
        return (jsonify(error="Sign in first."), 401) if api else redirect("/auth/login?next=/wallet")
    with staff._db() as db:
        if not vault.verified(db, uid) or not vault.unlocked(db, uid):
            if api:
                return jsonify(error="Verify your identity and unlock your wallet first."), 403
            return redirect("/wallet/vault", 303)
        if request.endpoint in ("api_wallet_send_gift", "api_live_gift", "coins.send"):
            data = request.get_json(silent=True)
            error = vault.authenticate(db, uid, data if isinstance(data, dict) else {})
            if error:
                return jsonify(error=error), 403


@bp.route("/wallet/vault", methods=["GET", "POST"])
def entry():
    uid = session.get("user_id")
    if not uid:
        return redirect("/auth/login?next=/wallet")
    with staff._db() as db:
        if not vault.verified(db, uid):
            return render_template("vault.html", mode="verify"), 403
        if request.method == "POST":
            error = vault.authenticate(db, uid, request.form, unlock=True)
            if not error:
                return redirect("/wallet", 303)
            flash(error)
        elif vault.unlocked(db, uid):
            return redirect("/wallet")
        setup = not db.execute("SELECT 1 FROM wallet_vault WHERE user_id=%s AND pin_hash IS NOT NULL", (uid,)).fetchone()
    return render_template("vault.html", mode="unlock", setup=setup)


@bp.post("/wallet/lock")
def lock():
    uid = session.get("user_id")
    with staff._db() as db:
        if uid and vault.unlocked(db, uid):
            db.execute("UPDATE wallet_vault SET token_hash=NULL WHERE user_id=%s", (uid,))
    session.pop("vault", None)
    return redirect("/wallet/vault", 303)


def details(form, bank=False):
    name = " ".join(form.get("name", "").split())
    if not 3 <= len(name) <= 65 or not all(c.isalpha() or c in " .'-’" for c in name):
        raise ValueError("Enter the full account holder or sender name.")
    data = dict(name=name)
    if bank:
        label = " ".join(form.get("bank", "").split())
        number = form.get("account", "").strip()
        branch = form.get("branch", "").strip()
        kind = form.get("account_type")
        if (not 2 <= len(label) <= 55 or not re.fullmatch("[0-9]{5,22}", number)
                or not re.fullmatch("[0-9]{3,10}", branch) or kind not in ("Savings", "Current", "Cheque", "Business")):
            raise ValueError("Check your bank name, branch, account number and account type.")
        data.update(bank=label, account=number, branch=branch, account_type=kind)
    else:
        phone = re.sub(r"[ ()-]", "", form.get("phone", ""))
        if not re.fullmatch(r"(?:0|\+?264)8[0-9]{8}", phone):
            raise ValueError("Enter a full Namibian mobile number, including 0 or +264.")
        data["phone"] = "+264" + phone[-9:]
    return data


def destination(db):
    row = db.execute("SELECT details FROM wallet_destination").fetchone()
    return vault.unseal("bank", row[0]) if row else None


def history(db, uid, kind):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(FIELDS + "WHERE r.user_id=%s AND r.kind=%s ORDER BY r.created_at DESC LIMIT 30",
                           (uid, kind)).fetchall()


def funds(db, uid):
    db.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (uid,))
    row = db.execute("SELECT coins FROM wallet WHERE user_id=%s FOR UPDATE", (uid,)).fetchone()
    balance = row[0] if row else 0
    return balance, min(balance, vault.available(db, uid))


def create(db, uid, kind, bank):
    form = request.form
    if db.execute("SELECT 1 FROM staff_accounts WHERE user_id=%s AND status='active' AND is_platform_owner", (uid,)).fetchone():
        raise ValueError("The owner cannot submit payments for self-approval.")
    if form.get("terms") != "yes":
        raise ValueError("Read and accept the payment terms before continuing.")
    ref = ("D" if kind == "deposit" else "W") + secrets.token_hex(8).upper()
    method = form.get("method")
    if kind == "deposit":
        amount = form.get("amount", "")
        if method not in METHODS or (method == "bank" and not bank) or not re.fullmatch("[1-9][0-9]{0,7}0", amount):
            raise ValueError("Select an available method and a multiple of N$10.")
        if db.execute("SELECT 1 FROM wallet_topups WHERE user_id=%s AND status='pending'", (uid,)).fetchone():
            raise ValueError("Please wait for the pending payment review.")
        data = details(form)
        data["destination"] = bank if method == "bank" else {"phone": PHONE}
        db.execute("""INSERT INTO wallet_requests(ref,user_id,kind,method,coins,details,state,created_at)
            VALUES(%s,%s,'deposit',%s,%s,%s,'issued',clock_timestamp())""",
            (ref, uid, method, int(amount)//10, vault.seal(ref, data)))
        return "Deposit instructions ready. Transfer once, then mark your payment sent."
    raw = form.get("coins", "")
    if not re.fullmatch("[1-9][0-9]{0,7}", raw):
        raise ValueError("Enter a whole number of coins.")
    coins = int(raw)
    balance, eligible = funds(db, uid)
    if balance <= 20 or not 2 <= coins <= eligible:
        raise ValueError("You need a balance above 20 coins and enough unspent earned coins.")
    method = "bank" if coins > 10 else "ewallet"
    data = details(form, method == "bank")
    if form.get("quote") != f"{method}:{coins}:{coins*9}":
        raise ValueError("Review the payout method and net amount first.")
    key = risk.destination_key(data)
    db.execute("SELECT pg_advisory_xact_lock(%s::bigint)",(-int(key[:15],16),))
    hold = debit_wallet(db, uid, coins, "Withdrawal reserved " + ref, "withdraw_hold", ref)
    db.execute("""INSERT INTO wallet_requests(ref,user_id,kind,method,coins,details,state,hold_id,payout_key)
              VALUES(%s,%s,'withdraw',%s,%s,%s,'held',%s,%s)""",
              (ref, uid, method, coins, vault.seal(ref, data), hold,key))
    return f"{coins} coins reserved. Net payout N${coins*9} after the N${coins} fee."


def flow(kind):
    uid = session["user_id"]
    try:
        with staff._db() as db:
            if kind == "deposit":
                expire(db)
            bank = destination(db)
            if request.method == "POST":
                # Serialize requests from multiple sessions before checking limits.
                error = vault.authenticate(db, uid, request.form)
                if error:
                    flash(error)
                else:
                    flash(create(db, uid, kind, bank))
                return redirect(request.path, 303)
            rows = history(db, uid, kind)
            balance, eligible = funds(db, uid) if kind == "withdraw" else (0, 0)
            ongoing = any(r["state"] in ("issued","held","processing") or r["status"] == "pending" for r in rows)
            earlier = db.execute("""SELECT t.id,t.amount_nad,t.status,t.reviewed_at,t.reason
                FROM wallet_topups t LEFT JOIN wallet_requests r ON r.topup_id=t.id
                WHERE t.user_id=%s AND r.ref IS NULL ORDER BY t.id DESC LIMIT 10""",
                (uid,)).fetchall() if kind=="deposit" else []
            ongoing = ongoing or any(row[2]=="pending" for row in earlier)
            server_now = db.execute("SELECT clock_timestamp()").fetchone()[0]
            for row in rows:
                if row["state"] == "issued":
                    row["info"] = vault.unseal(row["ref"], row["details"])
    except UniqueViolation:
        flash("There is already an open request. Check its status below.")
        return redirect(request.path, 303)
    except ValueError as exc:
        flash(str(exc))
        return redirect(request.path, 303)
    return render_template("vault.html", mode=kind, bank=bank, methods=METHODS, rows=rows,
                           ongoing=ongoing, earlier=earlier, deadline=deadline, server_now=server_now, balance=balance, eligible=eligible)


@bp.post("/wallet/live-rewards")
def live_rewards():
    from services.live_rewards import convert
    from services.coin_registry import InvalidCoins
    uid = session["user_id"]
    try:
        with staff._db() as db:
            error = vault.authenticate(db,uid,request.form)
            if error:
                flash(error,"error")
            else:
                expected = request.form.get("used", "")
                if not re.fullmatch(r"[0-9]{1,12}",expected):
                    return abort(400)
                convert(db,uid,int(expected))
                flash("160 Live Points converted to 40 wallet coins.","success")
    except (ValueError,InvalidCoins) as exc:
        flash(str(exc),"error")
    return redirect("/live/analytics",303)


@bp.route("/wallet/withdraw", methods=["GET","POST"])
def withdraw():
    return flow("withdraw")


@bp.post("/wallet/deposit/<ref>")
@on_timeout("/wallet/top-up")
def sent(ref):
    uid = session["user_id"]
    with staff._db() as db:
        expire(db)
        row = db.execute("""SELECT method,coins,details FROM wallet_requests WHERE user_id=%s
            AND ref=%s AND state='issued' FOR UPDATE""", (uid, ref)).fetchone()
        if not row:
            return "Deposit closed. Check status before making another payment.",409
        method, coins, blob = row
        if request.form.get("action") == "cancel":
            db.execute("UPDATE wallet_requests SET state='cancelled' WHERE ref=%s", (ref,))
        elif request.form.get("action") == "sent":
            phone = vault.unseal(ref, blob)["phone"]
            key = db.execute("""INSERT INTO wallet_topups(user_id,method,amount_nad,sender_suffix,paid_at)
                VALUES(%s,%s,%s,%s,now()) RETURNING id""", (uid, method, coins*10, phone[-4:])).fetchone()[0]
            db.execute("UPDATE wallet_requests SET state='sent',sent_at=now(),topup_id=%s WHERE ref=%s", (key, ref))
        else:
            abort(400)
    return redirect("/wallet/top-up", 303)


@bp.get("/wallet/deposit/<ref>.pdf")
def invoice(ref):
    from services.deposit_pdf import instructions
    with staff._db() as db:
        expire(db)
        with db.cursor(row_factory=dict_row) as cur:
            row = cur.execute(FIELDS + "WHERE r.ref=%s AND r.user_id=%s AND r.kind='deposit'",
                              (ref, session["user_id"])).fetchone()
    if not row:
        abort(404)
    if row["state"] != "issued":
        return "These payment instructions are closed. Check your wallet before sending money.",410
    data = vault.unseal(ref, row["details"])
    return send_file(BytesIO(instructions(row, data, METHODS[row["method"]])),
                     mimetype="application/pdf", as_attachment=True, download_name=f"NamVibe-{ref}.pdf")


@bp.app_template_filter("namtime")
def namtime(value):
    from api_routes.topup_routes import ZONE
    return value.astimezone(ZONE).strftime("%d %b %Y · %H:%M:%S CAT") if value else ""


def payout_action(db, context):
    form = request.form
    actor = context["user_id"]
    ref = form.get("ref", "")
    action = form.get("action")
    if action in ("configure", "disable"):
        from services.password_service import verify_password
        password = form.get("password", "")
        stored = db.execute("SELECT password_hash FROM users WHERE id=%s", (actor,)).fetchone()[0]
        if not password or len(password.encode()) > 72 or not verify_password(password, stored):
            abort(403)
        if action == "configure":
            db.execute("""INSERT INTO wallet_destination(details) VALUES(%s)
                ON CONFLICT(singleton) DO UPDATE SET details=excluded.details,updated_at=now()""",
                (vault.seal("bank", details(form, True)),))
        else:
            db.execute("DELETE FROM wallet_destination")
        ref = "company_bank"
    else:
        row = db.execute("""SELECT user_id,coins,state,payout_key,details FROM wallet_requests
             WHERE kind='withdraw' AND ref=%s FOR UPDATE""", (ref,)).fetchone()
        if not row or row[0] == actor:
            abort(403)
        uid, coins, state, key, blob = row
        receipt = release = None
        from services import coin_registry
        allowed = {"held": ("processing","rejected"), "processing": ("paid","rejected")}
        if action not in allowed.get(state, ()):
            abort(409)
        owned = coin_registry.checked(db,uid)
        coin_registry.check_hold(owned,uid,ref,coins)
        if action in ("processing","paid"):
            if not vault.verified(db,uid):
                raise ValueError("Current member verification required. Pause payout and reconcile any prior transfer.")
            if risk.destination_key(vault.unseal(ref,blob))!=key:
                raise coin_registry.InvalidCoins(uid,"Payout destination mismatch")
            risk.review_destination(db,uid,key,ref,actor,form)
        if action == "rejected":
            if form.get("unpaid") != "yes":
                abort(400)
            release = credit_wallet(db, uid, coins, "Withdrawal returned " + ref, "withdraw_release", ref)
        elif action == "paid":
            if form.get("net") != str(coins*9) or form.get("confirmed") != "yes":
                raise ValueError("Check the provider transaction ID and net payout amount.")
            receipt = risk.receipt_digest(db,form.get("receipt","").strip())
            coin_registry.release(db,owned,uid,ref,coins,spent=True)
        db.execute("""UPDATE wallet_requests SET reviewer=%s,reviewed_at=now(),state=%s,
                       release_id=%s,payout_hash=%s WHERE ref=%s""", (actor,action,release,receipt,ref))
    staff.audit.write_event(db, actor_staff_id=context["staff_id"], actor_user_id=actor,
                            action="wallet." + action, target_type="wallet_request",
                            target_id=ref, request_ip=request.remote_addr)


@bp.route("/admin/finance/payouts", methods=["GET","POST"])
def payouts():
    context, denied = staff._require_owner()
    if denied:
        return denied
    try:
        with staff._db() as db:
            if request.method == "POST":
                payout_action(db, context)
                flash("Finance records updated.")
                return redirect(request.path, 303)
            bank = destination(db)
            with db.cursor(row_factory=dict_row) as cur:
                rows = cur.execute(FIELDS + """WHERE r.kind='withdraw' AND r.state IN ('held','processing')
                    ORDER BY r.created_at""").fetchall()
                for r in rows:
                    r["matches"] = risk.linked(db,r["user_id"],r["payout_key"])
                    r["paused"] = not r["payout_key"] or not vault.verified(db,r["user_id"]) or bool(
                        db.execute("SELECT 1 FROM wallet_incidents WHERE holder=%s AND cleared_at IS NULL",
                                   (r["user_id"],)).fetchone())
                    if r["state"] == "processing" and not r["paused"]:
                        info = vault.unseal(r["ref"],r["details"])
                        if risk.destination_key(info)!=r["payout_key"]:
                            r["paused"]=True
                        else:
                            r["info"]=info
                rows += cur.execute(FIELDS + """WHERE r.kind='withdraw' AND r.state IN ('paid','rejected')
                    ORDER BY r.reviewed_at DESC LIMIT 30""").fetchall()
        return render_template("vault.html", mode="admin", rows=rows, bank=bank, methods=METHODS)
    except ValueError as exc:
        flash(str(exc))
    except UniqueViolation:
        flash("This payout ID has already been recorded. Check the transfer before proceeding.")
    return redirect(request.path, 303)
