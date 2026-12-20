(() => {
  const user = document.currentScript.dataset.alertUser;
  if (!user || window.nvCallListener) return;
  window.nvCallListener=true;
  const csrf=document.currentScript.dataset.callCsrf || document.querySelector('meta[name="csrf-token"]')?.content;

  const prefix = 'namvibe.alerts.' + user + '.';
  const memory = new Map();
  function read(key) {
    try { return localStorage.getItem(prefix + key); }
    catch { return memory.get(key); }
  }
  function save(key, value) {
    memory.set(key, value);
    try { localStorage.setItem(prefix + key, value); } catch {}
  }

  let audio, banner, ringingId, lastConfirmed = 0, handledId;
  let newestNotification = null, pollingCalls = false, pollingNotices = false;
  const playing = new Set();
  const pause = document.querySelector('[data-alert-paused]');
  const previews = document.querySelectorAll('[data-alert-preview]');
  const paused = () => read('paused') === 'yes';

  function stopSound() {
    for (const oscillator of playing) oscillator.stop();
    playing.clear();
  }
  function refreshSettings() {
    if (pause) pause.checked = paused();
    previews.forEach(button => { button.disabled = paused(); });
    if (paused()) stopSound();
  }
  refreshSettings();
  pause?.addEventListener('change', () => {
    save('paused', pause.checked ? 'yes' : 'no');
    refreshSettings();
    if (!paused()) unlock();
  });
  window.addEventListener('storage', event => {
    if (event.key === prefix + 'paused' || event.key === null) refreshSettings();
  });

  function unlock() {
    if (paused()) return;
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return;
    try {
      audio ||= new Audio();
      if (audio.state !== 'running') audio.resume().catch(() => {});
    } catch {}
  }
  for (const event of ['pointerup','keydown','click']) document.addEventListener(event, unlock, true);

  function play(isRing) {
    if (paused() || audio?.state !== 'running') return false;
    const notes = isRing
      ? [[392, 0, .22], [494, .14, .24], [587.33, .31, .38], [494, .75, .30]]
      : [[783.99, 0, .16], [1046.5, .085, .26]];
    for (const [hz, delay, duration] of notes) {
      const oscillator = audio.createOscillator();
      const gain = audio.createGain();
      const start = audio.currentTime + delay;
      oscillator.type = 'sine';
      oscillator.frequency.value = hz;
      gain.gain.setValueAtTime(.0001,start);
      gain.gain.exponentialRampToValueAtTime(isRing ? .095 : .047,start + .022);
      gain.gain.exponentialRampToValueAtTime(.0001,start + duration);
      oscillator.connect(gain).connect(audio.destination);
      oscillator.onended = () => { playing.delete(oscillator); oscillator.disconnect(); gain.disconnect(); };
      playing.add(oscillator);
      oscillator.start(start);
      oscillator.stop(start + duration);
    }
    return true;
  }
  previews.forEach(button => button.addEventListener('click', async () => {
    unlock();
    if (audio) { try { await audio.resume(); stopSound(); play(button.dataset.alertPreview === 'ring'); } catch {} }
  }));

  function coordinate(action) {
    if (navigator.locks) navigator.locks.request(prefix + 'sound', action).catch(() => {});
    else action();
  }
  function ring() {
    if (!ringingId || handledId === ringingId || Date.now() - lastConfirmed > 10000) return;
    coordinate(() => {
      if (!ringingId || handledId === ringingId) return;
      const last = Number(read('lastRing') || 0);
      if (Date.now() - last >= 2400 && play(true)) save('lastRing', String(Date.now()));
    });
  }
  function updateCall(call) {
    const id = call ? String(call.id) : null;
    if (call) lastConfirmed = Date.now();
    if (id === ringingId) return;
    if (ringingId && navigator.serviceWorker?.controller) {
      navigator.serviceWorker.controller.postMessage({dismissCall: Number(ringingId)});
    }
    stopSound();
    banner?.remove();
    banner = null;
    ringingId = id;
    if (!id) return;
    unlock();
    ring();
    if (location.pathname === '/calls/incoming/' + id) return;
    banner = document.createElement('aside');
    banner.setAttribute('role','alert');
    banner.className = 'nv-incoming-banner';
    const caller = call;
    const title = document.createElement('strong');
    const name = caller?.first_name || caller?.username || 'NamVibe member';
    title.textContent = name;
    const avatar = document.createElement('span');
    avatar.className = 'nv-ring-avatar';
    avatar.textContent = name.slice(0,1).toUpperCase();
    const info = document.createElement('div');
    const kind = document.createElement('small');
    kind.textContent = call.call_type === 'video' ? 'Incoming video call' : call.call_type === 'group' ? 'Incoming group call' : 'Incoming audio call';
    banner.dataset.kind = call.call_type;
    info.append(title, kind);
    const controls = document.createElement('div');
    controls.className = 'nv-ring-controls';
    for (const action of ['accept','reject']) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.ringAction = action;
      button.textContent = action === 'accept' ? 'Accept' : 'Decline';
      button.onclick = async () => {
        if (window.nvAnswerPending || id !== ringingId) return;
        window.nvAnswerPending = true;
        handledId = id;
        stopSound();
        controls.querySelectorAll('button').forEach(b => b.disabled = true);
        kind.textContent = action === 'accept' ? 'Connecting…' : 'Declining…';
        const controller = new AbortController();
        const timeout = setTimeout(()=>controller.abort(),18000);
        try {
          const response = await fetch('/api/calls/'+encodeURIComponent(id)+'/'+action, {
            method:'POST', headers:{'X-CSRF-Token':csrf}, signal:controller.signal
          });
          const data = await response.json();
          if (!response.ok || !data.ok) throw Error();
          save('handled',id);
          updateCall(null);
          if (action === 'accept') {
            location.assign('/calls/active/'+encodeURIComponent(id));
            return;
          }
          window.nvAnswerPending = false;
        } catch {
          window.nvAnswerPending = false;
          handledId = null;
          kind.textContent = 'Connection interrupted. Checking call…';
          controls.querySelectorAll('button').forEach(b => b.disabled = false);
          pollCalls();
        } finally { clearTimeout(timeout); }
      };
      controls.append(button);
    }
    banner.append(avatar, info, controls);
    placeBanner();
  }
  function placeBanner() {
    if (!banner) return;
    const target = document.querySelector('dialog[open]') || document.body;
    if (banner.parentElement !== target) target.append(banner);
  }
  new MutationObserver(placeBanner).observe(document.body,{subtree:true,attributes:true,attributeFilter:['open']});
  window.addEventListener('storage',event=>{
    if (event.key===prefix+'handled' && event.newValue === ringingId) {
      handledId=ringingId;
      updateCall(null);
    }
  });
  let pendingPoll=false;
  async function pollCalls() {
    if (document.querySelector('[data-testid="call-active-page"]') || window.nvAnswerPending) return;
    if (pollingCalls) { pendingPoll=true; return; }
    pollingCalls=true;
    const controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),12000);
    try {
      const response=await fetch('/api/calls/active?incoming=1',{cache:'no-store',signal:controller.signal});
      if (!response.ok) {
        if (response.status===401 || response.status===403) updateCall(null);
        return;
      }
      const data=await response.json();
      if (window.nvAnswerPending || !Array.isArray(data.calls)) return;
      const incoming=location.pathname.match(/^\/calls\/incoming\/(\d+)$/);
      if (incoming) {
        const current=data.calls.find(c=>String(c.id)===incoming[1]);
        if (!current || current.join_status==='joined') {
          updateCall(null);
          location.replace(current ? '/calls/active/'+incoming[1] : '/calls/history');
          return;
        }
      }
      const nextCall=data.calls.find(c=>c.join_status==='pending' &&
          (!incoming || String(c.id)===incoming[1]) && String(c.id)!==handledId);
      updateCall(nextCall);
    } catch {
      if (Date.now()-lastConfirmed>15000) updateCall(null);
    } finally {
      clearTimeout(timeout);
      pollingCalls=false;
      if (pendingPoll) {pendingPoll=false;setTimeout(pollCalls,100);}
    }
  }
  let queued = false, revision = 0, pushTimer, toastTimer;
  function toast() {
    if (document.hidden || !document.getElementById('notifBtn') || document.querySelector('dialog[open]')) return;
    let button = document.getElementById('nvAlertToast');
    if (!button) {
      button = document.createElement('button');
      button.id='nvAlertToast';
      button.type='button';
      button.setAttribute('aria-live','polite');
      button.onclick=()=>{button.hidden=true; document.getElementById('notifBtn').click();};
      document.body.append(button);
    }
    button.textContent='New activity  ·  View notifications →';
    button.hidden=false;
    clearTimeout(toastTimer);
    toastTimer=setTimeout(()=>button.hidden=true,5000);
  }
  async function pollNotices(expected) {
    if (pollingNotices) { queued=true; return; }
    const current=revision;
    pollingNotices = true;
    try {
      const response = await fetch('/api/notifications?limit=10', {cache:'no-store',signal:AbortSignal.timeout(15000)});
      if (!response.ok) return;
      const {notifications: rows, unread} = await response.json();
      if(current!==revision)return;
      if(expected && !rows.some(n=>n.id===expected)) {
        clearTimeout(pushTimer);
        pushTimer=setTimeout(()=>pollNotices(),850);
      }
      window.dispatchEvent(new CustomEvent('namvibe:activity-count', {detail: {unread, latest: rows[0]?.id}}));
      const previous = newestNotification;
      newestNotification = Math.max(previous || 0, ...rows.map(n => Number(n.id)));
      if (previous === null) return;
      const fresh = rows.filter(n => Number(n.id) > previous && !n.is_read && n.type !== 'incoming_call');
      if (!fresh.length || paused() || ringingId) return;
      toast();
      const id = Math.max(...fresh.map(n => Number(n.id)));
      coordinate(() => {
        if (id > Number(read('lastChime') || 0) && play(false)) save('lastChime',String(id));
      });
    } catch {} finally {
      pollingNotices = false;
      if(queued){queued=false;pollNotices();}
    }
  }
  unlock();
  pollCalls();
  pollNotices();
  setInterval(pollCalls,3500);
  window.addEventListener('namvibe:call-change',pollCalls);
  window.addEventListener('online',pollCalls);
  window.addEventListener('focus',pollCalls);
  window.addEventListener('pageshow',event=>{
    if (event.persisted) { window.nvAnswerPending=false; updateCall(null); pollCalls(); }
  });
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollCalls();});
  window.addEventListener('namvibe:answering',stopSound);
  setInterval(ring,800);
  setInterval(pollNotices,12000);
  window.addEventListener('namvibe:notification',e=>{
    clearTimeout(pushTimer);
    pushTimer=setTimeout(()=>pollNotices(Number(e.detail)),150);
  });
  const sync=()=>{revision++;pollNotices();};
  window.addEventListener('namvibe:notice-sync',()=>{
    sync();
    save('activitySync',String(Date.now()));
  });
  window.addEventListener('storage',e=>{if(e.key===prefix+'activitySync')sync();});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync();});
  window.addEventListener('pageshow',e=>{if(e.persisted)sync();});
  window.addEventListener('pagehide', () => { updateCall(null); stopSound(); });
})();
