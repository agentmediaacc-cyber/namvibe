"""Member tables for Snakes & Ladders."""
import secrets
import time
from flask import Blueprint, abort, redirect, render_template, request, session
from psycopg.types.json import Jsonb
from api_routes.ludo_routes import ALPHABET, RECENT, valid, private, can_share
from api_routes.profile_routes import _rate_check
from api_routes.staff_admin_routes import _db
from services.authz_service import feature_access
from services import snakes

bp = Blueprint("snakes", __name__)
bp.after_request(private)


@bp.get("/games/snakes")
@bp.get("/games/snakes/<code>")
def page(code=""):
    if code and not valid(code):
        abort(404)
    if not session.get("user_id"):
        return redirect("/auth/login?next="+request.path)
    return render_template("engagement/snakes.html", code=code, jumps=snakes.JUMPS)


@bp.errorhandler(snakes.RuleError)
def rejected(err):
    return {"error":str(err)},400


def member(db):
    uid=session.get("user_id")
    if not uid:
        abort(401)
    if not feature_access(db,uid)[0]:
        raise snakes.RuleError("Complete your account setup to play.")
    return uid


@bp.route("/api/snakes",methods=["GET","POST"])
def lobby():
    with _db() as db:
        uid=member(db)
        if request.method=="POST":
            if not _rate_check("snakes-create",10,60):
                abort(429)
            mode=request.form.get("mode")
            if mode not in ("solo","private","public"):
                raise snakes.RuleError("Choose a game mode.")
            code="".join(secrets.choice(ALPHABET) for _ in range(8))
            g=snakes.new(mode=="solo",int(time.time()))
            db.execute("DELETE FROM snakes_rooms WHERE updated_at < clock_timestamp()-interval '12 hours'")
            db.execute("INSERT INTO snakes_rooms(code,public,members,game) VALUES(%s,%s,%s,%s)",
                       (code,mode=="public",[uid],Jsonb(g)))
            return {"code":code},201
        rows=db.execute(f"""SELECT r.code,u.username,r.game->>'phase',cardinality(r.members),
            %s=ANY(r.members),r.public,r.game->'solo'
            FROM snakes_rooms r JOIN users u ON u.id=r.members[1]
            WHERE r.{RECENT} AND ((%s=ANY(r.members) AND NOT
              (r.game->'out' @> to_jsonb(ARRAY[array_position(r.members,%s)-1])))
            OR (r.public AND r.game->>'phase'='waiting' AND cardinality(r.members)<4
                AND r.updated_at>clock_timestamp()-interval '15 minutes'))
            AND NOT EXISTS(SELECT 1 FROM profile_blocked WHERE
              (blocker_id=%s AND blocked_id=ANY(r.members)) OR
              (blocked_id=%s AND blocker_id=ANY(r.members)))
            ORDER BY 5 DESC,r.updated_at DESC LIMIT 30""",(uid,)*5).fetchall()
        return {"rooms":rows}


@bp.route("/api/snakes/<code>",methods=["GET","POST"])
def room(code):
    if not valid(code):
        abort(404)
    write=request.method=="POST"
    action=request.form.get("action") if write else None
    with _db() as db:
        uid=member(db)
        if write and not _rate_check("snakes-turn",100,60):
            abort(429)
        row=db.execute(f"SELECT members,game,public FROM snakes_rooms WHERE code=%s AND {RECENT}"
                       +(" FOR UPDATE" if write else ""),(code,)).fetchone()
        if not row:
            return {"error":"Table expired or closed."},404
        members,g,public=row
        if not can_share(db,uid,members):
            abort(403)
        now=int(time.time())
        if uid not in members:
            if g["solo"] or len(members)>=4 or g["phase"]!="waiting":
                return {"error":"This table is private, full or already started."},403
            if not write:
                return {"join":True,"count":len(members)}
            if action!="join":
                abort(403)
            members.append(uid)
            g["positions"].append(1)
            g["rolls"].append(0)
            changed=True
        else:
            seat=members.index(uid)
            if seat in g["out"]:
                abort(403)
            changed=False
            if action=="leave" and (g["solo"] or g["phase"]=="waiting"):
                members.pop(seat)
                if not members:
                    db.execute("DELETE FROM snakes_rooms WHERE code=%s",(code,))
                    return {"left":True}
                g["positions"].pop(seat)
                g["rolls"].pop(seat)
                changed=True
            elif write and action!="join":
                if request.form.get("revision",type=int)!=g["revision"]:
                    return {"error":"Table updated. Check the latest turn."},409
                changed=snakes.act(g,seat,action,now)
        if changed:
            g["revision"]+=1
            db.execute("""UPDATE snakes_rooms SET members=%s,game=%s,updated_at=clock_timestamp()
                WHERE code=%s""",(members,Jsonb(g),code))
        if action=="leave":
            return {"left":True}
        names=dict(db.execute("SELECT id,username FROM users WHERE id=ANY(%s)",(members,)).fetchall())
        return dict(g,me=members.index(uid),names=[names.get(i,"Member") for i in members],
                    public=public,now=now)
