"""Business avatars use independent review and preserve personal account gates."""
import io
import uuid
import pytest
from PIL import Image
from app import app, _db
from services.account_types import validate_type


def test_type_input():
    assert validate_type({}) == ('personal',None)
    assert validate_type({'account_type':'business','business_name':' Local shop '}) == ('business','Local shop')
    for value in ['admin','support','verified','business']:
        with pytest.raises(ValueError):
            validate_type({'account_type':value})


def test_business_review(tmp_path,monkeypatch):
    from services.registration_service import create_account
    from services.explore_service import member_cards
    from api_routes import admin_review_routes as review
    monkeypatch.setenv("NAMVIBE_PRIVATE_STORAGE_ROOT", str(tmp_path))
    ids = []
    def client(uid):
        c=app.test_client()
        with c.session_transaction() as s:
            s.update(user_id=uid,_csrf_token='local-test')
        return c
    headers={'X-CSRF-Token':'local-test'}
    url='/profile/account-type'
    try:
        for kind in ('business','personal'):
            name='nvsocial_'+uuid.uuid4().hex[:10]
            with _db() as db:
                assert db.info.dbname=='namvibe_test'
                ok,uid,errors=create_account(db,dict(username=name,email=name+'@example.test',
                    account_type=kind,business_name='Sample Shop',dob='1996-04-17',password=uuid.uuid4().hex),defer_profile=True)
                assert ok,errors
                ids.append(uid)
        a,b=ids
        owner=client(a)
        visitor=client(b)
        assert b'Sample Shop' in owner.get(url).data
        assert visitor.post(url,data={'action':'type','account_type':'support'},headers=headers).status_code==422
        def upload(user):
            buf=io.BytesIO()
            Image.new('RGB',(160,160),'teal').save(buf,'PNG')
            buf.seek(0)
            return user.post(url,data=dict(action='logo',permission='yes',audience='members',logo=(buf,'logo.png')),headers=headers)
        assert upload(visitor).status_code==422
        assert upload(owner).status_code==303
        assert upload(owner).status_code==422
        with _db() as db:
            mid=db.execute("SELECT id FROM profile_media WHERE user_id=%s AND business_logo",(a,)).fetchone()[0]
            card=member_cards(db,[(a,'test',None,None)])[0]
            assert card['member_type']=='Business' and card['name']=='Sample Shop' and not card['verified']
        photo='/profile/photo/'+str(mid)
        assert visitor.get(photo).status_code==404
        assert owner.get(photo).status_code==200
        approve='/admin/review/photos/'+str(mid)+'/approve'
        assert owner.post(approve,headers=headers).status_code==403
        with monkeypatch.context() as m:
            m.setattr(review,'_require_admin',lambda:(b,None))
            assert b'Business logo' in visitor.get('/admin/review/photos/page').data
            assert visitor.post(approve,headers=headers).status_code==200
        assert visitor.get(photo).status_code==404  # short signup has no members-only access
        from services.authz_service import member_access
        with _db() as db:
            eligible=next(r[0] for r in db.execute("SELECT id FROM users WHERE id<>%s ORDER BY id",(a,)).fetchall() if member_access(db,r[0])[0])
        assert client(eligible).get(photo).status_code==200
        assert app.test_client().get(photo).status_code==404
        with _db() as db:
            assert db.execute('select avatar,account_status from users where id=%s',(a,)).fetchone()==(photo,'registered')
        assert owner.post(url,data=dict(action='type',account_type='personal'),headers=headers).status_code==303
        assert visitor.get(photo).status_code==404
        with _db() as db:
            assert db.execute("select account_type,avatar,business_name from users where id=%s",(a,)).fetchone()==('personal',None,None)
    finally:
        with _db() as db:
            db.execute("DELETE FROM verification_audit WHERE actor_user_id=ANY(%s) AND target_user_id=ANY(%s)",(ids,ids))
            db.execute("DELETE FROM users WHERE id=ANY(%s)",(ids,))


def test_business_signup():
    name='nvsocial_'+uuid.uuid4().hex[:10]
    c=app.test_client()
    with _db() as db:
        assert db.info.dbname=='namvibe_test'
    with c.session_transaction() as sess:
        sess['_csrf_token']='local-test'
    try:
        r=c.post('/auth/register',data=dict(_csrf_token='local-test',flow='short',username=name,
            email=name+'@example.test',password=uuid.uuid4().hex,dob='1995-06-12',
            account_type='business',business_name='Sample Studio'))
        assert r.status_code==302
        with _db() as db:
            assert db.execute('SELECT account_type,business_name,account_status FROM users WHERE username=%s',(name,)).fetchone()==('business','Sample Studio','registered')
        assert b'Sample Studio' in c.get('/profile/account-type').data
    finally:
        with _db() as db:
            db.execute("DELETE FROM users WHERE username=%s AND email=%s",(name,name+'@example.test'))
