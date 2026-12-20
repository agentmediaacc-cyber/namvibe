"""Member-only Omulongo tables."""
import json
import secrets
import time
from datetime import timedelta
from flask import Blueprint,abort,redirect,render_template,request,session
from psycopg.types.json import Jsonb
from api_routes.ludo_routes import ALPHABET, RECENT, valid, private, can_share, game_setup_gate
from api_routes.staff_admin_routes import _db
from api_routes.profile_routes import _rate_check
from services.authz_service import feature_access
from services import omulongo as cards

bp=Blueprint("omulongo",__name__)
bp.after_request(private)
EMOTES=("👏","🔥","😂","💛","😮","🤝")


@bp.get("/games/omulongo")
@bp.get("/games/omulongo/<code>")
def page(code=""):
    if code and not valid(code):
        abort(404)
    if not session.get("user_id"):
        return redirect("/auth/login?next="+request.path)
    gate = game_setup_gate(session["user_id"], "Omulongo Live")
    return gate if gate is not None else render_template("engagement/omulongo.html",code=code,emotes=EMOTES)


@bp.errorhandler(cards.RuleError)
def invalid(e):
    return {"error":str(e)},400


def member(db):
    uid=session.get("user_id")
    if not uid:
        abort(401)
    cards.check(feature_access(db,uid)[0],"Complete your account setup first.")
    return uid


@bp.route("/api/omulongo",methods=["GET","POST"])
def lobby():
    with _db() as db:
        uid=member(db)
        if request.method=="POST":
            if not _rate_check("omulongo-create",10,60):
                abort(429)
            mode=request.form.get("mode")
            cards.check(mode in ("private","public","ai"),"Choose a table.")
            size=request.form.get("size",type=int)
            cards.check(size in (2,4),"Choose 2 or 4 players.")
            g=cards.new(size,size-1 if mode=="ai" else 0)
            if g["bots"]:
                cards.start(g,int(time.time()))
            code="".join(secrets.choice(ALPHABET) for _ in range(8))
            db.execute("DELETE FROM omulongo_rooms WHERE updated_at<now()-interval '12 hours'")
            db.execute("INSERT INTO omulongo_rooms(code,public,members,game) VALUES(%s,%s,%s,%s)",
                       (code,mode=="public",[uid],Jsonb(g)))
            return {"code":code},201
        rooms=db.execute(f"""SELECT r.code,u.username,r.game->>'phase',cardinality(r.members),
            %s=ANY(r.members),r.game->>'size',r.game->'bots' FROM omulongo_rooms r JOIN users u ON u.id=r.members[1]
            WHERE r.{RECENT} AND ((%s=ANY(r.members) AND NOT
              (r.game->'out' @> to_jsonb(ARRAY[array_position(r.members,%s)-1])))
            OR (r.public AND r.game->>'phase'='waiting' AND cardinality(r.members)<(r.game->>'size')::int
                AND r.updated_at>now()-interval '15 minutes'))
            AND NOT EXISTS(SELECT 1 FROM profile_blocked WHERE
            (blocker_id=%s AND blocked_id=ANY(r.members)) OR (blocked_id=%s AND blocker_id=ANY(r.members)))
            ORDER BY 5 DESC,r.updated_at DESC LIMIT 25""",(uid,)*5).fetchall()
        return {"rooms":rooms}


@bp.get("/api/omulongo/standings")
def standings():
    with _db() as db:
        uid=member(db)
        rows=db.execute("""SELECT u.username,count(*) FILTER(WHERE result='win'),sum(points)
            FROM omulongo_results r JOIN users u ON u.id=r.user_id
            WHERE r.finished_at>=date_trunc('week',now() AT TIME ZONE 'Africa/Windhoek')
              AT TIME ZONE 'Africa/Windhoek'
            AND NOT EXISTS(SELECT 1 FROM profile_blocked WHERE
              (blocker_id=%s AND blocked_id=u.id) OR (blocked_id=%s AND blocker_id=u.id))
            GROUP BY u.id,u.username ORDER BY 2 DESC,3 DESC,u.id LIMIT 10""",(uid,uid)).fetchall()
        return {"leaders":rows}


def audio_pass(g,uid,seat):
    from services import livekit_service as lk
    from livekit.api import AccessToken
    from livekit.api.access_token import VideoGrants
    cards.check(not g["bots"] and g["phase"] in ("playing","support","parking"),"Voice is available during member rounds.")
    cards.check(lk.is_configured(),"Voice is unavailable.")
    grant=VideoGrants(room_join=True,room="omulongo-"+g["match"]+"-"+str(len(g["out"])),
                      can_publish=True,can_subscribe=True,can_publish_data=False,
                      can_publish_sources=["microphone"],can_update_own_metadata=False)
    token=(AccessToken(lk._LIVEKIT_API_KEY,lk._LIVEKIT_API_SECRET)
           .with_identity("seat-"+str(seat+1)).with_name("Seat "+str(seat+1))
           .with_grants(grant).with_ttl(timedelta(seconds=90)).to_jwt())
    return {"url":lk.get_ws_url(),"token":token}


@bp.route("/api/omulongo/<code>",methods=["GET","POST"])
def room(code):
    if not valid(code):
        abort(404)
    write=request.method=="POST"
    action=request.form.get("action") if write else None
    with _db() as db:
        uid=member(db)
        if write and not _rate_check("omulongo-move",120,60):
            abort(429)
        row=db.execute(f"SELECT members,game FROM omulongo_rooms WHERE code=%s AND {RECENT}"
                       +(" FOR UPDATE" if write else ""),(code,)).fetchone()
        cards.check(row,"Table closed or expired.")
        members,g=row
        if not can_share(db,uid,members):
            abort(403)
        now=int(time.time())
        before=g["phase"]
        changed=False
        if uid not in members:
            if before!="waiting" or len(members)>=g["size"] or g["bots"]:
                abort(403)
            if not write:
                return {"join":True,"count":len(members),"size":g["size"]}
            cards.check(action=="join","Join the table first.")
            members.append(uid)
            changed=True
        else:
            seat=members.index(uid)
            if seat in g["out"]:
                abort(403)
            if action=="voice":
                return audio_pass(g,uid,seat)
            if action in ("ask","vote"):
                cards.check(before in ("waiting","finished") and not g["bots"]
                            and len(members)==g["size"],"Wait for all seats to fill.")
                cards.check(request.form.get("round",type=int)==g["round"],"That round ended.")
                if action=="ask":
                    g["asked"]=seat
                else:
                    choice=request.form.get("seat",type=int)
                    cards.check(choice in cards.opening(g)["choices"],"Choose an eligible opener.")
                    g.setdefault("votes",{})[str(seat)]=choice
                changed=True
            elif action=="react":
                symbol=request.form.get("symbol")
                cards.check(symbol in EMOTES and _rate_check("omulongo-emoji",20,30),"Try again shortly.")
                g["reaction"]=[seat,symbol,now]
                changed=True
            elif action=="leave" and (before=="waiting" or g["bots"]):
                members.remove(uid)
                if not members:
                    db.execute("DELETE FROM omulongo_rooms WHERE code=%s",(code,))
                    return {"left":True}
                g.pop("reaction",None)
                changed=True
            elif action=="again" and before=="finished":
                cards.check(not g["out"] and request.form.get("round",type=int)==g["round"],"Open a new table.")
                if seat not in g["again"]:
                    g["again"].append(seat)
                    changed=True
                if len(g["again"])==len(members):
                    g["round"]+=1
                    cards.start(g,now)
            elif write and action!="join":
                if request.form.get("revision",type=int)!=g["revision"]:
                    if action!="tick":
                        return {"error":"Turn changed. Check your hand."},409
                elif action=="start":
                    cards.check(seat==0 and before=="waiting","Only the host can deal a new table.")
                    cards.check(len(members)==g["size"],"Wait until all seats are filled.")
                    cards.start(g,now)
                    changed=True
                elif action=="partner":
                    target=request.form.get("seat",type=int)
                    cards.check(seat==0 and before=="waiting" and g["size"]==4 and
                                len(members)>=3 and target in range(1,len(members)),"Choose a seated partner.")
                    members[2],members[target]=members[target],members[2]
                    g.pop("reaction",None)
                    changed=True
                elif action=="leave":
                    raise cards.RuleError("Use Lobby to leave the screen. Timed turns keep playing.")
                else:
                    try:
                        move=json.loads(request.form.get("move","{}"))
                    except (ValueError,RecursionError):
                        raise cards.RuleError("Invalid move.")
                    cards.check(isinstance(move,dict),"Invalid move.")
                    move["action"]=action
                    changed=cards.act(g,seat,move,now)
        if changed:
            if before=="waiting" and action in ("leave","join","partner"):
                g.update(asked=None,votes={})
            if action!="react":
                g["revision"]+=1
            if before in ("playing","support","parking") and g["phase"]=="finished" and not g["bots"]:
                for i,player in enumerate(members):
                    pts=g["result"][i%2]["total"]
                    other=g["result"][1-i%2]["total"]
                    result="win" if pts>other else "draw" if pts==other else "loss"
                    db.execute("""INSERT INTO omulongo_results(match_id,user_id,points,result)
                        VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (g["match"],player,pts,result))
            db.execute("UPDATE omulongo_rooms SET members=%s,game=%s,updated_at=now() WHERE code=%s",
                       (members,Jsonb(g),code))
        if action=="leave":
            return {"left":True}
        names=dict(db.execute("SELECT id,username FROM users WHERE id=ANY(%s)",(members,)).fetchall())
        return cards.view(g,members.index(uid),[names.get(i,"Member") for i in members]+
                          [f"AI {i+1}" for i in range(g["bots"])],now)


@bp.get("/api/omulongo/<code>/photos")
def photos(code):
    from services.media_service import get_profile_avatar_url
    if not valid(code):
        abort(404)
    with _db() as db:
        uid=member(db)
        row=db.execute(f"SELECT members FROM omulongo_rooms WHERE code=%s AND {RECENT}",(code,)).fetchone()
        if not row or uid not in row[0] or not can_share(db,uid,row[0]):
            abort(403)
        return {"photos":[get_profile_avatar_url(db,i,viewer_id=uid) for i in row[0]]}
