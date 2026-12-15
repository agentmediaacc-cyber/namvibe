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
      const firstFlip = flip && !video.srcObject;
      if (flip && video.srcObject) {
        const list = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'videoinput');
        if (list.length < 2) return error('Only one camera available.');
        device = list[(list.findIndex(d => d.deviceId === device) + 1) % list.length].deviceId;
      }
      stop();
      const run = generation;
      const stream = await navigator.mediaDevices.getUserMedia({
        video: device ? {deviceId:{exact:device}} : {facingMode:flip ? 'environment' : 'user'}
      });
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
      if (firstFlip && track.getSettings().facingMode !== 'environment') {
        const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
        if (devices.filter(d => d.kind === 'videoinput').length < 2) error('Only one camera available.');
      }
    } catch {
      stop();
      device = '';
      error('Camera unavailable. Check camera access and try Preview again.');
    } finally { lock(false); }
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
