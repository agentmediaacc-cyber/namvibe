(() => {
  const feed = document.querySelector('[data-testid="homepage-feed"]');
  if (!feed) return;
  const cards = feed.querySelector('[data-stream-cards]');
  const status = feed.querySelector('[data-stream-status]');
  const jump = feed.querySelector('[data-stream-new]');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const ratios = new Map();
  let active;
  function selectVideo() {
    for (const video of ratios.keys()) if (!video.isConnected) { playback.unobserve(video); ratios.delete(video); }
    const visible = [...ratios].filter(([, ratio]) => ratio >= 0.45);
    visible.sort((a,b) => b[1] - a[1]);
    const next = document.hidden || document.querySelector('dialog[open], [aria-modal="true"][aria-hidden="false"]') ? null : visible[0]?.[0];
    if (next === active) return;
    active?.pause();
    active = next;
    if (active && !reduced.matches && !navigator.connection?.saveData && active.dataset.manualPause !== '1') active.play().catch(() => {});
  }
  const playback = new IntersectionObserver(entries => {
    for (const entry of entries) ratios.set(entry.target, entry.intersectionRatio);
    selectVideo();
  }, {threshold:[0,0.25,0.45,0.6,0.8,1]});
  function observeVideos(root) {
    root.querySelectorAll('[data-feed-video]').forEach(video => playback.observe(video));
  }
  observeVideos(cards);
  document.addEventListener('play', event => {
    if (!event.target.matches?.('video,audio')) return;
    for (const video of ratios.keys()) if (video !== event.target) video.pause();
  }, true);
  new MutationObserver(selectVideo).observe(document.body, {subtree:true, attributes:true, attributeFilter:['open','aria-hidden']});
  document.addEventListener('visibilitychange', selectVideo);
  feed.addEventListener('click',async e=>{
    const button=e.target.closest('[data-feed-pref]');if(!button)return;
    const card=button.closest('[data-post-id]');if(!card)return;
    const action=button.dataset.feedPref;
    button.disabled=true;
    try{
      const r=await fetch('/api/home/posts/'+card.dataset.postId+'/preference',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name="csrf-token"]')?.content||window.NAMVIBE_APP?.CSRF_TOKEN||''},body:JSON.stringify({action})});
      if(!r.ok)throw Error();
      if(action==='undo'){card.querySelector('.nv-hidden-notice')?.remove();for(const child of card.querySelectorAll(':scope > [data-pref-hidden]')){child.hidden=false;delete child.dataset.prefHidden;}card.querySelector('details')?.removeAttribute('open');}
      else{card.querySelectorAll('video').forEach(v=>v.pause());for(const child of card.children)if(!child.hidden){child.hidden=true;child.dataset.prefHidden='1';}const notice=document.createElement('div');notice.className='nv-hidden-notice';notice.textContent='Post hidden from your feed. ';const undo=document.createElement('button');undo.type='button';undo.dataset.feedPref='undo';undo.textContent='Undo';notice.append(undo);card.append(notice);}
    }catch{const status=card.querySelector('[data-pref-status]');if(status)status.textContent='Could not save. Try again.';else button.textContent='Retry undo';}finally{button.disabled=false;}
  });
  let oldest = feed.dataset.oldest, newest = feed.dataset.newest;
  let initial = feed.dataset.initial === '1';
  let more = initial || feed.dataset.more === '1';
  let busy = false;
  const refresh = document.createElement('button');
  refresh.type='button';refresh.className='nv-feed-refresh';refresh.textContent='Refresh feed';
  refresh.setAttribute('aria-label','Refresh your feed');
  feed.querySelector('.home-card__heading').append(refresh);
  refresh.addEventListener('click',async()=>{if(busy)return;refresh.disabled=true;delete refresh.dataset.failed;refresh.textContent='Refreshing…';try{await load(!initial);}finally{refresh.disabled=false;refresh.textContent=refresh.dataset.failed?'Retry refresh':'Refresh feed';}});
  let touchStart=null;
  feed.addEventListener('touchstart',e=>{touchStart=window.scrollY<=4&&e.touches.length===1?e.touches[0].clientY:null;},{passive:true});
  feed.addEventListener('touchend',e=>{if(touchStart!==null&&window.scrollY<=4&&e.changedTouches[0].clientY-touchStart>90)refresh.click();touchStart=null;},{passive:true});
  feed.addEventListener('touchcancel',()=>{touchStart=null;},{passive:true});
  window.addEventListener('offline',()=>{status.textContent='You’re offline. Existing posts are still available.';});
  window.addEventListener('online',()=>{status.textContent='Reconnected. Updating your feed…';});

  const ids = new Set([...cards.querySelectorAll('[data-post-id]')].map(card => card.dataset.postId));
  let link = feed.querySelector('.home-load-more');
  if (!link) {
    link = document.createElement('button');
    link.type = 'button';
    link.className = 'home-load-more';
    link.textContent = 'Load more posts';
    status.before(link);
  }
  function updateLink() {
    link.hidden = !more;
    link.style.display = more ? '' : 'none';
  }
  updateLink();
  async function load(newer) {
    if (busy || document.hidden || !navigator.onLine || (!newer && !more)) return;
    busy = true;
    const controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),20000);
    cards.setAttribute('aria-busy','true');
    const cursor = newer ? newest : oldest;
    const params = new URLSearchParams({feed:feed.dataset.mode, direction:newer ? 'newer' : 'older'});
    if (cursor) params.set('cursor', cursor);
    let catchUp = false;
    try {
      const requestPage=()=>fetch('/api/home/posts?' + params, {signal:controller.signal,cache:'no-store', headers:{Accept:'application/json'}});
      let response=await requestPage();
      if([502,503,504].includes(response.status)){
        await new Promise(done=>setTimeout(done,450));
        response=await requestPage();
      }
      if (!response.ok) throw new Error();
      const page = await response.json();
      if(typeof page.html!=='string')throw Error();
      delete refresh.dataset.failed;
      refresh.setAttribute('aria-label','Refresh your feed');
      refresh.textContent='Refresh feed';
      const template = document.createElement('template');
      template.innerHTML = page.html;
      const batch = template.content;
      for (const card of [...batch.children]) {
        if (ids.has(card.dataset.postId)) card.remove();
        else ids.add(card.dataset.postId);
      }
      if (initial) {cards.querySelector('.home-empty')?.remove();initial=false;if(!batch.childElementCount){const empty=document.createElement('div');empty.className='home-empty';empty.textContent='No eligible posts to show right now. ';const manage=document.createElement('a');manage.href='/home/feed-preferences';manage.textContent='Review hidden posts';empty.append(manage);cards.append(empty)}}
      const added = batch.childElementCount;
      if (added) {
        cards.querySelector('.home-empty')?.remove();
        observeVideos(batch);
        if (newer) {
          const first=cards.firstElementChild;
          const top=first?.getBoundingClientRect().top;
          jump.hidden = cards.getBoundingClientRect().top >= 0;
          cards.prepend(batch);
          if(!jump.hidden && first)window.scrollBy({top:first.getBoundingClientRect().top-top,behavior:'instant'});
        } else cards.append(batch);
      }
      if (newer || !newest) newest = page.newest || newest;
      if (!newer || !oldest) { oldest = page.oldest || oldest; more = page.more; }
      catchUp = newer && cursor && page.more;
      updateLink();
      status.textContent = newer ? (added ? 'Feed updated.' : 'You’re up to date.') : '';
    } catch {
      if (initial) cards.querySelector('.nv-feed-loading')?.remove();
      if (newer) {
        status.textContent='Couldn’t refresh. Try again.';
        refresh.setAttribute('aria-label','Refresh failed. Try again');
        refresh.dataset.failed='1';
      } else status.textContent = 'Couldn’t load more posts. Tap Load more posts to retry.';
    } finally {
      clearTimeout(timeout);
      cards.setAttribute('aria-busy','false');
      busy = false;
    }
    if (catchUp) setTimeout(() => load(true), 1000);
  }
  jump.addEventListener('click', () => { cards.scrollIntoView({block:'start'}); jump.hidden = true; });
  link.addEventListener('click', event => {event.preventDefault(); load(false);});
  new IntersectionObserver(entries => {
    if (entries[0].isIntersecting) load(false);
  }, {rootMargin:'250px'}).observe(link);
  let pollTimer;
  function schedulePoll() {
    clearTimeout(pollTimer);
    if (document.hidden || !navigator.onLine) return;
    const delay = navigator.connection?.saveData ? 90000 : 30000;
    pollTimer = setTimeout(async () => {
      await load(!initial);
      schedulePoll();
    }, delay + Math.random()*5000);
  }
  async function resumeFeed() {
    clearTimeout(pollTimer);
    if (!document.hidden && navigator.onLine) {
      await load(!initial);
      schedulePoll();
    }
  }
  // Preserve the browser's native back/forward restoration; save an anchor
  // only for same-tab navigation back to this feed.
  const anchorKey='nv-feed-anchor:'+feed.dataset.mode;
  window.addEventListener('pagehide',()=>{
    const card=[...cards.querySelectorAll('[data-post-id]')].find(c=>c.getBoundingClientRect().bottom>100);
    try{if(card)sessionStorage.setItem(anchorKey,JSON.stringify({id:card.dataset.postId,top:card.getBoundingClientRect().top,time:Date.now()}));}catch{}
  });
  async function restoreAnchor(){
    let anchor;try{anchor=JSON.parse(sessionStorage.getItem(anchorKey)||'null');sessionStorage.removeItem(anchorKey);}catch{}
    if(!anchor||Date.now()-anchor.time>1800000||performance.getEntriesByType('navigation')[0]?.type!=='back_forward')return;
    for(let i=0;i<4;i++){
      const card=[...cards.querySelectorAll('[data-post-id]')].find(c=>c.dataset.postId===anchor.id);
      if(card){window.scrollBy(0,card.getBoundingClientRect().top-anchor.top);return;}
      if(!more||busy)return;await load(false);
    }
  }
  if(initial)load(false).then(restoreAnchor);else restoreAnchor();
  schedulePoll();
  document.addEventListener('visibilitychange', resumeFeed);
  window.addEventListener('online', resumeFeed);
  window.addEventListener('offline', () => clearTimeout(pollTimer));
})();
