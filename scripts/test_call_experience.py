"""Isolated checks: no real calls, devices, or database writes."""
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlparse
import mimetypes
import pytest

ROOT=Path(__file__).resolve().parents[1]
def sample_rows():
    common=dict(other_user_id=2,other_username='preview',other_first_name='Preview member',other_avatar=None)
    return [dict(common,call_id=41,call_type='video',status='ended',direction='outgoing',duration_ms=112000,occurred_at=datetime(2026,12,16,22,15,tzinfo=timezone.utc)),
            dict(common,call_id=40,call_type='voice',status='missed',direction='incoming',duration_ms=0,occurred_at=datetime(2026,12,16,19,15,tzinfo=timezone.utc)),
            dict(common,call_id=39,call_type='voice',status='cancelled',direction='outgoing',duration_ms=0,occurred_at=datetime(2026,12,15,19,15,tzinfo=timezone.utc))]

def test_timezone_duration_and_direction():
    from services.call_service import call_log_groups
    groups=call_log_groups(sample_rows(),datetime(2026,12,17,10,tzinfo=timezone.utc))
    assert [g['label'] for g in groups]==['Today','Yesterday','15 Dec 2026']
    assert groups[0]['rows'][0]['time_label']=='00:15'
    assert groups[0]['rows'][0]['duration_label']=='1m 52s'
    assert groups[1]['rows'][0]['status_label']=='Missed'
    assert groups[2]['rows'][0]['duration_label']==''

def test_call_notice_labels_are_minimal_and_link_to_missed_filter():
    from services.notification_service import present_call_notification,notification_visibility
    row=present_call_notification(dict(type='missed_call',call_type='video',title='Missed call',message='You missed a call',link_url='/calls/history'))
    assert row['title']=='Missed video call' and row['message'] is None
    assert row['link_url']=='/calls/history?filter=missed'
    f=notification_visibility()
    assert 'call_accepted' in f and "cm.join_status='pending'" in f and 'profile_blocked' in f

@pytest.mark.parametrize('width,height',[(360,770),(768,1024),(1440,900)])
def test_call_history_layout_filters_and_redial(pw,width,height):
    from app import app
    from flask import render_template,session
    from services.call_service import call_log_groups
    with app.test_request_context('/calls/history'):
        session['user_id']=1;session['username']='preview'
        html=render_template('calls/history.html',groups=call_log_groups(sample_rows(),datetime(2026,12,17,10,tzinfo=timezone.utc)),call_filter='all',page=1,more_history=False,contact_mode='voice',contacts_open=False,contacts=[],contacts_page=1,more_contacts=False)
    b=pw.chromium.launch();ctx=b.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500);page=ctx.new_page()
    calls=[]
    def respond(route):
        u=urlparse(route.request.url)
        if u.hostname!='offline.test': return route.fulfill(status=200,body='',content_type='text/plain')
        if u.path=='/calls/history':return route.fulfill(body=html,content_type='text/html')
        if u.path=='/api/calls/create':
            calls.append(route.request.post_data_json)
            return route.fulfill(json={'ok':True,'call_id':81})
        if u.path=='/calls/active/81':return route.fulfill(body='Preview active call',content_type='text/html')
        if u.path.startswith('/static/'):
            f=ROOT/u.path.lstrip('/')
            return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream') if f.is_file() else route.fulfill(status=404,body='')
        return route.fulfill(json={'ok':True,'calls':[],'notifications':[],'unread':0})
    page.route('**/*',respond);page.goto('http://offline.test/calls/history')
    assert page.get_by_test_id('call-history-row').count()==3
    assert page.locator('.call-log__filters [aria-current=page]').inner_text()=='All'
    assert page.locator('.call-log__row.call-row--missed').count()==1
    assert not page.locator('#call-alerts').evaluate('(e)=>e.open')
    assert page.locator('.call-log__filters a').count()==4
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.screenshot(path=f'/tmp/namvibe-call-log-{width}.png')
    page.get_by_role('button',name='Video call Preview member').click()
    page.wait_for_url('**/calls/active/81')
    assert calls==[{'callee_id':2,'call_type':'video'}]
    ctx.close();b.close()
