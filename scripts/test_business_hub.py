from datetime import date
import pytest
from services import business_hub as hub

def test_listing_values():
    assert hub.listing_fields(dict(region_slug='khomas',category='food',town='Windhoek',description='A genuine business description.'))[0]=='khomas'
    with pytest.raises(ValueError):hub.listing_fields(dict(region_slug='bad',category='food'))

def sample(**kw):
    return dict(kind='offer',title='Local service',description='Clear item description.',price='150.99',expires_on='2027-01-01',**kw)

def test_offer_price():
    assert str(hub.catalog_fields(sample(),date(2026,12,17))[3])=='150.99'

@pytest.mark.parametrize('changes',[{'price':'NaN'},{'price':'-1'},{'price':'1.234'},{'price':'Infinity'},{'expires_on':''},{'expires_on':'2020-01-01'},{'kind':'bad'}])
def test_invalid_catalog(changes):
    with pytest.raises(ValueError):hub.catalog_fields({**sample(),**changes},date(2026,12,17))

class Empty:
    def execute(self,sql,params):
        assert sql.count('%s')==len(params)
        assert "d.state='published'" in sql and 'profile_privacy' in sql and 'profile_blocked' in sql
        assert 'business_logo' in sql and "visibility_level='public'" in sql
        return self
    def fetchall(self):return []
    def fetchone(self):return None

def test_public_directory_filters_and_block():
    assert hub.directory(Empty(),1,'khomas','food','pizza',0,True)==[]
    assert hub.detail(Empty(),1,1)==(None,[])

def test_review_reason_required():
    with pytest.raises(ValueError):hub.review(None,{},'business',5,'reject','')

def test_guest_routes_and_csrf(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,'_schema_readiness_state','READY',raising=False)
    monkeypatch.setattr(mod,'_feed_read',lambda op: (None,[],{}) if mod.request.path=='/businesses/100' else [])
    c=mod.app.test_client()
    r=c.get('/businesses')
    assert r.status_code==200 and b'Local Business Hub' in r.data and b'List your business' in r.data
    assert c.get('/businesses?region=invalid').status_code==400
    assert c.get('/businesses/100').status_code==404
    assert c.get('/businesses/manage').status_code==302
    assert c.post('/businesses/manage',data={'action':'save'}).status_code==403
    assert c.post('/admin/business-hub/business/2',data={'decision':'publish'}).status_code==403
