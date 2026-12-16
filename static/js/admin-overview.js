(() => {
  const $ = id => document.getElementById(id);
  const rail = $('rail'), menu = $('menu'), mobile = matchMedia('(max-width:920px)');
  function toggle(open) {
    document.body.classList.toggle('open', open);
    menu.setAttribute('aria-expanded', String(open));
    $('main').inert = menu.parentElement.inert = open;
    $('shade').hidden = !open;
    if (open) {
      rail.scrollTop = 0;
      $('close').focus();
    } else if (mobile.matches) menu.focus();
  }
  menu.onclick = () => toggle(true);
  $('shade').onclick = $('close').onclick = () => toggle(false);
  document.addEventListener('keydown', e => {
    if (!document.body.classList.contains('open')) return;
    if (e.key === 'Escape') toggle(false);
    if (e.key === 'Tab') {
      const first = $('close'), last = rail.querySelector('.exit');
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  });
  mobile.addEventListener('change', () => toggle(false));
  const button = $('refresh'), status = $('status');
  async function refresh() {
    if (button.disabled || document.hidden) return;
    button.disabled = true;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      const res = await fetch('/admin', {cache:'no-store', signal:controller.signal});
      if (res.redirected || [401,403].includes(res.status)) return location.replace('/admin');
      if (!res.ok) throw Error();
      const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
      const next = doc.getElementById('snapshot');
      if (!next) throw Error();
      if (doc.body.dataset.staff !== document.body.dataset.staff ||
          doc.querySelector('#rail').innerHTML !== rail.innerHTML) return location.reload();
      const current = $('snapshot');
      const focused = current.contains(document.activeElement) && document.activeElement.href;
      current.replaceWith(next);
      if (focused) Array.from(next.querySelectorAll('a')).find(a => a.href === focused)?.focus({preventScroll:true});
      status.textContent = 'Updated ' + next.dataset.time + ' · Windhoek';
    } catch {
      status.textContent = 'Refresh failed. Showing data from ' + $('snapshot').dataset.time;
    } finally {
      clearTimeout(timer);
      button.disabled = false;
    }
  }
  button.onclick = refresh;
  setInterval(refresh, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  window.addEventListener('pageshow', e => { if (e.persisted) { toggle(false); refresh(); } });
})();
