"""Opt-in regional discovery, private follows, and reviewed public events."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from services.post_service import _collection_visibility_clause
from services.discovery_policy import HOME_MEMBER_SQL

TZ = ZoneInfo("Africa/Windhoek")
# Administrative regions and council seats: Regional Councils Act, Schedule 1.
# https://www.lac.org.na/laws/annoSTAT/Regional%20Councils%20Act%2022%20of%201992.pdf
REGIONS = {row[0]: dict(slug=row[0], name=row[1], seat=row[2], tag=row[3])
           for row in [["erongo","Erongo","Swakopmund","Erongo"],["hardap","Hardap","Mariental","Hardap"],["kavango-east","Kavango East","Rundu","KavangoEast"],["kavango-west","Kavango West","Nkurenkuru","KavangoWest"],["kharas","//Kharas","Keetmanshoop","Kharas"],["khomas","Khomas","Windhoek","Khomas"],["kunene","Kunene","Opuwo","Kunene"],["ohangwena","Ohangwena","Eenhana","Ohangwena"],["omaheke","Omaheke","Gobabis","Omaheke"],["omusati","Omusati","Outapi","Omusati"],["oshana","Oshana","Oshakati","Oshana"],["oshikoto","Oshikoto","Omuthiya","Oshikoto"],["otjozondjupa","Otjozondjupa","Otjiwarongo","Otjozondjupa"],["zambezi","Zambezi","Katima Mulilo","Zambezi"]]}

def region(slug):
    return REGIONS.get(slug)

def followed(conn, uid):
    return {r[0] for r in conn.execute("SELECT region_slug FROM namibia_region_follows WHERE user_id=%s", (uid,)).fetchall()}

def set_follow(conn, uid, slug, action):
    if slug not in REGIONS or action not in ("follow","unfollow"):
        raise ValueError("Invalid region or action")
    if action=="follow":
        conn.execute("INSERT INTO namibia_region_follows(user_id,region_slug) VALUES(%s,%s) ON CONFLICT DO NOTHING", (uid,slug))
    else:
        conn.execute("DELETE FROM namibia_region_follows WHERE user_id=%s AND region_slug=%s", (uid,slug))

def regional_posts(conn, slug, viewer=None, offset=0):
    r=REGIONS[slug]
    visibility, params=_collection_visibility_clause(None, searchable=True)
    if viewer is not None:
        visibility += """ AND NOT EXISTS (SELECT 1 FROM profile_blocked b
            WHERE (b.blocker_id=%s AND b.blocked_id=p.user_id) OR (b.blocker_id=p.user_id AND b.blocked_id=%s))
            AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h WHERE h.user_id=%s AND h.post_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h JOIN posts hp ON hp.id=h.post_id
                WHERE h.user_id=%s AND h.reason='not_interested' AND hp.user_id=p.user_id AND h.created_at>NOW()-interval '7 days')"""
        params += [viewer]*4
    tags=[r["tag"].lower()]
    if slug=="kharas":
        tags.append("karas")
    rows=conn.execute(f"""SELECT p.id,u.username,LEFT(COALESCE(p.content,''),240),p.created_at,
        EXISTS(SELECT 1 FROM post_media pm WHERE pm.post_id=p.id)
        FROM posts p JOIN users u ON u.id=p.user_id
        WHERE p.deleted_at IS NULL AND NOT p.is_draft AND NOT p.is_archived AND NOT p.is_scheduled
          AND p.moderation_status='approved' AND NOT COALESCE(p.is_nsfw,FALSE)
          AND ({visibility}) AND {HOME_MEMBER_SQL}
          AND EXISTS(SELECT 1 FROM post_hashtags ph JOIN hashtags h ON h.id=ph.hashtag_id
                    WHERE ph.post_id=p.id AND h.tag=ANY(%s))
        ORDER BY p.created_at DESC,p.id DESC LIMIT 13 OFFSET %s""", [*params,tags,offset]).fetchall()
    return [dict(id=x[0], username=x[1], content=x[2].strip(), date=x[3].astimezone(TZ).strftime("%d %b %Y"), media=x[4]) for x in rows]

def upcoming(conn, slug=None):
    where="publication_state='published' AND date_time>=NOW()"
    params=[]
    if slug:
        where+=" AND region_slug=%s"; params.append(slug)
    rows=conn.execute(f"""SELECT id,title,description,date_time,location,region_slug
        FROM events WHERE {where} ORDER BY date_time,id LIMIT 20""", params).fetchall()
    return [dict(id=x[0],title=x[1],description=x[2],date=x[3].astimezone(TZ).strftime("%a, %d %b · %H:%M"),location=x[4],region=x[5]) for x in rows]

def my_events(conn, uid, slug):
    rows=conn.execute("""SELECT id,title,publication_state,date_time,review_reason FROM events
        WHERE submitted_by=%s AND region_slug=%s ORDER BY created_at DESC,id DESC LIMIT 20""",(uid,slug)).fetchall()
    return [dict(id=r[0],title=r[1],state=r[2],date=r[3].astimezone(TZ).strftime("%d %b %Y, %H:%M"),reason=r[4]) for r in rows]

def validate_event(form, now=None):
    title=(form.get("title") or "").strip()
    location=(form.get("location") or "").strip()
    description=(form.get("description") or "").strip()
    if not 3<=len(title)<=100 or not 3<=len(location)<=120 or not 10<=len(description)<=1000:
        raise ValueError("Enter a title, public venue and description within the stated limits.")
    try:
        starts=datetime.fromisoformat(form.get("date_time") or "")
        if starts.tzinfo is not None or len(form.get("date_time") or "")!=16:
            raise ValueError
        starts=starts.replace(tzinfo=TZ)
    except (ValueError,TypeError):
        raise ValueError("Choose an event date and time in Namibia.")
    now=now or datetime.now(TZ)
    if not now < starts <= now+timedelta(days=365):
        raise ValueError("Choose a future date within the next year.")
    return title,location,description,starts

def submit_event(conn, uid, slug, form):
    if slug not in REGIONS:
        raise ValueError("Unknown region.")
    title,location,description,starts=validate_event(form)
    conn.execute("SELECT pg_advisory_xact_lock(230114,%s)",(uid,))
    recent=conn.execute("SELECT count(*) FROM events WHERE submitted_by=%s AND created_at>NOW()-interval '24 hours'",(uid,)).fetchone()[0]
    if recent>=3:
        raise ValueError("You can submit up to three events per day.")
    duplicate=conn.execute("""SELECT 1 FROM events WHERE submitted_by=%s AND region_slug=%s
       AND lower(title)=lower(%s) AND date_time=%s AND publication_state IN ('pending','published')""",(uid,slug,title,starts)).fetchone()
    if duplicate:
        raise ValueError("This event is already submitted.")
    return conn.execute("""INSERT INTO events(title,description,date_time,location,region_slug,submitted_by,publication_state)
        VALUES(%s,%s,%s,%s,%s,%s,'pending') RETURNING id""",(title,description,starts,location,slug,uid)).fetchone()[0]

def withdraw_event(conn, uid, slug, eid):
    return conn.execute("""UPDATE events SET publication_state='withdrawn' WHERE id=%s AND submitted_by=%s
        AND region_slug=%s AND publication_state IN ('pending','published') RETURNING id""",(eid,uid,slug)).fetchone() is not None

def review_queue(conn):
    rows=conn.execute("""SELECT e.id,e.title,e.description,e.date_time,e.location,e.region_slug,e.publication_state,
            COALESCE(u.username,''),e.review_reason FROM events e LEFT JOIN users u ON u.id=e.submitted_by
        WHERE e.region_slug IS NOT NULL AND e.publication_state IN ('pending','published')
        ORDER BY (e.publication_state='pending') DESC,e.created_at DESC LIMIT 100""").fetchall()
    return [dict(id=r[0],title=r[1],description=r[2],date=r[3].astimezone(TZ).strftime("%d %b %Y, %H:%M"),location=r[4],
                 region=REGIONS[r[5]]["name"],state=r[6],author=r[7]) for r in rows]

def review_event(conn, context, eid, decision, reason="", ip=None):
    from services.admin_audit_service import write_event
    if decision not in ("publish","reject","remove"):
        raise ValueError("Invalid decision")
    reason=(reason or "").strip()[:500]
    if decision!="publish" and not reason:
        raise ValueError("A reason is required.")
    row=conn.execute("SELECT publication_state,date_time FROM events WHERE id=%s AND region_slug IS NOT NULL FOR UPDATE",(eid,)).fetchone()
    if not row or (decision in ("publish","reject") and row[0]!="pending") or (decision=="remove" and row[0]!="published"):
        raise ValueError("This event is no longer available for that decision.")
    if decision=="publish" and row[1]<=datetime.now(TZ):
        raise ValueError("Past events cannot be published.")
    state={"publish":"published","reject":"rejected","remove":"withdrawn"}[decision]
    conn.execute("UPDATE events SET publication_state=%s,reviewed_by=%s,reviewed_at=NOW(),review_reason=%s WHERE id=%s",
                 (state,context["user_id"],reason or None,eid))
    write_event(conn,actor_staff_id=context["staff_id"],actor_user_id=context["user_id"],action="regional_event."+decision,
        target_type="event",target_id=eid,previous_state={"state":row[0]},new_state={"state":state},reason=reason,request_ip=ip)
