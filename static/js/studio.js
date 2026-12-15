(() => {
  const $ = id => document.getElementById(id);
  const video = document.querySelector('video');
  const form = $('live-studio-form');
  const sheet = form.querySelector('dialog');
  const submit = form.querySelector('[type=submit]');
  const alert = form.querySelector('[role=alert]');
  const status = document.querySelector('.status');
  let muted = false, busy = false, device = '', generation = 0;
  function error(message) {
    alert.hidden = !message;
    alert.textContent = message;
  }
  function lock(value) {
    busy = value;
    for (const el of document.querySelectorAll('button,input,select,textarea')) el.disabled = value;
    $('live-slow-mode').disabled = value || !$('live-chat-enabled').checked;
    submit.querySelector('span').textContent = value ? 'Please wait…' : 'Go Live';
  }
  $('edit').onclick = () => sheet.showModal();
  $('done').onclick = () => sheet.close();
  $('live-chat-enabled').onchange = () => lock(false);
  $('live-category').onchange = e => $('category').textContent = e.target.selectedOptions[0].text;
  $('sound').onclick = () => {
    muted = !muted;
    $('sound').setAttribute('aria-pressed', String(muted));
    $('sound').querySelector('span').textContent = muted ? 'Muted' : 'Mic on';
  };
  function stop() {
    generation++;
    video.srcObject?.getTracks().forEach(t => t.stop());
    video.srcObject = null;
    document.body.classList.remove('ready');
    $('stop').hidden = true;
    status.textContent = 'Not live';
  }
  async function camera(flip) {
    if (busy) return;
    lock(true);
    error('');
    try {
      const current = video.srcObject?.getVideoTracks()[0]?.getSettings();
      let target = flip ? 'environment' : 'user';
      let constraint = device && !flip ? {deviceId:{exact:device}} : {facingMode:target};
      if (flip && current) {
        const list = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
        if (list.length === 1) return error('Only one camera available.');
        if (['user','environment'].includes(current.facingMode)) {
          target = current.facingMode === 'user' ? 'environment' : 'user';
          constraint = {facingMode:{exact:target}};
        } else if (list.length) {
          const index = list.findIndex(d => d.deviceId === current.deviceId);
          constraint = {deviceId:{exact:list[(index+1)%list.length].deviceId}};
        }
      }
      stop();
      const run = generation;
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({video:constraint});
      } catch (e) {
        if (!current?.deviceId || run !== generation || e.name === 'NotAllowedError') throw e;
        stream = await navigator.mediaDevices.getUserMedia({video:{deviceId:{exact:current.deviceId}}});
        error('Switch failed. Previous camera restored.');
      }
      if (run !== generation) return stream.getTracks().forEach(t => t.stop());
      const track = stream.getVideoTracks()[0];
      device = track.getSettings().deviceId || '';
      track.onended = () => { if (stream === video.srcObject) stop(); };
      video.srcObject = stream;
      await video.play();
      if (run !== generation) return;
      document.body.classList.add('ready');
      $('stop').hidden = false;
      status.textContent = 'Private preview';
      const facing = track.getSettings().facingMode;
      status.textContent = facing === 'environment' ? 'Rear · Private' :
        facing === 'user' ? 'Front · Private' : 'Private preview';
      if (flip && current && device && device === current.deviceId)
        error('Camera did not change. Check available cameras.');
    } catch {
      stop();
      device = '';
      error('Camera unavailable. Check camera access and try Preview again.');
    } finally { lock(false); }
  }
  const testing = location.hash === '#camera-check' || new URLSearchParams(location.search).has('camera-check');
  if (testing) {
    const intro = document.querySelector('.intro');
    intro.querySelector('h2').textContent = 'Camera check';
    intro.querySelector('p').textContent = 'Front → Rear → Front · No recording';
    $('preview').lastChild.textContent = ' Start check';
    document.querySelector('.tools').hidden = true;
    for (const child of form.children) child.hidden = true;
    alert.setAttribute('role','alert');
    let running = false;
    $('preview').onclick = async () => {
      if (running) return;
      running = true;
      device = '';
      const results = [];
      try {
        for (const side of ['user','environment','user']) {
          const name = side === 'user' ? 'Front' : 'Rear';
          await camera(results.length > 0);
          const track = video.srcObject?.getVideoTracks()[0];
          if (!track || !alert.hidden) throw Error(name+' could not open. '+alert.textContent);
          const settings = track.getSettings();
          if (settings.facingMode !== side) throw Error(name+' direction could not be verified.');
          let frames = 0;
          const start = video.currentTime;
          const frame = () => {
            if (track.readyState === 'live' && frames++ < 3) video.requestVideoFrameCallback(frame);
          };
          video.requestVideoFrameCallback?.(frame);
          for (let n=0;n<25;n++) {
            await new Promise(resolve=>setTimeout(resolve,200));
            if (n>=5 && video.videoWidth && video.videoHeight && track.readyState==='live' &&
                (video.requestVideoFrameCallback ? frames>=3 : video.currentTime-start>0.4)) break;
            if (n===24) throw Error(name+' video stalled.');
          }
          results.push(name+' ✓');
        }
        error(results.join(' · ')+' — Camera check passed.');
      } catch (e) { error([...results,e.message].join(' · ')); }
      finally { stop(); device=''; running=false; }
    };
    form.onsubmit = e => e.preventDefault();
    window.addEventListener('pagehide',stop);
    document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
    return;
  }
  $('preview').onclick = () => camera(false);
  $('flip').onclick = () => camera(true);
  $('stop').onclick = () => { stop(); error(''); };
  window.addEventListener('pagehide', stop);
  window.addEventListener('pageshow', e => { if(e.persisted) lock(false); });
  $('live-title').onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      e.target.blur();
    }
  };
  form.onsubmit = async e => {
    e.preventDefault();
    if (busy || sheet.open) return;
    const title = $('live-title').value.trim();
    if (!title) {
      $('live-title').focus();
      return error('Add a title before going live.');
    }
    const payload = {
      title, category:$('live-category').value, description:$('live-description').value.trim(),
      tags:$('live-tags').value.trim(), allow_requests:$('live-allow-requests').checked,
      chat_enabled:$('live-chat-enabled').checked, mature:$('live-mature').checked,
      slow_mode_seconds:$('live-chat-enabled').checked ? Number($('live-slow-mode').value) : 0
    };
    lock(true);
    error('');
    const run = generation;
    try {
      if (!video.srcObject || !muted) {
        const media = await navigator.mediaDevices.getUserMedia({
          video:video.srcObject ? false : device ? {deviceId:{exact:device}} : {facingMode:'user'},
          audio:!muted
        });
        device = media.getVideoTracks()[0]?.getSettings().deviceId || device;
        media.getTracks().forEach(t => t.stop());
      }
    } catch {
      lock(false);
      return error(muted ? 'Allow camera access to go live.' : 'Allow camera and microphone access, or mute your mic to start silently.');
    }
    if (run !== generation) return lock(false);
    try {
      const response = await fetch('/api/live/start',{
        method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('[name=csrf-token]').content},
        body:JSON.stringify(payload)
      });
      const res = await response.json();
      if ((res.ok || res.error === 'already_live') && Number.isInteger(res.stream_id)) {
        stop();
        try { sessionStorage.setItem('nv-camera-'+res.stream_id,device); } catch {}
        location.replace('/live/'+res.stream_id+'/broadcast'+(muted ? '#muted' : ''));
        return;
      }
      error(response.status === 503 ? 'Streaming is temporarily unavailable.' : 'Could not start your stream. Check your settings and retry.');
    } catch { error('Connection interrupted. Check your connection and retry.'); }
    lock(false);
  };
})();
