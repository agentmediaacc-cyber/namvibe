(() => {
  const user = document.currentScript.dataset.alertUser;
  if (!user) return;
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
    const caller = call.members.find(m => m.role === 'caller');
    const title = document.createElement('strong');
    const name = caller?.first_name || caller?.username || 'NamVibe member';
    title.textContent = name;
    const avatar = document.createElement('span');
    avatar.className = 'nv-ring-avatar';
    avatar.textContent = name.slice(0,1).toUpperCase();
    const info = document.createElement('div');
    const kind = document.createElement('small');
    kind.textContent = call.call_type === 'video' ? 'Incoming video call' : 'Incoming audio call';
    info.append(title, kind);
    const link = document.createElement('a');
    link.href = '/calls/incoming/' + encodeURIComponent(id);
    link.textContent = 'Answer or decline';
    link.className = 'nv-ring-link';
    banner.append(avatar, info, link);
    document.body.append(banner);
  }
  document.addEventListener('click', event => {
    if (event.target.closest('[data-testid="call-accept"],[data-testid="call-reject"]')) {
      handledId = location.pathname.split('/').pop();
      stopSound();
    }
  },true);
  async function pollCalls() {
    if (pollingCalls || document.querySelector('[data-testid="call-active-page"]')) return;
    pollingCalls = true;
    try {
      const response = await fetch('/api/calls/active', {cache:'no-store'});
      if (!response.ok) return;
      const data = await response.json();
      const incoming = location.pathname.match(/^\/calls\/incoming\/(\d+)$/);
      if (incoming && !window.nvAnswerPending && Array.isArray(data.calls) &&
          !data.calls.some(c => String(c.id) === incoming[1])) {
        stopSound();
        location.replace('/calls/history');
        return;
      }
      updateCall(data.calls.find(c => c.status === 'ringing' && c.members.some(m =>
        m.role === 'callee' && m.join_status === 'pending' && String(m.user_id) === user)));
    } catch {} finally { pollingCalls = false; }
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
  setInterval(pollCalls,4000);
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
  window.addEventListener('pagehide', () => { ringingId = null; stopSound(); });
})();
