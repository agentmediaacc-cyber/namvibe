(() => {
  const storageKey = 'nv-admin-saved';
  function notice(target, message) {
    let el = target.querySelector('[data-save-note]');
    if (!el) {
      el = document.createElement('p');
      el.setAttribute('role','status');
      el.dataset.saveNote = '1';
      el.style.cssText = 'padding:12px;background:#eeeafa;color:#32235d;border-radius:10px;overflow-wrap:anywhere';
      target.prepend(el);
    }
    el.textContent = message;
    el.scrollIntoView({block:'nearest'});
  }
  try {
    const message = sessionStorage.getItem(storageKey);
    sessionStorage.removeItem(storageKey);
    if (message) notice(document.querySelector('main'), message);
  } catch {}
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (event.defaultPrevented || form.method !== 'post') return;
    const url = new URL(form.action);
    if (url.origin !== location.origin || !url.pathname.startsWith('/admin/')) return;
    event.preventDefault();
    if (form.dataset.busy) return;
    if (url.pathname.endsWith('/assign') && !confirm('Assign the selected role to this member?')) return;
    if (url.pathname.includes('/review/whatsapp/') && !confirm('Submit this verification decision?')) return;
    const body = new FormData(form);
    if (event.submitter?.name) body.append(event.submitter.name,event.submitter.value);
    form.dataset.busy = '1';
    const buttons = [...form.querySelectorAll('button:not(:disabled)')];
    buttons.forEach(b => b.disabled = true);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(url,{method:'POST',body,signal:controller.signal,headers:{Accept:'application/json'}});
      if (response.redirected && new URL(response.url).pathname.startsWith('/auth/')) {
        location.assign(response.url);
        return;
      }
      const data = response.headers.get('Content-Type')?.includes('application/json') ? await response.json() : null;
      if (response.ok && (data?.ok || (response.redirected && new URL(response.url).pathname.startsWith('/admin/')))) {
        const text = data?.work_order_id ? 'Work order #' + data.work_order_id + ' created.' : 'Changes saved.';
        const next = data?.work_order_id ? '/admin/work-orders' : location.href;
        try {sessionStorage.setItem(storageKey,text);} catch {}
        location.replace(next);
        return;
      }
      notice(form, data?.error || 'Save failed. Check your access and refresh before trying again.');
    } catch {
      notice(form, 'Save could not be confirmed. Refresh to check the result before retrying.');
    } finally {
      clearTimeout(timer);
      delete form.dataset.busy;
      buttons.forEach(b => b.disabled = false);
    }
  });
})();
