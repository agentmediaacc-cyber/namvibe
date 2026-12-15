(() => {
  const root = document.querySelector('[data-explore]');
  if (!root) return;
  const el = id => root.querySelector('#explore-' + id);
  const input = el('q'), results = el('results'), status = el('status');
  const more = el('more'), sort = el('sort'), trends = el('trends');
  const tabs = [...root.querySelectorAll('[data-type]')];
  const key = 'nv-explore-v2:' + document.body.dataset.callUser;
  const params = new URLSearchParams(location.search);
  let type = 'posts', term = '', request, offset, recent = [], seen;
  function button(label, fn) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = label;
    b.onclick = fn;
    return b;
  }
  function historyList() {
    el('history').replaceChildren();
    el('history').parentElement.hidden = !recent.length;
    for (const item of recent) {
      const chip = document.createElement('span');
      const remove = button('×', () => {
        recent = recent.filter(v => v !== item);
        historyList();
      });
      remove.setAttribute('aria-label', 'Remove ' + item.q);
      chip.append(button(item.q, () => start(item.type, item.q)), remove);
      el('history').append(chip);
    }
    try { sessionStorage.setItem(key, JSON.stringify(recent)); } catch {}
  }
  try {
    recent = JSON.parse(sessionStorage.getItem(key) || '[]')
      .filter(v => typeof v?.q === 'string' && tabs.some(b => b.dataset.type === v.type)).slice(0,8);
  } catch {}
  el('clear').onclick = () => { recent = []; historyList(); };
  historyList();

  async function get(url, signal) {
    const r = await fetch(url, {signal, cache:'no-store', headers:{Accept:'application/json'}});
    if (!r.ok || r.redirected) throw Error(String(r.redirected ? 401 : r.status));
    return r.json();
  }
  const rail = el('people'), slides = el('slides'), prev = el('prev'), next = el('next');
  let preview;
  function updateArrows() {
    const max = slides.scrollWidth - slides.clientWidth;
    prev.hidden = next.hidden = max <= 2;
    prev.disabled = slides.scrollLeft <= 2;
    next.disabled = slides.scrollLeft >= max - 2;
  }
  function move(direction) {
    const width = (slides.firstElementChild?.offsetWidth || 150) + 12;
    const step = Math.max(1, Math.floor(slides.clientWidth / width));
    slides.scrollBy({left:direction * step * width,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
  }
  prev.onclick = () => move(-1);
  next.onclick = () => move(1);
  el('all').onclick = () => start('people','');
  slides.onscroll = updateArrows;
  slides.onkeydown = e => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      move(e.key === 'ArrowRight' ? 1 : -1);
    }
  };
  new ResizeObserver(updateArrows).observe(slides);
  function person(p) {
    const a = document.createElement('a');
    a.href = '/profile/@' + encodeURIComponent(p.username);
    a.className = 'explore-card member-slide';
    const portrait = document.createElement('div');
    portrait.className = 'member-portrait';
    portrait.setAttribute('aria-hidden','true');
    portrait.textContent = Array.from((p.name || '').trim() || p.username || '?')[0].toUpperCase();
    if (p.avatar) {
      const img = new Image();
      img.alt = '';
      img.loading = 'lazy';
      img.decoding = 'async';
      img.onload = () => img.classList.add('ready');
      img.onerror = () => img.remove();
      img.src = p.avatar;
      portrait.append(img);
    }
    const title = document.createElement('strong'), name = document.createElement('b');
    name.textContent = p.name || p.username;
    title.append(name);
    if (p.verified === true) {
      const badge = document.createElement('i');
      badge.className = 'member-verified';
      badge.title = 'Identity verified by NamVibe';
      badge.setAttribute('role','img');
      badge.setAttribute('aria-label','Verified identity');
      badge.textContent = '✓';
      title.append(badge);
    }
    const handle = document.createElement('span'), label = document.createElement('small');
    handle.textContent = '@' + p.username;
    label.textContent = ['Support','Business'].includes(p.member_type) ? p.member_type : 'Public';
    label.className = 'member-' + label.textContent.toLowerCase();
    a.append(portrait,title,handle,label);
    return a;
  }
  function showPeople() {
    preview?.abort();
    slides.replaceChildren();
    slides.scrollLeft = 0;
    const active = type === 'people';
    rail.hidden = !active;
    el('all').hidden = active;
    (active ? el('page') : el('normal')).append(status, results, more);
    results.hidden = active;
    updateArrows();
    if (type !== 'posts' || term) return;
    const controller = preview = new AbortController();
    get('/api/explore/results?type=people',controller.signal).then(data => {
      if (controller.signal.aborted || !data.items.length) return;
      slides.replaceChildren(...data.items.slice(0,8).map(person));
      rail.hidden = false;
      updateArrows();
    }).catch(() => {});
  }

  function card(p) {
    if (p.tag) return button('#' + p.tag + ' · ' + p.posts, () => start('hashtags', '#' + p.tag, true));
    const a = document.createElement('a'), title = document.createElement('strong');
    const desc = document.createElement('span'), meta = document.createElement('small');
    a.className = 'explore-card';
    if (type === 'communities') {
      a.href = '/communities?id=' + p.id;
      title.textContent = p.name;
      desc.textContent = p.description || '';
      meta.textContent = [p.category, (p.members || 0) + ' members'].filter(Boolean).join(' · ');
    } else {
      const reel = type === 'reels';
      a.href = (reel ? '/reels/' : '/posts/') + p.id;
      title.textContent = '@' + p.username;
      desc.textContent = p.content || p.caption || (reel ? 'Watch reel' : 'View post');
      meta.textContent = reel ? 'Play reel' : [...new Set(p.media.map(t => t === 'image' ? 'Photo' : t)), p.score + ' likes and comments'].join(' · ');
    }
    a.append(title, desc, meta);
    return a;
  }
  async function load() {
    request?.abort();
    const controller = request = new AbortController();
    const timer = setTimeout(() => controller.abort(), 20000);
    more.hidden = true;
    status.textContent = 'Loading…';
    results.setAttribute('aria-busy','true');
    try {
      const data = await get('/api/explore/results?' + new URLSearchParams({type,q:term,sort:sort.value,offset}),controller.signal);
      if (controller !== request) return;
      const firstNew = slides.childElementCount;
      for (const row of data.items) {
        const id = row.tag || row.id;
        if (!seen.has(id)) { if (type === 'people') slides.append(person(row)); else results.append(card(row)); seen.add(id); }
      }
      if (type === 'people') {
        updateArrows();
        if (offset && slides.children[firstNew]) slides.scrollLeft = slides.children[firstNew].offsetLeft;
      }
      offset += data.items.length;
      more.hidden = !data.more;
      more.textContent = 'Load more';
      status.textContent = seen.size ? seen.size + (seen.size === 1 ? ' result' : ' results') :
        term ? 'No matches for “' + term + '”. Try another search or category.' :
        'No ' + (sort.value === 'photo' ? 'photos' : sort.value === 'video' ? 'videos' : type) + ' to show yet.';
    } catch (err) {
      if (controller !== request) return;
      if (['401','403'].includes(err.message)) {
        const a = document.createElement('a');
        a.href = err.message === '401' ? '/auth/login?next=/explore' : '/profile';
        a.textContent = err.message === '401' ? 'Sign in to continue' : 'Check your profile to finish setup';
        status.replaceChildren(a);
      } else {
        status.textContent = 'Couldn’t load results. Please try again.';
        more.hidden = false;
        more.textContent = 'Retry';
      }
    } finally {
      clearTimeout(timer);
      if (controller === request) results.setAttribute('aria-busy','false');
    }
  }
  function start(category, value, remember=false, filter='latest') {
    type = category;
    term = value.trim().slice(0,80);
    if (/^[#@]+$/.test(term)) term = '';
    input.value = term;
    tabs.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.type === type)));
    sort.parentElement.hidden = !(type === 'posts' || (type === 'hashtags' && term));
    sort.value = sort.parentElement.hidden ? 'latest' : filter;
    if (remember && term) {
      recent = [{type,q:term}, ...recent.filter(v => v.q.toLowerCase() !== term.toLowerCase())].slice(0,8);
      historyList();
    }
    const url = new URL(location.href);
    url.searchParams.set('type',type);
    if (term) url.searchParams.set('q',term); else url.searchParams.delete('q');
    url.searchParams.set('sort',sort.value);
    window.history.replaceState(null,'',url);
    offset = 0;
    seen = new Set();
    results.replaceChildren();
    showPeople();
    load();
  }
  el('search').onsubmit = e => { e.preventDefault(); start(type,input.value,true); };
  input.oninput = () => { if (!input.value && term) start(type,''); };
  tabs.forEach(b => b.onclick = () => start(b.dataset.type,input.value));
  sort.onchange = () => start(type,input.value,false,sort.value);
  more.onclick = () => input.value.trim() === term ? load() : start(type,input.value,true);
  root.querySelectorAll('[data-topic]').forEach(b => b.onclick = () => start('posts',b.dataset.topic,true));
  async function trending() {
    try {
      const {topics} = await get('/api/home/trending',AbortSignal.timeout(20000));
      trends.replaceChildren(...topics.map(t => button('#' + t.tag + ' · ' + t.posts, () => start('hashtags','#'+t.tag,true))));
      if (!topics.length) trends.append('No shared trends this week. ',button('Browse hashtags',() => start('hashtags','')));
    } catch { trends.replaceChildren(button('Retry trending topics',trending)); }
  }
  start(tabs.find(b => b.dataset.type === params.get('type'))?.dataset.type || 'posts',
    params.get('q') || '',false,[...sort.options].find(o => o.value === params.get('sort'))?.value || 'latest');
  trending();
})();
