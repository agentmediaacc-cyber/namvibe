"""National Pink Friday casting, live rounds and voluntary dating introductions."""
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, session)

from api_routes.staff_admin_routes import _db, _require_owner
from api_routes.profile_routes import _rate_check
from api_routes.dating_routes import blocked
from services.admin_audit_service import write_event
from services.authz_service import feature_access
from services.dating_compatibility import compatible
from services.dating_policy import eligible
from services.dating_settings import load
from services.notification_service import create_notification

bp = Blueprint("pink", __name__)
ZONE = ZoneInfo("Africa/Windhoek")
REGIONS = ("Erongo", "Hardap", "ǁKharas", "Kavango East", "Kavango West", "Khomas",
           "Kunene", "Ohangwena", "Omaheke", "Omusati", "Oshana", "Oshikoto",
           "Otjozondjupa", "Zambezi")
VIDEO = """s.status='live' AND s.deleted_at IS NULL AND p.video
           AND p.checked_at > now()-interval '35 seconds'"""


def current(db, lock=False):
    row = db.execute(f"""SELECT f.id,f.season,f.episode,f.phase,f.starts_at,f.stream_id,
        coalesce(({VIDEO}),false),s.user_id FROM pink_friday f
        LEFT JOIN live_streams s ON s.id=f.stream_id
        LEFT JOIN live_host_progress p ON p.stream_id=s.id
        ORDER BY f.id DESC LIMIT 1""" + (" FOR UPDATE OF f" if lock else "")).fetchone()
    if not row:
        abort(503)
    show = dict(zip(("id","season","episode","phase","date","stream","video","host"),row))
    show["on"] = show["phase"] == "live" and show["video"]
    show["date"] = row[4].astimezone(ZONE) if row[4] else None
    return show


def profile(db, uid):
    if not uid or not feature_access(db,uid)[0]:
        return None
    record = load(db,uid)
    return record if eligible(record) else None


def entry(db, show, uid):
    if not uid:
        return None
    row = db.execute("""SELECT role,confirmed,decision,region FROM pink_entries
        WHERE show_id=%s AND user_id=%s""",(show["id"],uid)).fetchone()
    return dict(zip(("role","confirmed","decision","region"),row)) if row else None


def lineup(db, show):
    return db.execute("""SELECT u.id,u.username,e.region,e.role,e.confirmed,e.decision
        FROM pink_entries e JOIN users u ON u.id=e.user_id
        WHERE show_id=%s AND role IN ('lead','player') ORDER BY role,submitted_at""",
        (show["id"],)).fetchall()


def notify(db,uid,title):
    create_notification(db,uid,"system",title,link_url="/pink-friday")


def check_show(show):
    if request.form.get("show",type=int) != show["id"]:
        abort(409)


@bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/pink-friday")
def page():
    uid = session.get("user_id")
    with _db() as db:
        show = current(db)
        mine = entry(db,show,uid)
        ready = bool(profile(db,uid)) if not mine and show["phase"]=="casting" else False
        matches = []
        if uid:
            # Only the lead can initiate after a player explicitly kept the balloon.
            rows = db.execute("""SELECT DISTINCT e.user_id,u.username FROM pink_entries e
                JOIN pink_friday f ON f.id=e.show_id JOIN users u ON u.id=e.user_id
                JOIN pink_entries lead ON lead.show_id=f.id
                WHERE f.phase='closed' AND e.role='player' AND e.decision='keep'
                AND lead.role='lead' AND lead.user_id=%s AND lead.confirmed AND e.confirmed
                ORDER BY e.user_id DESC LIMIT 30""",(uid,)).fetchall()
            own = profile(db,uid) if rows else None
            for other,name in rows:
                if own and not blocked(db,uid,other) and compatible(own,profile(db,other)):
                    state = db.execute("""SELECT status,sender_id FROM dating_interests
                        WHERE ((sender_id=%s AND recipient_id=%s) OR (recipient_id=%s AND sender_id=%s))
                        AND status IN ('pending','accepted') LIMIT 1""",(uid,other,uid,other)).fetchone()
                    matches.append((other,name,state))
    return render_template("pink/show.html", show=show, mine=mine, ready=ready,
                           regions=REGIONS, uid=uid, matches=matches)


@bp.get("/pink-friday/status")
def status():
    uid = session.get("user_id")
    sid = request.args.get("stream",type=int)
    with _db() as db:
        show = current(db)
        if request.args.get("card"):
            return {"on":show["on"],"phase":show["phase"],"season":show["season"],
                    "episode":show["episode"],"date":show["date"].strftime("%d %b · %H:%M CAT") if show["date"] else None}
        if sid and (show["stream"]!=sid or show["phase"]!="live"):
            return "",204
        people = lineup(db,show) if show["on"] else []
        mine = entry(db,show,uid)
        if uid and people:
            muted = {x[0] for x in db.execute("""SELECT CASE WHEN blocker_id=%s THEN blocked_id ELSE blocker_id END
                      FROM profile_blocked WHERE blocker_id=%s OR blocked_id=%s""",(uid,uid,uid))}
            people = [x for x in people if x[0] not in muted]
        html = render_template("pink/board.html",show=show,people=people,mine=mine,uid=uid,embedded=bool(sid))
        if uid:
            return {"html":html,"key":[show["id"],show["phase"],show["on"],mine and mine["role"],mine and mine["confirmed"]]}
        return {"html":html,"key":[show["id"],show["phase"],show["on"],None,None]}


@bp.post("/pink-friday")
def participate():
    uid=session.get("user_id")
    if not uid:
        abort(401)
    if not _rate_check("pink",20,60):
        abort(429)
    action = request.form.get("action")
    with _db() as db:
        show=current(db,True)
        check_show(show)
        args=(show["id"],uid)
        mine=entry(db,show,uid)
        if action=="withdraw" and mine:
            db.execute("DELETE FROM pink_entries WHERE show_id=%s AND user_id=%s",args)
            message="Your entry was removed."
        elif action=="apply" and not mine and show["phase"]=="casting":
            region=request.form.get("region")
            intro=request.form.get("intro","").strip()
            if region not in REGIONS or not 1<=len(intro)<=180 or request.form.get("consent")!="yes":
                abort(400)
            if not profile(db,uid):
                abort(403)
            db.execute("INSERT INTO pink_entries(show_id,user_id,region,introduction) VALUES(%s,%s,%s,%s)",
                       (*args,region,intro))
            message="Application received. Watch your notifications for an invitation."
        elif action=="confirm" and show["phase"]=="casting" and mine and mine["role"] in ("lead","player"):
            if not profile(db,uid) or request.form.get("consent")!="yes":
                abort(403)
            db.execute("UPDATE pink_entries SET confirmed=true WHERE show_id=%s AND user_id=%s",args)
            message="You’re on the lineup. Join the broadcast when it starts."
        elif action in ("pop","keep"):
            if not show["on"] or not mine or not mine["confirmed"] or mine["role"]!="player" or not profile(db,uid):
                abort(403)
            if mine["decision"]=="pop":
                abort(409)
            db.execute("UPDATE pink_entries SET decision=%s WHERE show_id=%s AND user_id=%s",(action,*args))
            return {"ok":True}
        else:
            abort(409)
    flash(message)
    return redirect("/pink-friday",303)


def cast_valid(db,show,host):
    people=lineup(db,show)
    if not 2<=len(people)<=6 or people[0][3]!="lead" or not all(p[4] for p in people):
        return False
    checked=[host]
    lead=profile(db,people[0][0])
    if not lead:
        return False
    for uid,_,_,role,_,_ in people:
        if uid in checked or any(blocked(db,uid,x) for x in checked):
            return False
        if role=="player" and not compatible(lead,profile(db,uid)):
            return False
        checked.append(uid)
    return True


def run_action(db, show, uid):
    check_show(show)
    action=request.form.get("action")
    sid=show["id"]
    phase=show["phase"]
    if action=="schedule" and phase=="casting":
        date=datetime.strptime(request.form.get("date",""),"%Y-%m-%dT%H:%M").replace(tzinfo=ZONE)
        if date.weekday()!=4 or date<=datetime.now(ZONE):
            raise ValueError("Choose a future Friday in Windhoek time.")
        db.execute("UPDATE pink_friday SET starts_at=%s WHERE id=%s",(date,sid))
    elif action in ("lead","player","declined","applicant") and phase=="casting":
        target=request.form.get("target",type=int)
        old=entry(db,show,target)
        if not old or old["role"]==action:
            abort(409)
        if action in ("lead","player"):
            if uid==target or not profile(db,target) or blocked(db,uid,target):
                raise ValueError("This member cannot join this lineup.")
            cast=[r for r in lineup(db,show) if r[0]!=target]
            if any(blocked(db,target,r[0]) for r in cast):
                raise ValueError("Choose a different lineup to respect member privacy.")
            if action=="lead" and any(r[3]=="lead" for r in cast):
                raise ValueError("Return the previous lead to the applicant list first.")
            if action=="player" and sum(r[3]=="player" for r in cast)>=5:
                raise ValueError("The five balloon spots are full.")
            for person in cast:
                if action!=person[3] and not compatible(profile(db,target),profile(db,person[0])):
                    raise ValueError("These members’ Dating preferences do not match.")
        db.execute("UPDATE pink_entries SET role=%s,confirmed=false WHERE show_id=%s AND user_id=%s",
                   (action,sid,target))
        notify(db,target,"Pink Friday · "+("You’re invited! Confirm your place." if action in ("player","lead") else "Your application status changed."))
    elif action=="start" and phase in ("casting","live"):
        stream=request.form.get("stream",type=int)
        active=db.execute(f"""SELECT s.id FROM live_streams s JOIN live_host_progress p ON p.stream_id=s.id
            WHERE s.id=%s AND s.user_id=%s AND s.allow_requests AND {VIDEO} FOR SHARE OF s""",
            (stream,uid)).fetchone()
        if not active:
            raise ValueError("Start your own show with guest requests on. Keep the host camera on and wait for video confirmation.")
        if not show["date"] or show["date"].date()!=datetime.now(ZONE).date() or show["date"]>datetime.now(ZONE):
            raise ValueError("Start on the scheduled Friday at or after the announced time.")
        if not cast_valid(db,show,uid):
            raise ValueError("Confirm one lead and one to five compatible players. Check every invitation was accepted.")
        db.execute("UPDATE pink_friday SET phase='live',stream_id=%s WHERE id=%s",(stream,sid))
        for person in lineup(db,show):
            notify(db,person[0],"Pink Friday is on air. Join your round.")
    elif action=="close" and phase!="closed":
        db.execute("UPDATE pink_friday SET phase='closed' WHERE id=%s",(sid,))
        for person in lineup(db,show):
            notify(db,person[0],"Pink Friday has closed. Check your event page.")
    elif action in ("next","season") and phase=="closed":
        fresh=action=="season"
        db.execute("INSERT INTO pink_friday(season,episode) VALUES(%s,%s)",
                   (show["season"]+int(fresh),1 if fresh else show["episode"]+1))
    else:
        abort(409)
    return action


@bp.route("/admin/pink-friday",methods=["GET","POST"])
def manage():
    ctx,denied=_require_owner()
    if denied:
        return denied
    uid=ctx["user_id"]
    if request.method=="POST":
        try:
            with _db() as db:
                show=current(db,True)
                action=run_action(db,show,uid)
                write_event(db,actor_staff_id=ctx["staff_id"],actor_user_id=uid,
                            action="pink."+action,target_type="pink_friday",target_id=show["id"])
            flash("Pink Friday updated.")
        except ValueError as e:
            flash(str(e) if request.form.get("date") is None or str(e).startswith("Choose") else "Choose a future Friday.")
        return redirect("/admin/pink-friday",303)
    page=max(1,min(100000,request.args.get("page",1,type=int)))
    with _db() as db:
        show=current(db)
        rows=db.execute("""SELECT u.id,u.username,e.region,e.introduction,e.role,e.confirmed
            FROM pink_entries e JOIN users u ON u.id=e.user_id WHERE show_id=%s
            ORDER BY CASE role WHEN 'lead' THEN 0 WHEN 'player' THEN 1 WHEN 'applicant' THEN 2 ELSE 3 END,
            submitted_at,user_id LIMIT 31 OFFSET %s""",(show["id"],(page-1)*30)).fetchall()
        streams=db.execute("""SELECT id,title FROM live_streams WHERE user_id=%s AND status='live'
             AND deleted_at IS NULL AND allow_requests ORDER BY id DESC""",(uid,)).fetchall()
    return render_template("pink/admin.html",show=show,rows=rows[:30],more=len(rows)>30,page=page,streams=streams)
