from datetime import datetime,timedelta
import pytest
from services.namibia_regions import REGIONS,TZ,validate_event,regional_posts,set_follow

def test_all_regions():
    assert len(REGIONS)==14
    assert len({r['tag'].lower() for r in REGIONS.values()})==14
    assert REGIONS['kavango-east']['seat']=='Rundu'

def form():
    return dict(title='Regional music night',location='Public venue',description='A community event with performances.',date_time='2027-01-01T18:30')

def test_event_local_time():
    now=datetime(2026,12,17,12,tzinfo=TZ)
    title,venue,desc,dt=validate_event(form(),now)
    assert dt.tzinfo==TZ and dt.hour==18

@pytest.mark.parametrize('change',[{'title':''},{'location':''},{'description':'x'},{'date_time':'2020-01-01T12:00'},{'date_time':'2027-01-01T18:30+12:00'},{'date_time':'2029-01-01T12:00'}])
def test_invalid_event(change):
    with pytest.raises(ValueError):
        validate_event({**form(),**change},datetime(2026,12,17,12,tzinfo=TZ))

class Empty:
    def execute(self,sql,params):
        assert sql.count('%s')==len(params)
        assert 'post_hashtags' in sql and 'is_nsfw' in sql and 'profile_privacy' in sql
        assert 'profile_blocked' in sql
        return self
    def fetchall(self): return []

def test_region_posts_explicit_tags_and_privacy():
    assert regional_posts(Empty(),'khomas',7)==[]

def test_follow_invalid_action():
    with pytest.raises(ValueError): set_follow(None,1,'khomas','bad')

def test_guest_pages_and_write_guards(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,'_schema_readiness_state','READY',raising=False)
    # Return empty real-shaped data for a purely isolated HTML and authorization test.
    monkeypatch.setattr(mod, '_feed_read', lambda read: (set(),[]) if mod.request.path=='/namibia' else ([],[],set(),[]))
    client=mod.app.test_client()
    index=client.get('/namibia')
    assert index.status_code==200
    assert all(('/namibia/'+slug).encode() in index.data for slug in REGIONS)
    detail=client.get('/namibia/kavango-east')
    assert detail.status_code==200 and b'#KavangoEast' in detail.data
    assert b'Follow region' not in detail.data
    assert client.get('/namibia/not-real').status_code==404
    assert client.get('/namibia/khomas/events/new').status_code==302
    assert client.post('/namibia/khomas/follow',data={'action':'follow'}).status_code==403
    assert client.post('/namibia/khomas/events/new',data=form()).status_code==403

def test_review_reject_requires_reason():
    from services.namibia_regions import review_event
    with pytest.raises(ValueError):
        review_event(None,{},7,'reject','')
