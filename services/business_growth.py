"""Business product photos, moderated reviews, private aggregate metrics and sponsored placements."""
from datetime import datetime,timedelta
from io import BytesIO
import hashlib,hmac
from PIL import Image,ImageOps
from services import business_hub as hub
from services.discovery_policy import public_account_sql
from services.namibia_regions import TZ

TABLES={"photo":"business_catalog_photos","customer-review":"business_customer_reviews","promotion":"business_promotions"}
ACTIVE_PROMOTION="EXISTS(SELECT 1 FROM business_promotions p WHERE p.business_id=d.id AND p.state='published' AND p.starts_at<=NOW() AND p.ends_at>NOW())"
LIVE_ITEM="c.state='published' AND (c.expires_on IS NULL OR c.expires_on >= (NOW() AT TIME ZONE 'Africa/Windhoek')::date)"
METRICS=("view","profile_click","photo_open")

def normalize_photo(upload):
    if not upload or not upload.filename:
        raise ValueError("Choose a product photo.")
    raw=upload.stream.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:
        raise ValueError("Choose a photo under 8 MB.")
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in ("JPEG","PNG","WEBP") or getattr(image,"n_frames",1)!=1 or min(image.size)<64 or max(image.size)>6000 or image.width*image.height>24000000:
                raise ValueError("Choose a still JPEG, PNG or WebP photo between 64 and 6000 pixels.")
            image=ImageOps.exif_transpose(image)
            image.thumbnail((1400,1400),Image.Resampling.LANCZOS)
            if image.mode in ("RGBA","LA") or "transparency" in image.info:
                rgba=image.convert("RGBA"); background=Image.new("RGB",rgba.size,"white")
                background.paste(rgba,mask=rgba.getchannel("A")); image=background
            else:
                image=image.convert("RGB")
            for quality in (90,82,74,65):
                out=BytesIO(); image.save(out,format="JPEG",quality=quality,optimize=True)
                if out.tell()<=650000:return out.getvalue()
    except (OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise ValueError("That image could not be safely opened.")
    raise ValueError("Photo too complex to process. Try a smaller image.")

def owner_business(conn,uid,lock=False):
    account=hub.owner_account(conn,uid,lock)
    row=conn.execute("SELECT id,business_name,state FROM business_directory WHERE user_id=%s"+(" FOR UPDATE" if lock else ""),(uid,)).fetchone()
    if not row or account!=("business",row[1]):raise ValueError("Set up your business listing first.")
    return row

def owner_item(conn,uid,iid,lock=False):
    bid,_,state=owner_business(conn,uid,lock)
    row=conn.execute("SELECT id,title,state FROM business_catalog WHERE business_id=%s AND id=%s"+(" FOR UPDATE" if lock else ""),(bid,iid)).fetchone()
    if not row:raise ValueError("Catalog entry not found.")
    return row,state

def photo_list(conn,iid):
    return [dict(zip(("id","alt","state","reason"),r)) for r in conn.execute("SELECT id,alt,state,review_reason FROM business_catalog_photos WHERE item_id=%s AND state IN ('pending','published') ORDER BY id",(iid,)).fetchall()]

def add_photo(conn,uid,iid,data,alt):
    item,listing_state=owner_item(conn,uid,iid,True)
    if item[2] not in ("pending","published") or listing_state not in ("pending","published"):
        raise ValueError("Submit the catalog entry before adding photos.")
    active,daily=conn.execute("""SELECT count(*) FILTER(WHERE state IN ('pending','published')),
      count(*) FILTER(WHERE created_at>NOW()-interval '24 hours') FROM business_catalog_photos WHERE item_id=%s""",(iid,)).fetchone()
    if active>=4 or daily>=12:raise ValueError("Photo limit reached (4 active photos per entry, 12 uploads daily).")
    return conn.execute("INSERT INTO business_catalog_photos(item_id,image_bytes,alt) VALUES(%s,%s,%s) RETURNING id",(iid,data,(alt or "").strip()[:120])).fetchone()[0]

def remove_photo(conn,uid,iid,pid):
    owner_item(conn,uid,iid,True)
    if not conn.execute("""UPDATE business_catalog_photos SET state='withdrawn',image_bytes=NULL,updated_at=NOW()
        WHERE id=%s AND item_id=%s AND state IN ('pending','published') RETURNING id""",(pid,iid)).fetchone():
        raise ValueError("Photo not found.")

def photo_bytes(conn,pid,viewer=None,mode="public"):
    where,params=hub.public_predicate(viewer)
    condition=f"{where} AND {LIVE_ITEM} AND p.state='published'"
    if mode=="owner":
        condition="d.user_id=%s AND u.account_type='business' AND d.business_name=u.business_name AND p.state IN ('pending','published')";params=[viewer]
    elif mode=="staff":
        condition="p.state IN ('pending','published')";params=[]
    row=conn.execute(f"""SELECT p.image_bytes FROM business_catalog_photos p JOIN business_catalog c ON c.id=p.item_id
      JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id WHERE {condition} AND p.id=%s""",[*params,pid]).fetchone()
    return bytes(row[0]) if row and row[0] else None

def review_fields(form):
    try:rating=int(form.get("rating",""))
    except (TypeError,ValueError):raise ValueError("Choose a rating from 1 to 5.")
    body=(form.get("body") or "").strip()
    if not 1<=rating<=5 or not 10<=len(body)<=600:raise ValueError("Choose 1–5 stars and write 10–600 characters.")
    if form.get("consent")!="yes":raise ValueError("Confirm this is your own genuine experience and may appear publicly.")
    return rating,body

def reviewer_condition(viewer):
    condition=f"r.state='published' AND {public_account_sql('a')} AND COALESCE(a.email,'') NOT ILIKE '%%@example.test'"
    params=[]
    if viewer:
        condition+=" AND NOT EXISTS(SELECT 1 FROM profile_blocked b WHERE (b.blocker_id=%s AND b.blocked_id=a.id) OR (b.blocked_id=%s AND b.blocker_id=a.id))";params=[viewer,viewer]
    return condition,params

def public_extras(conn,bid,viewer,items):
    condition,params=reviewer_condition(viewer)
    summary=conn.execute(f"SELECT count(*),avg(r.rating) FROM business_customer_reviews r JOIN users a ON a.id=r.author_id WHERE {condition} AND r.business_id=%s",[*params,bid]).fetchone()
    reviews=conn.execute(f"SELECT r.rating,r.body,r.updated_at FROM business_customer_reviews r JOIN users a ON a.id=r.author_id WHERE {condition} AND r.business_id=%s ORDER BY r.updated_at DESC LIMIT 30",[*params,bid]).fetchall()
    mine=conn.execute("SELECT rating,body,state,review_reason FROM business_customer_reviews WHERE business_id=%s AND author_id=%s",(bid,viewer)).fetchone() if viewer else None
    owner=conn.execute("SELECT user_id FROM business_directory WHERE id=%s",(bid,)).fetchone()[0]
    photos={}
    if items:
        for pid,iid,alt in conn.execute("SELECT id,item_id,alt FROM business_catalog_photos WHERE item_id=ANY(%s) AND state='published' ORDER BY id",([i["id"] for i in items],)).fetchall():
            photos.setdefault(iid,[]).append({"id":pid,"alt":alt})
    return {"reviews":reviews,"review_count":summary[0],"rating":summary[1],"mine":mine,"owner":owner==viewer,"photos":photos}

def save_customer_review(conn,bid,uid,form):
    if not uid:raise ValueError("Sign in to review.")
    where,params=hub.public_predicate(uid)
    row=conn.execute(f"SELECT d.user_id FROM business_directory d JOIN users u ON u.id=d.user_id WHERE {where} AND d.id=%s FOR UPDATE OF d",[*params,bid]).fetchone()
    if not row or row[0]==uid:raise ValueError("You cannot review this business.")
    if form.get("action")=="withdraw":
        conn.execute("UPDATE business_customer_reviews SET state='withdrawn',updated_at=NOW() WHERE business_id=%s AND author_id=%s",(bid,uid));return
    rating,body=review_fields(form)
    conn.execute("""INSERT INTO business_customer_reviews(business_id,author_id,rating,body) VALUES(%s,%s,%s,%s)
      ON CONFLICT(business_id,author_id) DO UPDATE SET rating=EXCLUDED.rating,body=EXCLUDED.body,state='pending',
      review_reason=NULL,reviewed_by=NULL,reviewed_at=NULL,updated_at=NOW()""",(bid,uid,rating,body))

def metric_digest(secret,day,identity):
    return hmac.new(str(secret).encode(),f"business:{day}:{identity}".encode(),hashlib.sha256).digest()

def record_metric(conn,bid,viewer,event,day,digest):
    if event not in METRICS:raise ValueError("Invalid event.")
    where,params=hub.public_predicate(viewer)
    conn.execute(f"""INSERT INTO business_daily_engagement(business_id,metric_day,metric,visitor_digest)
      SELECT d.id,%s,%s,%s FROM business_directory d JOIN users u ON u.id=d.user_id
      WHERE {where} AND d.id=%s AND d.user_id IS DISTINCT FROM %s ON CONFLICT DO NOTHING""",[day,event,digest,*params,bid,viewer])

def analytics(conn,bid,days):
    today=datetime.now(TZ).date();start=today-timedelta(days=days-1)
    conn.execute("DELETE FROM business_daily_engagement WHERE business_id=%s AND metric_day<%s",(bid,today-timedelta(days=90)))
    rows=conn.execute("""SELECT metric_day,metric,count(*) FROM business_daily_engagement WHERE business_id=%s AND metric_day>=%s AND metric_day<=%s GROUP BY metric_day,metric""",(bid,start,today)).fetchall()
    by_day={start+timedelta(days=i):dict.fromkeys(METRICS,0) for i in range(days)}
    for day,event,count in rows:by_day[day][event]=count
    return list(by_day.items()),{key:sum(v[key] for v in by_day.values()) for key in METRICS}

def owner_promotions(conn,bid):
    return conn.execute("""SELECT id,days,state,starts_at,ends_at,review_reason FROM business_promotions WHERE business_id=%s ORDER BY id DESC LIMIT 20""",(bid,)).fetchall()

def request_promotion(conn,uid,form):
    bid,_,state=owner_business(conn,uid,True)
    if form.get("action")=="withdraw":
        conn.execute("UPDATE business_promotions SET state='withdrawn',updated_at=NOW() WHERE business_id=%s AND id=%s AND (state='pending' OR (state='published' AND ends_at>NOW()))",(bid,form.get("promotion_id",type=int)));return
    if state!="published" or not hub.detail(conn,bid,uid)[0]:raise ValueError("Publish a public business listing first.")
    try:days=int(form.get("days",""))
    except (ValueError,TypeError):raise ValueError("Choose a promotion duration.")
    if days not in (3,7,14):raise ValueError("Choose a promotion duration.")
    if conn.execute("SELECT 1 FROM business_promotions WHERE business_id=%s AND (state='pending' OR (state='published' AND ends_at>NOW()))",(bid,)).fetchone():
        raise ValueError("You already have a pending or active promotion.")
    if conn.execute("SELECT count(*) FROM business_promotions WHERE business_id=%s AND created_at>NOW()-interval '24 hours'",(bid,)).fetchone()[0]>=3:raise ValueError("Try again tomorrow.")
    conn.execute("INSERT INTO business_promotions(business_id,days,message) VALUES(%s,%s,%s)",(bid,days,(form.get("message") or "").strip()[:240]))

def review_queues(conn):
    photos=conn.execute("""SELECT p.id,p.state,c.title,d.business_name,p.alt FROM business_catalog_photos p JOIN business_catalog c ON c.id=p.item_id JOIN business_directory d ON d.id=c.business_id WHERE p.state IN ('pending','published') ORDER BY (p.state='pending') DESC,p.id DESC LIMIT 100""").fetchall()
    reviews=conn.execute("""SELECT r.id,r.state,r.rating,r.body,d.business_name FROM business_customer_reviews r JOIN business_directory d ON d.id=r.business_id WHERE r.state IN ('pending','published') ORDER BY (r.state='pending') DESC,r.updated_at DESC LIMIT 100""").fetchall()
    return [dict(zip(("id","state","title","business","alt"),r)) for r in photos],[dict(zip(("id","state","rating","body","business"),r)) for r in reviews]

def promotion_queue(conn):
    return [dict(zip(("id","state","days","message","business","ends"),r)) for r in conn.execute("""SELECT p.id,p.state,p.days,p.message,d.business_name,p.ends_at FROM business_promotions p JOIN business_directory d ON d.id=p.business_id WHERE p.state='pending' OR (p.state='published' AND p.ends_at>NOW()) ORDER BY (p.state='pending') DESC,p.id DESC LIMIT 100""").fetchall()]

def moderate(conn,context,kind,target,decision,reason,ip):
    from services.admin_audit_service import write_event
    if kind not in TABLES or decision not in ("publish","reject","remove"):raise ValueError("Invalid decision.")
    reason=(reason or "").strip()[:500]
    if decision!="publish" and not reason:raise ValueError("A reason is required.")
    table=TABLES[kind]
    row=conn.execute(f"SELECT state FROM {table} WHERE id=%s FOR UPDATE",(target,)).fetchone()
    if not row or row[0]!=("published" if decision=="remove" else "pending"):raise ValueError("Entry no longer available for that decision.")
    if decision=="publish":
        where,params=hub.public_predicate()
        if kind=="photo":
            query=f"SELECT 1 FROM business_catalog_photos p JOIN business_catalog c ON c.id=p.item_id JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id WHERE {where} AND {LIVE_ITEM} AND p.id=%s"
        elif kind=="customer-review":
            query=f"SELECT 1 FROM business_customer_reviews p JOIN business_directory d ON d.id=p.business_id JOIN users u ON u.id=d.user_id JOIN users a ON a.id=p.author_id WHERE {where} AND {public_account_sql('a')} AND COALESCE(a.email,'') NOT ILIKE '%%@example.test' AND p.author_id<>d.user_id AND p.id=%s"
        else:
            query=f"SELECT 1 FROM business_promotions p JOIN business_directory d ON d.id=p.business_id JOIN users u ON u.id=d.user_id WHERE {where} AND p.id=%s"
        if not conn.execute(query,[*params,target]).fetchone():raise ValueError("The business or related content is not eligible for publication.")
    state={"publish":"published","reject":"rejected","remove":"withdrawn"}[decision]
    extra=",image_bytes=NULL" if kind=="photo" and decision!="publish" else ""
    if kind=="promotion" and decision=="publish":extra=",starts_at=NOW(),ends_at=NOW()+days*interval '1 day'"
    conn.execute(f"UPDATE {table} SET state=%s,review_reason=%s,reviewed_by=%s,reviewed_at=NOW(),updated_at=NOW(){extra} WHERE id=%s",(state,reason or None,context["user_id"],target))
    write_event(conn,actor_staff_id=context["staff_id"],actor_user_id=context["user_id"],action="business_hub."+decision,target_type=kind,target_id=target,previous_state={"state":row[0]},new_state={"state":state},reason=reason,request_ip=ip)
