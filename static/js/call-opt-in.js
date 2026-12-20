(async () => {
  const button = document.querySelector('#push-toggle');
  const test = document.querySelector('#push-test');
  const info = document.querySelector('#push-status');
  if (!button || !info) return;
  const settings=document.getElementById("call-alerts");
  const openSettings=()=>{if(location.hash==="#call-alerts"&&settings?.tagName==="DETAILS")settings.open=true;};
  openSettings(); window.addEventListener("hashchange",openSettings);
  if (/NamVibeAndroid\//.test(navigator.userAgent)) {
    info.textContent = 'Manage your Android call alerts.';
    if (/NamVibeAndroid\/1\.0\.[2-9]/.test(navigator.userAgent)) {
      const link=document.createElement('a');link.href='/app/call-alerts';link.textContent='Open app alert settings';link.className='btn btn--outline';info.after(link);
    } else info.textContent = 'Long-press the NamVibe app icon and choose Call alerts.';
    return;
  }
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (apple && !navigator.standalone && !matchMedia('(display-mode: standalone)').matches) {
    info.textContent = 'On iPhone or iPad, open Share → Add to Home Screen. Open NamVibe from that icon and enable alerts in Calls.';
    return;
  }
  if (!('serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window)) {
    info.textContent = 'This browser supports calls while NamVibe is open. Use a browser with push support for background alerts.';
    return;
  }
  const api = async (method, sub) => {
    const r = await fetch('/api/calls/push', {method, cache:'no-store',
      headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content},
      body:sub ? JSON.stringify(sub) : undefined});
    if (!r.ok || r.redirected) throw Error();
    return r.json();
  };
  let enabled = false;
  function draw(value) {
    enabled = value;
    button.hidden = false;
    if (test) {
      test.hidden = !enabled;
      button.classList.toggle('btn--primary', !enabled);
      button.classList.toggle('btn--outline', enabled);
    }
    button.textContent = value ? 'Turn off alerts' : 'Enable call alerts';
    info.textContent = value ? 'Call alerts are on for this device. Tap a notification to answer or decline.' :
      'Get a notification on this device when someone calls, even with NamVibe closed.';
  }
  try {
    const [state, reg] = await Promise.all([api('GET'),navigator.serviceWorker.register('/call-worker.js',{scope:'/'})]);
    await navigator.serviceWorker.ready;
    const key = Uint8Array.from(atob(state.key.replace(/-/g,'+').replace(/_/g,'/')), c=>c.charCodeAt(0));
    draw(state.enabled && Notification.permission === 'granted' && !!(await reg.pushManager.getSubscription()));
    test?.addEventListener('click', async () => {
      if (!enabled || test.disabled) return;
      test.disabled = true;
      try {
        const response = await fetch('/api/calls/push/test', {
          method:'POST', headers:{'X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content}
        });
        if (response.status !== 202) {
          info.textContent = response.status === 429 ? 'Wait a minute before testing again.' : 'Could not schedule a test. Reload and enable alerts on this phone.';
          test.disabled = false;
          return;
        }
        info.textContent = 'Close NamVibe and lock this phone now. A test notification will be sent in 15 seconds.';
        setTimeout(() => {
          test.disabled = false;
          if (enabled) info.textContent = 'Did you hear the test alert? If it was silent, check the sound settings below.';
        }, 20000);
      } catch {
        test.disabled = false;
        info.textContent = 'Check your connection and try again.';
      }
    });
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        if (enabled) {
          await api('DELETE');
          draw(false);
          await (await reg.pushManager.getSubscription())?.unsubscribe();
        } else {
          if (await Notification.requestPermission() !== 'granted') {
            info.textContent = 'Allow notifications in your device or browser settings, then try again.';
            return;
          }
          const sub = await reg.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:key});
          draw((await api('POST',sub)).enabled);
        }
      } catch {
        info.textContent = 'Could not update alerts. Check your connection and notification permissions, then try again.';
      } finally { button.disabled = false; }
    });
  } catch { info.textContent = 'Call alert setup is unavailable. Reload to retry.'; }
})();
