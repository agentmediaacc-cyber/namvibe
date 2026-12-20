"""Private business requests and opt-in storefront shopping, without payments."""
from datetime import datetime,timedelta
from decimal import Decimal
from uuid import UUID
from services import business_hub as hub,business_growth as growth
from services.discovery_policy import public_account_sql
from services.namibia_regions import TZ
from services.notification_service import create_notification

REQUEST_KINDS={"enquiry":"Enquiry","appointment":"Appointment request","cart":"Cart request"}
COLLECTIONS={"saved":("business_saved_items",100),"cart":("business_cart_items",40)}
LIVE=growth.LIVE_ITEM

def request_key(value):
    try:return UUID(str(value))
    except (ValueError,TypeError,AttributeError):raise ValueError("Refresh the page and try again.")

def quantity_value(value):
    try:n=int(value)
    except (ValueError,TypeError):raise ValueError("Choose a quantity from 1 to 20.")
    if not 1<=n<=20:raise ValueError("Choose a quantity from 1 to 20.")
    return n

def appointment_value(value,now=None):
    now=now or datetime.now(TZ)
    try:
        result=datetime.fromisoformat(str(value))
        if result.tzinfo is not None or result.second or result.microsecond or result.minute not in (0,30):raise ValueError
        result=result.replace(tzinfo=TZ)
    except (TypeError,ValueError):raise ValueError("Choose a local date and time on a half-hour boundary.")
    if not now+timedelta(minutes=30)<=result<=now+timedelta(days=180):
        raise ValueError("Choose an appointment at least 30 minutes ahead, within the next 180 days.")
    return result

def request_note(value,limit=500,required=False):
    value=(value or "").strip()
    if len(value)>limit or (required and len(value)<3):raise ValueError(f"Enter {'a message of 3–' if required else 'at most '}{limit} characters.")
    return value

def business_access(conn,bid,viewer,require_requests=False,lock=False):
    if lock:
        row=conn.execute("SELECT user_id FROM business_directory WHERE id=%s",(bid,)).fetchone()
        if not row:raise ValueError("Business is unavailable.")
        ids=sorted(set([viewer,row[0]]))
        conn.execute("SELECT id FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(ids,)).fetchall()
    where,params=hub.public_predicate(viewer)
    row=conn.execute(f"""SELECT d.user_id,d.business_name,d.accept_requests,u.username FROM business_directory d
        JOIN users u ON u.id=d.user_id WHERE {where} AND d.id=%s"""+(" FOR UPDATE OF d" if lock else ""),[*params,bid]).fetchone()
    if not row or row[0]==viewer:raise ValueError("Business is unavailable for this action.")
    if require_requests and not row[2]:raise ValueError("This business is not accepting requests right now.")
    return row

def storefront_extras(conn,business,viewer,items):
    bid=business["id"]
    row=conn.execute("SELECT accept_requests FROM business_directory WHERE id=%s",(bid,)).fetchone()
    saved=set()
    if viewer and items:
        saved={r[0] for r in conn.execute("SELECT item_id FROM business_saved_items WHERE user_id=%s AND item_id=ANY(%s)",(viewer,[i["id"] for i in items])).fetchall()}
    # Regional discovery is based only on the storefront's public region, never GPS or a home address.
    where,params=hub.public_predicate(viewer)
    rows=conn.execute(f"""SELECT d.id,d.business_name,d.town,d.category
         FROM business_directory d JOIN users u ON u.id=d.user_id WHERE {where} AND d.region_slug=%s AND d.id<>%s
         ORDER BY (d.category=%s) DESC,lower(d.business_name),d.id LIMIT 3""",[*params,business["region"],bid,business["category"]]).fetchall()
    return dict(accept_requests=bool(row and row[0]),saved_ids=saved,related=[dict(zip(("id","name","town","category"),r)) for r in rows])

def owner_settings(conn,uid,enabled):
    bid,_,_=growth.owner_business(conn,uid,True)
    conn.execute("UPDATE business_directory SET accept_requests=%s WHERE id=%s",(enabled,bid))

def visible_item(conn,uid,iid,require_cart=False):
    where,params=hub.public_predicate(uid)
    row=conn.execute(f"""SELECT c.id,c.title,c.kind,c.price,d.id,d.user_id,d.accept_requests
      FROM business_catalog c JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id
      WHERE {where} AND {LIVE} AND c.id=%s""",[*params,iid]).fetchone()
    if not row or row[5]==uid:raise ValueError("This catalog entry is unavailable.")
    if require_cart and (row[2] not in ("product","offer") or row[3] is None or not row[6]):raise ValueError("This entry is not available for a cart request.")
    return row

def collection_action(conn,uid,collection,iid,action,quantity=None,bid=None):
    if collection not in COLLECTIONS or not iid:raise ValueError("Invalid catalog entry.")
    table,cap=COLLECTIONS[collection]
    conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE",(uid,)).fetchone()
    if action=="remove":
        conn.execute(f"DELETE FROM {table} WHERE user_id=%s AND item_id=%s",(uid,iid))
        return
    if action not in ("add","update") or (collection=="saved" and action!="add"):raise ValueError("Invalid action.")
    entry=visible_item(conn,uid,iid,collection=="cart")
    if bid is not None and entry[4]!=bid:raise ValueError("Catalog entry does not belong to this business.")
    if conn.execute(f"SELECT count(*) FROM {table} WHERE user_id=%s",(uid,)).fetchone()[0]>=cap and not conn.execute(f"SELECT 1 FROM {table} WHERE user_id=%s AND item_id=%s",(uid,iid)).fetchone():
        raise ValueError("Your list is full. Remove an entry first.")
    if collection=="saved":
        conn.execute("INSERT INTO business_saved_items(user_id,item_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(uid,iid))
    elif action=="add":
        conn.execute("INSERT INTO business_cart_items(user_id,item_id,quantity) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",(uid,iid,quantity_value(quantity or 1)))
    else:
        if not conn.execute("UPDATE business_cart_items SET quantity=%s WHERE user_id=%s AND item_id=%s RETURNING item_id",(quantity_value(quantity),uid,iid)).fetchone():raise ValueError("Cart entry not found.")

def collections(conn,uid,collection):
    table,_=COLLECTIONS[collection];where,params=hub.public_predicate(uid)
    qty="s.quantity" if collection=="cart" else "1"
    rows=conn.execute(f"""SELECT s.item_id,{qty},v.title,v.kind,v.price,v.bid,v.business,v.accept_requests
      FROM {table} s LEFT JOIN (SELECT c.id,c.title,c.kind,c.price,d.id AS bid,d.business_name AS business,d.accept_requests
        FROM business_catalog c JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id
        WHERE {where} AND {LIVE} AND d.user_id<>%s) v ON v.id=s.item_id
      WHERE s.user_id=%s ORDER BY s.created_at DESC,s.item_id DESC""",[*params,uid,uid]).fetchall()
    return [dict(zip(("id","quantity","title","kind","price","bid","business","accept_requests"),r)) for r in rows]

def cart_groups(rows):
    groups={};unavailable=[]
    for row in rows:
        if not row["bid"] or row["price"] is None or row["kind"] not in ("product","offer") or not row["accept_requests"]:
            unavailable.append(row);continue
        group=groups.setdefault(row["bid"],{"name":row["business"],"items":[],"total":Decimal("0")})
        group["items"].append(row);group["total"]+=row["price"]*row["quantity"]
    return groups,unavailable

def _notice(conn,user_id,request_id,title,phase):
    # Generic content only, no enquiry text or private appointment details in notifications.
    create_notification(conn,user_id,"system",title,"Open Business Hub to view the update.",
      link_url=f"/businesses/requests/{request_id}",dedupe_key=f"business-request:{request_id}:{phase}")

def create_request(conn,uid,bid,kind,form):
    if kind not in REQUEST_KINDS:raise ValueError("Invalid customer request.")
    key=request_key(form.get("client_key"))
    existing=conn.execute("SELECT id,business_id,kind FROM business_customer_requests WHERE customer_id=%s AND client_key=%s",(uid,key)).fetchone()
    if existing:
        if existing[1:]!=(bid,kind):raise ValueError("Refresh the page before submitting another request.")
        return existing[0]
    owner,name,_,_=business_access(conn,bid,uid,True,True)
    # The user rows are locked at this point; repeat idempotency check after waiting for the lock.
    existing=conn.execute("SELECT id,business_id,kind FROM business_customer_requests WHERE customer_id=%s AND client_key=%s",(uid,key)).fetchone()
    if existing:
        if existing[1:]!=(bid,kind):raise ValueError("Refresh the page before submitting another request.")
        return existing[0]
    if form.get("consent")!="yes":raise ValueError("Confirm that you want to share this request with the business.")
    daily,pending=conn.execute("""SELECT count(*) FILTER(WHERE created_at>NOW()-interval '24 hours'),
      count(*) FILTER(WHERE state='pending') FROM business_customer_requests WHERE customer_id=%s""",(uid,)).fetchone()
    if daily>=12 or pending>=20:raise ValueError("Request limit reached. Wait or cancel older pending requests.")
    message=request_note(form.get("message"),required=kind=="enquiry")
    when=appointment_value(form.get("appointment")) if kind=="appointment" else None
    item_id=None;item_title=None;lines=[]
    if kind=="cart":
        # Lock the business and buyer above; listing, item and prices are always checked on the server.
        raw=conn.execute("""SELECT c.id,c.title,c.price,s.quantity,c.state,c.kind,c.expires_on
          FROM business_cart_items s JOIN business_catalog c ON c.id=s.item_id WHERE s.user_id=%s AND c.business_id=%s ORDER BY c.id""",(uid,bid)).fetchall()
        today=datetime.now(TZ).date()
        if not raw or any(r[2] is None or r[4]!="published" or r[5] not in ("product","offer") or (r[6] is not None and r[6]<today) for r in raw):
            raise ValueError("Cart contains unavailable entries. Remove them and try again.")
        lines=[r[:4] for r in raw]
    elif form.get("item_id"):
        try:item_id=int(form.get("item_id"))
        except (ValueError,TypeError):raise ValueError("Choose an available catalog entry.")
        entry=visible_item(conn,uid,item_id)
        if entry[4]!=bid or (kind=="appointment" and entry[2]!="service"):raise ValueError("Choose a service or catalog entry from this business.")
        item_title=entry[1]
    rid=conn.execute("""INSERT INTO business_customer_requests(business_id,customer_id,business_name,kind,item_id,item_title,message,requested_at,client_key)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",(bid,uid,name,kind,item_id,item_title,message,when,key)).fetchone()[0]
    for iid,title,price,qty in lines:
        conn.execute("INSERT INTO business_request_lines(request_id,item_id,title,quantity,unit_price) VALUES(%s,%s,%s,%s,%s)",(rid,iid,title,qty,price))
    if lines:conn.execute("DELETE FROM business_cart_items WHERE user_id=%s AND item_id=ANY(%s)",(uid,[r[0] for r in lines]))
    _notice(conn,owner,rid,"New business customer request","created")
    return rid

# Restrict owner-side access to the original business identity, and stop new contact after a block.
OWNER_RULE="""r.owner_visible AND u.account_type='business' AND u.business_name=d.business_name
   AND r.business_name=d.business_name AND NOT EXISTS(SELECT 1 FROM profile_blocked b
      WHERE (b.blocker_id=d.user_id AND b.blocked_id=r.customer_id) OR (b.blocker_id=r.customer_id AND b.blocked_id=d.user_id))"""
REQUEST_FIELDS="""r.id,r.business_id,r.business_name,r.kind,r.item_title,r.message,r.requested_at,
 r.state,r.response,r.created_at,r.updated_at,d.user_id,r.customer_id,u.username AS seller_username,a.username AS customer_username"""
REQUEST_KEYS=("id","bid","business","kind","item_title","message","when","state","response","created","updated","seller_id","customer_id","seller_username","customer_username")
REQUEST_JOIN="""FROM business_customer_requests r JOIN business_directory d ON d.id=r.business_id
 JOIN users u ON u.id=d.user_id JOIN users a ON a.id=r.customer_id"""

def request_list(conn,uid,owner=False,offset=0):
    where=f"d.user_id=%s AND {OWNER_RULE}" if owner else "r.customer_id=%s"
    rows=conn.execute(f"SELECT {REQUEST_FIELDS} {REQUEST_JOIN} WHERE {where} ORDER BY r.updated_at DESC,r.id DESC LIMIT 31 OFFSET %s",(uid,offset)).fetchall()
    return [dict(zip(REQUEST_KEYS,r)) for r in rows]

def get_request(conn,uid,rid):
    row=conn.execute(f"""SELECT {REQUEST_FIELDS}, ({OWNER_RULE}) AS seller_available {REQUEST_JOIN}
      WHERE r.id=%s AND (r.customer_id=%s OR (d.user_id=%s AND {OWNER_RULE}))""",(rid,uid,uid)).fetchone()
    if not row:return None
    result=dict(zip((*REQUEST_KEYS,"seller_available"),row))
    result["as_owner"]=result["seller_id"]==uid
    # Customer retains their own request history; hide chat links when original identity is no longer valid.
    result["lines"]=conn.execute("SELECT title,quantity,unit_price FROM business_request_lines WHERE request_id=%s ORDER BY title,item_id",(rid,)).fetchall()
    result["total"]=sum((r[1]*r[2] for r in result["lines"]),Decimal("0"))
    result["messages"]=conn.execute("SELECT sender_id,body,created_at FROM business_request_messages WHERE request_id=%s ORDER BY id LIMIT 100",(rid,)).fetchall()
    result["can_reply"]=bool(result["seller_available"] and result["state"] in ("pending","accepted"))

    return result

def update_request(conn,uid,rid,action,note=""):
    r=get_request(conn,uid,rid)
    if not r:raise ValueError("Request not found.")
    # Consistent locking: all participating user rows, then directory, then request.
    conn.execute("SELECT id FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(sorted({r["seller_id"],r["customer_id"]}),)).fetchall()
    conn.execute("SELECT id FROM business_directory WHERE id=%s FOR UPDATE",(r["bid"],)).fetchone()
    conn.execute("SELECT id FROM business_customer_requests WHERE id=%s FOR UPDATE",(rid,)).fetchone()
    r=get_request(conn,uid,rid)
    if not r:raise ValueError("Request is no longer accessible.")
    if conn.execute("SELECT 1 FROM business_purchase_orders WHERE request_id=%s",(rid,)).fetchone():raise ValueError("Manage this purchase using the order controls.")
    allowed={"pending":{"accept":"accepted","decline":"declined"},"accepted":{"complete":"completed","cancel":"cancelled"}} if r["as_owner"] else {"pending":{"cancel":"cancelled"},"accepted":{"cancel":"cancelled"}}
    state=allowed.get(r["state"],{}).get(action)
    if not state:raise ValueError("This request has already changed or that action is unavailable.")
    if r["as_owner"]:
        note=request_note(note,400)
        if action=="accept":
            business_access(conn,r["bid"],r["customer_id"])
            if not conn.execute(f"SELECT 1 FROM users a WHERE a.id=%s AND {public_account_sql('a')}",(r["customer_id"],)).fetchone():raise ValueError("Customer account is unavailable.")
            if r["kind"]=="appointment":
                if r["when"]<=datetime.now(TZ):raise ValueError("This appointment time has passed. Decline and ask for a new time.")
                if conn.execute("""SELECT 1 FROM business_customer_requests WHERE business_id=%s AND kind='appointment' AND state='accepted' AND owner_visible AND requested_at=%s AND id<>%s""",(r["bid"],r["when"],rid)).fetchone():raise ValueError("You already confirmed another appointment at this time.")
        conn.execute("UPDATE business_customer_requests SET state=%s,response=%s,updated_at=NOW() WHERE id=%s",(state,note or None,rid))
        _notice(conn,r["customer_id"],rid,"Business request updated",state)
    else:
        conn.execute("UPDATE business_customer_requests SET state=%s,updated_at=NOW() WHERE id=%s",(state,rid))
        if r["seller_available"]:_notice(conn,r["seller_id"],rid,"Customer request cancelled",state)
    return state

def post_request_message(conn,uid,rid,form):
    r=get_request(conn,uid,rid)
    if not r:raise ValueError("Request not found.")
    key=request_key(form.get("client_key"))
    body=request_note(form.get("body"),required=True)
    conn.execute("SELECT id FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(sorted({r["seller_id"],r["customer_id"]}),)).fetchall()
    conn.execute("SELECT id FROM business_directory WHERE id=%s FOR UPDATE",(r["bid"],)).fetchone()
    conn.execute("SELECT id FROM business_customer_requests WHERE id=%s FOR UPDATE",(rid,)).fetchone()
    r=get_request(conn,uid,rid)
    if not r or not r["can_reply"]:raise ValueError("This request conversation is closed or unavailable.")
    if not conn.execute(f"""SELECT count(*) FROM users a WHERE a.id=ANY(%s)
         AND COALESCE(a.account_status,'active') IN ('active','registered','verified') AND {public_account_sql('a')}""",(sorted({r["seller_id"],r["customer_id"]}),)).fetchone()[0]==2:
        raise ValueError("A participant account is unavailable.")
    if conn.execute("SELECT 1 FROM business_request_messages WHERE request_id=%s AND sender_id=%s AND client_key=%s",(rid,uid,key)).fetchone():return
    if len(r["messages"])>=100 or conn.execute("SELECT count(*) FROM business_request_messages WHERE sender_id=%s AND created_at>NOW()-interval '24 hours'",(uid,)).fetchone()[0]>=30:
        raise ValueError("Request message limit reached.")
    mid=conn.execute("INSERT INTO business_request_messages(request_id,sender_id,body,client_key) VALUES(%s,%s,%s,%s) RETURNING id",(rid,uid,body,key)).fetchone()[0]
    conn.execute("UPDATE business_customer_requests SET updated_at=NOW() WHERE id=%s",(rid,))
    peer=r["customer_id"] if r["as_owner"] else r["seller_id"]
    _notice(conn,peer,rid,"New message in your business request",f"message-{mid}")
