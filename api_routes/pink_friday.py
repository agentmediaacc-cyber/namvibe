"""National Pink Friday casting, live rounds and voluntary dating introductions."""
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, session)

from api_routes.staff_admin_routes import _db, _require_owner
from api_routes.profile_routes import _rate_check
from api_routes.dating_routes import blocked, accepted
from services.pink_matching import parse, rankings, QUESTIONS, TOPICS, GOALS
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


def episode_path(sid):
    return f"/pink-friday?episode={sid}"


def describe(show):
    city=show.get("city")
    edition=show.get("edition","National")
    show["title"]=city+" Night" if city else (
        ("National premiere" if show["episode"]==1 else "National night") if edition=="National" else edition+" edition")
    show["url"]="/pink-friday/windhoek-night" if city=="Windhoek" and show["season"]==1 and show["episode"]==2 else episode_path(show["id"])
    return show


def guide(db):
    rows=db.execute("""SELECT id,season,episode,phase,starts_at,edition,city
        FROM pink_friday ORDER BY season DESC,episode""").fetchall()
    episodes=[]
    for sid,season,number,phase,date,edition,city in rows:
        episodes.append(describe(dict(id=sid,season=season,episode=number,phase=phase,
            date=date.astimezone(ZONE) if date else None,edition=edition,city=city)))
    return episodes


def current(db, lock=False, episode=None):
    clause="WHERE f.id=%s" if episode is not None else ""
    params=(episode,) if episode is not None else ()
    row = db.execute(f"""SELECT f.id,f.season,f.episode,f.phase,f.starts_at,f.stream_id,
        coalesce(({VIDEO}),false),s.user_id,f.player_limit,f.edition,p.audience,f.city FROM pink_friday f
        LEFT JOIN live_streams s ON s.id=f.stream_id
        LEFT JOIN live_host_progress p ON p.stream_id=s.id
        {clause}
        ORDER BY CASE f.phase WHEN 'live' THEN 0 WHEN 'casting' THEN 1 ELSE 2 END,
        CASE WHEN f.phase='casting' THEN f.episode END, f.season DESC,f.episode DESC LIMIT 1"""
        + (" FOR UPDATE OF f" if lock else ""),params).fetchone()
    if not row:
        abort(404 if episode is not None else 503)
    show = dict(zip(("id","season","episode","phase","date","stream","video","host","limit","edition","audience","city"),row))
    show["on"] = show["phase"] == "live" and show["video"]
    show["date"] = row[4].astimezone(ZONE) if row[4] else None
    return describe(show)


def profile(db, uid):
    if not uid or not feature_access(db,uid)[0]:
        return None
    record = load(db,uid)
    return record if eligible(record) else None


def entry(db, show, uid):
    if not uid:
        return None
    row = db.execute("""SELECT role,confirmed,decision,region,answers IS NOT NULL FROM pink_entries
        WHERE show_id=%s AND user_id=%s""",(show["id"],uid)).fetchone()
    return dict(zip(("role","confirmed","decision","region","complete"),row)) if row else None


def lineup(db, show):
    return db.execute("""SELECT u.id,u.username,e.region,e.role,e.confirmed,e.decision
        FROM pink_entries e JOIN users u ON u.id=e.user_id
        WHERE show_id=%s AND role IN ('lead','player') ORDER BY role,submitted_at""",
        (show["id"],)).fetchall()


def notify(db,uid,title,show=None):
    create_notification(db,uid,"system",title if not show else show["title"]+" · "+title,link_url=show["url"] if show else "/pink-friday")


def check_show(show):
    if request.form.get("show",type=int) != show["id"]:
        abort(409)


@bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/pink-friday/windhoek-night")
@bp.get("/pink-friday")
def page():
    uid = session.get("user_id")
    with _db() as db:
        episodes=guide(db)
        selected=request.args.get("episode",type=int)
        if request.path.endswith("windhoek-night"):
            selected=next((e["id"] for e in episodes if e["url"]==request.path),-1)
        show = current(db,episode=selected)
        mine = entry(db,show,uid)
        ready = bool(profile(db,uid)) if (not mine or not mine["complete"]) and show["phase"]=="casting" else False
        matches = []
        preview = []
        if show["phase"]=="casting":
            preview=db.execute("""SELECT u.username,e.region,e.role FROM pink_entries e
              JOIN users u ON u.id=e.user_id WHERE show_id=%s AND e.confirmed AND e.preview
              AND NOT EXISTS (SELECT 1 FROM profile_blocked WHERE (blocker_id=%s AND blocked_id=u.id)
              OR (blocked_id=%s AND blocker_id=u.id)) ORDER BY role,submitted_at""",(show["id"],uid,uid)).fetchall()
        personal=[]
        if mine and mine["confirmed"] and mine["role"] in ("lead","player"):
            pool, scores = rankings(db,show["id"])
            lead=next((x for x in pool.values() if x["role"]=="lead" and x["confirmed"]),None)
            if lead:
                for key,score in scores.items():
                    x=pool[key]
                    if score is not None and x["role"]=="player" and x["confirmed"] and uid in (key,lead["user_id"]):
                        personal.append((score,x["username"] if key!=uid else lead["username"]))
            personal.sort(reverse=True)
        stories, pending, pairs = features(db,uid)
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
    return render_template("pink/show.html", episodes=episodes,show=show, mine=mine, ready=ready,
                           regions=REGIONS, uid=uid, matches=matches,questions=QUESTIONS,topics=TOPICS,goals=GOALS,
                           preview=preview,personal=personal,stories=stories,pending=pending,pairs=pairs)


@bp.get("/pink-friday/status")
def status():
    uid = session.get("user_id")
    sid = request.args.get("stream",type=int)
    with _db() as db:
        show = current(db,episode=None if sid else request.args.get("episode",type=int))
        if request.args.get("card"):
            upcoming=db.execute("""SELECT id,season,episode,city FROM pink_friday
                WHERE phase='casting' AND city IS NOT NULL AND id<>%s ORDER BY season,episode LIMIT 1""",(show["id"],)).fetchone()
            extra=describe(dict(zip(("id","season","episode","city"),upcoming))) if upcoming else None
            return {"extra":extra,"title":show["title"],"url":show["url"],"starts":show["date"].isoformat() if show["date"] else None,"limit":show["limit"],"edition":show["edition"],"audience":show["audience"] if show["on"] else 0,"on":show["on"],"phase":show["phase"],"season":show["season"],
                    "episode":show["episode"],"date":show["date"].strftime("%d %b · %H:%M CAT") if show["date"] else None}
        if sid and (show["stream"]!=sid or show["phase"]!="live"):
            return "",204
        people = lineup(db,show) if show["on"] else []
        mine = entry(db,show,uid)
        if uid and people:
            muted = {x[0] for x in db.execute("""SELECT CASE WHEN blocker_id=%s THEN blocked_id ELSE blocker_id END
                      FROM profile_blocked WHERE blocker_id=%s OR blocked_id=%s""",(uid,uid,uid))}
            people = [x for x in people if x[0] not in muted]
        votes={}
        chosen=None
        if show["on"]:
            for player,count,voted in db.execute("""SELECT player,count(*),bool_or(voter=%s)
                    FROM pink_votes WHERE show_id=%s GROUP BY player""",(uid,show["id"])):
                votes[player]=count
                if voted:
                    chosen=player
        html = render_template("pink/board.html",show=show,people=people,mine=mine,uid=uid,embedded=bool(sid),votes=votes,chosen=chosen)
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
        show=current(db,True,request.form.get("show",type=int))
        check_show(show)
        args=(show["id"],uid)
        mine=entry(db,show,uid)
        if action=="vote":
            player=request.form.get("player",type=int)
            if not show["on"] or uid==show["host"] or (mine and mine["confirmed"]) or not feature_access(db,uid)[0]:
                abort(403)
            choice=entry(db,show,player)
            if not choice or not choice["confirmed"] or choice["role"]!="player" or choice["decision"]=="pop" or blocked(db,uid,player):
                abort(403)
            db.execute("""INSERT INTO pink_votes(show_id,voter,player) VALUES(%s,%s,%s)
                ON CONFLICT(show_id,voter) DO UPDATE SET player=excluded.player""",(*args,player))
            return {"ok":True}
        elif action=="withdraw" and mine:
            db.execute("DELETE FROM pink_entries WHERE show_id=%s AND user_id=%s",args)
            message="Your entry was removed."
        elif action=="apply" and (not mine or not mine["complete"]) and show["phase"]=="casting":
            region=request.form.get("region")
            intro=request.form.get("intro","").strip()
            if region not in REGIONS or not 1<=len(intro)<=180 or request.form.get("consent")!="yes":
                abort(400)
            if not profile(db,uid):
                abort(403)
            try:
                answers=parse(request.form)
            except ValueError:
                abort(400)
            if show["city"] and request.form.get("resident")!=show["city"]:
                abort(400)
            if show["edition"] not in ("National",region):
                abort(400)
            db.execute("""INSERT INTO pink_entries(show_id,user_id,region,introduction,min_age,max_age,goal,local_only,answers)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(show_id,user_id) DO UPDATE SET region=excluded.region,introduction=excluded.introduction,
                min_age=excluded.min_age,max_age=excluded.max_age,goal=excluded.goal,local_only=excluded.local_only,
                answers=excluded.answers WHERE pink_entries.answers IS NULL""",(*args,region,intro,*answers))
            message="Application received. Watch your notifications for an invitation."
        elif action=="confirm" and show["phase"]=="casting" and mine and mine["role"] in ("lead","player"):
            if not mine["complete"] or not profile(db,uid) or request.form.get("consent")!="yes":
                abort(403)
            db.execute("UPDATE pink_entries SET confirmed=true,preview=%s WHERE show_id=%s AND user_id=%s",(request.form.get("preview")=="yes",*args))
            message="You’re on the lineup. Join the broadcast when it starts."
        elif action in ("pop","keep"):
            if not show["on"] or not mine or not mine["confirmed"] or mine["role"]!="player" or not profile(db,uid):
                abort(403)
            if mine["decision"]=="pop":
                abort(409)
            if action=="pop":
                db.execute("DELETE FROM pink_votes WHERE show_id=%s AND player=%s",args)
            db.execute("UPDATE pink_entries SET decision=%s WHERE show_id=%s AND user_id=%s",(action,*args))
            return {"ok":True}
        else:
            abort(409)
    flash(message)
    return redirect(show["url"],303)


def cast_valid(db,show,host):
    people=lineup(db,show)
    if not 2<=len(people)<=show["limit"]+1 or people[0][3]!="lead" or not all(p[4] for p in people):
        return False
    _,scores=rankings(db,show["id"])
    checked=[host]
    lead=profile(db,people[0][0])
    if not lead:
        return False
    for uid,_,_,role,_,_ in people:
        if uid in checked or any(blocked(db,uid,x) for x in checked):
            return False
        if role=="player" and (scores.get(uid) is None or not compatible(lead,profile(db,uid))):
            return False
        checked.append(uid)
    return True


def run_action(db, show, uid):
    check_show(show)
    action=request.form.get("action")
    sid=show["id"]
    phase=show["phase"]
    if action in ("publish","unpublish"):
        key=tuple(request.form.get(k,type=int) for k in ("episode","author","partner"))
        db.execute("""UPDATE pink_features SET published=%s WHERE show_id=%s AND author=%s AND partner=%s
            AND approved AND story=%s""",(action=="publish",*key,request.form.get("story")))
    elif action=="plan":
        city=" ".join(request.form.get("city","").split())
        region=request.form.get("region")
        if region not in REGIONS or not 2<=len(city)<=48 or not all(c.isalpha() or c in " -’'." for c in city):
            raise ValueError("Enter a city and its region.")
        if city.casefold()=="windhoek" and region!="Khomas":
            raise ValueError("Windhoek is in Khomas.")
        if db.execute("""SELECT 1 FROM pink_friday WHERE season>%s OR
                  (season=%s AND lower(city)=lower(%s) AND phase<>'closed')""",
                  (show["season"],show["season"],city)).fetchone():
            raise ValueError("Select the latest season and a city without an open episode.")
        show["destination"]=db.execute("""INSERT INTO pink_friday(season,episode,player_limit,edition,city)
            SELECT %s,max(episode)+1,%s,%s,%s FROM pink_friday WHERE season=%s RETURNING id""",
            (show["season"],show["limit"],region,city,show["season"])).fetchone()[0]
    elif action=="capacity" and phase=="casting":
        slots=request.form.get("slots",type=int)
        edition=request.form.get("edition")
        if not slots or not 1<=slots<=30 or edition not in ("National",*REGIONS):
            raise ValueError("Choose a region and 1 to 30 players.")
        if show.get("city") and edition!=show["edition"]:
            raise ValueError("The city episode has a fixed region.")
        if slots<sum(x[3]=="player" for x in lineup(db,show)):
            raise ValueError("Return excess players to applications first.")
        if edition!="National" and db.execute("SELECT 1 FROM pink_entries WHERE show_id=%s AND region<>%s LIMIT 1",(sid,edition)).fetchone():
            raise ValueError("Existing applications include other regions. Choose National or use a new episode.")
        db.execute("UPDATE pink_friday SET player_limit=%s,edition=%s WHERE id=%s",(slots,edition,sid))
    elif action=="schedule" and phase=="casting":
        date=datetime.strptime(request.form.get("date",""),"%Y-%m-%dT%H:%M").replace(tzinfo=ZONE)
        if date.weekday()!=4 or date<=datetime.now(ZONE):
            raise ValueError("Choose a future Friday in Windhoek time.")
        if db.execute("SELECT 1 FROM pink_friday WHERE id<>%s AND starts_at=%s AND phase<>'closed'",(sid,date)).fetchone():
            raise ValueError("Choose a different show time. Another episode has this slot.")
        db.execute("UPDATE pink_friday SET starts_at=%s WHERE id=%s",(date,sid))
    elif action in ("lead","player","declined","applicant") and phase=="casting":
        target=request.form.get("target",type=int)
        old=entry(db,show,target)
        if not old or old["role"]==action:
            abort(409)
        if action in ("lead","player"):
            if not old["complete"]:
                raise ValueError("The applicant needs to complete all 30 questions.")
            if uid==target or not profile(db,target) or blocked(db,uid,target):
                raise ValueError("This member cannot join this lineup.")
            cast=[r for r in lineup(db,show) if r[0]!=target]
            if any(blocked(db,target,r[0]) for r in cast):
                raise ValueError("Choose a different lineup to respect member privacy.")
            if action=="lead" and any(r[3]=="lead" for r in cast):
                raise ValueError("Return the previous lead to the applicant list first.")
            if action=="player" and sum(r[3]=="player" for r in cast)>=show["limit"]:
                raise ValueError("All balloon spots are full.")
            from services.pink_matching import candidates, similarity
            pool=candidates(db,sid)
            if action=="player" and not any(r[3]=="lead" for r in cast):
                raise ValueError("Choose a lead first to rank the applicants.")
            for person in cast:
                if action!=person[3] and similarity(pool[target],pool[person[0]]) is None:
                    raise ValueError("The two sets of preferences do not match.")
                if action!=person[3] and not compatible(profile(db,target),profile(db,person[0])):
                    raise ValueError("These members’ Dating preferences do not match.")
        db.execute("UPDATE pink_entries SET role=%s,confirmed=false,preview=false WHERE show_id=%s AND user_id=%s",
                   (action,sid,target))
        notify(db,target,"Pink Friday · "+("You’re invited! Confirm your place." if action in ("player","lead") else "Your application status changed."),show)
    elif action=="start" and phase in ("casting","live"):
        if db.execute("SELECT 1 FROM pink_friday WHERE id<>%s AND phase='live'",(sid,)).fetchone():
            raise ValueError("Close the current broadcast before starting another episode.")
        stream=request.form.get("stream",type=int)
        active=db.execute(f"""SELECT s.id FROM live_streams s JOIN live_host_progress p ON p.stream_id=s.id
            WHERE s.id=%s AND s.user_id=%s AND s.allow_requests AND {VIDEO} FOR SHARE OF s""",
            (stream,uid)).fetchone()
        if not active:
            raise ValueError("Start your own show with guest requests on. Keep the host camera on and wait for video confirmation.")
        if not show["date"] or show["date"].date()!=datetime.now(ZONE).date() or show["date"]>datetime.now(ZONE):
            raise ValueError("Start on the scheduled Friday at or after the announced time.")
        if not cast_valid(db,show,uid):
            raise ValueError("Confirm one lead and compatible players within the episode limit. Check every invitation was accepted.")
        db.execute("UPDATE pink_friday SET phase='live',stream_id=%s WHERE id=%s",(stream,sid))
        for person in lineup(db,show):
            notify(db,person[0],"Pink Friday is on air. Join your round.",show)
    elif action=="close" and phase!="closed":
        db.execute("UPDATE pink_friday SET phase='closed' WHERE id=%s",(sid,))
        for person in lineup(db,show):
            notify(db,person[0],"Pink Friday has closed. Check your event page.",show)
    elif action in ("next","season") and phase=="closed":
        if db.execute("SELECT 1 FROM pink_friday WHERE phase<>'closed' OR (season,episode)>(%s,%s)",(show["season"],show["episode"])).fetchone():
            raise ValueError("Finish all open episodes and select the last one first.")
        fresh=action=="season"
        show["destination"]=db.execute("INSERT INTO pink_friday(season,episode,player_limit) VALUES(%s,%s,%s) RETURNING id",
                   (show["season"]+int(fresh),1 if fresh else show["episode"]+1,show["limit"])).fetchone()[0]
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
                db.execute("SELECT pg_advisory_xact_lock(16436193)")
                show=current(db,True,request.form.get("show",type=int))
                action=run_action(db,show,uid)
                write_event(db,actor_staff_id=ctx["staff_id"],actor_user_id=uid,
                            action="pink."+action,target_type="pink_friday",target_id=show["id"])
            flash("Pink Friday updated.")
        except ValueError as e:
            flash(str(e) if request.form.get("date") is None or str(e).startswith("Choose") else "Choose a future Friday.")
        return redirect("/admin/pink-friday?episode="+str(show.get("destination",show["id"])),303)
    page=max(1,min(100000,request.args.get("page",1,type=int)))
    with _db() as db:
        episodes=guide(db)
        show=current(db,episode=request.args.get("episode",type=int))
        pool,scores=rankings(db,show["id"])
        def order(x):
            score=scores.get(x["user_id"])
            return (("lead","player","applicant","declined").index(x["role"]),-score if score is not None else 1)
        rows=sorted(pool.values(),key=order)[(page-1)*30:page*30+1]
        review=review_stories(db)
        stats=db.execute("SELECT count(*),coalesce(sum(gift_price),0) FROM live_gifts WHERE stream_id=%s",(show["stream"],)).fetchone()
        ballots=db.execute("SELECT count(*) FROM pink_votes WHERE show_id=%s",(show["id"],)).fetchone()[0]
        streams=db.execute("""SELECT id,title FROM live_streams WHERE user_id=%s AND status='live'
             AND deleted_at IS NULL AND allow_requests ORDER BY id DESC""",(uid,)).fetchall()
    return render_template("pink/admin.html",episodes=episodes,show=show,rows=rows[:30],more=len(rows)>30,page=page,streams=streams,regions=REGIONS,scores=scores,review=review,stats=stats,ballots=ballots,ranked=any(x["role"]=="lead" for x in pool.values()),total=len(pool))


def clip_available(db,author,post):
    return bool(db.execute("""SELECT 1 FROM posts p JOIN post_media m ON m.post_id=p.id
        WHERE p.id=%s AND p.user_id=%s AND p.visibility='public' AND p.deleted_at IS NULL
        AND NOT COALESCE(p.is_archived,false) AND m.media_type='video' LIMIT 1""",(post,author)).fetchone())


def review_stories(db):
    return db.execute("""SELECT f.show_id,f.author,f.partner,a.username,b.username,f.story,f.published
        FROM pink_features f JOIN users a ON a.id=f.author JOIN users b ON b.id=f.partner
        WHERE f.approved ORDER BY f.published,f.show_id DESC""").fetchall()


def features(db,uid):
    stories=db.execute("""SELECT a.username,b.username,f.story,f.author FROM pink_features f
        JOIN users a ON a.id=f.author JOIN users b ON b.id=f.partner
        WHERE f.published AND f.approved AND NOT EXISTS (SELECT 1 FROM profile_blocked
        WHERE (blocker_id IN (f.author,f.partner) AND blocked_id IN (f.author,f.partner,%s))
        OR (blocker_id=%s AND blocked_id IN (f.author,f.partner)))
        AND EXISTS (SELECT 1 FROM dating_interests i WHERE i.status='accepted' AND
        ((i.sender_id=f.author AND i.recipient_id=f.partner) OR (i.sender_id=f.partner AND i.recipient_id=f.author)))
        ORDER BY f.show_id DESC LIMIT 10""",(uid,uid)).fetchall()
    cards=[]
    for a,b,text,author in stories:
        caption,sep,number=text.rpartition(" · /posts/")
        post=int(number) if sep and number.isascii() and number.isdigit() and len(number)<=10 else None
        if post and clip_available(db,author,post):
            cards.append((a,b,caption,post))
        else:
            cards.append((a,b,caption if post else text,None))
    stories=cards
    if not uid:
        return stories,[],[]
    pending=db.execute("""SELECT f.show_id,f.author,f.partner,a.username,b.username,f.story,f.approved,f.published
        FROM pink_features f JOIN users a ON a.id=f.author JOIN users b ON b.id=f.partner
        WHERE %s IN (f.author,f.partner) ORDER BY f.show_id DESC""",(uid,)).fetchall()
    pairs=db.execute("""SELECT x.show_id,y.user_id,u.username FROM pink_entries x
        JOIN pink_entries y ON x.show_id=y.show_id JOIN users u ON u.id=y.user_id
        JOIN pink_friday s ON s.id=x.show_id WHERE x.user_id=%s AND x.confirmed AND y.confirmed
        AND s.phase='closed' AND x.role='lead' AND y.role='player' AND y.decision='keep'
        AND NOT EXISTS (SELECT 1 FROM pink_features f WHERE f.show_id=x.show_id AND f.author=x.user_id AND f.partner=y.user_id)
        AND EXISTS (SELECT 1 FROM dating_interests i WHERE i.status='accepted' AND
        ((i.sender_id=x.user_id AND i.recipient_id=y.user_id) OR (i.sender_id=y.user_id AND i.recipient_id=x.user_id)))
        ORDER BY x.show_id DESC LIMIT 20""",(uid,)).fetchall()
    return stories,[x for x in pending if not blocked(db,x[1],x[2])],[x for x in pairs if not blocked(db,uid,x[1])]


@bp.post("/pink-friday/story")
def story():
    uid=session.get("user_id")
    if not uid or not _rate_check("pink-story",10,60):
        abort(403)
    key=tuple(request.form.get(k,type=int) for k in ("episode","author","partner"))
    sid,a,b=key
    action=request.form.get("action")
    with _db() as db:
        if action=="remove" and uid in (a,b):
            db.execute("DELETE FROM pink_features WHERE show_id=%s AND author=%s AND partner=%s",key)
        elif action in ("submit","approve") and accepted(db,a,b) and not blocked(db,a,b):
            if action=="submit" and uid==a:
                text=request.form.get("story","").strip()
                if not text or " · /posts/" in text:
                    abort(400)
                if request.form.get("clip","").strip():
                    import re
                    match=re.fullmatch(r"(?:https://(?:www[.])?namvibe[.]com/posts/)?([1-9][0-9]{0,9})",request.form["clip"].strip())
                    if not match or not clip_available(db,a,int(match[1])):
                        flash("Use your own public NamVibe video post link or leave the video blank.")
                        return redirect("/pink-friday",303)
                    text+=" · /posts/"+match[1]
                if not 1<=len(text)<=400 or not any(x[:2]==(sid,b) for x in features(db,a)[2]):
                    abort(400)
                db.execute("INSERT INTO pink_features(show_id,author,partner,story) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",(*key,text))
                notify(db,b,"Review your shared Pink Friday story")
            elif action=="approve" and uid==b:
                db.execute("UPDATE pink_features SET approved=true WHERE show_id=%s AND author=%s AND partner=%s AND story=%s",(*key,request.form.get("story")))
            else:
                abort(403)
        else:
            abort(403)
    return redirect("/pink-friday",303)


@bp.post("/pink-friday/mute-track")
def mute_track():
    uid=session.get("user_id")
    data=request.get_json()
    if not uid or not _rate_check("pink-track",30,60):
        abort(403)
    kind=data.get("kind")
    if kind not in ("audio","video"):
        abort(400)
    with _db() as db:
        show=current(db)
        if show["phase"]!="live" or show["host"]!=uid or show["stream"]!=data.get("stream"):
            abort(403)
        member=next((p for p in lineup(db,show) if p[0]==data.get("target") and p[4]),None)
        if not member:
            abort(403)
        room=db.execute("SELECT room_name FROM live_streams WHERE id=%s AND status='live'",(show["stream"],)).fetchone()
        if not room:
            abort(409)
    import asyncio
    from services.livekit_service import _async_api
    from livekit import api

    async def mute():
        client=_async_api()
        try:
            participant=await client.room.get_participant(api.RoomParticipantIdentity(room=room[0],identity=member[1]))
            track_type=api.TrackType.AUDIO if kind=="audio" else api.TrackType.VIDEO
            targets=[t for t in participant.tracks if t.type==track_type and not t.muted]
            for track in targets:
                await client.room.mute_published_track(api.MuteRoomTrackRequest(
                    room=room[0],identity=member[1],track_sid=track.sid,muted=True))
            return bool(targets)
        finally:
            await client.aclose()
    async def run():
        return await asyncio.wait_for(mute(),8)
    try:
        return {"ok":asyncio.run(run())}
    except Exception:
        return {"ok":False},502
