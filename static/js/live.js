/* NamVibe Live JavaScript (LiveKit streaming + realtime chat/gifts) */

(function () {
  'use strict';

  var room = null;
  var streamId = null;
  var isHost = false;
  var isGuest = false;
  var micMuted = false;
  var videoOff = false;
  var joinedViewer = false;
  var timerHandle = null;
  var timerSeconds = 0;
  var giftAnimating = false;

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : (window.csrfToken || '');
  }

  function api(url, method, body, cb) {
    var opts = {
      method: method || 'GET', keepalive:url.endsWith('/leave'),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() }
    };
    if (body) opts.body = JSON.stringify(body);
    fetch(url, opts)
      .then(function (r) { return r.json(); })
      .then(function (data) { if (cb) cb(data); })
      .catch(function () {
        showToast('Connection interrupted. Check your connection.');
      });
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fmtDuration(total) {
    total = total || 0;
    var s = total % 60, m = Math.floor(total / 60) % 60, h = Math.floor(total / 3600);
    return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  /* ---------------------------------------------------------------- */
  /* Socket                                                            */
  /* ---------------------------------------------------------------- */
  var socket = null;

  function wireSocket() {
    if (!streamId || !window.io) return;
    socket = window.io({ reconnection: true });
    socket.on('connect', function () {
      socket.emit('live:join', { stream_id: streamId });
    });
    socket.on('live:chat_message', function (p) {
      if (p && p.stream_id === streamId) appendChat(p);
    });
    socket.on('live:chat_deleted', function (p) {
      if (p && p.stream_id === streamId) removeChat(p.chat_id);
    });
    socket.on('live:gift', function (p) {
      if (p && p.stream_id === streamId) showGiftAnimation(p);
    });
    socket.on('live:viewer_joined', function (p) {
      if (p && p.stream_id === streamId) bumpViewerCount(1);
    });
    socket.on('live:viewer_left', function (p) {
      if (p && p.stream_id === streamId) bumpViewerCount(-1);
    });
    socket.on('live:like', function (p) {
      if (p && p.stream_id === streamId) bumpLikeCount(1);
    });
    socket.on('live:guest_requested', function (p) {
      if (p && p.stream_id === streamId && isHost) refreshHostPanel();
    });
    socket.on('live:guest_joined', function (p) {
      if (p && p.stream_id === streamId && isHost) refreshHostPanel();
    });
    socket.on('live:stream_ended', function (p) {
      if (p && p.stream_id === streamId) onStreamEnded();
    });
    socket.on('live:guest_invited', function (p) {
      if (p && p.stream_id === streamId) showGuestInvite();
    });
    socket.on('live:guest_approved', function (p) {
      if (p && p.stream_id === streamId && !isHost) showToast('You are approved to go live as a guest 🎤');
    });
    socket.on('live:guest_removed', function (p) {
      if (p && p.stream_id === streamId) showToast('The host ended your guest role');
    });
    socket.on('live:banned', function (p) {
      if (p && p.stream_id === streamId) onBanned();
    });
    window.addEventListener('pagehide', function () {
      if (room) room.disconnect();
      leaveViewer();
    });
  }

  function bumpViewerCount(delta) {
    var el = document.querySelector('[data-testid="live-viewer-count"], [data-testid="live-broadcast-viewers"]');
    if (!el) return;
    var m = el.textContent.match(/(\d+)/);
    var n = m ? parseInt(m[1], 10) : 0;
    el.textContent = el.textContent.replace(/(\d+)/, String(Math.max(0, n + delta)));
  }

  function bumpLikeCount(delta) {
    var el = document.getElementById('live-like-count');
    if (!el) return;
    var n = parseInt(el.textContent || '0', 10) || 0;
    el.textContent = n + delta;
  }

  function onStreamEnded() {
    var statusEl = document.querySelector('.live-watch');
    if (!statusEl) return;
    if (!isHost) {
      if (room) room.disconnect();
      window.location.href = '/live/' + streamId + '?ended=1';
    }
  }

  function onBanned() {
    var banner = document.querySelector('[data-testid="live-banned-banner"]');
    if (banner) banner.style.display = 'block';
    if (room) room.disconnect();
  }

  function showToast(msg) {
    var el = document.createElement('div');
    el.className = 'live-toast';
    el.textContent = msg;
    el.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);' +
      'background:#111;color:#fff;padding:12px 18px;border-radius:999px;z-index:200;' +
      'font-size:14px;box-shadow:0 8px 24px rgba(0,0,0,.3)';
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 3500);
  }

  /* ---------------------------------------------------------------- */
  /* LiveKit                                                           */
  /* ---------------------------------------------------------------- */
  function mediaError(text) {
    const el=document.querySelector('.live-stage__ph-text');
    if(el){el.textContent=text;el.parentElement.style.display='flex'}
    showToast(text);
  }
  function connectRoom(token, wsUrl, publish) {
    const LK=window.LivekitClient||window.LiveKitClient;
    if(!LK||!token||!wsUrl){mediaError('Live video unavailable. Reload to reconnect.');return}
    room=new LK.Room({adaptiveStream:true,dynacast:true,publishDefaults:{simulcast:!isGuest},videoCaptureDefaults:{resolution:isGuest?{width:640,height:360,frameRate:15}:{width:1280,height:720,frameRate:24}}});
    const stage=document.querySelector('.live-stage'),host=document.querySelector('[data-stream-id]').dataset.host;
    const guests=document.createElement('div');
    guests.className='pf-videos';
    stage.append(guests);
    const ph=stage.querySelector('.live-stage__placeholder');
    const expand=document.createElement('button');
    expand.type='button';expand.className='nv-expand';expand.textContent='⛶';
    expand.setAttribute('aria-label','Toggle full screen');
    expand.onclick=async()=>{
      try{
        if(document.fullscreenElement)await document.exitFullscreen();
        else if(stage.requestFullscreen)await stage.requestFullscreen();
        else stage.classList.toggle('nv-wide');
      }catch{stage.classList.toggle('nv-wide')}
    };
    stage.append(expand);
    const sound=document.createElement('button');
    sound.type='button';sound.className='nv-sound';sound.textContent='Tap for sound';sound.hidden=true;stage.append(sound);
    sound.onclick=async()=>{try{await room.startAudio();for(const a of stage.querySelectorAll('audio'))await a.play();sound.hidden=true}catch{showToast('Allow audio and tap again.')}};
    room.on(LK.RoomEvent.TrackSubscribed,(track,pub,person)=>{
      const el=track.attach();el.autoplay=true;el.playsInline=true;
      if(track.kind==='audio'){
        stage.append(el);el.play().catch(()=>{sound.hidden=false});return;
      }
      if(person.identity===host){
        document.getElementById('live-host-video')?.replaceChildren(el);ph.style.display='none';
      }else{el.className='nv-guest-video';el.muted=true;guests.append(el);el.play().catch(()=>{})}
    });
    room.on(LK.RoomEvent.TrackUnsubscribed,(track,pub,person)=>{
      track.detach().forEach(el=>el.remove());
      if(track.kind==='video'&&person.identity===host)ph.style.display='flex';
    });
    room.on(LK.RoomEvent.AudioPlaybackStatusChanged,()=>{sound.hidden=room.canPlaybackAudio});
    room.on(LK.RoomEvent.Reconnecting,()=>showToast('Reconnecting…'));
    room.on(LK.RoomEvent.Reconnected,()=>showToast('Back live'));
    room.on(LK.RoomEvent.Disconnected,()=>{if(!isHost)mediaError('Stream disconnected. Refresh to reconnect.')});
    room.connect(wsUrl,token).then(()=>{
      if(!isHost)joinViewer();
      if(isGuest){
        const panel=document.getElementById('guest-controls');
        panel.hidden=false;
        document.getElementById('live-broadcast-mic').onclick=toggleMic;
        document.getElementById('live-broadcast-cam').onclick=toggleCam;
        document.getElementById('live-broadcast-switch').onclick=switchCam;
        room.on(LK.RoomEvent.TrackMuted,(pub,who)=>{
          if(who!==room.localParticipant)return;
          if(pub.source==='microphone'){micMuted=true;renderMic();}
          if(pub.source==='camera'){videoOff=true;renderCamera();}
        });
      }
      if(publish){
        if (!micMuted) setMic(true);
        enableCamera();
      }
    }).catch(()=>mediaError('Connection failed. Refresh to retry.'));
  }
  async function enableCamera(){
    try {
      let device;
      if(isHost) {
        try { device=sessionStorage.getItem('nv-camera-'+streamId);sessionStorage.removeItem('nv-camera-'+streamId); } catch {}
      }
      let pub;
      try { pub=await room.localParticipant.setCameraEnabled(true,device ? {deviceId:{exact:device}} : undefined); }
      catch(err) { if(!device || !['NotFoundError','OverconstrainedError'].includes(err.name))throw err; pub=await room.localParticipant.setCameraEnabled(true); }
      if(!pub || !pub.track)throw new Error('Camera track not published');
      const el=pub.track.attach();el.muted=true;el.autoplay=true;el.playsInline=true;
      const target=document.getElementById('live-broadcast-video');
      if(target){target.replaceChildren(el);document.getElementById('live-broadcast-placeholder').style.display='none'}
      else{document.querySelector('[data-self-video]')?.remove();el.dataset.selfVideo='';el.className='nv-guest-video';document.querySelector('.pf-videos').prepend(el)}
      videoOff=false;
    }catch(err){videoOff=true;showToast('Camera failed: '+(err.name||'Error')+'. Tap Camera to retry.')}finally{renderCamera()}
  }


  function initWatch() {
    var page = document.querySelector('[data-testid="live-watch-page"]');
    if (!page) return;
    streamId = parseInt(page.getAttribute('data-stream-id'), 10);
    var cfg = window.livePage || {};
    isHost = !!(cfg.stream && cfg.stream.is_host);

    if (cfg.stream && cfg.stream.status === 'live' && cfg.token) {
      var publish = false;
      var role = cfg.stream.my_role || 'viewer';
      var status = cfg.stream.my_status || 'none';
      if (isHost) { publish = true; }
      else if ((role === 'guest' || role === 'cohost') && (status === 'joined' || status === 'approved')) {
        try {
          const key='nv-join-'+streamId;
          const stamp=Number(sessionStorage.getItem(key));
          sessionStorage.removeItem(key);
          publish=isGuest=stamp>0 && Math.abs(Date.now()-stamp)<30000;
        } catch {}
      }
      connectRoom(cfg.token, cfg.wsUrl, publish);
      startWatchTimer();
    }

    if(!cfg.token){const g=document.getElementById('nv-give');if(g)g.disabled=true;if(cfg.stream?.status==="live")mediaError("Live video unavailable. Check your account or reconnect.");return;}
    wireSocket();
    wireChat();
    wireGiftBar();
    wireLikeShareReport();
    wireGuestActions();

    if (isHost) refreshHostPanel();
  }

  function startWatchTimer() {
    var t0 = Date.parse(document.querySelector('[data-stream-id]').dataset.start)||Date.now();
    var el = document.getElementById('live-broadcast-timer');
    if (!el) return;
    timerHandle = setInterval(function () {
      timerSeconds = Math.floor((Date.now() - t0) / 1000);
      if (el) el.textContent = fmtDuration(timerSeconds);
    }, 1000);
  }

  function joinViewer() {
    if (joinedViewer) return;
    joinedViewer = true;
    api('/api/live/' + streamId + '/join', 'POST', {},function(r){
      if(!r.ok){joinedViewer=false;showToast('Unable to join the room. Reload to retry.')}
    });
  }

  function leaveViewer() {
    if (!joinedViewer || !streamId) return;
    joinedViewer = false;
    api('/api/live/' + streamId + '/leave', 'POST', {});
  }

  function wireChat() {
    var form = document.getElementById('live-chat-form');
    var list = document.getElementById('live-chat-list');
    if (!form || !list) return;
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var input = document.getElementById('live-chat-input');
      var msg = (input.value || '').trim();
      if (!msg) return;
      input.value = '';
      api('/api/live/' + streamId + '/chat', 'POST', { message: msg }, function (res) {
        if(!res.ok){input.value=msg;showToast(res.error||'Message not sent.')}else if(res.chat_id)appendChat({id:res.chat_id,username:'You',message:msg})
      });
    });
  }

  function appendChat(p) {
    var list = document.getElementById('live-chat-list');
    if (!list || !Number.isInteger(p.id) || list.querySelector('[data-chat-id="'+p.id+'"]')) return;
    var div = document.createElement('div');
    div.className = 'live-chat-msg';
    div.setAttribute('data-testid', 'live-chat-message');
    div.setAttribute('data-chat-id', p.id);
    var badge = p.is_moderator ? '<span class="live-chat-msg__badge">mod</span>' : '';
    div.innerHTML =
      '<span class="live-chat-msg__name">' + escapeHtml(p.username) + '</span>' +
      '<span class="live-chat-msg__text">' + escapeHtml(p.message) + '</span>' + badge;
    list.appendChild(div);
    list.scrollTop = list.scrollHeight;
    var count = document.querySelector('[data-testid="live-chat-count"]');
    if (count) count.textContent = (parseInt(count.textContent, 10) || 0) + 1;
    while (list.children.length > 200) list.removeChild(list.firstChild);
  }

  function removeChat(chatId) {
    var list = document.getElementById('live-chat-list');
    if (!list) return;
    var items = list.querySelectorAll('[data-chat-id="' + chatId + '"]');
    items.forEach(function (it) {
      it.classList.add('live-chat-msg--deleted');
      var text = it.querySelector('.live-chat-msg__text');
      if (text) text.textContent = 'message deleted';
    });
  }

  function wireGiftBar() {
    const by = id => document.getElementById('nv-'+id);
    const dialog=by('gifts');
    if (!dialog) return;
    const to=by('to'), amount=by('amount'), send=by('send'), pin=by('pin');
    const base='/api/live/'+streamId;
    let gift, balance=-1, busy=false, received, polling=false;
    const pendingKey='nv-live-'+streamId+'-'+window.currentUserId;
    let pending=null;
    try { pending=JSON.parse(sessionStorage.getItem(pendingKey)); } catch {}
    function quote(){
      let price=gift?.id==='tip'?Number(amount.value):gift?.price;
      amount.disabled=gift?.id!=='tip';
      by('amount-row').hidden=amount.disabled;
      let valid=Number.isInteger(price)&&price>0&&price<=100&&to.value;
      by('quote').textContent=valid ? to.selectedOptions[0].text+' · '+price+' coins · N$'+price*10 : 'Choose a participant and a whole number of coins.';
      send.disabled=busy||!valid||(!pending&&price>balance);
      send.textContent=pending?'Retry same payment':'Confirm '+(valid?'N$'+price*10:'');
      return price;
    }
    function select(g){
      gift=g;
      for(const b of by('options').children) b.setAttribute('aria-pressed',b.dataset.key===g.id);
      quote();
    }
    async function wallet(){
      balance=-1; quote();
      try{
        const response=await fetch('/api/wallet',{cache:'no-store'});
        if(response.ok) balance=(await response.json()).balance.coins;
      }catch{}
      by('balance').textContent=balance<0?'Verify and unlock your wallet, then refresh.':balance+' coins available · N$'+balance*10;
      quote();
    }
    async function refresh(opening=false){
      const r=await fetch(base+'/support',{cache:'no-store'});
      if(r.status===403){room?.disconnect();location.replace('/live');return;}
      if(!r.ok) throw Error();
      const data=await r.json();
      by('activity').textContent=data.count+' room gifts · '+data.likes+' likes';
      if(data.status!=='live'){if(room) room.disconnect();location.replace('/live/'+streamId);return;}
      if(received!==undefined && data.received>received){
        showGiftAnimation({gift:{icon:'🎁'}});
        by('receipt').textContent='+'+(data.received-received)+(data.received-received===1?' gift coin':' gift coins')+' credited to your wallet';
      }
      received=data.received;
      by('earned').textContent=received+(received===1?' coin':' coins');
      const invite=document.getElementById('live-accept-invite'),stageButton=document.getElementById('live-go-stage');
      if(invite) invite.hidden=data.my_status!=='invited';
      if(stageButton){
        stageButton.hidden=data.my_status!=='approved'||isGuest;
        stageButton.onclick=joinStage;
      }
      if(isGuest && data.my_status==='removed'){room?.disconnect();location.replace('/live');return}
      const viewers=document.querySelector('[data-testid="live-viewer-count"],[data-testid="live-broadcast-viewers"]');
      if(viewers) viewers.textContent=data.viewers;
      const likes=document.getElementById('live-like-count');
      if(likes) likes.textContent=data.likes;
      if(opening){
        const previous=to.value;
        to.replaceChildren();
        for(const person of data.people)to.add(new Option('@'+person.name+(person.role==='host'?' · Host':''),person.id));
        if(previous)to.value=previous;
        if(!to.length) by('result').textContent='Wait for another member to join.';
      }
    }
    async function poll(){
      if(polling||document.hidden)return;
      polling=true;
      try {
        await refresh();
        if(document.getElementById('live-chat-list')){
          const r=await fetch(base+'/chat?limit=25',{cache:'no-store'});
          if(r.ok) for(const m of (await r.json()).messages)appendChat(m);
        }
      }catch{}finally{polling=false}
    }
    poll();setInterval(poll,8000);
    if(isHost)setInterval(()=>{if(!document.hidden&&document.getElementById('live-guest-list')?.closest('details').open) refreshHostPanel()},12000);
    by('give').onclick=async()=>{
      if(busy)return;
      to.replaceChildren();dialog.showModal();by('result').textContent='';send.disabled=true;gift=null;
      by('options').replaceChildren();to.replaceChildren();amount.value='1';
      try{
        const [catalog]=await Promise.all([fetch('/api/live/gifts/catalog').then(r=>r.json()),refresh(true),wallet()]);
        for(const g of catalog.gifts){
          const b=document.createElement('button');b.type='button';b.dataset.key=g.id;
          b.textContent=g.icon+' '+g.name+' · '+g.price;b.onclick=()=>select(g);by('options').append(b);
        }
        if(pending){
          to.value=String(pending.recipient);amount.value=pending.amount;
          by('result').textContent='Previous payment unconfirmed. Check wallet history or retry the same payment.';
        }
        select(catalog.gifts.find(g=>g.id===pending?.gift_id)||catalog.gifts[0]);
      }catch{by('result').textContent='Unable to load gifts. Close and try again.'}
    };
    by('refresh').onclick=()=>{wallet();refresh(true).then(quote).catch(()=>by('result').textContent='Refresh failed.')} ;
    by('close').onclick=()=>{if(!busy)dialog.close()};
    dialog.oncancel=e=>{if(busy)e.preventDefault()};
    dialog.onclose=()=>{pin.value=''};
    amount.oninput=to.onchange=quote;
    by('pay').onsubmit=async e=>{
      e.preventDefault();
      const price=quote();if(send.disabled)return;
      const payload={amount:price,recipient:Number(to.value),gift_id:gift.id};
      if(pending&&Object.keys(payload).some(k=>pending[k]!==payload[k])){
        by('result').textContent='Retry the original payment first, with the same recipient and amount.';return;
      }
      pending=pending||{...payload,request_id:crypto.randomUUID()};
      try{sessionStorage.setItem(pendingKey,JSON.stringify(pending))}catch{}
      busy=true;send.disabled=true;by('result').textContent='Confirming…';
      const body=JSON.stringify({...pending,pin:pin.value});pin.value='';
      try{
        const r=await fetch(base+'/gifts',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrfToken()},body,signal:window.AbortSignal?.timeout?.(25000)});
        const res=await r.json();
        if(r.status>=500)throw Error();
        pending=null;try{sessionStorage.removeItem(pendingKey)}catch{}
        if(!res.ok){by('result').textContent=res.error||'Payment declined.';return}
        by('result').textContent='Payment confirmed';dialog.close();showGiftAnimation({gift:res.gift||gift});
        by('receipt').textContent=(res.replayed?'Already processed · ':'Sent '+price+' coins · ')+res.reference.slice(0,8);
        poll();
      }catch{by('result').textContent='No confirmation. Check your wallet or retry with the same reference.'}
      finally{busy=false;quote()}
    };
  }


  function showGiftAnimation(p) {
    var stage = document.querySelector('.live-stage');
    if (!stage || giftAnimating) return;
    giftAnimating = true;
    var el = document.createElement('div');
    el.className = 'live-gift-burst';
    el.textContent = (p.gift && p.gift.icon) || '🎁';
    el.style.cssText = 'position:absolute;left:50%;top:45%;transform:translate(-50%,-50%);' +
      'font-size:72px;z-index:20;animation:liveGiftFloat 2.2s ease forwards;pointer-events:none;' +
      'text-shadow:0 6px 24px rgba(0,0,0,.5)';
    var style = document.createElement('style');
    style.textContent = '@keyframes liveGiftFloat{0%{opacity:0;transform:translate(-50%,-40%) scale(.4)}' +
      '20%{opacity:1}70%{opacity:1;transform:translate(-50%,-140%) scale(1.15)}' +
      '100%{opacity:0;transform:translate(-50%,-200%) scale(1.3)}}';
    document.head.appendChild(style);
    stage.appendChild(el);
    setTimeout(function () {
      el.remove();
      style.remove();
      giftAnimating = false;
    }, 2300);
  }

  function wireLikeShareReport() {
    var likeBtn = document.getElementById('live-like-btn');
    if (likeBtn) {
      likeBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/like', 'POST', {},res=>{
          if(res.ok)showGiftAnimation({gift:{icon:'💜'}});
          else showToast('Could not add your like.');
        });
      });
    }
    var shareBtn = document.getElementById('live-share-btn');
    if (shareBtn) {
      shareBtn.addEventListener('click', function () {
        var url = window.location.origin + '/live/' + streamId;
        if (navigator.share) {
          navigator.share({ title: 'NamVibe Live', url: url }).catch(function () {});
        } else if (navigator.clipboard) {
          navigator.clipboard.writeText(url);
          showToast('Link copied to clipboard');
        }
      });
    }
    var reportBtn = document.getElementById('live-report-btn');
    var reportModal = document.getElementById('live-report-modal');
    if (reportBtn && reportModal) {
      reportBtn.addEventListener('click', function () { reportModal.hidden = false; });
      var close = document.getElementById('live-report-modal-close');
      if (close) close.addEventListener('click', function () { reportModal.hidden = true; });
      var form = document.getElementById('live-report-form');
      if (form) {
        form.addEventListener('submit', function (e) {
          e.preventDefault();
          var reason = document.getElementById('live-report-reason').value;
          var desc = document.getElementById('live-report-description').value || '';
          api('/api/live/' + streamId + '/report', 'POST',
              { reason: reason, description: desc }, function (res) {
            reportModal.hidden = true;
            showToast(res && res.ok ? 'Report submitted. Thank you.' : 'Could not submit report');
          });
        });
      }
    }
  }

  function joinStage(){
    try{sessionStorage.setItem('nv-join-'+streamId,String(Date.now()))}
    catch{return showToast('Allow session storage to join on camera.')}
    joinedViewer=false;
    location.reload();
  }
  function wireGuestActions() {
    var requestBtn = document.getElementById('live-request-guest');
    if (requestBtn) {
      requestBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/guests/request', 'POST', {}, function (res) {
          if (res && res.ok) {
            showToast('Request sent — waiting for the host');
            requestBtn.disabled = true;
            requestBtn.textContent = 'Request pending…';
          } else {
            showToast(res && res.error === 'requests_disabled'
              ? 'The host is not accepting requests' : 'Could not send request');
          }
        });
      });
    }
    var acceptBtn = document.getElementById('live-accept-invite');
    if (acceptBtn) {
      acceptBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/guests/accept-invite', 'POST', {}, function (res) {
          if (res && res.ok) {
            showToast('You joined the live 🎤');
            joinStage();
          }
        });
      });
    }
  }

  function showGuestInvite() {
    var box = document.querySelector('[data-testid="live-guest-invite"]');
    if (box) return;
    const accept=document.getElementById("live-accept-invite");if(accept)accept.hidden=false;
    showToast('The host invited you to go live 🎤');
  }

  function refreshHostPanel() {
    if (!isHost || !streamId) return;
    api('/api/live/' + streamId + '/guests', 'GET', null, function (data) {
      renderGuestList((data && data.guests) || []);
    });
    api('/api/live/' + streamId + '/moderators', 'GET', null, function (data) {
      renderModList((data && data.moderators) || []);
    });
    api('/api/live/' + streamId + '/bans', 'GET', null, function (data) {
      renderBanList((data && data.bans) || []);
    });
  }

  function renderGuestList(guests) {
    var list = document.getElementById('live-guest-list');
    if (!list) return;
    list.innerHTML = '';
    var pending = guests.filter(function (g) { return g.status === 'requested'; }).length;
    var badge = document.getElementById('live-guest-request-count');
    if (badge) badge.textContent = pending ? String(pending) : '';
    if (!guests.length) {
      list.innerHTML = '<div class="live-studio__hint">No guests yet.</div>';
      return;
    }
    guests.forEach(function (g) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-guest-row');
      var avatar = g.avatar
        ? '<img src="' + escapeHtml(g.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((g.first_name || g.username || '?')[0]) + '</span>';
      var actions = '';
      if (g.status === 'requested') {
        actions += '<button class="btn btn--action btn--small" data-action="approve" data-uid="' + g.user_id + '">Approve</button>';
      }
      actions += '<button class="btn btn--outline btn--small" data-action="invite" data-uid="' + g.user_id + '">Invite</button>';
      if (g.status === 'invited' || g.status === 'requested' || g.status === 'approved' || g.status === 'joined') {
        actions += '<button class="btn btn--outline btn--small" data-action="remove" data-uid="' + g.user_id + '">Remove</button>';
      }
      if (g.status === 'approved' || g.status === 'joined') {
        if(isHost && document.querySelector('[data-host-round]')){
          for(const kind of ['audio','video']) actions+='<button class="btn btn--outline btn--small" data-action="cut-'+kind+'" data-uid="'+g.user_id+'">'+(kind==='audio'?'Mute mic':'Pause camera')+'</button>';
        }
        actions += '<button class="btn btn--outline btn--small" data-action="mute"  data-uid="' + g.user_id + '">' +
          (g.is_muted ? 'Unmute chat' : 'Mute chat') + '</button>';
      }
      actions += '<button class="btn btn--outline btn--small" data-action="promote" data-uid="' + g.user_id + '">Mod</button>';
      actions += '<button class="btn btn--outline btn--small" data-action="ban" data-uid="' + g.user_id + '">Ban</button>';
      row.innerHTML =
        avatar +
        '<span class="live-guest-row__name">' + escapeHtml(g.first_name || g.username) + '</span>' +
        '<span class="live-guest-row__status">' + escapeHtml(g.status) + '</span>' +
        '<span class="live-guest-row__actions">' + actions + '</span>';
      list.appendChild(row);
    });
  }

  function renderModList(mods) {
    var list = document.getElementById('live-mod-list');
    if (!list) return;
    list.innerHTML = '';
    if (!mods.length) {
      list.innerHTML = '<div class="live-studio__hint">No moderators.</div>';
      return;
    }
    mods.forEach(function (m) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-mod-row');
      var avatar = m.avatar
        ? '<img src="' + escapeHtml(m.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((m.first_name || m.username || '?')[0]) + '</span>';
      row.innerHTML = avatar +
        '<span class="live-guest-row__name">' + escapeHtml(m.first_name || m.username) + '</span>' +
        '<span class="live-guest-row__actions">' +
        '<button class="btn btn--outline btn--small" data-action="unmod" data-uid="' + m.user_id + '">Remove</button>' +
        '</span>';
      list.appendChild(row);
    });
  }

  function renderBanList(bans) {
    var list = document.getElementById('live-ban-list');
    if (!list) return;
    list.innerHTML = '';
    if (!bans.length) {
      list.innerHTML = '<div class="live-studio__hint">No bans.</div>';
      return;
    }
    bans.forEach(function (b) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-ban-row');
      var avatar = b.avatar
        ? '<img src="' + escapeHtml(b.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((b.first_name || b.username || '?')[0]) + '</span>';
      row.innerHTML = avatar +
        '<span class="live-guest-row__name">' + escapeHtml(b.first_name || b.username) + '</span>' +
        '<span class="live-guest-row__status">' + escapeHtml(b.is_permanent ? 'permanent' : 'banned') + '</span>' +
        '<span class="live-guest-row__actions">' +
        '<button class="btn btn--outline btn--small" data-action="unban" data-uid="' + b.user_id + '">Unban</button>' +
        '</span>';
      list.appendChild(row);
    });
  }

  function wireHostActions() {
    var pages = document.querySelectorAll('[data-testid="live-watch-page"], [data-testid="live-broadcast-page"]');
    if (!pages.length) return;

    document.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-action]');
      if (!btn) return;
      var action = btn.getAttribute('data-action');
      var uid = parseInt(btn.getAttribute('data-uid'), 10);
      var guestList = document.getElementById('live-guest-list');
      var row = btn.closest('.live-guest-row');
      if(action==='cut-audio'||action==='cut-video'){
        btn.disabled=true;
        setTimeout(()=>btn.disabled=false,10000);
        api('/pink-friday/mute-track','POST',{target:uid,stream:Number(streamId),kind:action.slice(4)},r=>{
          btn.disabled=false; showToast(r.ok?'Track muted':'Could not mute. Check the guest is on stage and publishing.');
        });
      } else if (action === 'approve') {
        api('/api/live/' + streamId + '/guests/' + uid + '/approve', 'POST', {}, refreshHostPanel);
      } else if (action === 'invite') {
        api('/api/live/' + streamId + '/invite', 'POST', { user_id: uid }, refreshHostPanel);
      } else if (action === 'remove') {
        api('/api/live/' + streamId + '/guests/' + uid + '/remove', 'POST', {}, refreshHostPanel);
      } else if (action === 'promote') {
        api('/api/live/' + streamId + '/moderators', 'POST', { user_id: uid }, refreshHostPanel);
      } else if (action === 'unmod') {
        api('/api/live/' + streamId + '/moderators/' + uid, 'DELETE', {}, refreshHostPanel);
      } else if (action === 'mute') {
        var muted = btn.textContent === 'Mute chat';
        api('/api/live/' + streamId + '/mute', 'POST', { user_id: uid, muted: muted }, refreshHostPanel);
      } else if (action === 'ban') {
        api('/api/live/' + streamId + '/ban', 'POST', { user_id: uid, duration_seconds: 3600 }, refreshHostPanel);
      } else if (action === 'unban') {
        api('/api/live/' + streamId + '/unban', 'POST', { user_id: uid }, refreshHostPanel);
      }
    });

    var inviteForm = document.getElementById('live-invite-form');
    if (inviteForm) {
      inviteForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var username = (document.getElementById('live-invite-username').value || '').trim();
        if (!username) return;
        resolveUsername(username, function (uid) {
          if (!uid) { showToast('User not found'); return; }
          api('/api/live/' + streamId + '/invite', 'POST', { user_id: uid }, refreshHostPanel);
          document.getElementById('live-invite-username').value = '';
        });
      });
    }
    var modForm = document.getElementById('live-mod-form');
    if (modForm) {
      modForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var username = (document.getElementById('live-mod-username').value || '').trim();
        if (!username) return;
        resolveUsername(username, function (uid) {
          if (!uid) { showToast('User not found'); return; }
          api('/api/live/' + streamId + '/moderators', 'POST', { user_id: uid }, refreshHostPanel);
          document.getElementById('live-mod-username').value = '';
        });
      });
    }
  }

  function resolveUsername(username, cb) {
    api('/api/users/by-username/' + encodeURIComponent(username), 'GET', null, function (res) {
      cb(res && res.id ? res.id : null);
    });
  }

  /* ---------------------------------------------------------------- */
  /* Broadcast page (host)                                             */
  /* ---------------------------------------------------------------- */
  function initBroadcast() {
    var page = document.querySelector('[data-testid="live-broadcast-page"]');
    if (!page) return;
    streamId = parseInt(page.getAttribute('data-stream-id'), 10);
    isHost = true;
    let checking = false;
    const counter = document.getElementById('nv-audience');
    async function updateRewards() {
      if (checking || document.getElementById('live-broadcast-end').disabled || !counter || room?.state !== 'connected') return;
      checking = true;
      try {
        const response = await fetch('/api/live/'+streamId+'/progress',{
          method:'POST',headers:{'X-CSRF-Token':csrfToken()}
        });
        if(!response.ok) throw Error();
        const data=await response.json();
        if(data.unavailable) throw Error();
        counter.textContent=data.video ? data.audience+(data.audience===1?' active viewer':' active viewers')+' · 160 pts = N$400' : 'Turn on video to earn';
        document.getElementById('nv-show-points').textContent=data.points+' pts';
        for(const [name,seconds] of [['small',data.base],['large',data.crowd]]){
          const meter=document.getElementById('nv-'+name);
          meter.value=seconds;
          document.getElementById('nv-'+name+'-time').textContent=seconds===meter.max ?
            'Earned' : Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0')+' / '+meter.max/60+':00';
        }
      } catch { counter.textContent='Unable to verify audience. Retrying…'; }
      finally { checking=false; }
    }
    setTimeout(updateRewards,1800);
    setInterval(updateRewards,10000);
    micMuted = location.hash === '#muted';
    renderMic();
    var cfg = window.livePage || {};

    if (cfg.token && cfg.wsUrl) {
      connectRoom(cfg.token, cfg.wsUrl, true);
      startWatchTimer();
    }
    if(!cfg.token)mediaError("Streaming unavailable. End this live and reconnect.");
    wireSocket();
    wireHostActions();
    refreshHostPanel();

    document.getElementById('live-broadcast-mic').addEventListener('click', toggleMic);
    document.getElementById('live-broadcast-cam').addEventListener('click', toggleCam);
    document.getElementById('live-broadcast-switch').addEventListener('click', switchCam);
    document.getElementById('live-broadcast-end').addEventListener('click', endStream);
  }

  function renderMic() {
    const btn = document.getElementById('live-broadcast-mic');
    if(!btn) return;
    btn.textContent = micMuted ? 'Unmute' : 'Mute';
    btn.classList.toggle('live-control--active',micMuted);
    btn.setAttribute('aria-pressed',String(micMuted));
  }
  async function setMic(enabled) {
    const btn = document.getElementById('live-broadcast-mic');
    if(btn) btn.disabled=true;
    try {
      await room.localParticipant.setMicrophoneEnabled(enabled);
      micMuted = !enabled;
    } catch {
      micMuted = !room.localParticipant.isMicrophoneEnabled;
      showToast('Check microphone access and retry.');
    } finally {
      if(btn) {
        btn.disabled=false;
        renderMic();
        history.replaceState(null,'',location.pathname+location.search+(micMuted?'#muted':''));
      }
    }
  }
  function toggleMic() {
    if (room?.state === 'connected') setMic(micMuted);
    else showToast('Waiting for connection…');
  }

  function renderCamera(){
    const btn=document.getElementById('live-broadcast-cam');
    if(!btn)return;
    btn.classList.toggle('live-control--active',videoOff);
    btn.setAttribute('aria-pressed',String(videoOff));
    if(isGuest)btn.textContent=videoOff?'Camera on':'Camera off';
  }
  async function toggleCam(){
    if(room?.state!=='connected')return showToast('Waiting for connection…');
    const btn=document.getElementById('live-broadcast-cam');
    btn.disabled=true;
    try{
      if(videoOff)await enableCamera();
      else{
        await room.localParticipant.setCameraEnabled(false);
        videoOff=true;
        if(isGuest)document.querySelector('[data-self-video]')?.remove();
        else{
          document.getElementById('live-broadcast-video').replaceChildren();
          const ph=document.getElementById('live-broadcast-placeholder');
          ph.style.display='flex';ph.querySelector('.live-stage__ph-text').textContent='Camera off';
        }
      }
    }catch{showToast('Unable to change camera. Please retry.')}
    finally{btn.disabled=false;renderCamera()}
  }
  async function switchCam(){
    if(!room||videoOff)return showToast('Turn on the camera first.');
    const button=document.getElementById('live-broadcast-switch');
    if(button.disabled)return;
    button.disabled=true;
    const camera=document.getElementById('live-broadcast-cam');
    camera.disabled=true;
    const track=room.localParticipant.getTrackPublication('camera')?.track;
    const current=track?.mediaStreamTrack.getSettings();
    try {
      const devices=(await navigator.mediaDevices.enumerateDevices()).filter(d=>d.kind==='videoinput');
      if(devices.length===1)return showToast('Only one camera available.');
      if(['user','environment'].includes(current?.facingMode)){
        const target=current.facingMode==='user'?'environment':'user';
        await track.restartTrack({facingMode:{exact:target}});
        if(track.mediaStreamTrack.getSettings().facingMode!==target)throw Error();
      } else {
        if(devices.length<2)return showToast('No second camera found.');
        const i=devices.findIndex(d=>d.deviceId===(current?.deviceId||room.getActiveDevice('videoinput')));
        await room.switchActiveDevice('videoinput',devices[(i+1)%devices.length].deviceId);
      }
    } catch {
      try {
        if(current?.deviceId)await track.restartTrack({deviceId:{exact:current.deviceId}});
        showToast('Could not switch camera.');
      } catch { videoOff=true;mediaError('Camera unavailable. Tap Camera to retry.'); }
    } finally {button.disabled=false;camera.disabled=false;}
  }
  async function endStream() {
    const button = document.getElementById('live-broadcast-end');
    if (button.disabled || !confirm('End this live stream?')) return;
    button.disabled = true;
    try {
      const response = await fetch('/api/live/'+streamId+'/end',{
        method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrfToken()},body:'{}'
      });
      const result = await response.json();
      if (!result.ok && result.error !== 'not_live') throw Error();
      if (room) room.disconnect();
      window.location.href = '/live/analytics';
    } catch {
      button.disabled = false;
      showToast('Unable to end this stream. Try again.');
    }
  }

  /* ---------------------------------------------------------------- */
  /* Init                                                              */
  /* ---------------------------------------------------------------- */
  function init() {
    if (document.querySelector('[data-testid="live-watch-page"]')) initWatch();
    if (document.querySelector('[data-testid="live-broadcast-page"]')) {
      initBroadcast();
      wireGiftBar();
      wireChat();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
