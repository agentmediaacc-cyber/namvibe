(() => {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const icon = path => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg>';
  const up = document.createElement('button');
  up.type='button';
  up.className='nv-up';
  up.setAttribute('aria-label','Back to top');
  up.innerHTML=icon('M5 11l7-7 7 7M12 4v16');
  up.onclick=()=>{
    document.querySelector('.social-home__brand')?.focus({preventScroll:true});
    window.scrollTo({top:0,behavior:reduced.matches?'instant':'smooth'});
  };
  document.body.append(up);
  function update(){up.hidden=scrollY<innerHeight;}
  update();
  window.addEventListener('scroll',update,{passive:true});
  function init(){
    const stream=document.getElementById('discover-stream');
    if(!stream || stream.dataset.browse)return;
    stream.dataset.browse='1';
    const strip=document.querySelector('.home-stories__rail');
    const updates=document.querySelector('.vibe-rings');
    if (strip && updates) {
      strip.append(updates);
      window.dispatchEvent(new Event('resize'));
    }
    const nav=document.createElement('nav');
    nav.className='nv-browse';
    nav.setAttribute('aria-label','Jump to posts');
    stream.before(nav);
    const shortcuts=[
      ['Videos','.community-tile video','M3 5h13v14H3zM16 10l6-4v12l-6-4'],
      ['Photos','.post-card__img','M3 3h18v18H3zM3 17l6-6 4 4 3-3 5 5M15 7h1v1h-1z']
    ];
    function sync(){
      for(const [title,selector,path] of shortcuts){
        if(!stream.querySelector(selector)||nav.querySelector('[data-jump="'+title+'"]'))continue;
        const button=document.createElement('button');
        button.type='button';button.dataset.jump=title;
        button.innerHTML=icon(path)+title;
        button.onclick=()=>{
          const card=stream.querySelector(selector)?.closest('.community-tile');
          if(!card)return;
          card.tabIndex=-1;
          card.focus({preventScroll:true});
          card.scrollIntoView({behavior:reduced.matches?'instant':'smooth',block:'start'});
        };
        nav.append(button);
      }
      nav.hidden=!nav.childElementCount;
    }
    sync();
    new MutationObserver(sync).observe(stream,{childList:true});
    const videos=new Map();
    let current;
    function choose(){
      let next,ratio=0.44;
      if(!document.hidden&&!document.querySelector('dialog[open],#mobileDrawer[aria-hidden="false"]')){
        for(const [video,r] of videos)if(r>ratio){next=video;ratio=r;}
      }
      if(next===current)return;
      current?.pause();current=next;
      if(next&&next.muted&&!reduced.matches&&!navigator.connection?.saveData&&next.dataset.manualPause!=='1')next.play().catch(()=>{});
    }
    const observer=new IntersectionObserver(entries=>{
      for(const entry of entries)videos.set(entry.target,entry.intersectionRatio);
      choose();
    },{threshold:[0,.45,.6,.8,1]});
    function watch(){
      for(const video of stream.querySelectorAll('[data-feed-video]')){
        if(!videos.has(video)){videos.set(video,0);observer.observe(video);}
      }
    }
    watch();
    new MutationObserver(watch).observe(stream,{childList:true});
    new MutationObserver(choose).observe(document.body,{subtree:true,attributes:true,attributeFilter:['open','aria-hidden']});
    document.addEventListener('visibilitychange',choose);
  }
  document.addEventListener('namvibe:guest-feed-loaded',init);
  init();
})();

(() => {
  const drawer = document.querySelector('#mobileDrawer');
  const sidebar = document.querySelector('.home-rail');
  const live = sidebar?.querySelector('.pulse-live');
  const panels = sidebar?.querySelectorAll('[data-active-friends],.home-profile-setup');
  if (!drawer || !live || !panels.length) return;
  const compact = matchMedia('(max-width:860px)');
  function placePanels() {
    if (compact.matches) drawer.append(...panels);
    else live.after(...panels);
  }
  compact.addEventListener('change', placePanels);
  placePanels();
})();
