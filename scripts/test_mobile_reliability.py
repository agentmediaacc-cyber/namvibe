"""Offline regressions for the device-audit fixes. No production DB or calls."""
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock
import mimetypes
import pytest

ROOT = Path(__file__).resolve().parents[1]

def test_ringing_end_records_cancelled_without_duration(monkeypatch):
    from services import call_service as calls
    db = Mock(); db.cursor.return_value.__enter__ = Mock(return_value=Mock()); db.cursor.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(calls, '_get_call_row', lambda *a, **k: {'status':'ringing','started_at':datetime.now(timezone.utc),'room_name':'call_test'})
    monkeypatch.setattr(calls, '_member_exists', lambda *a: True)
    history = Mock(); monkeypatch.setattr(calls, '_finalize_history',history)
    monkeypatch.setattr(calls, '_log_event', Mock()); monkeypatch.setattr(calls, '_call_participant_ids',lambda *a: [1,2]); monkeypatch.setattr(calls, '_emit',Mock())
    cleanup=Mock(); result=calls.end_call(db,1,77,cleanup=cleanup)
    assert result['ok'] and result['duration_ms']==0
    history.assert_called_once_with(db,77,'cancelled',0)
    cleanup.assert_called_once_with('call_test')

def test_legacy_call_notification_has_human_preview():
    from services.notification_service import get_user_notifications
    row=(1,2,'message','Message from member','📞 video call · /calls/active/77',False,'/messages/member',None,3,'message','123','member',None)
    cur=Mock(); cur.fetchall.return_value=[row]; db=Mock(); db.cursor.return_value=nullcontext(cur)
    assert get_user_notifications(db,2)[0]['message']=='Video call invitation'

def test_game_setup_gate_keeps_feature_guard(monkeypatch):
    from api_routes import ludo_routes
    monkeypatch.setattr(ludo_routes,'_db',lambda:nullcontext(object()))
    monkeypatch.setattr(ludo_routes,'feature_access',lambda *a:(False,'onboarding_required',{'state':'ONBOARDING_REQUIRED','next_path':'/profile/onboarding'}))
    from app import app
    with app.test_request_context('/games/omulongo'):
        html=ludo_routes.game_setup_gate(1,'Omulongo Live')
        assert 'Get ready to play' in html and 'href="/profile/onboarding"' in html
    monkeypatch.setattr(ludo_routes,'feature_access',lambda *a:(True,None,{'state':'ACTIVE'}))
    assert ludo_routes.game_setup_gate(1,'Omulongo Live') is None

# The real active-call template/JS/CSS run with an isolated SDK double. A canvas
# supplies a harmless live track, so autoplay, video DOM and responsive layout
# can be tested without real credentials, cameras, members or a LiveKit room.
SDK = r'''(() => {
  function track(color) { const canvas=document.createElement('canvas'); canvas.width=320;canvas.height=180;const c=canvas.getContext('2d');c.fillStyle=color;c.fillRect(0,0,320,180);const stream=canvas.captureStream(12);return {kind:'video',attach(el){el.srcObject=stream;return el;},detach(){return []},stop(){}}; }
  const localTrack=track('#7157bd'), remoteTrack=track('#315b7e');
  const peer={identity:'offline-peer',name:'Preview member',isLocal:false};
  class Room { constructor(){this.events={};this.remoteParticipants=new Map([[peer.identity,peer]]);this.localParticipant={identity:'offline-self',isLocal:true,setMicrophoneEnabled:async()=>{},setCameraEnabled:async(on)=>on?{track:localTrack}:undefined,videoTrackPublications:new Map([['preview',{track:localTrack}]]),trackPublications:new Map()};}
  on(e,fn){this.events[e]=fn;return this;} async connect(){setTimeout(()=>this.events.TrackSubscribed?.(remoteTrack,{kind:'video'},peer),100);} async startAudio(){} disconnect(){} }
  window.LivekitClient={Room,RoomEvent:new Proxy({}, {get:(_,k)=>k})};
})();'''

@pytest.mark.parametrize('width,height',[(360,770),(768,1024),(1440,900)])
def test_video_surface_inline_playback_and_end(pw,width,height):
    from app import app
    from flask import render_template,session
    with app.test_request_context('/calls/active/77'):
        session['user_id']=1;session['username']='Preview'
        call={'id':77,'call_type':'video','members':[{'user_id':1,'first_name':'Preview','username':'preview'},{'user_id':2,'first_name':'Preview member','username':'peer'}]}
        html=render_template('calls/active.html',call=call,token='offline-test-token',ws_url='wss://invalid.test',livekit_configured=True)
    b=pw.chromium.launch(); ctx=b.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500); page=ctx.new_page()
    def fulfill(route):
        from urllib.parse import urlparse
        u=urlparse(route.request.url);path=u.path
        if u.hostname!='offline.test': return route.fulfill(status=200,body='',content_type='text/plain')
        if path=='/calls/active/77': return route.fulfill(body=html,content_type='text/html')
        if path=='/static/vendor/livekit-client-2.26.3.umd.min.js': return route.fulfill(body=SDK,content_type='application/javascript')
        if path.startswith('/static/'):
            f=ROOT/path.lstrip('/');return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream') if f.is_file() else route.fulfill(status=404,body='')
        if path=='/calls/history': return route.fulfill(body='Call history',content_type='text/html')
        return route.fulfill(json={'ok':True,'call':{'status':'ongoing'},'notifications':[],'unread':0,'calls':[]})
    page.route('**/*',fulfill);page.goto('http://offline.test/calls/active/77');page.wait_for_selector('#self-video video');page.wait_for_selector('[data-participant="offline-peer"] video');
    assert page.locator('.call-tile video').count()==2
    assert page.locator('.call-tile video').evaluate_all('(vs)=>vs.every(v=>v.autoplay&&v.muted&&v.playsInline&&!!v.srcObject)')
    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    page.get_by_test_id('call-end').scroll_into_view_if_needed();assert page.get_by_test_id('call-end').is_visible()
    page.screenshot(path=f'/tmp/namvibe-staged-call-{width}.png')
    page.get_by_test_id('call-end').click();page.wait_for_url('**/calls/history?ended=77');ctx.close();b.close()
