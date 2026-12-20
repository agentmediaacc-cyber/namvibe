"""Opt-in, reviewed business listings and catalog. No payments or personal contact disclosure."""
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation
from services.namibia_regions import REGIONS, TZ
from services.discovery_policy import public_account_sql, HOME_MEMBER_SQL
from services.authz_service import basic_sql

CATEGORIES={"food":"Food & hospitality","retail":"Retail & fashion","beauty":"Beauty & wellness",
 "transport":"Transport & automotive","tourism":"Tourism & accommodation","services":"Professional services",
 "creative":"Music, media & creative","technology":"Technology","agriculture":"Agriculture","other":"Other"}
KINDS={"product":"Product","service":"Service","offer":"Special offer"}
STATES=("pending","published","rejected","withdrawn")

def listing_fields(form):
    region,category=form.get("region_slug"),form.get("category")
    town=(form.get("town") or "").strip()
    description=(form.get("description") or "").strip()
    if region not in REGIONS or category not in CATEGORIES:
        raise ValueError("Select a region and business category.")
    if not 2<=len(town)<=80 or not 10<=len(description)<=1000:
        raise ValueError("Enter a public business town and a clear description.")
    return region,category,town,description

def catalog_fields(form, today=None):
    kind=form.get("kind")
    title=(form.get("title") or "").strip()
    description=(form.get("description") or "").strip()
    if kind not in KINDS or not 3<=len(title)<=100 or not 10<=len(description)<=1000:
        raise ValueError("Choose a type, title and description within the stated limits.")
    raw=(form.get("price") or "").strip(); price=None
    if raw:
        try:
            price=Decimal(raw)
            if not price.is_finite() or price<0 or price>99999999 or price.as_tuple().exponent < -2:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError("Enter a valid N$ price with no more than two decimal places.")
    end=(form.get("expires_on") or "").strip(); expires=None
    today=today or datetime.now(TZ).date()
    if end:
        try:
            expires=date.fromisoformat(end)
            if not today<=expires<=today+timedelta(days=365):
                raise ValueError
        except ValueError:
            raise ValueError("Choose an expiry date from today up to one year ahead.")
    if kind=="offer" and expires is None:
        raise ValueError("Special offers need an expiry date.")
    return kind,title,description,price,expires

def owner_account(conn, uid, lock=False):
    row=conn.execute("SELECT account_type,business_name FROM users WHERE id=%s"+(" FOR UPDATE" if lock else ""),(uid,)).fetchone()
    return row if row else (None,None)

def owner_listing(conn, uid):
    row=conn.execute("""SELECT id,business_name,region_slug,category,town,description,state,review_reason
      FROM business_directory WHERE user_id=%s""",(uid,)).fetchone()
    return dict(zip(("id","business_name","region_slug","category","town","description","state","review_reason"),row)) if row else None

def save_listing(conn,uid,form):
    kind,name=owner_account(conn,uid,True)
    if kind!="business" or not name:
        raise ValueError("Switch to a Business account first.")
    region,category,town,description=listing_fields(form)
    old=conn.execute("SELECT id,business_name FROM business_directory WHERE user_id=%s FOR UPDATE",(uid,)).fetchone()
    if old and old[1]!=name:
        conn.execute("UPDATE business_catalog SET state='withdrawn',updated_at=NOW() WHERE business_id=%s AND state IN ('pending','published')",(old[0],))
    return conn.execute("""INSERT INTO business_directory(user_id,business_name,region_slug,category,town,description)
        VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT(user_id) DO UPDATE SET business_name=EXCLUDED.business_name,region_slug=EXCLUDED.region_slug,
          category=EXCLUDED.category,town=EXCLUDED.town,description=EXCLUDED.description,state='pending',
          review_reason=NULL,reviewed_by=NULL,reviewed_at=NULL,updated_at=NOW()
        RETURNING id""",(uid,name,region,category,town,description)).fetchone()[0]

def withdraw_business(conn,uid):
    return conn.execute("""UPDATE business_directory SET state='withdrawn',updated_at=NOW()
      WHERE user_id=%s AND state IN ('pending','published') RETURNING id""",(uid,)).fetchone() is not None

def public_predicate(viewer=None):
    where=f"""d.state='published' AND u.account_type='business' AND d.business_name=u.business_name
       AND COALESCE(u.account_status,'active') IN ('active','registered','verified')
       AND (NOT EXISTS(SELECT 1 FROM registration_account r WHERE r.user_id=u.id)
           OR (u.account_status='verified' AND (SELECT COUNT(*) FROM registration_consent rc WHERE rc.user_id=u.id
               AND rc.policy_key IN ('terms','privacy','safety','verification_disclosure'))>=4)
           OR {basic_sql('u')})
       AND {public_account_sql('u')} AND {HOME_MEMBER_SQL}
       AND COALESCE((SELECT pc.profile_status FROM profile_core pc WHERE pc.user_id=u.id),'active')='active'
       AND COALESCE((SELECT pv.profile_visibility FROM profile_privacy_v2 pv WHERE pv.user_id=u.id),'public')='public'
       AND NOT EXISTS(SELECT 1 FROM profile_privacy p WHERE p.user_id=u.id AND (NOT p.searchable OR NOT p.discoverable))"""
    params=[]
    if viewer is not None:
        where+=""" AND NOT EXISTS(SELECT 1 FROM profile_blocked b WHERE
          (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocked_id=%s AND b.blocker_id=u.id))"""
        params.extend([viewer,viewer])
    return where,params

# Only approved business logos can appear here, and only when the normal public-photo audience permits them.
LOGO_SQL="""CASE WHEN COALESCE((SELECT pv.photos_vis FROM profile_privacy_v2 pv WHERE pv.user_id=u.id),'public')='public'
    THEN (SELECT '/profile/photo/'||m.id::text FROM profile_media m
        WHERE m.user_id=u.id AND m.business_logo AND m.is_primary AND m.is_visible
          AND m.review_status='approved' AND m.moderation_status='approved' AND m.visibility_level='public'
          AND m.album_id IS NULL LIMIT 1) ELSE NULL END"""
FIELDS=f"d.id,d.business_name,d.region_slug,d.category,d.town,d.description,u.username,{LOGO_SQL}"
def business_row(r):
    return dict(zip(("id","name","region","category","town","description","username","logo"),r))

def directory(conn,viewer=None,region="",category="",q="",offset=0,offers=False):
    where,params=public_predicate(viewer)
    if region:
        where+=" AND d.region_slug=%s";params.append(region)
    if category:
        where+=" AND d.category=%s";params.append(category)
    if q:
        where+=" AND (strpos(lower(concat_ws(' ',d.business_name,d.town,d.description)),lower(%s))>0 OR EXISTS (SELECT 1 FROM business_catalog c WHERE c.business_id=d.id AND c.state='published' AND (c.expires_on IS NULL OR c.expires_on >= (NOW() AT TIME ZONE 'Africa/Windhoek')::date) AND strpos(lower(concat_ws(' ',c.title,c.description)),lower(%s))>0))"
        params.extend([q,q])
    if offers:
        where+=" AND EXISTS(SELECT 1 FROM business_catalog c WHERE c.business_id=d.id AND c.kind='offer' AND c.state='published' AND c.expires_on >= (NOW() AT TIME ZONE 'Africa/Windhoek')::date)"
    from services.business_growth import ACTIVE_PROMOTION
    rows=conn.execute(f"""SELECT {FIELDS}, {ACTIVE_PROMOTION} AS sponsored FROM business_directory d JOIN users u ON u.id=d.user_id
        WHERE {where} ORDER BY sponsored DESC,lower(d.business_name),d.id LIMIT 25 OFFSET %s""",[*params,offset]).fetchall()
    return [dict(business_row(r),sponsored=bool(r[8])) for r in rows]

def detail(conn,bid,viewer=None):
    where,params=public_predicate(viewer)
    row=conn.execute(f"SELECT {FIELDS} FROM business_directory d JOIN users u ON u.id=d.user_id WHERE {where} AND d.id=%s",[*params,bid]).fetchone()
    if not row:return None,[]
    items=conn.execute("""SELECT id,kind,title,description,price,expires_on,state,review_reason FROM business_catalog
       WHERE business_id=%s AND state='published' AND (expires_on IS NULL OR expires_on >= (NOW() AT TIME ZONE 'Africa/Windhoek')::date)
       ORDER BY (kind='offer') DESC,updated_at DESC,id DESC LIMIT 100""",(bid,)).fetchall()
    return business_row(row),[item_row(r) for r in items]

def item_row(r):
    return dict(zip(("id","kind","title","description","price","expires_on","state","review_reason"),r))

def owner_items(conn,bid):
    return [item_row(r) for r in conn.execute("""SELECT id,kind,title,description,price,expires_on,state,review_reason FROM business_catalog
       WHERE business_id=%s ORDER BY updated_at DESC,id DESC LIMIT 100""",(bid,)).fetchall()]

def save_item(conn,uid,form,item_id=None):
    account=owner_account(conn,uid,True)
    listing=conn.execute("SELECT id,business_name,state FROM business_directory WHERE user_id=%s FOR UPDATE",(uid,)).fetchone()
    if not listing or account!=("business",listing[1]) or listing[2] not in ("pending","published"):
        raise ValueError("Submit your business listing first.")
    kind,title,description,price,expires=catalog_fields(form)
    if item_id is not None:
        row=conn.execute("""UPDATE business_catalog SET kind=%s,title=%s,description=%s,price=%s,expires_on=%s,
          state='pending',review_reason=NULL,reviewed_by=NULL,reviewed_at=NULL,updated_at=NOW()
          WHERE id=%s AND business_id=%s RETURNING id""",(kind,title,description,price,expires,item_id,listing[0])).fetchone()
        if not row: raise ValueError("Catalog entry not found.")
        return row[0]
    count=conn.execute("SELECT count(*) FROM business_catalog WHERE business_id=%s AND created_at>NOW()-interval '24 hours'",(listing[0],)).fetchone()[0]
    active=conn.execute("SELECT count(*) FROM business_catalog WHERE business_id=%s AND state IN ('pending','published')",(listing[0],)).fetchone()[0]
    if count>=10 or active>=100:
        raise ValueError("Catalog limit reached. Withdraw older entries or try again tomorrow.")
    return conn.execute("""INSERT INTO business_catalog(business_id,kind,title,description,price,expires_on)
       VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",(listing[0],kind,title,description,price,expires)).fetchone()[0]

def withdraw_item(conn,uid,iid):
    return conn.execute("""UPDATE business_catalog c SET state='withdrawn',updated_at=NOW()
        FROM business_directory d WHERE c.business_id=d.id AND d.user_id=%s AND c.id=%s
        AND c.state IN ('pending','published') RETURNING c.id""",(uid,iid)).fetchone() is not None

def review_queue(conn):
    businesses=conn.execute("""SELECT d.id,d.business_name,d.region_slug,d.category,d.town,d.description,d.state,u.username
      FROM business_directory d JOIN users u ON u.id=d.user_id WHERE d.state IN ('pending','published')
      ORDER BY (d.state='pending') DESC,d.updated_at DESC LIMIT 100""").fetchall()
    items=conn.execute("""SELECT c.id,d.business_name,c.kind,c.title,c.description,c.price,c.expires_on,c.state,d.state
      FROM business_catalog c JOIN business_directory d ON d.id=c.business_id WHERE c.state IN ('pending','published')
      ORDER BY (c.state='pending') DESC,c.updated_at DESC LIMIT 100""").fetchall()
    return ([dict(zip(("id","name","region","category","town","description","state","username"),r)) for r in businesses],
       [dict(zip(("id","name","kind","title","description","price","expires_on","state","business_state"),r)) for r in items])

def review(conn,context,kind,target,decision,reason="",ip=None):
    from services.admin_audit_service import write_event
    if kind not in ("business","item") or decision not in ("publish","reject","remove"):
        raise ValueError("Invalid review decision.")
    reason=(reason or "").strip()[:500]
    if decision!="publish" and not reason:
        raise ValueError("A reason is required.")
    table="business_directory" if kind=="business" else "business_catalog"
    row=conn.execute(f"SELECT state FROM {table} WHERE id=%s FOR UPDATE",(target,)).fetchone()
    if not row or (decision in ("publish","reject") and row[0]!="pending") or (decision=="remove" and row[0]!="published"):
        raise ValueError("Entry is no longer available for that decision.")
    if decision=="publish":
        where,params=public_predicate()
        # A pending directory entry may be approved if all non-publication checks hold.
        where=where.replace("d.state='published' AND ","",1)
        if kind=="business":
            eligible=conn.execute(f"SELECT 1 FROM business_directory d JOIN users u ON u.id=d.user_id WHERE {where} AND d.id=%s",[*params,target]).fetchone()
        else:
            eligible=conn.execute(f"""SELECT 1 FROM business_catalog c JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id
              WHERE {where} AND d.state='published' AND c.id=%s AND (c.expires_on IS NULL OR c.expires_on>=(NOW() AT TIME ZONE 'Africa/Windhoek')::date)""",[*params,target]).fetchone()
        if not eligible: raise ValueError("Business account or listing is not publicly eligible, or offer has expired.")
    state={"publish":"published","reject":"rejected","remove":"withdrawn"}[decision]
    conn.execute(f"""UPDATE {table} SET state=%s,review_reason=%s,reviewed_by=%s,reviewed_at=NOW(),updated_at=NOW() WHERE id=%s""",
        (state,reason or None,context["user_id"],target))
    write_event(conn,actor_staff_id=context["staff_id"],actor_user_id=context["user_id"],action="business_hub."+decision,
        target_type=kind,target_id=target,previous_state={"state":row[0]},new_state={"state":state},reason=reason,request_ip=ip)
