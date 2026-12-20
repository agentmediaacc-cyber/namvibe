"""Private, server-authoritative Ludo tables shared by all app workers."""
import secrets
import time

from flask import Blueprint, abort, redirect, render_template, request, session
from psycopg.types.json import Jsonb

from api_routes.profile_routes import _rate_check
from api_routes.staff_admin_routes import _db
from services.authz_service import feature_access
from services import ludo

bp = Blueprint("ludo", __name__)
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RECENT = "updated_at > clock_timestamp()-interval '12 hours'"


def valid(code):
    return len(code)==8 and all(c in ALPHABET for c in code)


@bp.after_request
def private(response):
    response.headers["Cache-Control"]="private, no-store"
    return response


def game_setup_gate(uid, game_name):
    """Render the authoritative account gate before loading interactive table assets."""
    with _db() as db:
        allowed, _, state = feature_access(db, uid)
    if allowed:
        return None
    return render_template("engagement/game_setup.html", game_name=game_name,
                           setup_path=state.get("next_path") or "/profile/setup",
                           restricted=state.get("state") == "RESTRICTED")


@bp.get("/games/ludo")
@bp.get("/games/ludo/<code>")
def table(code=""):
    if code and not valid(code):
        abort(404)
    if not session.get("user_id"):
        return redirect("/auth/login?next="+request.path)
    gate = game_setup_gate(session["user_id"], "Ludo Live")
    return gate if gate is not None else render_template("engagement/ludo.html",code=code)


def can_share(db,uid,members):
    return not db.execute("""SELECT 1 FROM profile_blocked
        WHERE (blocker_id=%s AND blocked_id=ANY(%s))
           OR (blocked_id=%s AND blocker_id=ANY(%s)) LIMIT 1""",
        (uid,members,uid,members)).fetchone()


def require_member(db):
    uid=session.get("user_id")
    if not uid:
        abort(401)
    if not feature_access(db,uid)[0]:
        raise ludo.RuleError("Complete your account setup to play Ludo.")
    return uid


@bp.errorhandler(ludo.RuleError)
def rejected(error):
    return {"error":str(error)},400


@bp.route("/api/ludo",methods=["GET","POST"])
def lobby():
    with _db() as db:
        uid=require_member(db)
        if request.method=="POST":
            if not _rate_check("ludo-create",6,60):
                abort(429)
            g=ludo.new_game(4)
            bots=request.form.get("bots","0")
            if bots not in ("0","1","2","3"):
                raise ludo.RuleError("Invalid player count.")
            if bots!="0":
                ludo.solo(g,int(bots),request.form.get("level","smart"),int(time.time()))
            db.execute("DELETE FROM ludo_rooms WHERE updated_at < clock_timestamp()-interval '12 hours'")
            code="".join(secrets.choice(ALPHABET) for _ in range(8))
            db.execute("INSERT INTO ludo_rooms(code,public,members,game) VALUES(%s,%s,%s,%s)",
                       (code,bots=="0" and request.form.get("open")=="yes",[uid],Jsonb(g)))
            return {"code":code},201
        rooms=db.execute(f"""SELECT r.code,u.username,r.game->>'phase',
            CASE WHEN r.game->>'phase'='waiting' THEN '4' ELSE r.game->>'pieces' END,
            cardinality(r.members),%s=ANY(r.members),r.public,r.game->>'bots'
            FROM ludo_rooms r JOIN users u ON u.id=r.members[1]
            WHERE r.{RECENT} AND (%s=ANY(r.members) OR
                (r.public AND r.game->>'phase'='waiting' AND cardinality(r.members)<4
                 AND r.updated_at>clock_timestamp()-interval '15 minutes'))
            AND NOT EXISTS (SELECT 1 FROM profile_blocked WHERE
                (blocker_id=%s AND blocked_id=ANY(r.members)) OR (blocked_id=%s AND blocker_id=ANY(r.members)))
            ORDER BY 6 DESC,r.updated_at DESC LIMIT 30""",(uid,uid,uid,uid)).fetchall()
        stats=db.execute("""SELECT solo,count(*),count(*) FILTER (WHERE won)
            FROM ludo_results WHERE user_id=%s GROUP BY solo""",(uid,)).fetchall()
        leaders=db.execute("""SELECT u.username,count(*) FILTER (WHERE r.won),count(*)
            FROM ludo_results r JOIN users u ON u.id=r.user_id
            WHERE NOT r.solo GROUP BY u.id,u.username
            ORDER BY 2 DESC,3 ASC,u.id LIMIT 20""").fetchall()
        history=db.execute("""SELECT won,solo,pieces,finished_at::text FROM ludo_results
            WHERE user_id=%s ORDER BY finished_at DESC LIMIT 20""",(uid,)).fetchall()
        return {"rooms":rooms,"stats":stats,"leaders":leaders,"history":history}


def snapshot(db,uid,code,members,g,public):
    names=dict(db.execute("SELECT id,username FROM users WHERE id=ANY(%s)",(members,)).fetchall())
    return dict(g,code=code,public=public,me=members.index(uid),now=int(time.time()),
                legal=ludo.legal(g),names=[names.get(i,"Former player") for i in members]+list(ludo.RIVALS[:g.get("bots",0)]))


@bp.route("/api/ludo/<code>",methods=["GET","POST"])
def room(code):
    if not valid(code):
        abort(404)
    write=request.method=="POST"
    action=request.form.get("action","") if write else ""
    if write and not _rate_check("ludo-actions",100,60):
        abort(429)
    with _db() as db:
        uid=require_member(db)
        row=db.execute(f"""SELECT members,game,public FROM ludo_rooms
            WHERE code=%s AND {RECENT}""" + (" FOR UPDATE" if write else ""),(code,)).fetchone()
        if not row:
            return {"error":"Room not found or expired."},404
        members,g,public=row
        if not can_share(db,uid,members):
            return {"error":"This room is unavailable."},403
        now=int(time.time())
        phase=g["phase"]
        if phase=="waiting":
            g["pieces"]=4
        solo=g.get("bots",0)
        if solo and uid not in members:
            abort(403)
        if uid not in members:
            if g["phase"]!="waiting" or len(members)>=4:
                return {"error":"The table is full or the game has started."},409
            if not write:
                return {"join":True,"pieces":g["pieces"],"count":len(members)}
            if action!="join":
                abort(403)
            members.append(uid)
        elif not write or action=="join":
            return snapshot(db,uid,code,members,g,public)
        else:
            seat=members.index(uid)
            phase=g["phase"]
            name=db.execute("SELECT username FROM users WHERE id=%s",(uid,)).fetchone()[0]
            expected=request.form.get("revision",-1,type=int)
            # Rematch votes commute. Accept votes on the same finish screen
            # even when another player voted during the last poll interval.
            same_finish=(phase=="finished" and action=="again" and
                         g["revision"]-len(g["again"])<=expected<=g["revision"])
            if solo and action=="leave":
                db.execute("DELETE FROM ludo_rooms WHERE code=%s",(code,))
                return {"left":True}
            if action=="chat":
                msg=" ".join(request.form.get("message","").split())
                if not 1<=len(msg)<=160 or not _rate_check("ludo-chat",18,30):
                    raise ludo.RuleError("Send a short message and give others time to reply.")
                g["messages"]=(g["messages"]+[[name,msg]])[-40:]
            elif action=="leave" and phase=="waiting":
                members.remove(uid)
                if not members:
                    db.execute("DELETE FROM ludo_rooms WHERE code=%s",(code,))
                    return {"left":True}
                g["messages"]=[]
            elif action=="leave" and phase=="playing":
                ludo.forfeit(g,seat,now)
                g["event"]=name+" left the race"
            elif action=="timeout" and expected!=g["revision"]:
                return snapshot(db,uid,code,members,g,public)
            elif expected!=g["revision"] and not same_finish:
                return {"error":"Table changed. Check the latest turn."},409
            elif action=="auto":
                ludo.auto_play(g,now)
                ludo.react(g)
            elif (not solo or action=="timeout") and ludo.timeout(g,now):
                pass
            elif action=="timeout":
                return snapshot(db,uid,code,members,g,public)
            elif action=="start" and phase=="waiting" and seat==0:
                ludo.start(g,len(members),now)
            elif action=="again" and phase=="finished":
                if seat in g["again"]:
                    return snapshot(db,uid,code,members,g,public)
                g["again"].append(seat)
                if len(g["again"])==len(members):
                    g["pieces"]=4
                    ludo.start(g,len(members)+solo,now)
            elif action in ("roll","move"):
                ludo.human_play(g,seat,action,request.form.get("piece",type=int),now)
                g["event"]=name+" · "+g["event"]
                ludo.react(g)
            else:
                raise ludo.RuleError("That action is unavailable.")
        if action!="chat":
            g["revision"]+=1
        if g["phase"]=="finished" and action!="chat" and phase=="playing":
            for i,member in enumerate(members):
                db.execute("""INSERT INTO ludo_results(room_code,finish_revision,user_id,won,solo,pieces)
                    VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (code,g["revision"],member,i==g["winner"],bool(solo),g["pieces"]))
        db.execute("""UPDATE ludo_rooms SET members=%s,game=%s,updated_at=clock_timestamp()
            WHERE code=%s""",(members,Jsonb(g),code))
        if action=="leave":
            return {"left":True}
        return snapshot(db,uid,code,members,g,public)
