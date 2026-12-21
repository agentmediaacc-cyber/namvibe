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

(() => {
  const modes = document.querySelector('.nv-modes');
  if (!modes) return;
  const body = document.body;
  const compact = document.querySelector('[data-compact]');
  const column = modes.closest('.social-home__feed-column');
  const intro = column.querySelector('.nv-intro');
  const rail = document.querySelector('.home-rail');
  const wide = matchMedia('(min-width: 1150px)');
  function positionWelcome() {
    if (!intro || !rail) return;
    if (wide.matches && rail.offsetWidth && !body.classList.contains('nv-discover')) {
      rail.prepend(intro);
    } else {
      column.querySelector('.nv-view').after(intro);
    }
  }
  function show(discover) {
    body.classList.toggle('nv-discover', discover);
    for (const item of modes.querySelectorAll('button')) {
      item.setAttribute('aria-pressed', String((item.dataset.view === 'discover') === discover));
    }
    compact.hidden = discover;
    positionWelcome();
  }
  modes.addEventListener('click', event => {
    const target = event.target.closest('button[data-view]');
    if (target) show(target.dataset.view === 'discover');
  });
  wide.addEventListener('change', positionWelcome);
  document.querySelector('.nv-view > a').addEventListener('click', () => show(false));
  modes.hidden = false;
  body.classList.add('nv-ready');
  show(false);
})();

(() => {
  const trigger = document.getElementById('find-in-feed');
  const dialog = document.getElementById('feed-finder');
  if (!trigger || !dialog?.showModal) return;
  const query = dialog.querySelector('input');
  const filters = dialog.querySelectorAll('[data-kind]');
  const results = dialog.querySelector('.finder-results');
  const status = dialog.querySelector('[role=status]');
  const resume = document.getElementById('feed-resume');
  const posts = () => [...document.querySelectorAll('#discover-stream .homepage-post-card, [data-stream-cards] .homepage-post-card')]
    .filter(card => card.getClientRects().length);
  const text = (node, selector) => node.querySelector(selector)?.textContent.trim() || '';
  const normalize = str => str.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().trim();
  let kind = 'all';
  let bookmark;

  function jump(card, offset) {
    if (!card?.isConnected || !card.getClientRects().length) return;
    const top = offset ?? (document.querySelector('.social-home__header')?.offsetHeight || 64) + 12;
    card.tabIndex = -1;
    card.focus({preventScroll:true});
    window.scrollBy({top:card.getBoundingClientRect().top - top, behavior:'instant'});
  }
  function render() {
    const term = normalize(query.value);
    const list = document.createDocumentFragment();
    const cards = posts();
    let count = 0;
    for (const card of cards) {
      const name = text(card,'.post-card__name');
      const handle = text(card,'.post-card__username');
      const caption = text(card,'.post-card__content');
      const photo = card.querySelector('.post-card__img');
      const video = card.querySelector('video');
      if (kind === 'photo' && !photo || kind === 'video' && !video || kind === 'text' && (photo || video)) continue;
      if (!normalize([name, handle, caption].join(' ')).includes(term)) continue;
      const item = document.createElement('button');
      item.type = 'button';
      const avatar = document.createElement('span');
      avatar.textContent = Array.from(name || 'N')[0].toUpperCase();
      const details = document.createElement('div');
      const author = document.createElement('strong');
      author.textContent = name + '  ' + handle;
      const preview = document.createElement('small');
      preview.textContent = [video && 'Video', photo && 'Photo', caption.slice(0,150) || text(card,'time')].filter(Boolean).join(' · ');
      details.append(author,preview);
      item.append(avatar,details);
      item.onclick = () => { dialog.close(); jump(card); };
      list.append(item);
      count++;
    }
    results.replaceChildren(list);
    results.scrollTop = 0;
    status.textContent = !cards.length ? 'No posts loaded yet. Try again after scrolling.' :
      count ? count + ' of ' + cards.length + ' loaded posts' : 'No matches in loaded posts. Try another name or filter.';
  }
  function open() {
    dialog.showModal();
    render();
    query.focus();
    query.select();
  }
  trigger.hidden = false;
  trigger.onclick = open;
  dialog.querySelector('[data-find-close]').onclick = () => dialog.close();
  dialog.addEventListener('close', () => results.replaceChildren());
  query.oninput = render;
  query.onkeydown = event => {
    if (event.key === 'Escape' && !event.isComposing) {
      event.preventDefault();
      dialog.close();
    }
    if (event.key === 'Enter' && !event.isComposing) {
      event.preventDefault();
      results.firstElementChild?.click();
    }
  };
  for (const filter of filters) filter.onclick = () => {
    kind = filter.dataset.kind;
    for (const other of filters) other.setAttribute('aria-pressed', String(other === filter));
    render();
  };
  document.addEventListener('keydown', event => {
    if (event.key !== '/' || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey ||
        event.target.isContentEditable || event.target.closest('input,textarea,select') ||
        document.querySelector('dialog[open],#mobileDrawer[aria-hidden="false"]') || !trigger.getClientRects().length) return;
    event.preventDefault();
    open();
  });
  function clear() {
    bookmark = null;
    resume.hidden = true;
  }
  document.addEventListener('click', event => {
    if (event.target.closest('[data-view], [data-compact]')) clear();
    if (!event.target.closest('.nv-up') || document.body.classList.contains('nv-discover')) return;
    const card = posts().find(node => {
      const box = node.getBoundingClientRect();
      return box.bottom > 90 && box.top < innerHeight;
    });
    bookmark = {card, offset:card?.getBoundingClientRect().top, y:scrollY};
    resume.querySelector('[data-resume]').textContent = card ? '↓ Return to post' : '↓ Return to spot';
    resume.hidden = false;
  }, true);
  resume.querySelector('[data-resume]').onclick = () => {
    if (bookmark?.card?.isConnected) jump(bookmark.card, bookmark.offset);
    else if (bookmark) window.scrollTo({top:bookmark.y,behavior:'instant'});
    clear();
  };
  resume.querySelector('[data-dismiss]').onclick = clear;
})();

// Keep captions readable without obscuring the media or replacing post links.
(() => {
  let sequence = 0;
  const selector = '.homepage-post-card .post-card__content';
  const resize = new ResizeObserver(entries => {
    for (const {target:caption} of entries) {
      if (!caption.isConnected) { resize.unobserve(caption); continue; }
      if (!caption.clientWidth) continue;
      const link = caption.closest('.post-card__link');
      if (!link) continue;
      const control = link.nextElementSibling;
      if (control?.matches('.nv-read-more')) {
        if (!caption.classList.contains('nv-expanded')) control.hidden = caption.scrollHeight <= caption.clientHeight + 2;
      } else if (caption.scrollHeight > caption.clientHeight + 2) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'nv-read-more';
        caption.id = 'nv-caption-' + (++sequence);
        button.setAttribute('aria-controls',caption.id);
        button.setAttribute('aria-expanded','false');
        button.textContent = 'Read more';
        button.onclick = () => {
          const expanded = caption.classList.toggle('nv-expanded');
          button.setAttribute('aria-expanded',String(expanded));
          button.textContent = expanded ? 'Show less' : 'Read more';
          if (!expanded && caption.getBoundingClientRect().top < 70) {
            caption.scrollIntoView({block:'start',behavior:'instant'});
          }
        };
        link.after(button);
      }
    }
  });
  function watch(root) {
    if (root.matches?.(selector)) resize.observe(root);
    root.querySelectorAll?.(selector).forEach(caption => resize.observe(caption));
  }
  watch(document);
  new MutationObserver(records => {
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType === 1) watch(node);
    }
  }).observe(document.querySelector('.social-home__feed-column') || document.body,{childList:true,subtree:true});
})();
