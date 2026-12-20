(() => {
  const button = document.querySelector('[data-compact]');
  if (!button) return;
  const key = 'namvibe.home.compact';
  function setCompact(on) {
    document.body.classList.toggle('nv-compact', on);
    button.setAttribute('aria-pressed', String(on));
  }
  try { setCompact(localStorage.getItem(key) === '1'); } catch { /* Storage is optional. */ }
  button.hidden = false;
  button.addEventListener('click', () => {
    const on = button.getAttribute('aria-pressed') !== 'true';
    setCompact(on);
    try { localStorage.setItem(key, on ? '1' : '0'); } catch { /* Keep the current view. */ }
  });
})();
