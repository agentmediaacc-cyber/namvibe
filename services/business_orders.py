"""Negotiated local sales with pay on delivery. No wallet debits, cash custody or payouts."""
from decimal import Decimal,InvalidOperation
import re
from datetime import datetime,timedelta
from services import business_market as market,business_hub as hub,business_growth as growth
from services.namibia_regions import TZ
from services.admin_audit_service import write_event

STATES={"negotiating":"Negotiating price","agreed":"Price agreed","confirmed":"Pay on delivery confirmed",
 "dispatched":"Ready / dispatched","received":"Buyer received","completed":"Completed (cash confirmed by seller)",
 "cancelled":"Cancelled","disputed":"Dispute open","resolved":"Dispute closed"}
OPEN=("negotiating","agreed","confirmed","dispatched","received")
KEYS=("id","request_id","amount","proposed_by","version","state","method","agreed_at","dispatched_at","received_at","cash_confirmed_at","dispute_reason","resolution","created","updated")
FIELDS="id,request_id,amount_nad,proposed_by,version,state,payment_method,agreed_at,dispatched_at,received_at,cash_confirmed_at,dispute_reason,resolution,created_at,updated_at"

def money(value):
    raw=str(value or "").strip()
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?",raw):raise ValueError("Enter a negotiated N$ total with up to two decimal places.")
    try:amount=Decimal(raw)
    except InvalidOperation:raise ValueError("Enter a valid price.")
    if not Decimal("0.01")<=amount<=Decimal("99999999.99"):raise ValueError("Enter a positive negotiated total.")
    return amount.quantize(Decimal("0.01"))

def order_for(conn,rid,lock=False):
    row=conn.execute(f"SELECT {FIELDS} FROM business_purchase_orders WHERE request_id=%s"+(" FOR UPDATE" if lock else ""),(rid,)).fetchone()
    if not row:return None
    o=dict(zip(KEYS,row))
    o["events"]=conn.execute("SELECT actor_id,action,old_state,new_state,amount_nad,note,created_at FROM business_order_events WHERE order_id=%s ORDER BY id DESC LIMIT 40",(o["id"],)).fetchall()
    return o

def eligible_request(conn,r):
    if r["kind"] not in ("enquiry","cart"):return False
    where,params=hub.public_predicate(r["customer_id"])
    common=f"JOIN business_directory d ON d.id=c.business_id JOIN users u ON u.id=d.user_id WHERE {where} AND {growth.LIVE_ITEM} AND c.kind IN ('product','offer')"
    if r["kind"]=="cart":
        if not r["lines"]:return False
        count=conn.execute(f"""SELECT count(*) FROM business_request_lines l JOIN business_catalog c ON c.id=l.item_id
            {common} AND l.request_id=%s AND d.id=%s""",[*params,r["id"],r["bid"]]).fetchone()[0]
        return count==len(r["lines"])
    return bool(conn.execute(f"""SELECT 1 FROM business_customer_requests r JOIN business_catalog c ON c.id=r.item_id
        {common} AND r.id=%s AND d.id=%s""",[*params,r["id"],r["bid"]]).fetchone())

def _event(conn,oid,uid,action,old,state,amount,note=None):
    conn.execute("""INSERT INTO business_order_events(order_id,actor_id,action,old_state,new_state,amount_nad,note)
     VALUES(%s,%s,%s,%s,%s,%s,%s)""",(oid,uid,action,old,state,amount,note or None))

def _sync_request(conn,rid,state):
    next_state={"agreed":"accepted","confirmed":"accepted","dispatched":"accepted","received":"accepted",
     "completed":"completed","cancelled":"cancelled","resolved":"completed"}.get(state)
    if next_state:conn.execute("UPDATE business_customer_requests SET state=%s,updated_at=NOW() WHERE id=%s",(next_state,rid))
    else:conn.execute("UPDATE business_customer_requests SET updated_at=NOW() WHERE id=%s",(rid,))

def _lock_request(conn,uid,rid):
    r=market.get_request(conn,uid,rid)
    if not r:raise ValueError("Request not found.")
    conn.execute("SELECT id FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(sorted({r["seller_id"],r["customer_id"]}),)).fetchall()
    conn.execute("SELECT id FROM business_directory WHERE id=%s FOR UPDATE",(r["bid"],)).fetchone()
    conn.execute("SELECT id FROM business_customer_requests WHERE id=%s FOR UPDATE",(rid,)).fetchone()
    r=market.get_request(conn,uid,rid)
    if not r:raise ValueError("Request is now unavailable.")
    return r

def _live_parties(conn,r):
    if not r["seller_available"]:raise ValueError("The business relationship is no longer available.")
    # The original users may complete an existing sale after the public storefront is paused.
    n=conn.execute("""SELECT count(*) FROM users a WHERE a.id=ANY(%s)
        AND COALESCE(a.account_status,'active') IN ('active','registered','verified')
        AND NOT EXISTS(SELECT 1 FROM profile_moderation pm WHERE pm.user_id=a.id AND COALESCE(pm.account_status,'active') IN ('suspended','banned','blocked','rejected','inactive','deactivated','deleted'))""",
        (sorted({r["seller_id"],r["customer_id"]}),)).fetchone()[0]
    if n!=2:raise ValueError("A participant is unavailable.")

def perform(conn,uid,rid,form):
    action=form.get("action")
    if action=="wallet":raise ValueError("Protected wallet payment is not available yet. No funds were moved.")
    r=_lock_request(conn,uid,rid)
    o=order_for(conn,rid,True)
    note=market.request_note(form.get("note"),500,required=action=="dispute")
    try:version=int(form.get("version",0))
    except (TypeError,ValueError):raise ValueError("Refresh the request before continuing.")
    if o and version!=o["version"]:raise ValueError("The order changed. Refresh and review the latest terms.")
    if not o:
        if action!="propose" or version!=0 or r["state"] not in ("pending","accepted") or not eligible_request(conn,r):raise ValueError("This request cannot start a purchase negotiation.")
        _live_parties(conn,r)
        amount=money(form.get("amount"))
        oid=conn.execute("INSERT INTO business_purchase_orders(request_id,amount_nad,proposed_by) VALUES(%s,%s,%s) RETURNING id",(rid,amount,uid)).fetchone()[0]
        _event(conn,oid,uid,"propose",None,"negotiating",amount,note)
        _sync_request(conn,rid,"negotiating")
        market._notice(conn,r["customer_id"] if r["as_owner"] else r["seller_id"],rid,"New marketplace price proposal",f"order-{oid}-1")
        return "negotiating"
    oid=o["id"];old=o["state"];owner=r["as_owner"];amount=o["amount"];extra="";values=[]
    if action=="propose" and old=="negotiating":
        _live_parties(conn,r)
        if not eligible_request(conn,r):raise ValueError("A catalog item is no longer available. Cancel or contact the business.")
        amount=money(form.get("amount"));state="negotiating"
        extra=",amount_nad=%s,proposed_by=%s";values=[amount,uid]
    elif action=="agree" and old=="negotiating" and o["proposed_by"]!=uid and o["proposed_by"] is not None:
        _live_parties(conn,r)
        if not eligible_request(conn,r):raise ValueError("A catalog item is no longer available.")
        state="agreed";extra=",agreed_at=NOW()"
    elif action=="cod" and old=="agreed" and not owner:
        _live_parties(conn,r)
        if not eligible_request(conn,r):raise ValueError("A catalog item is no longer available.")
        if form.get("consent")!="yes":raise ValueError("Confirm that payment is made directly on receipt, not through NamVibe.")
        state="confirmed";extra=",payment_method='cod'"
    elif action=="dispatch" and old=="confirmed" and owner:
        _live_parties(conn,r);state="dispatched";extra=",dispatched_at=NOW()"
    elif action=="received" and old=="dispatched" and not owner:
        _live_parties(conn,r)
        if form.get("consent")!="yes":raise ValueError("Confirm actual receipt of all agreed products.")
        state="received";extra=",received_at=NOW()"
    elif action=="cash_received" and old=="received" and owner:
        _live_parties(conn,r)
        if form.get("consent")!="yes":raise ValueError("Confirm that you actually received the agreed cash payment.")
        state="completed";extra=",cash_confirmed_at=NOW()"
    elif action=="cancel" and old in ("negotiating","agreed","confirmed"):
        state="cancelled"
    elif action=="dispute" and (old in ("confirmed","dispatched","received") or (old=="completed" and o["updated"]>=datetime.now(TZ)-timedelta(days=7))):
        state="disputed";extra=",dispute_reason=%s";values=[note]
    else:raise ValueError("This action is not available for the current order.")
    conn.execute(f"UPDATE business_purchase_orders SET state=%s,version=version+1,updated_at=NOW(){extra} WHERE id=%s",(state,*values,oid))
    _event(conn,oid,uid,action,old,state,amount,note)
    _sync_request(conn,rid,state)
    if r["seller_available"]:market._notice(conn,r["customer_id"] if owner else r["seller_id"],rid,"Marketplace order updated",f"order-{oid}-{o['version']+1}")
    return state

def identity_changed(conn,uid):
    conn.execute("SELECT id FROM business_directory WHERE user_id=%s FOR UPDATE",(uid,)).fetchall()
    conn.execute("""SELECT r.id FROM business_customer_requests r JOIN business_directory d ON d.id=r.business_id WHERE d.user_id=%s FOR UPDATE OF r""",(uid,)).fetchall()
    rows=conn.execute("""SELECT o.id,o.request_id,o.state,o.amount_nad FROM business_purchase_orders o
       JOIN business_customer_requests r ON r.id=o.request_id JOIN business_directory d ON d.id=r.business_id
       WHERE d.user_id=%s AND o.state IN ('negotiating','agreed','confirmed','dispatched','received') FOR UPDATE OF o""",(uid,)).fetchall()
    for oid,rid,old,amount in rows:
        state="cancelled" if old in ("negotiating","agreed") else "disputed"
        note="Business identity changed; support review required." if state=="disputed" else "Business identity changed."
        conn.execute("""UPDATE business_purchase_orders SET state=%s,version=version+1,updated_at=NOW(),
           dispute_reason=CASE WHEN %s='disputed' THEN %s ELSE dispute_reason END WHERE id=%s""",(state,state,note,oid))
        _event(conn,oid,uid,"identity_changed",old,state,amount,note)

def disputes(conn):
    return conn.execute("""SELECT o.id,o.request_id,r.business_name,o.amount_nad,o.dispute_reason,o.updated_at
     FROM business_purchase_orders o JOIN business_customer_requests r ON r.id=o.request_id WHERE o.state='disputed'
     ORDER BY o.updated_at DESC LIMIT 100""").fetchall()

def resolve(conn,context,oid,note,ip):
    note=market.request_note(note,500,True)
    parties=conn.execute("""SELECT r.id,r.business_id,r.customer_id,d.user_id FROM business_purchase_orders o
       JOIN business_customer_requests r ON r.id=o.request_id JOIN business_directory d ON d.id=r.business_id WHERE o.id=%s""",(oid,)).fetchone()
    if not parties:raise ValueError("Dispute not found.")
    conn.execute("SELECT id FROM users WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(sorted({parties[2],parties[3]}),)).fetchall()
    conn.execute("SELECT id FROM business_directory WHERE id=%s FOR UPDATE",(parties[1],)).fetchone()
    conn.execute("SELECT id FROM business_customer_requests WHERE id=%s FOR UPDATE",(parties[0],)).fetchone()
    row=conn.execute("SELECT request_id,state,amount_nad FROM business_purchase_orders WHERE id=%s FOR UPDATE",(oid,)).fetchone()
    if not row or row[1]!="disputed":raise ValueError("Dispute is no longer open.")
    rid,old,amount=row
    conn.execute("UPDATE business_purchase_orders SET state='resolved',resolution=%s,version=version+1,updated_at=NOW() WHERE id=%s",(note,oid))
    _event(conn,oid,context["user_id"],"resolve",old,"resolved",amount,note)
    _sync_request(conn,rid,"resolved")
    write_event(conn,actor_staff_id=context["staff_id"],actor_user_id=context["user_id"],action="marketplace.dispute_resolved",target_type="business_order",target_id=oid,previous_state={"state":old},new_state={"state":"resolved"},reason=note,request_ip=ip)
    who=conn.execute("SELECT r.customer_id,d.user_id,r.owner_visible FROM business_customer_requests r JOIN business_directory d ON d.id=r.business_id WHERE r.id=%s",(rid,)).fetchone()
    if who:
        market._notice(conn,who[0],rid,"Marketplace dispute reviewed",f"order-{oid}-resolved")
        if who[2]:market._notice(conn,who[1],rid,"Marketplace dispute reviewed",f"order-{oid}-resolved")
