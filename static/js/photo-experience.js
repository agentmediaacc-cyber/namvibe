(() => {
  'use strict';
  if (window.NamVibePhotoExperience) return;
  window.NamVibePhotoExperience = true;
  const selector = 'img[data-nv-photo-id],img[data-nv-profile-photo],img.chat-photo,.gallery-item img[data-full-src],.profile-album-media-grid img[data-full-src]';
  const postSelector = 'img[data-nv-photo-id],img.post-card__img,img.post-detail__media-img';
  let dialog, current, group = [], index = 0, generation = 0, meta = null, commentGeneration = 0;
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
  const api = async (url, options = {}) => {
    const r = await fetch(url, {credentials:'same-origin',cache:'no-store',...options,
      headers:{'Accept':'application/json',...(options.method === 'POST' ? {'Content-Type':'application/json','X-CSRF-Token':csrf()} : {})}});
    if (!r.ok) throw Error('Photo service unavailable');
    return r.json();
  };
  function decorate(root) {
    const images = [];
    if (root.nodeType === 1 && root.matches(postSelector+','+selector)) images.push(root);
    if (root.querySelectorAll) images.push(...root.querySelectorAll(postSelector+','+selector));
    for (const img of images) {
      if (img.dataset.nvPhotoReady) continue;
      img.dataset.nvPhotoReady = '1';
      img.setAttribute('role','button'); img.tabIndex = 0;
      img.setAttribute('aria-label','Open full photo');
      if (img.matches(postSelector)) {
        const tile = document.createElement('div'); tile.className = 'nv-photo-tile';
        img.before(tile); tile.append(img);
        const backdrop = () => {
          try {
            const src = new URL(img.currentSrc || img.src,location.href);
            if (src.origin === location.origin && img.naturalWidth/img.naturalHeight > 0.64) {
              tile.style.setProperty('--nv-photo-backdrop','url('+JSON.stringify(src.href)+')');
            }
          } catch (_) {}
        };
        img.addEventListener('load', backdrop, {passive:true});
        if (img.complete) backdrop();
      }
    }
  }
  const q = s => dialog.querySelector(s);
  const show = (s, visible) => { q(s).hidden = !visible; };
  const status = msg => { q('.nv-pv-status').textContent = msg || ''; };
  function init() {
    if (dialog) return;
    dialog = document.createElement('dialog'); dialog.className='nv-photo-viewer';
    dialog.setAttribute('aria-label','Full photo viewer');
    dialog.innerHTML = '<header class="nv-pv-header"><span class="nv-pv-title">Photo</span><button type="button" data-pv="zoom" aria-label="Zoom photo">＋</button><button type="button" data-pv="close" aria-label="Close photo">×</button></header><div class="nv-pv-stage"><img alt="Full photograph"><button type="button" class="nv-pv-nav nv-pv-prev" data-pv="prev" aria-label="Previous photo">‹</button><button type="button" class="nv-pv-nav nv-pv-next" data-pv="next" aria-label="Next photo">›</button></div><section class="nv-pv-comments" hidden><h3>Post comments</h3><div class="nv-pv-comment-list"></div><form class="nv-pv-form"><input maxlength="1000" aria-label="Write a comment" placeholder="Write a comment…" required><button type="submit">Send</button></form></section><footer><p class="nv-pv-status" role="status" aria-live="polite"></p><div class="nv-pv-actions"><button type="button" data-pv="like" aria-pressed="false" hidden>♡ <span>Like</span></button><button type="button" data-pv="comments" hidden>◌ <span>Comments</span></button><button type="button" data-pv="share" hidden>↗ Share with credit</button><a data-pv="reuse" hidden>↻ Reuse</a><a data-pv="download" hidden>↓ Download</a><a data-pv="signin" href="/auth/login" hidden>Sign in</a></div></footer>';
    document.body.append(dialog);
    dialog.addEventListener('close', () => { generation++; commentGeneration++; q('.nv-pv-stage img').removeAttribute('src'); current?.focus({preventScroll:true}); });
    dialog.addEventListener('click', async e => {
      const target = e.target.closest('[data-pv]');
      if (!target) { if(e.target === q('.nv-pv-stage img')) zoom(); return; }
      const action=target.dataset.pv;
      if(action==='close') dialog.close();
      else if(action==='zoom') zoom();
      else if(action==='prev' || action==='next') open(group[(index+(action==='prev'?-1:1)+group.length)%group.length],true);
      else if(action==='like' && meta?.signed_in) {
        const stamp=generation; target.disabled=true;
        try {const updated=await api(endpoint(current),{method:'POST',body:JSON.stringify({liked:!meta.liked})});if(stamp===generation){meta=updated;render();status(meta.download_url?'Download includes a discreet NamVibe signature.':'');}}
        catch(_){if(stamp===generation)status('Could not update your like. Try again.');}
        finally{target.disabled=false;}
      } else if(action==='comments' && meta?.post_id) {
        const section=q('.nv-pv-comments');section.hidden=!section.hidden;
        if(!section.hidden) await comments();
      } else if(action==='share' && meta?.share_url) {
        const url=new URL(meta.share_url, location.origin).href;
        try {
          if(navigator.share) await navigator.share({title:'NamVibe photo by @'+meta.owner,url});
          else if(navigator.clipboard) {await navigator.clipboard.writeText(url);status('Photo link copied with creator credit.');}
          else {const temp=document.createElement('textarea');temp.value=url;dialog.append(temp);temp.select();document.execCommand('copy');temp.remove();status('Photo link copied with creator credit.');}
        } catch(e){if(e.name!=='AbortError')status('Unable to share this photo.');}
      }
    });
    dialog.addEventListener('keydown',e=>{
      if (e.target.matches('input,textarea')) return;
      if (group.length>1 && ['ArrowLeft','ArrowRight'].includes(e.key)) {e.preventDefault();open(group[(index+(e.key==='ArrowLeft'?-1:1)+group.length)%group.length],true);}
    });
    q('.nv-pv-form').addEventListener('submit',async e=>{
      e.preventDefault(); if(!meta?.signed_in || !meta.allow_comments)return;
      const input=q('.nv-pv-form input'), button=q('.nv-pv-form button'), stamp=generation, post=meta.post_id, content=input.value.trim();
      if(!content)return;button.disabled=true;
      try{await api('/api/posts/'+post+'/comments',{method:'POST',body:JSON.stringify({content,idempotency_key:globalThis.crypto?.randomUUID?.()||String(Date.now())+'-'+Math.random()})});if(stamp===generation){input.value='';meta=await api(endpoint(current));if(stamp===generation){render();await comments();}}}
      catch(_){if(stamp===generation)status('Comment could not be sent. Try again.');}
      finally{button.disabled=false;}
    });
    q('.nv-pv-stage img').addEventListener('error',()=>status('Photo could not load. Please try again.'));
  }
  function endpoint(img) {
    if (/^\d+$/.test(img.dataset.nvPhotoId||'')) return '/api/photos/post/'+img.dataset.nvPhotoId;
    if (/^[0-9a-f-]{36}$/i.test(img.dataset.nvProfilePhoto||'')) return '/api/photos/profile/'+img.dataset.nvProfilePhoto;
    return null;
  }
  function zoom() {
    const stage=q('.nv-pv-stage'), on=stage.classList.toggle('zoomed');
    q('[data-pv=zoom]').textContent=on?'−':'＋'; if(!on){stage.scrollTop=0;stage.scrollLeft=0;}
  }
  function render() {
    const hasPost=!!meta?.post_id;
    show('[data-pv=like]',hasPost && meta.signed_in);show('[data-pv=comments]',hasPost);
    show('[data-pv=share]',!!meta?.share_url);show('[data-pv=reuse]',!!(meta?.share_url && meta.signed_in)); if(meta?.share_url && meta.signed_in)q('[data-pv=reuse]').href='/posts/composer?reuse_photo='+current.dataset.nvPhotoId;else q('[data-pv=reuse]').removeAttribute('href');show('[data-pv=download]',!!meta?.download_url);
    show('[data-pv=signin]',hasPost && !meta.signed_in);
    if(meta?.download_url) q('[data-pv=download]').href=meta.download_url;
    else q('[data-pv=download]').removeAttribute('href');
    q('[data-pv=like]').setAttribute('aria-pressed',String(!!meta?.liked));
    q('[data-pv=like] span').textContent=(meta?.liked?'Liked':'Like')+' · '+(meta?.like_count||0);
    q('[data-pv=comments] span').textContent='Comments · '+(meta?.comment_count||0);
    if(hasPost){
      for(const card of document.querySelectorAll('[data-post-id="'+meta.post_id+'"]')){
        const btn=card.querySelector('[data-testid="homepage-post-like"]');
        if(btn){btn.setAttribute('aria-pressed',String(!!meta.liked));btn.classList.toggle('post-action--active',!!meta.liked);}
        const stats=card.querySelector('.post-card__stats');
        if(stats){for(const span of stats.querySelectorAll('span')){if(/^\d+ likes$/.test(span.textContent.trim()))span.textContent=meta.like_count+' likes';if(/^\d+ comments$/.test(span.textContent.trim()))span.textContent=meta.comment_count+' comments';}}
      }
    }
    q('.nv-pv-title').textContent=(meta?.owner?'@'+meta.owner:'Photo')+(group.length>1?' · '+(index+1)+'/'+group.length:'');
    show('.nv-pv-form',!!(meta?.signed_in && meta.allow_comments));
  }
  async function comments() {
    const stamp=++commentGeneration, post=meta?.post_id, list=q('.nv-pv-comment-list');
    list.textContent='Loading comments…';
    try {
      const data=await api('/api/posts/'+post+'/comments?limit=20');
      if(stamp!==commentGeneration)return;
      list.replaceChildren();
      if(!data.comments?.length){list.textContent='No comments yet.';return;}
      for(const c of data.comments){const p=document.createElement('p'), name=document.createElement('strong');name.textContent=c.first_name||c.username||'Member';p.append(name,document.createTextNode(c.content||''));list.append(p);}
    }catch(_){if(stamp===commentGeneration)list.textContent='Comments could not load.';}
  }
  async function open(img, keepGroup=false) {
    init();const stamp=++generation;commentGeneration++;current=img;meta=null;
    if(!keepGroup) {
      const album=img.closest('.post-card__media,.post-detail__media,.profile-album-media-grid,.profile-media-grid');
      group=album?Array.from(album.querySelectorAll('img[data-nv-photo-ready]')):[img];
      if(!group.includes(img))group=[img];
    }
    index=group.indexOf(img);q('.nv-pv-comments').hidden=true;q('.nv-pv-form input').value='';
    q('.nv-pv-stage').classList.remove('zoomed');q('[data-pv=zoom]').textContent='＋';
    show('.nv-pv-prev',group.length>1);show('.nv-pv-next',group.length>1);
    q('.nv-pv-stage img').removeAttribute('src'); render();status('Opening photo…');
    if(!dialog.open)dialog.showModal();
    let url=img.dataset.fullSrc||img.currentSrc||img.src;
    const path=endpoint(img);
    if(path) {
      try {const data=await api(path);if(stamp!==generation)return;meta=data;url=data.preview_url||url;render();}
      catch(_){if(stamp===generation)status('This photo is unavailable.');return;}
    }
    if(stamp!==generation)return;
    q('.nv-pv-stage img').src=url;
    status(meta?.download_url?'Download includes a discreet NamVibe signature.':meta?.post_id && !meta.signed_in?'Sign in to interact with photos.':'Full photo · tap to zoom');
  }
  function intercept(e) {
    const img=e.target.closest?.('img[data-nv-photo-ready]');
    if(!img || (e.type==='keydown'&&!['Enter',' '].includes(e.key)))return;
    e.preventDefault();e.stopImmediatePropagation();open(img);
  }
  function start() {
    decorate(document);
    document.addEventListener('click',intercept,true);
    document.addEventListener('keydown',intercept,true);
    new MutationObserver(records=>{for(const record of records)for(const node of record.addedNodes)if(node.nodeType===1&&!node.closest('.nv-photo-viewer'))decorate(node);}).observe(document.body,{childList:true,subtree:true});
    const selected=new URLSearchParams(location.search).get('photo');
    if(/^\d+$/.test(selected||'')){const img=document.querySelector('img[data-nv-photo-id="'+selected+'"]');if(img)open(img);}
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',start,{once:true});else start();
})();
