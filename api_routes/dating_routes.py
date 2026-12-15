from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session
from api_routes.profile_routes import _require_auth, _rate_check
from services.dating_settings import load, save, normalize, VISIBILITY, registered_birth_date

AVATARS = ('avatar:portrait-0105', 'avatar:portrait-0126', 'avatar:portrait-0013', 'avatar:portrait-0081', 'avatar:portrait-0011', 'avatar:portrait-0106', 'avatar:portrait-0049', 'avatar:portrait-0191', 'avatar:portrait-0015', 'avatar:portrait-0059', 'avatar:portrait-0029', 'avatar:portrait-0175', 'avatar:portrait-0016', 'avatar:portrait-0067', 'avatar:portrait-0132', 'avatar:portrait-0197', 'avatar:portrait-0154', 'avatar:portrait-0201', 'avatar:portrait-0147', 'avatar:portrait-0113', 'avatar:portrait-0014', 'avatar:portrait-0169', 'avatar:portrait-0056', 'avatar:portrait-0091')
LEGACY_AVATARS = ('avatar:african-woman-head', 'avatar:smiling-woman-head', 'avatar:african-man-head', 'avatar:smiling-man-head', 'avatar:middle-aged-woman-head', 'avatar:middle-aged-man-head', 'avatar:rose', 'avatar:violet', 'avatar:ocean', 'avatar:forest', 'avatar:sun', 'avatar:moon')

dating_bp = Blueprint('dating_bp', __name__, url_prefix='/matches/dating')

@dating_bp.post('/join')
def join():
    uid, err = _require_auth()
    if err: return err
    if request.form.get('consent') != '1': abort(400)
    from app import _db
    from services.dating_policy import adult
    with _db() as conn:
        if not adult(registered_birth_date(conn,uid)):
            abort(403)
    session['dating_join_uid'] = uid
    return redirect(url_for('dating_bp.settings'), code=303)

@dating_bp.route('/settings', methods=['GET','POST'])
def settings():
    uid, err = _require_auth()
    if err:
        return err
    from app import _db
    with _db() as conn:
        if request.method == "POST":
            conn.execute("SELECT pg_advisory_xact_lock(%s)",(uid,))
        photos = conn.execute("SELECT 'dating:'||id::text,NULL FROM dating_photos WHERE user_id=%s ORDER BY created_at DESC LIMIT 6",(uid,)).fetchall()
        photos = [(str(p[0]),p[1] or 'Personal photo '+str(i+1)) for i,p in enumerate(photos)] + [(a, 'NamVibe avatar · '+a.split(':')[1].title()) for a in AVATARS]
        from services.dating_policy import adult
        dob = registered_birth_date(conn,uid)
        if not adult(dob): abort(403)
        from api_routes.identity_routes import identity_status
        badge = identity_status(conn,uid)
        profile = load(conn,uid)
        profile["birth_date"] = dob
        if not profile.get("display_name") and session.get("dating_join_uid") != uid:
            return redirect(url_for("dating_landing"), code=303)
        if request.method=='POST':
            if not _rate_check('dating_settings',8,60):
                abort(429)
            try:
                form = request.form.copy()
                form["birth_date"] = dob.isoformat()
                data = normalize(form,{p[0] for p in photos})
            except ValueError as exc:
                flash(str(exc),'error')
                for key in profile.keys() | set(form.keys()):
                    if key not in ('birth_date','_csrf_token'):
                        profile[key] = form.get(key,'')
                for key in ('interested_in','interests'):
                    profile[key] = [v.strip() for v in form.get(key,'').split(',') if v.strip()]
                profile['active'] = form.get('active') == '1'
                response=make_response(render_template('matches/dating_settings.html',badge=badge,profile=profile,photos=photos,visibility=VISIBILITY),400)
                response.headers['Cache-Control']='private, no-store'
                return response
            save(conn,uid,data)
            session.pop('dating_join_uid',None)
            flash('Dating settings saved.','success')
            return redirect(url_for('dating_bp.discover' if eligible(data) else 'dating_bp.settings'), code=303)
    response=make_response(render_template('matches/dating_settings.html',badge=badge,profile=profile,photos=photos,visibility=VISIBILITY))
    response.headers['Cache-Control']='private, no-store'
    return response

from services.dating_policy import eligible, photo_allowed
from services.dating_compatibility import score
from services.profile_service import is_blocked, is_following
from services.authz_service import feature_access
from services.media_service import get_media_by_id, apply_media_urls
from flask import make_response

def blocked(conn,a,b):
    return is_blocked(conn,a,b) or is_blocked(conn,b,a)

def accepted(conn,a,b):
    return bool(conn.execute("SELECT 1 FROM dating_interests WHERE status='accepted' AND ((sender_id=%s AND recipient_id=%s) OR (sender_id=%s AND recipient_id=%s))",(a,b,b,a)).fetchone())

@dating_bp.get('')
def discover():
    uid,err=_require_auth()
    if err: return err
    from app import _db
    cards=[]
    tab=request.args.get('tab','discover')
    location_filter=request.args.get('location','').strip()[:80]
    interest_filter=request.args.get('interest','').strip()[:80]
    min_age=request.args.get('min_age',18,type=int)
    max_age=request.args.get('max_age',100,type=int)
    min_age=max(18,min(100,min_age));max_age=max(min_age,min(100,max_age))
    if tab not in ('discover','incoming','sent','matches'): tab='discover'
    with _db() as conn:
        own=load(conn,uid)
        if not eligible(own) or not feature_access(conn,uid)[0]:
            return redirect(url_for("dating_landing"), code=303)
        if eligible(own):
            rows=conn.execute("SELECT d.user_id FROM dating_profiles d JOIN users u ON u.id=d.user_id WHERE d.active AND d.user_id<>%s AND u.account_status='verified' AND (EXISTS (SELECT 1 FROM dating_interests i WHERE i.status IN ('pending','accepted') AND ((i.sender_id=d.user_id AND i.recipient_id=%s) OR (i.recipient_id=d.user_id AND i.sender_id=%s))) OR %s='discover') ORDER BY d.updated_at DESC LIMIT 100",(uid,uid,uid,tab)).fetchall()
            for (other,) in rows:
                if blocked(conn,uid,other) or not feature_access(conn,other)[0]: continue
                p=load(conn,other)
                rating=score(own,p)
                if not eligible(p): continue
                state=conn.execute("SELECT sender_id,status,kind FROM dating_interests WHERE (sender_id=%s AND recipient_id=%s) OR (sender_id=%s AND recipient_id=%s) ORDER BY updated_at DESC LIMIT 1",(uid,other,other,uid)).fetchone()
                if rating is None and not (state and state[1] in ('pending','accepted')): continue
                group=('matches' if state and state[1]=='accepted' else 'sent' if state and state[1]=='pending' and state[0]==uid else 'incoming' if state and state[1]=='pending' else 'discover')
                if group!=tab: continue
                from datetime import date
                today=date.today();dob=p['birth_date']
                age=today.year-dob.year-((today.month,today.day)<(dob.month,dob.day))
                if tab=='discover' and (not min_age<=age<=max_age or location_filter.casefold() not in p['location'].casefold() or (interest_filter and not any(interest_filter.casefold() in i.casefold() for i in p['interests']))): continue
                visible=photo_allowed(p['photo_visibility'],member=True,coins=get_balance(conn,uid)['coins'] if p['photo_visibility']=='coins' else 0,follows=accepted(conn,uid,other),matched=accepted(conn,uid,other))
                cards.append(dict(avatar=p['photo_key'] in AVATARS+LEGACY_AVATARS,photo_visible=visible,id=other,name=p['display_name'],age=age,bio=p['bio'],location=p['location'],rating=rating,state=state))
            cards.sort(key=lambda c:c['rating'] if c['rating'] is not None else -1,reverse=True)
    response=make_response(render_template('matches/dating_discover.html',cards=cards[:30],active=eligible(own),uid=uid,tab=tab,location_filter=location_filter,interest_filter=interest_filter,min_age=min_age,max_age=max_age))
    response.headers['Cache-Control']='private, no-store'
    return response

@dating_bp.post('/interest/<int:other>')
def interest(other):
    uid,err=_require_auth()
    if err: return err
    if uid==other or not _rate_check('dating_interest',30,60): abort(400)
    from app import _db
    action=request.form.get('action')
    with _db() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(min(uid,other),max(uid,other)))
        if blocked(conn,uid,other) or not feature_access(conn,uid)[0] or not feature_access(conn,other)[0] or not eligible(load(conn,uid)) or not eligible(load(conn,other)): abort(403)
        if action in ('send','rose','super'):
            if score(load(conn,uid),load(conn,other)) is None: abort(403)
            if not conn.execute("SELECT 1 FROM dating_interests WHERE (sender_id=%s AND recipient_id=%s OR sender_id=%s AND recipient_id=%s) AND status IN ('pending','accepted')",(uid,other,other,uid)).fetchone():
                conn.execute("INSERT INTO dating_interests(sender_id,recipient_id,kind) VALUES(%s,%s,%s) ON CONFLICT(sender_id,recipient_id) DO UPDATE SET status='pending',kind=EXCLUDED.kind,updated_at=NOW()",(uid,other,{"send":"like","rose":"rose","super":"super"}[action]))
        elif action in ('accept','decline'):
            conn.execute("UPDATE dating_interests SET status=%s,updated_at=NOW() WHERE sender_id=%s AND recipient_id=%s AND status='pending'",('accepted' if action=='accept' else 'declined',other,uid))
        elif action=='cancel':
            conn.execute("UPDATE dating_interests SET status='cancelled',updated_at=NOW() WHERE sender_id=%s AND recipient_id=%s AND status='pending'",(uid,other))
        elif action=='unmatch':
            conn.execute("UPDATE dating_interests SET status='unmatched',updated_at=NOW() WHERE status='accepted' AND ((sender_id=%s AND recipient_id=%s) OR (sender_id=%s AND recipient_id=%s))",(uid,other,other,uid))
        else: abort(400)
    return redirect(url_for('dating_bp.discover',tab={'send':'sent','rose':'sent','super':'sent','accept':'matches','decline':'incoming','cancel':'sent','unmatch':'matches'}[action]),code=303)

from services.dating_policy import chat_allowed

@dating_bp.route('/chat/<int:other>',methods=['GET','POST'])
def chat(other):
    uid,err=_require_auth()
    if err: return err
    from app import _db
    with _db() as conn:
        if uid==other: abort(404)
        conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(min(uid,other),max(uid,other)))
        own,target=load(conn,uid),load(conn,other)
        if not feature_access(conn,uid)[0] or not feature_access(conn,other)[0] or not chat_allowed(own,target,accepted(conn,uid,other),blocked(conn,uid,other)): abort(403)
        if request.method=='POST':
            if not _rate_check('dating_chat',20,60): abort(429)
            body=request.form.get('body','').strip()
            if not 1<=len(body)<=2000: abort(400)
            conn.execute('INSERT INTO dating_messages(sender_id,recipient_id,body) VALUES(%s,%s,%s)',(uid,other,body))
            return redirect(url_for('dating_bp.chat',other=other))
        rows=conn.execute('SELECT sender_id,body,created_at FROM dating_messages WHERE (sender_id=%s AND recipient_id=%s) OR (sender_id=%s AND recipient_id=%s) ORDER BY id DESC LIMIT 100',(uid,other,other,uid)).fetchall()
    response=make_response(render_template('matches/dating_chat.html',name=target['display_name'],messages=list(reversed(rows)),uid=uid))
    response.headers['Cache-Control']='private, no-store'
    return response

from services.media_service import get_signed_url
from services.privacy_service import can_view_field
from services.wallet_service import get_balance

@dating_bp.get('/photo/<int:other>')
def photo(other):
    uid,err=_require_auth()
    if err: return err
    from app import _db
    with _db() as conn:
        target=load(conn,other)
        if not eligible(target) or not feature_access(conn,other)[0] or not eligible(load(conn,uid)): abort(404)
        if blocked(conn,uid,other): abort(404)
        if not photo_allowed(target['photo_visibility'],owner=uid==other,member=True,coins=get_balance(conn,uid)['coins'] if target['photo_visibility']=='coins' else 0,follows=accepted(conn,uid,other),matched=accepted(conn,uid,other)): abort(404)
        if target['photo_key'] in AVATARS+LEGACY_AVATARS:
            return redirect(url_for('static',filename='dating-avatars/'+(target['photo_key'].split(':')[1] if target['photo_key'] in AVATARS else AVATARS[LEGACY_AVATARS.index(target['photo_key']) % len(AVATARS)].split(':')[1])+'.webp'))
        row=conn.execute("SELECT image FROM dating_photos WHERE 'dating:'||id::text=%s AND user_id=%s",(target['photo_key'],other)).fetchone()
        if not row: abort(404)
        return private_image(row[0])


@dating_bp.get('/verify')
def verify():
    uid,err=_require_auth()
    if err: return err
    from app import _db
    with _db() as conn:
        if not eligible(load(conn,uid)): return redirect(url_for('dating_landing'))
    response=redirect('/profile/verification')
    response.headers['Cache-Control']='private, no-store'
    return response

from uuid import uuid4
from services.dating_photos import process_photo

def photo_setup_allowed(conn,uid):
    from services.dating_policy import adult
    return adult(registered_birth_date(conn,uid)) and (bool(load(conn,uid)) or session.get('dating_join_uid')==uid)

def private_image(data):
    response=make_response(bytes(data))
    response.headers.update({'Content-Type':'image/jpeg','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})
    return response

@dating_bp.route('/photos',methods=['GET','POST'])
def manage_photos():
    uid,err=_require_auth()
    if err: return err
    from app import _db
    with _db() as conn:
        if not photo_setup_allowed(conn,uid): abort(403)
        if request.method=='POST':
            if not _rate_check('dating_photos',12,60): abort(429)
            conn.execute('SELECT pg_advisory_xact_lock(%s)',(uid,))
            action=request.form.get('action')
            key=request.form.get('id','')
            try:
                if action=='delete':
                    conn.execute("UPDATE dating_profiles SET active=FALSE,photo_key=NULL WHERE user_id=%s AND photo_key=%s",(uid,'dating:'+key))
                    conn.execute('DELETE FROM dating_photos WHERE id::text=%s AND user_id=%s',(key,uid))
                elif action in ('upload','edit'):
                    if action=='upload':
                        if conn.execute('SELECT count(*) FROM dating_photos WHERE user_id=%s',(uid,)).fetchone()[0]>=6: raise ValueError('Maximum six photos.')
                        file=request.files.get('photo')
                        raw=file.read(8*1024*1024+1) if file else b''
                    else:
                        row=conn.execute('SELECT image FROM dating_photos WHERE id::text=%s AND user_id=%s',(key,uid)).fetchone()
                        if not row: abort(404)
                        raw=bytes(row[0])
                    image=process_photo(raw,int(request.form.get('rotation',0)),int(request.form.get('brightness',100)),request.form.get('crop')=='1')
                    if action=='upload': conn.execute('INSERT INTO dating_photos(id,user_id,image) VALUES(%s,%s,%s)',(uuid4(),uid,image))
                    else: conn.execute('UPDATE dating_photos SET image=%s WHERE id::text=%s AND user_id=%s',(image,key,uid))
                else: abort(400)
                flash('Dating photos updated.','success')
            except ValueError as exc: flash(str(exc),'error')
            return redirect(url_for('dating_bp.manage_photos'),code=303)
        rows=conn.execute('SELECT id::text FROM dating_photos WHERE user_id=%s ORDER BY created_at DESC',(uid,)).fetchall()
    response=make_response(render_template('matches/dating_photos.html',photos=rows))
    response.headers['Cache-Control']='private, no-store'
    return response

@dating_bp.get('/photos/mine/<key>')
def own_photo(key):
    uid,err=_require_auth()
    if err: return err
    from app import _db
    with _db() as conn:
        if not photo_setup_allowed(conn,uid): abort(404)
        row=conn.execute('SELECT image FROM dating_photos WHERE id::text=%s AND user_id=%s',(key,uid)).fetchone()
        if not row: abort(404)
        return private_image(row[0])



@dating_bp.route('/gifts',methods=['GET','POST'])
def gifts():
    from uuid import UUID,uuid4
    uid,err=_require_auth()
    if err: return err
    from app import _db
    from services.dating_gifts import GIFTS, settle_gift, current_catalog
    with _db() as conn:
        GIFTS=current_catalog(conn)
        catalog={g[0]:g for g in GIFTS}
        if not eligible(load(conn,uid)) or not feature_access(conn,uid)[0]:
            if request.method=='GET': return redirect(url_for('dating_landing'),code=303)
            abort(403)
        if request.method=='POST':
            if not _rate_check('dating_gifts',10,60): abort(429)
            other=request.form.get('recipient',type=int)
            key=request.form.get('gift')
            message=request.form.get('message','').strip()
            try: token=UUID(request.form.get('token',''))
            except ValueError: abort(400)
            if not other or other==uid or key not in catalog or len(message)>240: abort(400)
            if catalog[key][3]!=0: abort(403)
            conn.execute('SELECT pg_advisory_xact_lock(%s,%s)',(min(uid,other),max(uid,other)))
            if not eligible(load(conn,other)) or not feature_access(conn,other)[0] or blocked(conn,uid,other) or not accepted(conn,uid,other): abort(403)
            inserted=settle_gift(conn,token,uid,other,key,message,paid_enabled=False)
            flash('Your gift was sent.' if inserted else 'This gift request was already processed.','success')
            return redirect(url_for('dating_bp.gifts'),code=303)
        rows=conn.execute("SELECT DISTINCT CASE WHEN sender_id=%s THEN recipient_id ELSE sender_id END FROM dating_interests WHERE status='accepted' AND (sender_id=%s OR recipient_id=%s)",(uid,uid,uid)).fetchall()
        recipients=[]
        for (other,) in rows:
            profile=load(conn,other)
            if eligible(profile) and feature_access(conn,other)[0] and not blocked(conn,uid,other): recipients.append((other,profile['display_name']))
        from services.wallet_vault import unlocked, verified
        balance=get_balance(conn,uid)['coins'] if unlocked(conn,uid) and verified(conn,uid) else None
        history=conn.execute("SELECT g.sender_id,g.recipient_id,g.gift_key,g.message,g.created_at,p.display_name FROM dating_gift_ledger g JOIN dating_profiles p ON p.user_id=CASE WHEN g.sender_id=%s THEN g.recipient_id ELSE g.sender_id END WHERE g.sender_id=%s OR g.recipient_id=%s ORDER BY g.created_at DESC LIMIT 100",(uid,uid,uid)).fetchall()
    response=make_response(render_template('matches/dating_gifts.html',gifts=GIFTS,recipients=recipients,history=history,catalog=catalog,uid=uid,token=uuid4(),balance=balance))
    response.headers['Cache-Control']='private, no-store'
    return response
