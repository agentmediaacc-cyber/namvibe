"""Isolated mobile and desktop checks for the new activity and conversation UI."""
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
import mimetypes
import pytest

ROOT=Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('width,height',[(360,770),(768,1024),(1440,900)])
def test_chat_layout_and_activity_actions(pw,width,height):
    from app import app
    from flask import render_template,render_template_string,session
    from jinja2 import Template
    now=datetime.now(timezone.utc)
    person={'id':2,'username':'preview','first_name':'Preview Member','call_allowed':True}
    rows=[dict(id='conv-1',other_user=person,unread_count=2,last_message_preview='Photo',time_label='10:16',pinned_at=None,is_muted=True),
          dict(id='conv-2',other_user=dict(person,username='longname',first_name='Longer display name for mobile'),unread_count=0,last_message_preview='A longer example message to test that the preview does not overflow the screen.',time_label='Yesterday',pinned_at=None,is_muted=False)]
    messages=[dict(id=i,sender_id=1 if i%2==0 else 2, message_type='text' if i!=4 else 'call',content=content,created_at=now,delivery_status='read') for i,content in enumerate(['Hello!','How are things?','Great, thanks.','📞 video call /calls/active/1','This is a longer message to check wrapping and layout on a small device.'],1)]
    with app.test_request_context('/messages'):
        session['user_id']=1;session['username']='preview'
        inbox=render_template('messages/index.html',conversations=rows,query='',next_cursor='example',archived=False,unread=False,contacts_open=False,contacts=[],contacts_page=1,more_contacts=False,contact_mode='message')
        thread=render_template('messages/thread.html',conversation={'id':'conv-1'},messages=messages,other_user=person,user_id=1,next_cursor=None,draft=None)
        home_src=(ROOT/'templates/home.html').read_text()
        start=home_src.index('<dialog id="notifPanel"')
        end=home_src.index('</dialog>',start)+len('</dialog>')
        panel=render_template_string("{% from 'profile/partials/_icons.html' import icon %}"+home_src[start:end])
    home='<!doctype html><html><meta charset="utf-8"><style>body{font-family:system-ui,sans-serif}</style><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="csrf-token" content="test"><link rel="stylesheet" href="/static/css/activity-panel.css"><button id="notifBtn">Notifications<span id="notifBadge">2</span></button>'+panel+'<script src="/static/js/app.js"></script></html>'
    notices=[dict(id=1,type='message',title='Message from preview',message='Hello there',actor_first_name='Preview Member',actor_username='preview',link_url='/messages/preview',created_at=now.isoformat(),is_read=False),
             dict(id=2,type='missed_call',title='Missed video call',message=None,actor_first_name='Sample Friend',actor_username='sample',link_url='/calls/history?filter=missed',created_at=now.isoformat(),is_read=False,call_type='video')]
    b=pw.chromium.launch();ctx=b.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500);page=ctx.new_page()
    errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    mutations=[]
    def respond(route):
        u=urlparse(route.request.url)
        if u.hostname!='offline.test': return route.fulfill(status=200,body='',content_type='text/plain')
        if u.path=='/messages':return route.fulfill(body=inbox,content_type='text/html')
        if u.path=='/messages/preview':return route.fulfill(body=thread,content_type='text/html')
        if u.path=='/':return route.fulfill(body=home,content_type='text/html')
        if u.path.startswith('/static/'):
            f=ROOT/u.path.lstrip('/')
            return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream') if f.is_file() else route.fulfill(status=404,body='')
        if u.path=='/api/notifications':
            result=[n for n in notices if 'category=unread' not in u.query or not n['is_read']]
            return route.fulfill(json={'notifications':result,'unread':sum(not n['is_read'] for n in notices),'has_more':False})
        if u.path.startswith('/api/notifications/'):
            mutations.append((route.request.method,u.path))
            if u.path.endswith('/read-all'):
                for n in notices:n['is_read']=True
            elif route.request.method=='DELETE':
                notices[:]=[n for n in notices if n['id']!=int(u.path.split('/')[-1])]
            return route.fulfill(json={'ok':True})
        return route.fulfill(json={'ok':True,'calls':[],'messages':[],'notifications':[],'unread':0,'typing':False})
    try:
        page.route('**/*',respond)
        page.goto('http://offline.test/messages')
        assert page.get_by_test_id('conversation-card').count()==2
        assert page.locator('.inbox-filters a').count()==4
        assert page.get_by_role('link',name='Unread').get_attribute('href')=='/messages?unread=1'
        assert page.get_by_test_id('unread-count').inner_text()=='2'
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        page.screenshot(path=f'/tmp/nv-inbox-{width}.png')
        page.get_by_test_id('conversation-card').first.click()
        page.get_by_test_id('message-composer').wait_for()
        assert page.get_by_test_id('message-item').count()==5
        assert page.locator('[data-message-type=call] .message-bubble__body p').inner_text()=='Video call'
        assert page.locator('.member-bottom-nav').count()==0
        assert page.get_by_role('button',name='Video call').is_visible()
        assert page.get_by_test_id('message-input').is_visible()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        assert page.get_by_test_id('message-composer').bounding_box()['y']+page.get_by_test_id('message-composer').bounding_box()['height']<=height+2
        page.screenshot(path=f'/tmp/nv-thread-{width}.png')
        page.goto('http://offline.test/')
        page.locator('#notifBtn').click()
        page.locator('[data-notice-id="1"]').wait_for()
        assert page.locator('[data-notice-id="1"] .activity-copy>a').inner_text()=='Preview Member · New message'
        assert page.locator('.activity-row.is-new').count()==2
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        page.screenshot(path=f'/tmp/nv-activity-{width}.png')
        page.locator('#notifMarkAllRead').click()
        page.locator('#notifBadge').wait_for(state='hidden')
        page.locator('[data-notice-id="1"] summary').click()
        page.locator('[data-notice-id="1"]').get_by_role('button',name='Delete notification').click()
        page.locator('[data-notice-id="1"]').wait_for(state='detached')
        assert ('DELETE','/api/notifications/1') in mutations
        assert not errors, errors
    finally:
        ctx.close();b.close()

def test_unread_filter_and_typed_previews(monkeypatch):
    from scripts.test_messages_engine import FakeConn
    from services.messaging_service import list_conversations_page
    now=datetime.now(timezone.utc)
    payload=dict(id='c1',updated_at=now,user_id_1=1,user_id_2=2,last_message_at=now,last_message_id=1,archived_at=None,muted_until=None,pinned_at=None,hidden_at=None,other_id=2,username='preview',first_name='Preview',last_name='',avatar='',is_online=False,last_active=None,unread_count=1,last_message_preview='/private/media/file',last_message_type='voice')
    def handler(sql,params):
        assert 'm.recipient_id=p.user_id' in sql
        return [tuple(payload.values())], [(key,) for key in payload], 1
    rows,_=list_conversations_page(FakeConn(handler),1,unread=True)
    assert rows[0]['last_message_preview']=='Voice message'
    assert len(rows[0]['time_label'])==5
