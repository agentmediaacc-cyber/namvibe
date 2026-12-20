"""Public local discovery, business-owner management, and staff moderation."""
from datetime import datetime
from io import BytesIO
from uuid import uuid4
import secrets
from flask import make_response,current_app,send_file,Blueprint,abort,flash,redirect,render_template,request,session,url_for
from services import business_hub as hub,business_growth as growth,business_market as market,business_shop as shop,business_orders as orders,staff_authz_service,authz_service
from services.namibia_regions import REGIONS

bp=Blueprint("business_hub",__name__)
def _app():
    import app
    return app

def _access():
    uid=session.get("user_id")
    if not uid:return None,False,None
    allowed,_,state=_app()._member_access_for(uid)
    return uid,bool(allowed or authz_service.basic_social(state) or state.get("state")=="ONBOARDING_REQUIRED"),state.get("next_path") or "/profile/setup"

def _owner():
    uid,allowed,setup=_access()
    if not allowed:
        if request.method!="GET":abort(403)
        return None,redirect(setup or url_for("login",next=request.path))
    return uid,None

def _template(name,**kwargs):
    return render_template("business_hub/"+name+".html",regions=REGIONS,categories=hub.CATEGORIES,kinds=hub.KINDS,**kwargs)

@bp.get("/businesses")
def index():
    viewer=session.get("user_id")
    try:filters=shop.filters(request.args)
    except ValueError:abort(400)
    if filters["view"]=="stores":
        rows=_app()._feed_read(lambda c:hub.directory(c,viewer,filters["region"],filters["category"],filters["q"],filters["offset"],filters["offers"]))
        return _template("index",rows=rows[:24],more=len(rows)>24,**filters)
    products=_app()._feed_read(lambda c:shop.product_feed(c,viewer,**filters))
    return _template("shop",products=products[:24],more=len(products)>24,fragment=False,**filters)

@bp.get("/businesses/<int:bid>")
def detail(bid):
    viewer=session.get("user_id")
    business,items,extras=_app()._feed_read(lambda c:_growth_detail(c,bid,viewer))
    if not business:abort(404)
    products=[dict(id=i["id"],title=i["title"],description=i["description"],kind=i["kind"],price=i["price"],photos=[p["id"] for p in extras.get("photos",{}).get(i["id"],[])],business=business["name"],bid=business["id"],town=business["town"],sponsored=False) for i in items]
    return _template("detail",business=business,items=items,products=products,may_review=_access()[1] if viewer else False,**extras)

@bp.route("/businesses/manage",methods=["GET","POST"])
def manage():
    uid,denied=_owner()
    if denied:return denied
    error=None
    with _app()._db() as conn:
        account=hub.owner_account(conn,uid)
        if request.method=="POST":
            try:
                if request.form.get("action")=="withdraw":
                    if not hub.withdraw_business(conn,uid):abort(404)
                    flash("Business listing withdrawn.","success")
                else:
                    if request.form.get("action")!="save":abort(400)
                    if request.form.get("consent")!="yes":
                        raise ValueError("Confirm that these details may be displayed publicly after review.")
                    hub.save_listing(conn,uid,request.form)
                    flash("Business listing submitted for review.","success")
                return redirect(url_for("business_hub.manage"),303)
            except ValueError as exc:error=str(exc)
        listing=hub.owner_listing(conn,uid)
        items=hub.owner_items(conn,listing["id"]) if listing else []
        accept_requests=conn.execute("SELECT accept_requests FROM business_directory WHERE id=%s",(listing["id"],)).fetchone()[0] if listing else False
    return _template("manage",account=account,listing=listing,items=items,accept_requests=accept_requests,error=error,values=request.form if error else listing or {})

@bp.route("/businesses/manage/catalog",methods=["GET","POST"])
@bp.route("/businesses/manage/catalog/<int:iid>",methods=["GET","POST"])
def catalog(iid=None):
    uid,denied=_owner()
    if denied:return denied
    error=None
    with _app()._db() as conn:
        listing=hub.owner_listing(conn,uid)
        account=hub.owner_account(conn,uid)
        if not listing or account!=("business",listing["business_name"]) or listing["state"] not in ("pending","published"):
            if request.method!="GET":abort(403)
            flash("Submit your business listing before adding catalog entries.","error")
            return redirect(url_for("business_hub.manage"))
        existing=next((r for r in hub.owner_items(conn,listing["id"]) if r["id"]==iid),None) if iid else None
        if iid and not existing:abort(404)
        if request.method=="POST":
            try:
                hub.save_item(conn,uid,request.form,iid)
                flash("Catalog entry submitted for review.","success")
                return redirect(url_for("business_hub.manage"),303)
            except ValueError as exc:error=str(exc)
    return _template("catalog",listing=listing,error=error,values=request.form if error else existing or {},iid=iid)

@bp.post("/businesses/manage/catalog/<int:iid>/withdraw")
def withdraw(iid):
    uid,denied=_owner()
    if denied:return denied
    with _app()._db() as conn:
        if not hub.withdraw_item(conn,uid,iid):abort(404)
    flash("Catalog entry withdrawn.","success")
    return redirect(url_for("business_hub.manage"),303)

@bp.get("/admin/business-hub")
def admin():
    with _app()._db() as conn:
        context,status=staff_authz_service.require_capability(conn,session.get("user_id"),"engagement.manage")
        if status:abort(status)
        businesses,items=hub.review_queue(conn)
        photos,reviews=growth.review_queues(conn)
    return _template("admin",businesses=businesses,items=items,photos=photos,reviews=reviews)

@bp.post("/admin/business-hub/<kind>/<int:target>")
def review(kind,target):
    try:
        with _app()._db() as conn:
            context,status=staff_authz_service.require_capability(conn,session.get("user_id"),"ads.manage" if kind=="promotion" else "engagement.manage")
            if status:abort(status)
            handler=growth.moderate if kind in growth.TABLES else hub.review
            handler(conn,context,kind,target,request.form.get("decision"),request.form.get("reason"),request.remote_addr)
        flash("Review saved.","success")
    except ValueError as exc:flash(str(exc),"error")
    return redirect(url_for("business_hub.promotion_admin" if kind=="promotion" else "business_hub.admin"),303)

def _growth_detail(conn,bid,viewer):
    business,items=hub.detail(conn,bid,viewer)
    return business,items,dict(growth.public_extras(conn,bid,viewer,items),**market.storefront_extras(conn,business,viewer,items)) if business else {}

@bp.route("/businesses/manage/catalog/<int:iid>/photos",methods=["GET","POST"])
def photos(iid):
    uid,denied=_owner()
    if denied:return denied
    error=None
    with _app()._db() as conn:
        try:item,state=growth.owner_item(conn,uid,iid)
        except ValueError:abort(404)
        if request.method=="POST":
            try:
                if request.form.get("action")=="remove":
                    growth.remove_photo(conn,uid,iid,request.form.get("photo_id",type=int))
                    flash("Photo withdrawn.","success")
                elif request.form.get("action")=="upload":
                    if request.form.get("consent")!="yes":raise ValueError("Confirm you have permission to publish this photo.")
                    data=growth.normalize_photo(request.files.get("photo"))
                    growth.add_photo(conn,uid,iid,data,request.form.get("alt"))
                    flash("Photo submitted for review.","success")
                else:abort(400)
                return redirect(url_for("business_hub.photos",iid=iid),303)
            except ValueError as exc:error=str(exc)
        photos=growth.photo_list(conn,iid)
    return _template("photos",item=item,listing_state=state,photos=photos,error=error)

def _image_response(data):
    if not data:abort(404)
    response=send_file(BytesIO(data),mimetype="image/jpeg",max_age=0)
    response.headers["Cache-Control"]="private, no-store"
    response.headers["X-Content-Type-Options"]="nosniff"
    return response

@bp.get("/businesses/photos/<int:pid>")
def public_photo(pid):
    return _image_response(_app()._feed_read(lambda c:growth.photo_bytes(c,pid,session.get("user_id"))))

@bp.get("/businesses/manage/photos/<int:pid>")
def owner_photo(pid):
    uid,denied=_owner()
    if denied:return denied
    return _image_response(_app()._feed_read(lambda c:growth.photo_bytes(c,pid,uid,"owner")))

@bp.get("/admin/business-hub/photos/<int:pid>")
def staff_photo(pid):
    with _app()._db() as conn:
        _,status=staff_authz_service.require_capability(conn,session.get("user_id"),"engagement.manage")
        if status:abort(status)
        data=growth.photo_bytes(conn,pid,mode="staff")
    return _image_response(data)

@bp.post("/businesses/<int:bid>/reviews")
def customer_review(bid):
    uid,allowed,_=_access()
    if not uid or not allowed:abort(403)
    try:
        with _app()._db() as conn:growth.save_customer_review(conn,bid,uid,request.form)
        flash("Review withdrawn." if request.form.get("action")=="withdraw" else "Review submitted for moderation.","success")
    except ValueError as exc:flash(str(exc),"error")
    return redirect(url_for("business_hub.detail",bid=bid)+"#reviews",303)

@bp.post("/businesses/<int:bid>/engagement")
def engagement(bid):
    event=request.form.get("event")
    if event not in growth.METRICS:abort(400)
    viewer=session.get("user_id")
    day=datetime.now(growth.TZ).date()
    identity="member:"+str(viewer) if viewer else "guest:"+session.setdefault("business_metric_key",secrets.token_hex(20))
    digest=growth.metric_digest(current_app.secret_key,day,identity)
    with _app()._db() as conn:growth.record_metric(conn,bid,viewer,event,day,digest)
    return "",204

@bp.get("/businesses/manage/analytics")
def analytics():
    uid,denied=_owner()
    if denied:return denied
    days=request.args.get("days",7,type=int)
    if days not in (7,30):abort(400)
    with _app()._db() as conn:
        try:bid,name,_=growth.owner_business(conn,uid)
        except ValueError:abort(404)
        daily,totals=growth.analytics(conn,bid,days)
    return _template("analytics",name=name,days=days,daily=daily,totals=totals)

@bp.route("/businesses/manage/promotions",methods=["GET","POST"])
def promotions():
    uid,denied=_owner()
    if denied:return denied
    error=None
    with _app()._db() as conn:
        try:bid,name,state=growth.owner_business(conn,uid)
        except ValueError:abort(404)
        if request.method=="POST":
            try:
                growth.request_promotion(conn,uid,request.form)
                flash("Promotion withdrawn." if request.form.get("action")=="withdraw" else "Promotion request submitted.","success")
                return redirect(url_for("business_hub.promotions"),303)
            except ValueError as exc:error=str(exc)
        rows=growth.owner_promotions(conn,bid)
    return _template("promotions",name=name,state=state,rows=rows,error=error,now=datetime.now(growth.TZ))

@bp.get("/admin/business-hub/promotions")
def promotion_admin():
    with _app()._db() as conn:
        _,status=staff_authz_service.require_capability(conn,session.get("user_id"),"ads.manage")
        if status:abort(status)
        rows=growth.promotion_queue(conn)
    return _template("promotion_admin",rows=rows)

def _private(name,**kwargs):
    response=make_response(_template(name,**kwargs))
    response.headers["Cache-Control"]="private, no-store"
    return response

@bp.post("/businesses/manage/request-settings")
def request_settings():
    uid,denied=_owner()
    if denied:return denied
    try:
        with _app()._db() as conn:market.owner_settings(conn,uid,request.form.get("enabled")=="yes")
        flash("Customer request settings saved.","success")
    except ValueError as exc:flash(str(exc),"error")
    return redirect(url_for("business_hub.manage"),303)

@bp.get("/businesses/saved")
def saved():
    uid,denied=_owner()
    if denied:return denied
    with _app()._db() as conn:rows=market.collections(conn,uid,"saved")
    return _private("saved",rows=rows)

@bp.get("/businesses/cart")
def cart():
    uid,denied=_owner()
    if denied:return denied
    with _app()._db() as conn:rows=market.collections(conn,uid,"cart")
    groups,unavailable=market.cart_groups(rows)
    return _private("cart",groups=groups,unavailable=unavailable,keys={bid:str(uuid4()) for bid in groups})

@bp.post("/businesses/collection/<collection>")
def collection_action(collection):
    if collection not in market.COLLECTIONS:abort(404)
    uid,denied=_owner()
    if denied:return denied
    bid=request.form.get("bid",type=int)
    iid=request.form.get("item_id",type=int)
    try:
        with _app()._db() as conn:
            market.collection_action(conn,uid,collection,request.form.get("item_id",type=int),request.form.get("action"),
              request.form.get("quantity"),bid=bid)
        flash("Your list was updated.","success")
    except ValueError as exc:flash(str(exc),"error")
    if iid and request.form.get("return_to")=="product":return redirect(url_for("business_hub.product",iid=iid),303)
    if bid and request.form.get("return_to")=="storefront":
        return redirect(url_for("business_hub.detail",bid=bid)+"#catalog",303)
    return redirect(url_for("business_hub.saved" if collection=="saved" else "business_hub.cart"),303)

@bp.route("/businesses/<int:bid>/request/<kind>",methods=["GET","POST"])
def new_request(bid,kind):
    if kind not in market.REQUEST_KINDS:abort(404)
    uid,denied=_owner()
    if denied:return denied
    if request.method=="POST":
        try:
            with _app()._db() as conn:rid=market.create_request(conn,uid,bid,kind,request.form)
            flash("Your request was sent. No payment has been collected.","success")
            return redirect(url_for("business_hub.request_detail",rid=rid),303)
        except ValueError as exc:
            flash(str(exc),"error")
            if kind=="cart":return redirect(url_for("business_hub.cart"),303)
    elif kind=="cart":return redirect(url_for("business_hub.cart"))
    with _app()._db() as conn:
        try:market.business_access(conn,bid,uid,True)
        except ValueError as exc:
            flash(str(exc),"error")
            return redirect(url_for("business_hub.index"),303)
        business,items=hub.detail(conn,bid,uid)
    if not business:abort(404)
    if kind=="appointment":items=[item for item in items if item["kind"]=="service"]
    selected=request.form.get("item_id",type=int) or request.args.get("item",type=int)
    return _private("new_request",business=business,items=items,kind=kind,label=market.REQUEST_KINDS[kind],
      selected=selected,client_key=str(uuid4()),values=request.form,now=datetime.now(growth.TZ))

@bp.get("/businesses/requests")
@bp.get("/businesses/manage/requests")
def requests():
    uid,denied=_owner()
    if denied:return denied
    owner=request.path.startswith("/businesses/manage/")
    offset=request.args.get("offset",0,type=int)
    if not 0<=offset<=1200:abort(400)
    with _app()._db() as conn:
        if owner:
            try:market.growth.owner_business(conn,uid)
            except ValueError:abort(404)
        rows=market.request_list(conn,uid,owner,offset)
    return _private("requests",rows=rows[:30],more=len(rows)>30,owner=owner,offset=offset,labels=market.REQUEST_KINDS,now_tz=growth.TZ)

@bp.route("/businesses/requests/<int:rid>",methods=["GET","POST"])
def request_detail(rid):
    uid,denied=_owner()
    if denied:return denied
    if request.method=="POST":
        try:
            with _app()._db() as conn:
                if request.form.get("action")=="message":market.post_request_message(conn,uid,rid,request.form)
                else:market.update_request(conn,uid,rid,request.form.get("action"),request.form.get("response"))
            flash("Request updated.","success")
        except ValueError as exc:flash(str(exc),"error")
        return redirect(url_for("business_hub.request_detail",rid=rid),303)
    with _app()._db() as conn:
        row=market.get_request(conn,uid,rid)
        if not row:abort(404)
        order=orders.order_for(conn,rid)
        eligible_order=bool(not order and row["seller_available"] and row["state"] in ("pending","accepted") and orders.eligible_request(conn,row))
    return _private("request_detail",row=row,label=market.REQUEST_KINDS[row["kind"]],now_tz=growth.TZ,message_key=str(uuid4()),uid=uid,order=order,eligible_order=eligible_order,order_states=orders.STATES)

@bp.get("/businesses/shop-feed")
def shop_feed():
    try:filters=shop.filters(request.args)
    except ValueError:abort(400)
    if filters["view"]!="shop":abort(400)
    products=_app()._feed_read(lambda c:shop.product_feed(c,session.get("user_id"),**filters))
    return _private("shop_feed",products=products[:24],more=len(products)>24,fragment=True,**filters)

@bp.get("/businesses/product/<int:iid>")
def product(iid):
    viewer=session.get("user_id")
    product=_app()._feed_read(lambda c:shop.product_detail(c,iid,viewer))
    if not product:abort(404)
    return _private("product_content" if request.args.get("preview")=="1" else "product",product=product,may_buy=_access()[1] if viewer else False)

@bp.post("/businesses/requests/<int:rid>/order")
def purchase_order(rid):
    uid,denied=_owner()
    if denied:return denied
    try:
        with _app()._db() as conn:orders.perform(conn,uid,rid,request.form)
        flash("Purchase agreement updated. No funds were moved by NamVibe.","success")
    except ValueError as exc:flash(str(exc),"error")
    return redirect(url_for("business_hub.request_detail",rid=rid)+"#order",303)

@bp.get("/admin/business-hub/order-disputes")
def order_disputes():
    with _app()._db() as conn:
        _,status=staff_authz_service.require_capability(conn,session.get("user_id"),"support.manage")
        if status:abort(status)
        rows=orders.disputes(conn)
    return _private("order_disputes",rows=rows)

@bp.post("/admin/business-hub/order-disputes/<int:oid>")
def order_dispute_resolve(oid):
    try:
        with _app()._db() as conn:
            context,status=staff_authz_service.require_capability(conn,session.get("user_id"),"support.manage")
            if status:abort(status)
            orders.resolve(conn,context,oid,request.form.get("note"),request.remote_addr)
        flash("Dispute resolution recorded. No cash transaction was performed.","success")
    except ValueError as exc:flash(str(exc),"error")
    return redirect(url_for("business_hub.order_disputes"),303)
