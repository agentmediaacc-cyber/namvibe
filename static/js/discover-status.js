(() => {
  const stream=document.querySelector('#discover-stream');
  if(!stream)return;
  const player=document.querySelector('#status-player'),stage=player.querySelector('.status-stage');
  const sheet=document.querySelector('#social-sheet'),body=sheet.querySelector('.sheet-body');
  const cards=()=>Array.from(stream.querySelectorAll('[data-edition]'));
  // Only full story frames belong in this viewer. Campaign launch controls
  // elsewhere in the feed may also carry a data-campaign attribute.
  const storyFrames=()=>Array.from(stream.querySelectorAll('.vibe-frame[data-edition],.vibe-frame[data-campaign]'));
  let index=0, elapsed=0, paused=false, timer, origin, lastFocus;
  const progress=player.querySelector('progress');
  const count=document.createElement('span');
  count.className='nv-story-position';
  player.querySelector('.status-top nav').prepend(count);
  const storyDuration=5000;
  const csrf=document.querySelector('meta[name="csrf-token"]').content;
  const button=(label,fn)=>{const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=fn;return b};
  let restorePhoto;
  function show(i){
    const items=storyFrames();
    const src=items[i];if(!src){player.close();return}
    index=i;elapsed=0;paused=false;
    count.textContent=(index+1)+' / '+items.length;
    progress.setAttribute('aria-label','Story '+(index+1)+' of '+items.length);
    stage.querySelector('video')?.pause();
    if(!player.open){lastFocus=document.activeElement;player.showModal()}
    restorePhoto?.();
    restorePhoto=undefined;
    // Keep a decoded feed photo when opening the same status in the viewer.
    const photo=src.querySelector(':scope > img');
    let marker;
    if(photo){
      marker=document.createComment('status photo');
      photo.replaceWith(marker);
    }
    const clone=src.cloneNode(true);clone.removeAttribute('id');
    if(photo){
      const slot=Array.from(clone.childNodes)[Array.from(src.childNodes).indexOf(marker)];
      slot.replaceWith(photo);
      restorePhoto=()=>marker.replaceWith(photo);
    }
    const image=clone.querySelector('img');
    if(image){image.loading='eager';image.fetchPriority='high'}
    stage.replaceChildren(clone);
    if(photo?.dataset.original){
      const full=new Image();
      full.alt=photo.alt;
      // Preserve the decoded preview if the original cannot be fetched.
      full.onerror=()=>{
        full.onerror=null;
        setTimeout(()=>{if(stage.contains(clone)&&clone.contains(photo)){
          full.src=photo.dataset.original;
          full.decode().then(()=>{if(stage.contains(clone)&&clone.contains(photo))photo.replaceWith(full)}).catch(()=>{});
        }},550);
      };
      full.src=photo.dataset.original;
      full.decode().then(()=>{
        if(stage.contains(clone) && clone.contains(photo))photo.replaceWith(full);
      }).catch(()=>{});
    }
    player.querySelector('progress').value=0;
    player.querySelector('[data-pause]').textContent='Pause';
    const video=stage.querySelector('video');
    if(video){video.muted=true;video.onended=()=>show(index+1);video.play().catch(()=>{if(!stage.contains(video))return;paused=true;player.querySelector('[data-pause]').textContent='Play'})}
    clearInterval(timer);timer=setInterval(()=>{
      if(paused||sheet.open||document.hidden)return;
      if(video){player.querySelector('progress').value=100*video.currentTime/(video.duration||1);return}
      if(image && !image.complete) return;
      elapsed+=200;progress.value=100*elapsed/storyDuration;
      if(elapsed>=storyDuration)show(index+1)
    },200);
  }
  player.addEventListener('close',()=>{clearInterval(timer);restorePhoto?.();restorePhoto=undefined;stage.replaceChildren();lastFocus?.focus({preventScroll:true})});
  player.querySelector('[data-close]').onclick=()=>player.close();
  player.querySelector('[data-pause]').onclick=e=>{paused=!paused;e.target.textContent=paused?'Play':'Pause';const v=stage.querySelector('video');if(v){if(paused)v.pause();else v.play().catch(()=>{})}};
  player.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>show(Math.max(0,index+Number(b.dataset.step))));
  player.addEventListener('keydown',e=>{if(e.key==='ArrowRight')show(index+1);if(e.key==='ArrowLeft')show(Math.max(0,index-1))});
  stage.addEventListener('touchstart',e=>{
    origin=null;
    if(e.touches.length!==1 || e.target.closest('button,a,input,textarea'))return;
    const point=e.touches[0];
    origin={x:point.clientX,y:point.clientY};
  },{passive:true});
  stage.addEventListener('touchcancel',()=>{origin=null});
  stage.addEventListener('touchend',e=>{
    if(!origin)return;
    const point=e.changedTouches[0];
    const dx=origin.x-point.clientX,dy=origin.y-point.clientY;
    origin=null;
    const distance=Math.abs(dx)>Math.abs(dy)?dx:dy;
    if(Math.abs(distance)<60)return;
    if(e.cancelable)e.preventDefault();
    show(Math.max(0,index+Math.sign(distance)));
  },{passive:false});
  function panel(title){sheet.querySelector('h2').textContent=title;body.replaceChildren();if(!sheet.open)sheet.showModal();stage.querySelector('video')?.pause()}
  function signIn(id){const a=document.createElement('a');a.href='/auth/login?next='+encodeURIComponent('/discover/'+id);a.textContent='Log in to participate';body.append(a)}
  async function share(path){const url=new URL(path,location.origin).href;if(navigator.share){try{await navigator.share({url});return}catch(e){if(e.name==='AbortError')return}}
    panel('Share this update');const input=document.createElement('input');input.readOnly=true;input.value=url;input.setAttribute('aria-label','Share link');body.append(input);input.select();try{await navigator.clipboard.writeText(url);body.append('Link copied.')}catch{}}
  async function social(id,action,btn){
    const endpoint='/discover/'+id+'/social';
    async function request(data){const r=await fetch(endpoint,data?{method:'POST',headers:{'X-CSRF-Token':csrf},body:new URLSearchParams(data)}:{});if(!r.ok)throw Error();return r.json()}
    let s=await request();
    if(action==='comments'){
      panel('Comments');
      for(const [name,text] of s.comments){const p=document.createElement('p');p.textContent=name+' · '+text;body.append(p)}
      if(!s.comments.length)body.append('No comments yet. ');
      if(!s.member){signIn(id);return}
      const input=document.createElement('textarea');input.maxLength=500;input.placeholder='Write a comment';input.setAttribute('aria-label','Write a comment');
      body.append(input,button('Post comment',async e=>{if(!input.value.trim())return;e.target.disabled=true;try{await request({action:'comment',body:input.value});await social(id,'comments',btn)}catch{body.append('Could not post. Try again.');e.target.disabled=false}}));return
    }
    if(!s.member){panel(action==='like'?'Like this update':'Follow NamVibe');signIn(id);return}
    s=await request({action:action==='like'?(s.liked?'unlike':'like'):(s.following?'unfollow':'follow')});
    document.querySelectorAll('[data-edition="'+id+'"] [data-act="'+action+'"]').forEach(b=>b.lastElementChild.textContent=action==='like'?(s.liked?'Liked':'Like')+' '+s.count:(s.following?'Following':'Follow'));
  }
  document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b)return;
    if(b.dataset.open){show(storyFrames().findIndex(c=>(c.dataset.edition||c.dataset.campaign)===b.dataset.open));return}
    if(b.dataset.sharePost){await share('/posts/'+b.dataset.sharePost);return}
    const id=b.closest('[data-edition]')?.dataset.edition;if(!id||!b.dataset.act)return;
    if(b.dataset.act==='share'){await share('/discover/'+id);return}
    try{await social(id,b.dataset.act,b)}catch{panel('Update unavailable');body.textContent='Refresh the feed and try again.'}
  });
  stage.addEventListener('click',e=>{
    if(e.target.closest('button,a,video,.vibe-caption'))return;
    const rect=stage.getBoundingClientRect();
    show(e.clientX-rect.left<rect.width/2?Math.max(0,index-1):index+1);
  });
  const sentinel=document.querySelector('#feed-sentinel');let loading=false,more=stream.dataset.more !== "0";
  async function append(){if(loading||!more)return;loading=true;
    sentinel.textContent='Loading posts…';
    const controller=new AbortController();
    const timeout=setTimeout(()=>controller.abort(),20000);
    try{const r=await fetch('/discover/more?offset='+stream.dataset.offset+'&before='+stream.dataset.before,{signal:controller.signal});if(!r.ok)throw Error();
      const p=await r.json(),t=document.createElement('template');t.innerHTML=p.html;
      for(const card of Array.from(t.content.children)){if(!document.getElementById(card.id))stream.append(card)}
      stream.dataset.offset=p.offset;stream.dataset.before=p.before;more=p.more;sentinel.replaceChildren();offerMore()
    }catch{sentinel.replaceChildren(button('Retry loading',append))}finally{clearTimeout(timeout);loading=false}
  }
  let polling=false;
  setInterval(async()=>{
    if(document.hidden||player.open||sheet.open||polling||more||sentinel.getBoundingClientRect().top>innerHeight+240)return;
    polling=true;
    try{
      const after=cards().reduce((n,c)=>Math.max(n,Number(c.dataset.edition)),0);
      const r=await fetch('/discover/latest?after='+after);if(!r.ok)return;
      const t=document.createElement('template');t.innerHTML=(await r.json()).html;
      for(const card of Array.from(t.content.children)){
        if(document.getElementById(card.id))continue;
        stream.append(card);
        const ring=button('',()=>{});ring.dataset.open=card.dataset.edition;
        const logo=document.createElement('b'),label=document.createElement('span');
        const photo=card.querySelector(':scope > img');
        if(photo)logo.append(photo.cloneNode());
        else if(card.querySelector('video[poster]')){
          const cover=new Image();cover.alt='';cover.src=card.querySelector('video').poster;logo.append(cover);
        }else logo.textContent='NamVibe';
        label.textContent=card.querySelector('.edition-byline span')?.textContent==='Sponsored'?'Sponsored':card.querySelector('h2').textContent;
        ring.append(logo,label);document.querySelector('.vibe-rings')?.append(ring);
      }
    }catch{}finally{polling=false}
  },30000);
  function offerMore(){
    if(!more)return;
    const load=button('Load more posts',append);
    load.className='nv-retry';
    sentinel.replaceChildren(load);
  }
  offerMore();
  new IntersectionObserver(es=>{if(es[0].isIntersecting)append()},{rootMargin:'240px'}).observe(sentinel);
})();
