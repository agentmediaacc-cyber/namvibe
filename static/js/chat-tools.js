(() => {
  const shell = document.querySelector('.thread-shell');
  if (!shell) return;
  const input = shell.querySelector('textarea');
  const error = shell.querySelector('[role="alert"]');
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const picker = document.getElementById('emoji-panel');
  const search = picker.querySelector('input');
  const category = picker.querySelector('select');
  const grid = document.getElementById('emoji-grid');
  const more = document.getElementById('more-emoji');
  let catalog, limit, position;
  function renderEmoji() {
    const query = search.value.trim().toLowerCase();
    const matches = catalog.filter(([glyph,name,group]) => (!category.value || category.value === group) &&
      (!query || name.toLowerCase().includes(query) || glyph.includes(query)));
    const fragment = document.createDocumentFragment();
    for (const [glyph,name] of matches.slice(0,limit)) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = glyph;
      button.title = name;
      button.setAttribute('aria-label',name);
      fragment.append(button);
    }
    grid.replaceChildren(fragment);
    if (!matches.length) grid.textContent = 'No matching emoji';
    more.hidden = matches.length <= limit;
  }
  document.getElementById('chat-emoji').onclick = async () => {
    position = [input.selectionStart,input.selectionEnd];
    try {
      if (!catalog) {
        const res = await fetch('/static/vendor/chat/emoji.json');
        if (!res.ok) throw Error();
        catalog = await res.json();
        category.add(new Option('All categories',''));
        for (const group of new Set(catalog.map(row=>row[2]))) category.add(new Option(group,group));
      }
      limit = 84;
      renderEmoji();
      picker.showModal();
      search.focus();
    } catch { error.textContent = 'Could not open emoji. Please try again.'; }
  };
  for (const field of [search,category]) field.oninput = () => {limit=84;renderEmoji();};
  more.onclick = () => {limit+=84;renderEmoji();};
  grid.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    if (input.value.length - (position[1]-position[0]) + button.textContent.length > input.maxLength) return;
    input.setRangeText(button.textContent,...position,'end');
    input.dispatchEvent(new Event('input',{bubbles:true}));
    picker.close();
    input.focus();
  };
  shell.querySelectorAll('[data-close]').forEach(b => b.onclick=()=>b.closest('dialog').close());

  const mic = document.getElementById('chat-record');
  let take = null;
  function finish(cancel=false) {
    if (!take) return;
    const current = take;
    current.held = false;
    current.cancel ||= cancel;
    current.release?.();
    clearTimeout(current.timer);
    if (current.recorder?.state === 'recording') current.recorder.stop();
    mic.classList.remove('recording');
  }
  async function begin() {
    if (take) return;
    const current = {held:true, cancel:false};
    current.released = new Promise(resolve => { current.release = resolve; });
    take = current;
    error.textContent = 'Opening microphone…';
    try {
      const stream = await navigator.mediaDevices.getUserMedia({audio:true});
      current.stream = stream;
      if (!current.held) { stream.getTracks().forEach(t=>t.stop()); take=null; error.textContent='Hold again to record.'; return; }
      const mime = ['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus'].find(t=>MediaRecorder.isTypeSupported(t));
      const recorder = new MediaRecorder(stream,mime ? {mimeType:mime} : undefined);
      const chunks=[];
      current.recorder=recorder;
      recorder.ondataavailable=e=>{if(e.data.size) chunks.push(e.data);};
      recorder.onstop=async ()=>{
        stream.getTracks().forEach(t=>t.stop());
        await current.released;
        if(current.cancel || !chunks.length || Date.now()-current.start<260) { take=null;error.textContent=current.cancel?'Recording cancelled.':'Hold a little longer to record.';return; }
        const data=new FormData();
        data.append('audio',new Blob(chunks,{type:recorder.mimeType}),'voice');
        data.append('recipient',shell.dataset.recipient);
        data.append('idempotency_key',crypto.randomUUID());
        error.textContent='Sending voice message…';
        try {
          let response;
          for(let attempt=0;attempt<2;attempt++){
            try { response=await fetch('/messages/api/voice',{method:'POST',headers:{'X-CSRF-Token':csrf},body:data});break; }
            catch(e){if(attempt)throw e;}
          }
          const result=await response.json();
          if(!result.ok)throw Error(result.error || 'Could not send recording.');
          shell.dispatchEvent(new CustomEvent('voice-sent',{detail:result.message}));
          error.textContent='';
        }catch(e){error.textContent=e.message || 'Could not send voice message.';}
        finally{take=null;}
      };
      recorder.start(); current.start=Date.now();
      mic.classList.add('recording');
      error.textContent='Recording · Release to send · Slide away to cancel';
      current.timer=setTimeout(()=>{
        if(recorder.state === 'recording') recorder.stop();
        error.textContent='Two-minute limit reached · Release to send';
      },120000);
    }catch(e){current.stream?.getTracks().forEach(t=>t.stop());take=null;error.textContent='Microphone unavailable. Check your microphone permission.';}
  }
  mic.onpointerdown=e=>{if(e.button!==0 || take)return;e.preventDefault();mic.setPointerCapture(e.pointerId);begin();};
  mic.onpointerup=e=>{const r=mic.getBoundingClientRect();finish(e.clientX<r.left-20 || e.clientX>r.right+20 || e.clientY<r.top-20 || e.clientY>r.bottom+20);};
  mic.onpointercancel=()=>finish(true);
  mic.oncontextmenu=e=>e.preventDefault();
  mic.onkeydown=e=>{if([' ','Enter'].includes(e.key)){e.preventDefault();if(!e.repeat)begin();}if(e.key==='Escape')finish(true);};
  mic.onkeyup=e=>{if([' ','Enter'].includes(e.key)){e.preventDefault();finish();}};
  window.addEventListener('pagehide',()=>finish(true));
  document.addEventListener('visibilitychange',()=>{if(document.hidden)finish(true);});

  const list=shell.querySelector('.thread-messages');
  const menu=document.getElementById('message-actions'),confirm=document.getElementById('delete-panel'),edit=menu.querySelector('#edit-message-text'),save=menu.querySelector('[data-save-edit]'),status=menu.querySelector('[role=status]');
  let selected,timer,origin;
  function select(target){const item=target.closest('.message-bubble[data-message-id]');if(!item?.dataset.messageId||menu.open||confirm.open||target.closest('audio,a,button'))return;selected=item;const own=item.classList.contains('message-bubble--outgoing');menu.querySelector('[data-edit]').hidden=!own||item.dataset.messageType!=='text';menu.querySelector('[data-unsend]').hidden=!own;menu.querySelector('[data-forward]').hidden=item.dataset.messageType!=='text';edit.hidden=save.hidden=true;status.textContent='';refreshStar();menu.showModal();}
  list.addEventListener('contextmenu',e=>{clearTimeout(timer);if(e.target.closest('.message-bubble')&&!e.target.closest('audio,a')){e.preventDefault();select(e.target);}});
  list.addEventListener('pointerdown',e=>{clearTimeout(timer);if(e.button!==0)return;origin=[e.clientX,e.clientY];timer=setTimeout(()=>select(e.target),550);});
  list.addEventListener('pointermove',e=>{if(origin&&Math.hypot(e.clientX-origin[0],e.clientY-origin[1])>10)clearTimeout(timer);});
  for(const name of ['pointerup','pointercancel','scroll'])list.addEventListener(name,()=>clearTimeout(timer));
  list.addEventListener('keydown',e=>{if(e.shiftKey&&e.key==='F10'){e.preventDefault();select(e.target);}});
  async function action(name,data={}){const r=await fetch('/messages/api/message/'+encodeURIComponent(selected.dataset.messageId)+'/'+name,{method:'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/json'},body:JSON.stringify(data)});if(!r.ok||!(await r.json()).ok)throw Error('Action unavailable. The message may be too old.');}
  const replyBox=document.querySelector('#chat-reply'),replyField=shell.querySelector('[name=reply_to_id]'),replyPreview=document.querySelector('#chat-reply-preview');
  function reply(item){if(!item?.dataset.messageId)return;replyField.value=item.dataset.messageId;replyPreview.textContent='Replying to: '+item.querySelector('.message-bubble__body p').textContent.slice(0,160);replyBox.hidden=false;shell.querySelector('textarea[name=content]').focus();}
  document.querySelector('#chat-reply-cancel').onclick=()=>{replyField.value='';replyBox.hidden=true;};
  menu.querySelector('[data-reply]').onclick=()=>{menu.close();reply(selected);};
  let swipe;
  list.addEventListener('pointerdown',e=>{swipe=e.pointerType==='touch'&&!e.target.closest('audio,a,button')?{x:e.clientX,y:e.clientY,item:e.target.closest('.message-bubble')}:null;});
  list.addEventListener('pointerup',e=>{if(swipe&&e.clientX-swipe.x>65&&Math.abs(e.clientY-swipe.y)<35)reply(swipe.item);swipe=null;});
  list.addEventListener('pointercancel',()=>swipe=null);
  list.addEventListener('click',e=>{const b=e.target.closest('[data-quote-id]');if(!b)return;const target=[...list.querySelectorAll('[data-message-id]')].find(n=>n.dataset.messageId===b.dataset.quoteId);if(target){target.scrollIntoView({block:'center'});target.focus();}else error.textContent='Original message is not loaded. Load older messages to find it.';});
  menu.querySelector('[data-dismiss]').onclick=()=>menu.close();
  menu.querySelector('[data-copy]').onclick=async()=>{try{await navigator.clipboard.writeText(selected.querySelector('.message-bubble__body p').textContent);menu.close();}catch{status.textContent='Copy unavailable.';}};
  menu.querySelector('[data-edit]').onclick=()=>{edit.value=selected.querySelector('.message-bubble__body p').textContent;edit.hidden=save.hidden=false;edit.focus();};
  save.onclick=async()=>{if(!edit.value.trim())return;save.disabled=true;try{await action('edit',{content:edit.value.trim()});location.reload();}catch(e){status.textContent=e.message;}finally{save.disabled=false;}};
  for(const b of menu.querySelectorAll('[data-react]'))b.onclick=async()=>{b.disabled=true;try{await action('react',{emoji:b.dataset.react});location.reload();}catch(e){status.textContent=e.message;}finally{b.disabled=false;}};
  menu.querySelector('[data-unsend]').onclick=()=>{menu.close();confirm.showModal();};
  document.getElementById('confirm-delete').onclick=async()=>{try{await action('delete-everyone');selected.remove();}catch(e){error.textContent=e.message;}confirm.close();};
  const file=shell.querySelector('#chat-file'),attach=shell.querySelector('#chat-attach');
  attach.onclick=()=>file.click();
  file.onchange=async()=>{const f=file.files[0];file.value='';if(!f)return;if(f.size>8*1024*1024){error.textContent='Choose a file under 8 MB.';return;}attach.disabled=true;error.textContent='Sending attachment…';try{const data=new FormData();data.append('file',f);data.append('recipient',shell.dataset.recipient);data.append('idempotency_key',crypto.randomUUID());const r=await fetch('/messages/api/media',{method:'POST',headers:{'X-CSRF-Token':csrf},body:data});const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Upload failed');shell.dispatchEvent(new CustomEvent('voice-sent',{detail:result.message}));error.textContent='';}catch(e){error.textContent=e.message;}finally{attach.disabled=false;}};
  const gallery=shell.querySelector('#chat-gallery');
  shell.querySelector('#chat-gallery-open').onclick=()=>{const items=gallery.querySelector('#chat-gallery-items');items.replaceChildren();for(const media of list.querySelectorAll('img.chat-photo,video.chat-photo')){const a=document.createElement('a');a.href=media.src;a.target='_blank';a.rel='noopener';if(media.tagName==='IMG'){const img=document.createElement('img');img.src=media.src;img.alt='Shared photo';img.loading='lazy';a.append(img);}else a.textContent='▶ Shared video';items.append(a);}if(!items.children.length)items.textContent='No photos or videos in the loaded messages.';gallery.showModal();};
  function speeds(){for(const audio of list.querySelectorAll('audio')){if(audio.nextElementSibling?.classList.contains('voice-speed'))continue;const b=document.createElement('button');b.type='button';b.className='voice-speed';b.textContent='1×';b.onclick=()=>{audio.playbackRate=audio.playbackRate===1?1.5:audio.playbackRate===1.5?2:1;b.textContent=audio.playbackRate+'×';};audio.after(b);}}
  speeds();new MutationObserver(speeds).observe(list,{childList:true,subtree:true});
  const stylePanel=shell.querySelector('#chat-style'),styleKey='nv-chat-style:'+shell.dataset.userId+':'+shell.dataset.conversationId;
  let appearance={theme:'classic',wall:'plain'};
  try{appearance={...appearance,...JSON.parse(localStorage.getItem(styleKey)||'{}')};}catch{}
  function applyStyle(){if(!['classic','ocean','berry','sunset','midnight'].includes(appearance.theme))appearance.theme='classic';if(!['plain','dots','waves'].includes(appearance.wall))appearance.wall='plain';shell.dataset.chatTheme=appearance.theme;shell.dataset.chatWall=appearance.wall;for(const b of stylePanel.querySelectorAll('[data-chat-theme]'))b.setAttribute('aria-pressed',String(b.dataset.chatTheme===appearance.theme));for(const b of stylePanel.querySelectorAll('[data-chat-wall]'))b.setAttribute('aria-pressed',String(b.dataset.chatWall===appearance.wall));}
  function saveStyle(){applyStyle();try{localStorage.setItem(styleKey,JSON.stringify(appearance));stylePanel.querySelector('[role=status]').textContent='Saved on this device.';}catch{stylePanel.querySelector('[role=status]').textContent='Applied for this visit only.';}}
  applyStyle();
  shell.querySelector('#chat-style-open').onclick=()=>stylePanel.showModal();
  shell.querySelector('#chat-style-close').onclick=()=>stylePanel.close();
  shell.querySelector('#chat-style-reset').onclick=()=>{appearance={theme:'classic',wall:'plain'};saveStyle();};
  for(const b of stylePanel.querySelectorAll('[data-chat-theme]'))b.onclick=()=>{appearance.theme=b.dataset.chatTheme;saveStyle();};
  for(const b of stylePanel.querySelectorAll('[data-chat-wall]'))b.onclick=()=>{appearance.wall=b.dataset.chatWall;saveStyle();};
  const camera=shell.querySelector('#chat-camera'),live=camera.querySelector('video'),preview=camera.querySelector('img'),cameraStatus=camera.querySelector('[role=status]'),capture=camera.querySelector('#chat-camera-capture'),retake=camera.querySelector('#chat-camera-retake'),sendPhoto=camera.querySelector('#chat-camera-send'),switchCamera=camera.querySelector('#chat-camera-switch');
  let stream=null,photo=null,photoURL='',facing='environment',generation=0;
  function stopCamera(){generation++;stream?.getTracks().forEach(t=>t.stop());stream=null;live.srcObject=null;}
  function clearPhoto(){photo=null;if(photoURL)URL.revokeObjectURL(photoURL);photoURL='';preview.removeAttribute('src');preview.hidden=true;live.hidden=false;retake.hidden=sendPhoto.hidden=true;capture.hidden=switchCamera.hidden=false;}
  async function startCamera(){stopCamera();clearPhoto();const g=generation;capture.disabled=true;cameraStatus.textContent='Opening camera…';try{const next=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:facing},width:{ideal:1280}},audio:false});if(g!==generation||!camera.open){next.getTracks().forEach(t=>t.stop());return;}stream=next;live.srcObject=stream;await live.play();if(g!==generation)return;capture.disabled=false;cameraStatus.textContent='Ready';}catch{if(g===generation)cameraStatus.textContent='Camera unavailable. Check permission or use the attachment button.';}}
  shell.querySelector('#chat-camera-open').onclick=()=>{camera.showModal();startCamera();};
  camera.querySelector('#chat-camera-close').onclick=()=>camera.close();
  camera.addEventListener('close',()=>{stopCamera();clearPhoto();});
  switchCamera.onclick=()=>{facing=facing==='environment'?'user':'environment';startCamera();};
  retake.onclick=startCamera;
  capture.onclick=()=>{if(!live.videoWidth)return;const g=generation,c=document.createElement('canvas'),scale=Math.min(1,1600/Math.max(live.videoWidth,live.videoHeight));c.width=Math.round(live.videoWidth*scale);c.height=Math.round(live.videoHeight*scale);c.getContext('2d').drawImage(live,0,0,c.width,c.height);c.toBlob(blob=>{if(!blob||g!==generation||!camera.open)return;photo=blob;photoURL=URL.createObjectURL(blob);preview.src=photoURL;preview.hidden=false;live.hidden=true;capture.hidden=switchCamera.hidden=true;retake.hidden=sendPhoto.hidden=false;stopCamera();cameraStatus.textContent='Review your photo before sending.';},'image/jpeg',.85);};
  sendPhoto.onclick=async()=>{if(!photo)return;sendPhoto.disabled=retake.disabled=true;cameraStatus.textContent='Sending…';try{const data=new FormData();data.append('file',photo,'camera.jpg');data.append('recipient',shell.dataset.recipient);data.append('idempotency_key',crypto.randomUUID());const r=await fetch('/messages/api/media',{method:'POST',headers:{'X-CSRF-Token':csrf},body:data});const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Could not send photo');shell.dispatchEvent(new CustomEvent('voice-sent',{detail:result.message}));camera.close();}catch(e){cameraStatus.textContent=e.message;}finally{sendPhoto.disabled=retake.disabled=false;}};
  window.addEventListener('pagehide',stopCamera);document.addEventListener('visibilitychange',()=>{if(document.hidden&&camera.open)camera.close();});
  const forward=shell.querySelector('#chat-forward'),forwardSend=forward.querySelector('#forward-send'),forwardStatus=forward.querySelector('[role=status]'),forwardRecipient=forward.querySelector('input');
  let forwardId,forwardKey;
  menu.querySelector('[data-forward]').onclick=()=>{forwardId=selected.dataset.messageId;forwardKey=crypto.randomUUID();forward.querySelector('#forward-preview').textContent=selected.querySelector('.message-bubble__body p').textContent;forwardRecipient.value='';forwardStatus.textContent='';menu.close();forward.showModal();};
  forward.querySelector('#forward-close').onclick=()=>forward.close();
  forwardSend.onclick=async()=>{const recipient=forwardRecipient.value.trim().replace(/^@/,'');if(!recipient){forwardStatus.textContent='Enter a recipient username.';return;}forwardSend.disabled=true;try{const r=await fetch('/messages/api/message/'+encodeURIComponent(forwardId)+'/forward',{method:'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/json'},body:JSON.stringify({recipient,idempotency_key:forwardKey})});const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Forwarding failed');forwardStatus.textContent='Message forwarded.';forward.close();error.textContent='Message forwarded.';}catch(e){forwardStatus.textContent=e.message;}finally{forwardSend.disabled=false;}};
  let refreshStar = () => {};
  if (shell.querySelector("#nv-find")) {
  // Store only identifiers, scoped to the signed-in member and this thread.
  const starKey = 'nv:stars:' + shell.dataset.userId + ':' + shell.dataset.conversationId;
  const readStars = () => {
    try { return new Set(JSON.parse(localStorage.getItem(starKey) || '[]')); }
    catch { return new Set(); }
  };
  let stars = readStars();
  const starButton = menu.querySelector('[data-star]');
  const finder = shell.querySelector('#nv-find');
  const query = finder.querySelector('input');
  const matches = finder.querySelector('section');
  const count = finder.querySelector('output');
  const filter = finder.querySelector('[data-stars]');
  const more = shell.querySelector('.chat-more');
  const earlier = list.querySelector('[data-testid="load-older-messages"]');
  const expand = finder.querySelector('[data-earlier]');
  const latest = shell.querySelector('#nv-latest');
  const items = () => [...list.querySelectorAll('article[data-message-id]')].filter(n=>n.dataset.messageId);
  const summary = n => n.querySelector('.message-bubble__body p')?.textContent.trim() ||
      ({image:'Photo',voice:'Voice note',video:'Video'}[n.dataset.messageType] || 'Attachment');
  function decorate() {
    const rows = items();
    const ids = new Map(rows.map(n=>[n.dataset.messageId,n]));
    for (const n of rows) {
      n.classList.toggle('nv-starred',stars.has(n.dataset.messageId));
      const quote = n.querySelector('[data-quote-id]');
      if (quote) {
        const source = ids.get(quote.dataset.quoteId);
        const preview = source ? '↪ ' + summary(source).slice(0,90) : '↪ Reply to message';
        if (quote.textContent !== preview) quote.textContent = preview;
      }
      const audio = n.querySelector('audio');
      if (audio && !n.querySelector('.nv-speed')) {
        const speed = document.createElement('button');
        speed.type='button';
        speed.className='nv-speed';
        const label=()=>{
          speed.textContent=audio.playbackRate+'×';
          speed.setAttribute('aria-label','Voice note speed '+speed.textContent+'. Change speed');
        };
        speed.onclick=()=>{
          const rates=[1,1.5,2];
          audio.playbackRate=rates[(rates.indexOf(audio.playbackRate)+1)%rates.length];
          label();
        };
        audio.addEventListener('ratechange',label);
        label();
        audio.after(speed);
      }
    }
    if (finder.open) renderMatches();
  }
  refreshStar = () => {
    starButton.textContent = stars.has(selected?.dataset.messageId) ? '★  Remove star' : '☆  Star on this device';
  }
  starButton.onclick=()=>{
    if (!selected?.isConnected) return menu.close();
    const next=readStars(), id=selected.dataset.messageId;
    if(next.has(id)) next.delete(id); else next.add(id);
    try { localStorage.setItem(starKey,JSON.stringify([...next])); }
    catch { status.textContent='Allow browser storage to save stars.';return; }
    stars=next;
    menu.close();
    decorate();
  };
  window.addEventListener('storage',e=>{
    if(e.key===starKey || !e.key){stars=readStars();decorate();refreshStar();}
  });
  function jumpTo(n) {
    finder.close();
    n.focus({preventScroll:true});
    n.scrollIntoView({block:'center'});
    n.classList.add('nv-focus');
    setTimeout(()=>n.classList.remove('nv-focus'),2000);
  }
  function renderMatches() {
    const term=query.value.toLocaleLowerCase().trim();
    const starred=filter.getAttribute('aria-pressed')==='true';
    const found=items().reverse().filter(n=>
      (!starred || stars.has(n.dataset.messageId)) && summary(n).toLocaleLowerCase().includes(term));
    matches.replaceChildren();
    for(const n of found) {
      const entry=document.createElement('button');
      entry.type='button';
      const meta=document.createElement('small');
      const who=n.classList.contains('message-bubble--outgoing')?'You':shell.dataset.recipient;
      meta.textContent=(stars.has(n.dataset.messageId)?'★  ':'')+who+' · '+(n.querySelector('.message-bubble__meta span')?.textContent||'');
      const text=summary(n), at=Math.max(0,text.toLocaleLowerCase().indexOf(term)-40);
      entry.append(meta, (at?'…':'')+text.slice(at,at+135)+(text.length>at+135?'…':''));
      entry.onclick=()=>jumpTo(n);
      matches.append(entry);
    }
    expand.hidden=!earlier?.dataset.cursor;
    count.textContent=found.length ? found.length+' matching message'+(found.length===1?'':'s') :
      (starred && !stars.size?'Hold a message to star it on this device.':'No matches in loaded messages.');
  }
  function openFinder(starred) {
    more.open=false;
    filter.setAttribute('aria-pressed',String(starred));
    query.value='';
    finder.showModal();
    renderMatches();
    matches.scrollTop=0;
    if(!starred) query.focus();
  }
  more.querySelector('[data-find]').onclick=()=>openFinder(false);
  more.querySelector('[data-saved]').onclick=()=>openFinder(true);
  finder.querySelector('[data-close]').onclick=()=>finder.close();
  filter.onclick=()=>{
    filter.setAttribute('aria-pressed',String(filter.getAttribute('aria-pressed')!=='true'));
    renderMatches();
  };
  query.oninput=renderMatches;
  query.onkeydown=e=>{if(e.key==='Enter' && !e.isComposing) matches.firstElementChild?.click();};
  document.addEventListener('keydown',e=>{
    if((e.metaKey||e.ctrlKey) && e.shiftKey && e.key.toLowerCase()==='f' && !document.querySelector('dialog[open]')){
      e.preventDefault();openFinder(false);
    }
  });
  // Reuse authenticated, server-rendered history. Only import message rows.
  async function loadHistory() {
    if(!earlier?.dataset.cursor || earlier.disabled) return;
    earlier.disabled=expand.disabled=true;
    earlier.textContent=expand.textContent='Loading…';
    try {
      const url=new URL(location.href);
      url.searchParams.set('before',earlier.dataset.cursor);
      const response=await fetch(url,{cache:'no-store',redirect:'error',signal:AbortSignal.timeout(30000)});
      if(!response.ok) throw Error();
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      const thread=doc.querySelector('.thread-shell');
      if(thread?.dataset.conversationId!==shell.dataset.conversationId || thread.dataset.userId!==shell.dataset.userId) throw Error();
      const next=thread.dataset.nextCursor;
      if(next===earlier.dataset.cursor) throw Error();
      const known=new Set(items().map(n=>n.dataset.messageId));
      const fragment=document.createDocumentFragment();
      for(const n of thread.querySelectorAll('.thread-messages > article, .thread-messages > .date-separator')){
        if(!known.has(n.dataset.messageId))fragment.append(document.importNode(n,true));
      }
      const oldTop=list.scrollTop, height=list.scrollHeight;
      const first=earlier.nextElementSibling;
      const dates=fragment.querySelectorAll('.date-separator');
      if(first?.matches('.date-separator') && dates.length && first.textContent===dates[dates.length-1].textContent) first.remove();
      earlier.after(fragment);
      earlier.dataset.cursor=next||'';
      earlier.hidden=!next;
      decorate();
      list.scrollTop=oldTop+list.scrollHeight-height;
    } catch {
      (finder.open?count:error).textContent='Could not load older messages. Please try again.';
    } finally {
      earlier.disabled=expand.disabled=false;
      earlier.textContent=expand.textContent='Load older messages';
    }
  }
  expand.onclick=loadHistory;
  earlier?.addEventListener('click',loadHistory);
  let missed=0;
  function updateLatest(){
    latest.hidden=list.scrollHeight-list.scrollTop-list.clientHeight<90;
    if(latest.hidden) missed=0;
    latest.textContent=missed ? missed+' new ↓' : 'Latest ↓';
  }
  latest.onclick=()=>{list.scrollTop=list.scrollHeight;updateLatest();input.focus({preventScroll:true});};
  list.addEventListener('scroll',updateLatest,{passive:true});
  new MutationObserver(changes=>{
    for(const change of changes) for(const n of change.addedNodes){
      if(n.nodeType===1 && n.matches('article:not(.message-bubble--outgoing)') && !n.nextElementSibling) missed++;
    }
    decorate();updateLatest();
  }).observe(list,{childList:true,attributes:true,attributeFilter:['data-message-id'],subtree:true});
  decorate();
  list.scrollTop=list.scrollHeight;
  updateLatest();
  }
})();
