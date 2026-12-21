(() => {
  const root = document.documentElement;
  const toggle = document.querySelector('#nv-theme');
  const picker = document.querySelector('#nv-appearance');
  const device = matchMedia('(prefers-color-scheme: dark)');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const key = 'namvibe.home.theme';
  let choice = 'auto';
  try { choice = localStorage.getItem(key) || 'auto'; } catch {}
  function set(value, save = false) {
    choice = ['light','dark'].includes(value) ? value : 'auto';
    const dark = choice === 'auto' ? device.matches : choice === 'dark';
    root.dataset.nvTheme = dark ? 'dark' : 'light';
    toggle.setAttribute('aria-pressed', String(dark));
    toggle.title = dark ? 'Switch to light mode' : 'Switch to dark mode';
    picker.value = choice;
    if (save) {
      try { localStorage.setItem(key, choice); } catch {}
    }
  }
  set(choice);
  toggle.hidden = false;
  toggle.onclick = () => set(root.dataset.nvTheme === 'dark' ? 'light' : 'dark', true);
  picker.onchange = () => set(picker.value, true);
  device.addEventListener('change', () => set(choice));
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) set(event.newValue);
  });

  // Animate the incoming section, leaving scroll position and keyboard focus alone.
  const column = document.querySelector('.social-home__feed-column');
  column.addEventListener('click', event => {
    if (motion.matches || !Element.prototype.animate) return;
    const control = event.target.closest('[data-view], [data-compact], #nv-theme, .story-tile, [data-open], .post-action');
    if (!control) return;
    if (control === toggle) {
      toggle.querySelector('svg').animate([{transform:'rotate(-70deg)'},{transform:'rotate(0deg)'}], {duration:260,easing:'ease-out'});
    } else if (control.matches('[data-view], [data-compact]')) {
      const selector = document.body.classList.contains('nv-discover')
        ? '.nv-intro,.pf-banner,.nv-vibe-hub,.nv-home-namibia' : '.home-stories,.home-composer,.home-feed,#nv-posts';
      const nodes = [...column.children].filter(n => n.matches(selector) && n.offsetWidth);
      nodes.forEach((node,i) => node.animate([{opacity:.55,transform:'translateY(6px)'},{opacity:1,transform:'none'}],
        {duration:190,delay:i*26,easing:'ease-out'}));
    } else {
      control.animate([{transform:'scale(.94)'},{transform:'scale(1)'}],{duration:200,easing:'ease-out'});
    }
  });
})();
