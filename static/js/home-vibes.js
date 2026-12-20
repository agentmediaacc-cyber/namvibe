(() => {
  const hub = document.querySelector('[data-vibe-hub]');
  if (!hub) return;
  const panel = hub.querySelector('[data-vibe-panel]');
  const tabs = [...hub.querySelectorAll('[data-vibe-tab]')];
  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  let data, active = 'daily', busy = false, status = '';
  function message(text) { panel.append(make('p', 'nv-vibe-empty', text)); }
  function render() {
    panel.replaceChildren();
    tabs.forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.vibeTab === active)));
    if (!data) return;
    if (active === 'daily') {
      const p = data.poll;
      panel.append(make('p', 'nv-vibe-question', p.question));
      const options = make('div', 'nv-vibe-options');
      p.options.forEach((label, i) => {
        const b = make('button', 'nv-vibe-option');
        b.type = 'button'; b.disabled = busy || !p.can_vote;
        b.setAttribute('aria-pressed', String(p.selected === i));
        b.append(make('span', '', label));
        if (p.total && p.selected !== null) b.append(make('span','nv-vibe-amount', Math.round(100*p.counts[i]/p.total)+'%'));
        b.addEventListener('click', () => cast(i));
        options.append(b);
      });
      panel.append(options);
      const footer = make('div','nv-vibe-footer');
      footer.append(make('span','',status || (p.total ? p.total + (p.total === 1 ? ' vote' : ' votes') : 'Be the first to vote')));
      if (!p.can_vote) {
        const a = make('a','nv-vibe-cta',data.action_label || 'Join to vote'); a.href=data.action_url || '/auth/login?next=/'; footer.append(a);
      } else if (p.selected !== null) footer.append(make('span','','Vote saved · change anytime today'));
      panel.append(footer);
    } else if (active === 'trending') {
      if (!data.trending.length) { message('No trending posts yet. Share a moment and start the conversation.'); return; }
      const list = make('div','nv-vibe-list');
      data.trending.forEach(p => {
        const a = make('a','nv-vibe-trend'); a.href='/posts/'+encodeURIComponent(p.id);
        a.append(make('strong','',p.excerpt),make('small','', '@'+p.username+' · '+p.reactions+' reactions · '+p.comments+' comments'));
        list.append(a);
      });
      panel.append(list);
    } else {
      if (!data.people.length) { message('No new suggestions right now. Explore the community to find more people.'); return; }
      const list = make('div','nv-vibe-people');
      data.people.forEach(p => {
        const a = make('a','nv-vibe-person'); a.href='/profile/@'+encodeURIComponent(p.username);
        const avatar = make('span','nv-vibe-avatar',(p.name || p.username).slice(0,1).toUpperCase());
        if (typeof p.avatar === 'string' && /^\/(?!\/)/.test(p.avatar)) {
          const img = make('img','nv-vibe-avatar'); img.src = p.avatar; img.alt = ''; img.loading='lazy';
          img.addEventListener('error', () => img.replaceWith(avatar), {once:true}); a.append(img);
        } else a.append(avatar);
        a.append(make('span','',p.name || p.username)); list.append(a);
      });
      panel.append(list);
    }
  }
  async function cast(choice) {
    if (busy || !data.poll.can_vote) return;
    busy = true; status = 'Saving…'; render();
    try {
      const res = await fetch('/api/home/vibes/vote',{method:'POST',credentials:'same-origin',
        headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name="csrf-token"]').content},
        body:JSON.stringify({day:data.poll.day,choice})});
      if (!res.ok) throw new Error('Vote could not be saved. Refresh and try again.');
      data.poll = (await res.json()).poll; status = '';
    } catch (e) { status = e.message; }
    finally { busy=false; render(); }
  }
  tabs.forEach(b => b.addEventListener('click',()=>{active=b.dataset.vibeTab; render();}));
  async function load() {
    try {
      const r = await fetch('/api/home/vibes',{credentials:'same-origin',cache:'no-store'});
      if (!r.ok) return;
      data=await r.json();
      const picks=document.querySelector('[data-region-picks]');
      if (picks && Array.isArray(data.regions) && data.regions.length) {
        for (const region of data.regions) {
          const link=make('a','',region.name);
          link.href='/namibia/'+encodeURIComponent(region.slug);
          picks.append(link);
        }
        picks.hidden=false;
      }
      hub.querySelector('[data-vibe-date]').textContent = new Intl.DateTimeFormat('en-NA',{day:'numeric',month:'short',timeZone:'UTC'}).format(new Date(data.poll.day+'T12:00:00Z'));
      const people = tabs.find(b=>b.dataset.vibeTab==='people');
      if (people && data.poll.can_vote) people.hidden=false;
      render(); hub.hidden=false;
    } catch (_) { /* Keep the existing feed usable when discovery is unavailable. */ }
  }
  if ('requestIdleCallback' in window) window.requestIdleCallback(load,{timeout:1800}); else window.setTimeout(load,400);
})();