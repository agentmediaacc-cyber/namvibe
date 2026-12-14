from datetime import datetime,timezone
from flask import request,session,abort,render_template,redirect,flash,make_response
from api_routes.advertising_routes import advertising_bp as bp,_db,_require_admin,_campaign_form
from services import admin_audit_service as audit, staff_authz_service as staff

FIELDS={'name':40,'town':50,'job':60,'bio':500,'interests':160,'question':110,'first_choice':50,'second_choice':50,'headline':130,'copy':500}

def profiles(conn,slug=None,editor=False):
    sql="SELECT * FROM nv_promos WHERE true"
    if not editor:
        sql+=" AND published"
    if slug:
        sql+=" AND slug=%s"
    cur=conn.execute(sql+" ORDER BY id", (slug,) if slug else ())
    rows=[dict(zip([c.name for c in cur.description],row)) for row in cur.fetchall()]
    if slug and not rows: abort(404)
    return rows

def page(rows,editor=False,detail=False,status=200):
    res=make_response(render_template('ads/promos.html',items=rows,editor=editor,detail=detail,fields=FIELDS),status)
    res.headers['Cache-Control']='private, no-store'
    return res

@bp.get('/spotlight')
@bp.get('/spotlight/<slug>')
def spotlight(slug=None):
    with _db() as conn:
        rows=profiles(conn,slug)
    return page(rows,detail=bool(slug))

@bp.get('/admin/ads/profiles')
@bp.route('/admin/ads/profiles/<slug>',methods=['GET','POST'])
def promo_editor(slug=None):
    denied,_=_require_admin()
    if denied:return denied
    with _db() as conn:
        rows=profiles(conn,slug,True)
        if request.method=='POST':
            context,status=staff.require_capability(conn,session['user_id'],'ads.manage')
            if status:abort(status)
            p=rows[0]
            values={k:request.form.get(k,'').strip() for k in FIELDS}
            values.update(age=request.form.get('age',type=int), cover=request.form.get('cover',type=int), published=request.form.get('published')=='1')
            if any(not values[k] or len(values[k])>limit for k,limit in FIELDS.items()) or values['age'] not in range(18,100) or values['cover'] not in range(5):
                flash('Complete every field, select a photo and use an adult age from 18 to 99.')
                return page([dict(p,**values)],True,True,400)
            assignments=','.join(k+'=%s' for k in values)
            changed=conn.execute('UPDATE nv_promos SET '+assignments+',revision=revision+1 WHERE id=%s AND revision=%s RETURNING revision',(*values.values(),p['id'],request.form.get('revision',type=int))).fetchone()
            if not changed:
                flash('Someone else edited this profile. Review their latest changes before saving.')
                return page(rows,True,True,409)
            audit.write_event(conn,actor_staff_id=context['staff_id'],actor_user_id=session['user_id'],action='ads.profile.update',target_type='promo',target_id=p['id'],new_state={'revision':changed[0],'published':values['published']})
            conn.commit()
            flash('Promotion saved. Existing adverts are managed separately in Campaigns.')
            return redirect(request.path,303)
    return page(rows,True,bool(slug))

@bp.get('/admin/ads/profiles/<slug>/campaign')
def promo_campaign(slug):
    denied,_=_require_admin()
    if denied:return denied
    with _db() as conn:
        p=profiles(conn,slug)[0]
    root='https://www.namvibe.com'
    return _campaign_form(dict(internal_name='Spotlight / '+p['slug'],advertiser_name='NamVibe · AI character · '+p['name'],
        title=p['headline'],body=p['copy'],media_type='image',media_url=root+'/static/cast/'+str(p['id']*5+p['cover'])+'.webp',
        destination_url=root+'/spotlight/'+slug,placement='home_feed',status='draft',starts_at=datetime.now(timezone.utc)))

from flask import jsonify
import secrets

def publish_spot(conn,uid,profile,form,*,demo_uid=None):
    headline=form.get('headline','').strip()
    caption=form.get('caption','').strip()
    placement=form.get('placement')
    nonce=form.get('nonce','')
    try:
        photo=int(form.get('photo',''))
        days=int(form.get('days',''))
    except (ValueError,TypeError):
        abort(400)
    if (photo not in range(5) or days not in (1,3,7,14,30) or placement not in ('home','story','both')
            or not 1<=len(headline)<=130 or not 1<=len(caption)<=500 or len(nonce)!=32):
        abort(400)
    if placement=='story':
        days=1
    return conn.execute("""INSERT INTO nv_spotlight_posts
        (author_id,profile_id,headline,caption,placement,photo,ends_at,nonce,demo_uid)
        SELECT %s,id,%s,%s,%s,%s,now()+%s*interval '1 day',%s,%s FROM nv_promos
        WHERE id=%s AND published ON CONFLICT(nonce) DO NOTHING RETURNING id""",
        (uid,headline,caption,placement,photo,days,nonce,demo_uid,profile['id'])).fetchone()

@bp.route('/admin/ads/profiles/<slug>/post',methods=['GET','POST'])
def spot_post(slug):
    denied,_=_require_admin()
    if denied:return denied
    with _db() as conn:
        p=profiles(conn,slug,True)[0]
        if request.method=='POST':
            uid=session['user_id']
            context,status=staff.require_capability(conn,uid,'ads.manage')
            if status:abort(status)
            stop=request.form.get('stop')
            if stop:
                result=conn.execute("""UPDATE nv_spotlight_posts SET stopped_at=now()
                    WHERE id=%s AND profile_id=%s AND stopped_at IS NULL AND demo_uid IS NULL RETURNING id""",
                    (request.form.get('stop',type=int),p['id'])).fetchone()
            else:
                if not p['published']:abort(409)
                result=publish_spot(conn,uid,p,request.form)
            if result:
                audit.write_event(conn,actor_staff_id=context['staff_id'],actor_user_id=uid,
                    target_type='spotlight_post',target_id=result[0],action='ads.spotlight.stop' if stop else 'ads.spotlight.publish',
                    new_state={'profile':slug,'placement':request.form.get('placement')})
                conn.commit()
                flash('Advert stopped.' if stop else 'Advert published.')
            else:
                flash('No changes made. Check the current adverts below.')
            return redirect(request.path,303)
        posts=conn.execute("""SELECT id,headline,placement,ends_at AT TIME ZONE 'Africa/Windhoek',
            posted_at+interval '24 hours'>now(),photo, (posted_at+interval '24 hours') AT TIME ZONE 'Africa/Windhoek'
            FROM nv_spotlight_posts WHERE profile_id=%s AND stopped_at IS NULL AND ends_at>now()
            AND demo_uid IS NULL ORDER BY id DESC""",(p['id'],)).fetchall()
    response=make_response(render_template('ads/post.html',p=p,posts=posts,nonce=secrets.token_hex(16)))
    response.headers['Cache-Control']='private, no-store'
    return response

@bp.get('/api/spotlight/active')
def spot_active():
    uid=session.get('user_id')
    with _db() as conn:
        rows=conn.execute("""WITH current_ads AS (
            SELECT a.id,p.name,p.slug,a.headline,a.caption,p.id*5+a.photo AS image,
                   a.placement!='story' AS home,
                   a.placement!='home' AND a.posted_at+interval '24 hours'>now() AS story,
                   extract(epoch from a.ends_at-now())::int AS ttl,
                   extract(epoch from least(a.ends_at,a.posted_at+interval '24 hours')-now())::int AS sttl,
                   a.demo_uid IS NOT NULL AS demo,
                   row_number() over(partition by p.id,a.placement order by a.id desc) AS n
            FROM nv_spotlight_posts a JOIN nv_promos p ON a.profile_id=p.id
            WHERE p.published AND a.stopped_at IS NULL AND a.ends_at>now() AND a.posted_at<=now()
            AND (a.demo_uid IS NULL OR a.demo_uid=%s))
            SELECT id,name,slug,headline,caption,image,home,story,ttl,sttl
            FROM current_ads WHERE n<=5 ORDER BY demo DESC,id DESC""",(uid,)).fetchall()
    res=jsonify([dict(zip(('id','name','slug','title','copy','image','home','story','ttl','sttl'),r)) for r in rows])
    res.headers['Cache-Control']='private, no-store'
    return res
