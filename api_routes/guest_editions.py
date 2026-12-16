"""Guest-facing editorial feed and staff review desk."""
from io import BytesIO
from services import guest_tour as tour
from collections import OrderedDict
from threading import Lock
from flask import Blueprint, Response, abort, redirect, render_template, request, send_file
from api_routes.staff_admin_routes import _db, _require
from services.edition_thumbnail import make_thumbnail
from services.admin_audit_service import write_event
from services.notification_service import create_notification

from api_routes.home_assets import install as install_home_styles

bp = Blueprint("editions", __name__)
install_home_styles(bp)
RELEASED = "published_at<=now() AND state='published' AND (expires_at IS NULL OR expires_at>now())"


VISIBLE = RELEASED + " AND NOT (kind='Sponsored' AND left(title,7)='Demo · ')"


@bp.get("/api/guest-tour")
def guest_tour():
    from app import _feed_read
    from flask import jsonify
    rows = _feed_read(lambda conn: conn.execute(
        "SELECT id,title,caption,mime FROM guest_editions WHERE kind='Sponsored' "
        "AND left(title,7)='Demo · ' AND " + RELEASED +
        " ORDER BY published_at DESC,id DESC LIMIT 60").fetchall())
    cards = []
    for number,title,caption,mime in rows:
        feature,sep,name = title[len(tour.PREFIX):].partition(' · ')
        if sep and feature in tour.FEATURES:
            cards.append(dict(id=number,key=feature,name=name,caption=caption,mime=mime))
    response = jsonify(cards)
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.post("/api/guest-tour/view")
def tour_view():
    from flask import session
    from app import get_client_ip
    from api_routes.registration_routes import _rate
    feature = request.form.get('feature')
    if feature not in tour.FEATURES or session.get('user_id'):
        abort(400)
    if not _rate('tour:'+get_client_ip(),120,60):
        abort(429)
    tour.metrics(feature,'view')
    return '',204


@bp.get("/tour/join/<feature>")
def tour_join(feature):
    from flask import session
    from time import time
    if feature not in tour.FEATURES:
        abort(404)
    if not session.get('user_id'):
        session['tour_source'] = (feature,time())
        tour.metrics(feature,'join')
    return redirect('/auth/register',303)


# Two recently viewed uploads per worker (uploads are limited to 8 MiB each).
_media_cache = OrderedDict()
_media_lock = Lock()


def public_editions(conn):
    return conn.execute("SELECT id,kind,title,caption,mime,published_at FROM guest_editions WHERE " +
                        VISIBLE + " ORDER BY id DESC LIMIT 30").fetchall()


def homepage_editions_cursor(conn):
    """Let the browser fetch images separately from public feed metadata."""
    return conn.execute(
        "SELECT id,kind,title,caption,mime,published_at FROM guest_editions WHERE "
        + VISIBLE + " ORDER BY id DESC LIMIT 30"
    )


def read_homepage_editions(cursor):
    return cursor.fetchall(), None


# A database visibility/version check is mandatory even on a cache hit.
_thumbnail_cache = OrderedDict()
_thumbnail_lock = Lock()


def _thumbnail_row(conn, item):
    with _thumbnail_lock:
        cached = _thumbnail_cache.get(item)
    row = conn.execute(
        "SELECT CASE WHEN xmin::text IS DISTINCT FROM %s THEN thumbnail_jpeg END, "
        "mime, xmin::text FROM guest_editions WHERE id=%s AND media IS NOT NULL AND "
        + RELEASED, (cached[0] if cached else '', item), binary=True
    ).fetchone()
    if not row:
        return None
    cover, mime, version = row
    if cached and cached[0] == version:
        return cached[1], mime, version
    if cover and len(cover) <= 131072:
        with _thumbnail_lock:
            _thumbnail_cache[item] = (version, cover)
            _thumbnail_cache.move_to_end(item)
            if len(_thumbnail_cache) > 32:
                _thumbnail_cache.popitem(last=False)
    return row


def record(conn, ctx, action, target, number, reason=None):
    write_event(conn, actor_staff_id=ctx["staff_id"], actor_user_id=ctx["user_id"],
                action=action, target_type=target, target_id=number, reason=reason)


@bp.get("/admin/marketing")
def studio():
    ctx, denied = _require("admin.access")
    if denied:
        return denied
    caps = ctx["capabilities"]
    if not {"ads.manage","media.moderate"}.intersection(caps):
        abort(403)
    with _db() as conn:
        items = conn.execute("SELECT id,kind,title,caption,mime,state FROM guest_editions ORDER BY id DESC LIMIT 100").fetchall()
        windows = {row[0]:row[1:] for row in conn.execute(
            "SELECT id,published_at,expires_at FROM guest_editions WHERE kind='Sponsored' "
            "AND left(title,7)='Demo · ' ORDER BY id DESC LIMIT 100").fetchall()}
    return render_template("admin/editions.html", items=items, caps=caps, features=tour.FEATURES,
                           windows=windows, zone=tour.ZONE, totals=tour.metrics())


@bp.post("/admin/marketing/submit")
def submit():
    ctx, denied = _require("ads.manage")
    if denied:
        return denied
    kind = request.form.get("kind")
    title = request.form.get("title","").strip()
    caption = request.form.get("caption","").strip()
    if kind not in ("Story","Status","Sponsored") or not 1 <= len(title) <= 90 or not 1 <= len(caption) <= 600:
        abort(400)
    feature = request.form.get("feature")
    start = end = None
    if feature:
        if feature not in tour.FEATURES or len(title)>48 or len(caption)>180:
            abort(400)
        kind = "Sponsored"
        title = tour.PREFIX + feature + " · " + title
        start,end = tour.schedule(request.form)
    elif kind == "Sponsored" and title.startswith(tour.PREFIX):
        abort(400)
    upload = request.files.get("file")
    data = mime = None
    if upload and upload.filename:
        data = upload.stream.read(8*1024*1024+1)
        if len(data)>8*1024*1024:
            abort(413)
        if data.startswith(b'\xff\xd8\xff'):
            mime = 'image/jpeg'
        elif data.startswith(b'\x89PNG\r\n\x1a\n'):
            mime = 'image/png'
        elif data[4:8] == b'ftyp' and data[8:12] in (b'isom', b'iso2', b'mp41', b'mp42', b'avc1', b'M4V '):
            mime = 'video/mp4'
        else:
            abort(415)
    thumbnail = make_thumbnail(data, mime) if data else None
    with _db() as conn:
        item = conn.execute("INSERT INTO guest_editions(kind,title,caption,media,mime,author,thumbnail_jpeg) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                            (kind,title,caption,data,mime,ctx["user_id"],thumbnail)).fetchone()[0]
        if feature:
            conn.execute("UPDATE guest_editions SET published_at=%s, expires_at=%s WHERE id=%s",
                         (start,end,item))
        record(conn,ctx,"edition.submitted","edition",item)
    return redirect("/admin/marketing",303)


@bp.get("/editions/<int:item>/thumbnail")
def thumbnail(item):
    from app import _feed_read
    row = _feed_read(lambda conn: _thumbnail_row(conn, item))
    if not row:
        abort(404)
    cover, mime, version = row
    if cover:
        response = send_file(BytesIO(cover), mimetype="image/jpeg", conditional=True,
                             etag=f"cover-{item}-{version}")
    elif mime == "video/mp4":
        response = Response('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
                            '<rect width="64" height="64" fill="#252328"/>'
                            '<path d="M25 17v30l24-15z" fill="white"/></svg>',
                            mimetype="image/svg+xml")
    else:
        response = redirect(f"/editions/{item}/media")
    response.headers["Cache-Control"] = "private, no-cache"
    return response


@bp.get("/editions/<int:item>/media")
@bp.get("/admin/marketing/<int:item>/preview")
def media(item):
    private = request.path.startswith("/admin/")
    if private:
        ctx, denied = _require("admin.access")
        if denied:
            return denied
        if not {"ads.manage","media.moderate"}.intersection(ctx["capabilities"]):
            abort(403)
    # A cached public preview must still pass publication and expiry checks.
    cached = request.if_none_match.as_set(include_weak=True) if not private else set()
    versions = [tag.split("-", 1)[1] for tag in cached if tag.startswith(f"{item}-")]
    with _media_lock:
        previous = None if private else _media_cache.get(item)
    if previous:
        versions.append(previous[0])
    from app import _feed_read
    row = _feed_read(lambda conn: conn.execute(
            "SELECT xmin::text, mime, CASE WHEN xmin::text = ANY(%s::text[]) "
            "THEN NULL ELSE media END FROM guest_editions WHERE id=%s AND media IS NOT NULL"
            + ("" if private else " AND " + RELEASED), (versions, item), binary=True
        ).fetchone())
    if not row:
        abort(404)
    version, mime, payload = row
    tag = f"{item}-{version}"
    if not private and request.if_none_match.contains_weak(tag):
        response = Response(status=304)
        response.set_etag(tag)
    else:
        if payload is None:
            payload = previous[1]
        elif not private:
            payload = bytes(payload)
            with _media_lock:
                _media_cache[item] = (version, payload)
                _media_cache.move_to_end(item)
                if len(_media_cache) > 2:
                    _media_cache.popitem(last=False)
        response = send_file(BytesIO(payload), mimetype=mime, conditional=True, etag=tag)
    response.headers["Cache-Control"] = "private, no-store" if private else "private, no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@bp.post("/admin/marketing/<int:item>/review")
def review(item):
    ctx, denied = _require("media.moderate")
    if denied:
        return denied
    decision = request.form.get("decision")
    reason = request.form.get("reason","").strip()
    if decision not in ("publish","block") or not 1 <= len(reason) <= 500:
        abort(400)
    with _db() as conn:
        if decision == "publish":
            row = conn.execute("""UPDATE guest_editions SET state='published',published_at=GREATEST(published_at,now()),
                expires_at=CASE WHEN kind='Story' THEN now()+interval '24 hours' ELSE expires_at END
                WHERE id=%s AND state='pending' AND (expires_at IS NULL OR expires_at>now()) AND author IS DISTINCT FROM %s RETURNING id""",(item,ctx["user_id"])).fetchone()
        else:
            row = conn.execute("UPDATE guest_editions SET state='blocked' WHERE id=%s AND state IN ('pending','published') RETURNING id",(item,)).fetchone()
        if not row:
            abort(409)
        record(conn,ctx,"edition."+decision,"edition",item,reason)
    return redirect("/admin/marketing",303)


@bp.post("/admin/users/<int:uid>/discipline")
def discipline(uid):
    ctx, denied = _require("users.moderate")
    if denied:
        return denied
    action = request.form.get("decision")
    reason = request.form.get("reason","").strip()
    if action not in ("warn","block") or not 1 <= len(reason) <= 500:
        abort(400)
    with _db() as conn:
        target = conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE",(uid,)).fetchone()
        if not target:
            abort(404)
        if uid==ctx["user_id"] or conn.execute("SELECT 1 FROM staff_accounts WHERE user_id=%s",(uid,)).fetchone():
            abort(403)
        if action=="block":
            conn.execute("UPDATE users SET account_status='blocked' WHERE id=%s",(uid,))
        create_notification(conn,uid,"system","Account warning" if action=="warn" else "Account blocked",reason)
        record(conn,ctx,"member."+action,"user",uid,reason)
    return redirect(f"/admin/users/{uid}",303)


@bp.get("/discover")
@bp.get("/discover/<int:item>")
def discover(item=None):
    from flask import session
    if item is None and session.get("user_id"):
        return redirect("/explore")
    from services.post_service import discover_posts
    with _db() as conn:
        editions = public_editions(conn)
        if item is not None:
            selected = conn.execute("SELECT id,kind,title,caption,mime,published_at FROM guest_editions WHERE id=%s AND "+VISIBLE,(item,)).fetchone()
            if not selected:
                abort(404)
            editions = [selected]+[row for row in editions if row[0]!=item]
        posts = discover_posts(conn,session.get("user_id"),limit=6)
    return render_template("home.html", logged_in=False, data={}, editions=editions, posts=posts,
                           app_name="NamVibe", selected=item)


@bp.get("/discover/more")
def more():
    from flask import jsonify, session
    from services.post_service import discover_posts
    offset = request.args.get("offset",0,type=int)
    before = request.args.get("before",0,type=int)
    if offset<0 or before<0:
        abort(400)
    with _db() as conn:
        posts = discover_posts(conn,session.get("user_id"),limit=7,offset=offset)
        editions = conn.execute("SELECT id,kind,title,caption,mime,published_at FROM guest_editions WHERE "+VISIBLE+
                                " AND id<%s ORDER BY id DESC LIMIT 7",(before,)).fetchall() if before else []
    return jsonify(html=render_template("discover_cards.html",editions=editions[:6],posts=posts[:6]),
                   offset=offset+min(6,len(posts)),before=editions[5][0] if len(editions)>6 else 0,
                   more=len(posts)>6 or len(editions)>6)


@bp.route("/discover/<int:item>/social",methods=["GET","POST"])
def social(item):
    from flask import jsonify, session
    from services.authz_service import member_access
    uid=session.get("user_id")
    with _db() as conn:
        if not conn.execute("SELECT 1 FROM guest_editions WHERE id=%s AND "+VISIBLE,(item,)).fetchone():
            abort(404)
        if request.method=="POST":
            if not uid:
                abort(401)
            if not member_access(conn,uid)[0]:
                abort(403)
            action=request.form.get("action")
            if action=="like":
                conn.execute("INSERT INTO edition_likes VALUES (%s,%s) ON CONFLICT DO NOTHING",(item,uid))
            elif action=="unlike":
                conn.execute("DELETE FROM edition_likes WHERE edition_id=%s AND user_id=%s",(item,uid))
            elif action=="follow":
                conn.execute("INSERT INTO edition_followers VALUES (%s) ON CONFLICT DO NOTHING",(uid,))
            elif action=="unfollow":
                conn.execute("DELETE FROM edition_followers WHERE user_id=%s",(uid,))
            elif action=="comment":
                body=request.form.get("body","").strip()
                if not 1<=len(body)<=500:
                    abort(400)
                conn.execute("INSERT INTO edition_comments(edition_id,user_id,body) VALUES (%s,%s,%s)",(item,uid,body))
            else:
                abort(400)
        count,liked,following=conn.execute("""SELECT (SELECT count(*) FROM edition_likes WHERE edition_id=%s),
            EXISTS(SELECT 1 FROM edition_likes WHERE edition_id=%s AND user_id=%s),
            EXISTS(SELECT 1 FROM edition_followers WHERE user_id=%s)""",(item,item,uid,uid)).fetchone()
        comments=conn.execute("""SELECT u.username,c.body FROM edition_comments c JOIN users u ON u.id=c.user_id
            WHERE c.edition_id=%s AND u.account_status NOT IN ('blocked','suspended','deleted','deactivated','rejected')
            ORDER BY c.id DESC LIMIT 50""",(item,)).fetchall()
    response=jsonify(count=count,liked=liked,following=following,comments=comments,member=bool(uid))
    response.headers["Cache-Control"]="private, no-store"
    return response


@bp.get("/discover/latest")
def latest():
    from flask import jsonify
    after=request.args.get("after",0,type=int)
    with _db() as conn:
        rows=conn.execute("SELECT id,kind,title,caption,mime,published_at FROM guest_editions WHERE "+VISIBLE+
                          " AND id>%s ORDER BY id ASC LIMIT 12",(after,)).fetchall()
    return jsonify(html=render_template("discover_cards.html",editions=rows,posts=[]))
