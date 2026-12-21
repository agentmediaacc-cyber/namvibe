(()=>{const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';async function api(url,body,method){const r=await fetch(url,{credentials:'same-origin',...(body?{method:method||'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)}:{})});const d=await r.json();if(!r.ok||d.ok===false)throw Error('Request failed');return d}
async function comments(card){if(card.dataset.nvLoading)return;card.dataset.nvLoading='1';const list=card.querySelector('[data-nv-comments-list]');if(!list){delete card.dataset.nvLoading;return}if(!list.children.length)list.textContent='Loading comments…';try{const d=await api('/api/posts/'+card.dataset.postId+'/comments?limit=20');list.replaceChildren();function render(c,depth=0){const row=document.createElement('div');row.className='nv-thread'+(depth?' nv-thread-reply':'');const bubble=document.createElement('div');bubble.className='nv-thread-bubble';const name=document.createElement('strong');name.textContent=c.first_name||c.username||'Member';const text=document.createElement('div');text.textContent=c.content||'';bubble.append(name,text);if(c.has_media){const a=document.createElement('a');a.href='/api/comments/'+Number(c.id)+'/media';a.textContent='View attachment';a.target='_blank';a.rel='noopener';bubble.append(a)}row.append(bubble);const actions=document.createElement('div');actions.className='nv-thread-actions';const like=document.createElement('button');like.type='button';like.textContent=(c.viewer_liked?'♥':'♡')+' '+(c.like_count||0);like.setAttribute('aria-pressed',String(!!c.viewer_liked));like.onclick=async()=>{like.disabled=true;try{await api('/api/comments/'+Number(c.id)+(c.viewer_liked?'/unlike':'/like'),{});await comments(card)}catch{like.title='Could not update like'}finally{like.disabled=false}};actions.append(like);if(!depth&&card.querySelector('[data-nv-comment-form]')){const reply=document.createElement('button');reply.type='button';reply.textContent='Reply';reply.onclick=()=>{const form=card.querySelector('[data-nv-comment-form]');form.dataset.parentId=c.id;const banner=card.querySelector('.nv-reply-banner');banner.hidden=false;banner.querySelector('span').textContent='Replying to '+name.textContent+' · '+(c.content||'').slice(0,80);form.elements.content.focus()};actions.append(reply)}const menu=document.createElement('details');menu.className='nv-comment-menu';const summary=document.createElement('summary');summary.textContent='⋯';summary.setAttribute('aria-label','Comment options');menu.append(summary);function option(label,fn){const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=fn;menu.append(b)}if(String(c.user_id)===document.body.dataset.callUser){option('Edit',()=>{menu.open=false;const edit=document.createElement('textarea');edit.value=c.content||'';edit.maxLength=1000;const save=document.createElement('button');save.type='button';save.textContent='Save';const cancel=document.createElement('button');cancel.type='button';cancel.textContent='Cancel';bubble.replaceChildren(name,edit,save,cancel);cancel.onclick=()=>comments(card);save.onclick=async()=>{if(!edit.value.trim())return;save.disabled=true;try{await api('/api/comments/'+Number(c.id),{content:edit.value});await comments(card)}catch{save.textContent='Retry';save.disabled=false}}});option('Delete',async()=>{if(!confirm('Delete this comment?'))return;try{await api('/api/comments/'+Number(c.id),{},'DELETE');await comments(card)}catch{menu.open=false;card.querySelector('[data-nv-comment-status]').textContent='Could not delete comment'}})}else{option('Report',()=>{menu.open=false;const panel=document.createElement('div');panel.className='nv-report-panel';const label=document.createElement('label');label.textContent='Why are you reporting this comment?';const select=document.createElement('select');for(const [key,title] of [['spam','Spam'],['harassment','Harassment'],['hate','Hateful content'],['sexual_content','Sexual content'],['violence','Violence'],['other','Other']]){const o=document.createElement('option');o.value=key;o.textContent=title;select.append(o)}label.append(select);const send=document.createElement('button');send.type='button';send.textContent='Submit report';const cancel=document.createElement('button');cancel.type='button';cancel.textContent='Cancel';cancel.onclick=()=>panel.remove();send.onclick=async()=>{send.disabled=true;try{await api('/api/comments/'+Number(c.id)+'/report',{reason:select.value});panel.textContent='Report submitted';setTimeout(()=>panel.remove(),2500)}catch{send.disabled=false;send.textContent='Try again'}};panel.append(label,send,cancel);row.append(panel)});option('Mention',()=>{const input=card.querySelector('textarea[name=content]');if(!input)return;if(c.username)input.value+='@'+c.username+' ';input.focus();menu.open=false})}actions.append(menu);row.append(actions);if(c.replies?.length){const thread=document.createElement('details');thread.className='nv-thread-expand';const label=document.createElement('summary');label.textContent='View '+c.replies.length+' replies';thread.append(label);for(const r of c.replies)thread.append(render(r,depth+1));row.append(thread)}return row}for(const c of d.comments||[])list.append(render(c));if(!list.children.length)list.textContent='No comments yet. Start the conversation.'}catch{list.textContent='Could not load comments. Close and reopen to retry.'}finally{delete card.dataset.nvLoading}}
setInterval(()=>{if(document.hidden)return;document.querySelectorAll('.nv-inline-comments:not([hidden])').forEach(panel=>{if(panel.contains(document.activeElement)||panel.querySelector('details[open],.nv-report-panel,.nv-thread-bubble textarea'))return;comments(panel.closest('[data-post-id]'))})},20000);document.addEventListener('toggle',e=>{if(e.target.matches?.('.nv-inline-comments')&&e.target.open)comments(e.target.closest('[data-post-id]'))},true);
document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-nv-reaction]');
  if(!button)return;
  const card=button.closest('[data-post-id]');
  const panel=card.querySelector('.nv-reactions');
  const status=panel.querySelector('[data-nv-reaction-status]');
  const choices=panel.querySelectorAll('[data-nv-reaction]');
  const trigger=card.querySelector('.nv-reaction-trigger');
  const remove=button.getAttribute('aria-pressed')==='true';
  choices.forEach(choice=>choice.disabled=true);
  status.textContent='Saving…';
  try{
    await api('/api/posts/'+card.dataset.postId+(remove?'/unreact':'/react'),remove?{}:{reaction:button.dataset.nvReaction});
    choices.forEach(choice=>choice.setAttribute('aria-pressed',String(!remove&&choice===button)));
    trigger.querySelector('b').textContent=remove?'React':button.querySelector('span').textContent+' '+button.getAttribute('aria-label');
    trigger.setAttribute('aria-label',remove?'Choose reaction':'Your reaction: '+button.getAttribute('aria-label')+'. Change reaction');
    trigger.classList.toggle('nv-reacted',!remove);
    status.textContent='';
    panel.hidden=true;
    if(document.activeElement===document.body||panel.contains(document.activeElement))trigger.focus({preventScroll:true});
  }catch{
    status.textContent='Could not save your reaction. Try again.';
  }finally{choices.forEach(choice=>choice.disabled=false);}
});
document.addEventListener('submit',async e=>{const form=e.target;if(!form.matches('[data-nv-comment-form]'))return;e.preventDefault();const card=form.closest('[data-post-id]'),input=form.elements.content,button=form.querySelector('button[type=submit]'),status=card.querySelector('[data-nv-comment-status]');const file=form.elements.media?.files[0];if(button.disabled||(!input.value.trim()&&!file))return;button.disabled=true;const content=input.value.trim();const fingerprint=(form.dataset.parentId||'')+'|'+content+'|'+(file?file.name+file.size+file.lastModified:'');if(form.dataset.lastContent!==fingerprint){form.dataset.lastContent=fingerprint;form.dataset.key=crypto.randomUUID?.()||Date.now()+'-'+Math.random()}try{if(file){const data=new FormData();data.append('content',content);data.append('idempotency_key',form.dataset.key);data.append('media',file);if(form.dataset.parentId)data.append('parent_id',form.dataset.parentId);const r=await fetch('/api/posts/'+card.dataset.postId+'/comments',{method:'POST',credentials:'same-origin',headers:{'X-CSRF-Token':csrf},body:data});const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Upload failed');form.elements.media.value='';card.querySelector('.nv-comment-preview').hidden=true}else await api('/api/posts/'+card.dataset.postId+'/comments',{content,idempotency_key:form.dataset.key,parent_id:Number(form.dataset.parentId)||null});input.value='';input.dispatchEvent(new Event('input',{bubbles:true}));
const count=card.querySelector('[data-comment-count]');
if(count){const total=(parseInt(count.textContent,10)||0)+1;count.textContent=total+(total===1?' comment':' comments');}
delete form.dataset.parentId;card.querySelector('.nv-reply-banner').hidden=true;delete form.dataset.lastContent;delete form.dataset.key;status.textContent='Comment sent';await comments(card)}catch(err){status.textContent=err.message==='Request failed'?'Could not send comment. Try again.':err.message}finally{button.disabled=false}})})();
document.addEventListener('click',e=>{const trigger=e.target.closest('.nv-reaction-trigger'),comment=e.target.closest('[data-testid="homepage-post-comment"]');if(trigger){const card=trigger.closest('[data-post-id]'),panel=card.querySelector('.nv-reactions');if(!panel)return;panel.hidden=!panel.hidden;trigger.setAttribute('aria-expanded',String(!panel.hidden));return}if(comment){const card=comment.closest('[data-post-id]'),panel=card.querySelector('.nv-inline-comments');if(!panel)return;e.preventDefault();panel.hidden=!panel.hidden;comment.setAttribute('aria-expanded',String(!panel.hidden));if(!panel.hidden){panel.open=true;panel.dispatchEvent(new Event('toggle'));panel.querySelector('textarea[name=content]')?.focus()}else panel.open=false}});
document.addEventListener('click',e=>{const toggle=e.target.closest('.nv-comment-emoji'),choice=e.target.closest('[data-comment-emoji]');if(toggle){const panel=toggle.closest('.nv-inline-comments'),picker=panel.querySelector('.nv-comment-emoji-picker');picker.hidden=!picker.hidden;toggle.setAttribute('aria-expanded',String(!picker.hidden));return}if(choice){const panel=choice.closest('.nv-inline-comments'),input=panel.querySelector('textarea[name=content]'),emoji=choice.dataset.commentEmoji,start=input.selectionStart,end=input.selectionEnd;if(input.value.length-(end-start)+emoji.length>input.maxLength)return;input.setRangeText(emoji,start,end,'end');input.dispatchEvent(new Event('input',{bubbles:true}));input.focus();return}document.querySelectorAll('.nv-comment-emoji-picker:not([hidden])').forEach(p=>{if(!p.contains(e.target)){p.hidden=true;p.closest('.nv-inline-comments').querySelector('.nv-comment-emoji').setAttribute('aria-expanded','false')}})});

document.addEventListener('click',e=>{const camera=e.target.closest('.nv-comment-camera'),remove=e.target.closest('[data-remove-comment-media]');if(camera)camera.closest('form').elements.media.click();if(remove){const panel=remove.closest('.nv-inline-comments');panel.querySelector('input[type=file]').value='';panel.querySelector('.nv-comment-preview').hidden=true}});
document.addEventListener('change',e=>{if(!e.target.matches('.nv-inline-comments input[type=file]'))return;const panel=e.target.closest('.nv-inline-comments'),preview=panel.querySelector('.nv-comment-preview'),file=e.target.files[0];if(file&&file.size>20*1024*1024){e.target.value='';preview.hidden=true;panel.querySelector('[data-nv-comment-status]').textContent='Choose a file under 20 MB';return}preview.hidden=!file;if(file)preview.querySelector('span').textContent=file.name});

document.addEventListener('click',e=>{const b=e.target.closest('[data-cancel-reply]');if(b){const panel=b.closest('.nv-inline-comments');delete panel.querySelector('form').dataset.parentId;panel.querySelector('.nv-reply-banner').hidden=true}});
(()=>{let timer=null,active=null,x=0,y=0,suppress=null;const selector='[data-testid="homepage-post-like"]';function cancel(){clearTimeout(timer);timer=null;active=null}function show(b){const panel=b.closest('[data-post-id]').querySelector('.nv-reactions');if(!panel)return;document.querySelectorAll('.nv-reactions:not([hidden])').forEach(p=>{p.hidden=true;p.closest('[data-post-id]').querySelector(selector)?.setAttribute('aria-expanded','false')});panel.hidden=false;b.setAttribute('aria-expanded','true');suppress=b}document.addEventListener('pointerdown',e=>{const b=e.target.closest(selector);if(!b||e.button!==0)return;cancel();active=b;x=e.clientX;y=e.clientY;timer=setTimeout(()=>{if(active===b)show(b)},500)});document.addEventListener('pointermove',e=>{if(active&&Math.hypot(e.clientX-x,e.clientY-y)>10)cancel()});for(const type of ['pointerup','pointercancel','scroll'])document.addEventListener(type,()=>{cancel();if(suppress){const b=suppress;setTimeout(()=>{if(suppress===b)suppress=null},700)}},true);document.addEventListener('click',e=>{const b=e.target.closest(selector);if(b&&suppress===b){e.preventDefault();e.stopImmediatePropagation();suppress=null;return}if(!e.target.closest('.nv-reactions,.nv-reaction-trigger')&&!b)document.querySelectorAll('.nv-reactions:not([hidden])').forEach(p=>{p.hidden=true;p.closest('[data-post-id]').querySelector(selector)?.setAttribute('aria-expanded','false')})},true);document.addEventListener('contextmenu',e=>{const b=e.target.closest(selector);if(b){e.preventDefault();cancel();show(b)}});document.addEventListener('keydown',e=>{const b=e.target.closest(selector);if(b&&(e.key==='ArrowDown'||e.key==='ContextMenu'||(e.shiftKey&&e.key==='F10'))){e.preventDefault();show(b);suppress=null}if(e.key==='Escape')document.querySelectorAll('.nv-reactions:not([hidden])').forEach(p=>{p.hidden=true;p.closest('[data-post-id]').querySelector(selector)?.setAttribute('aria-expanded','false')})})})();

// The long press and the visible button share one palette and one saved state.
(() => {
  function sync(panel) {
    const card = panel.closest('.homepage-post-card');
    const trigger = card?.querySelector('.nv-reaction-trigger');
    if (!trigger) return;
    const choice = panel.querySelector('[aria-pressed=true]');
    trigger.classList.toggle('nv-reacted', !!choice);
    trigger.setAttribute('aria-expanded', String(!panel.hidden));
    card.querySelector('[data-testid=homepage-post-like]')?.setAttribute('aria-expanded', String(!panel.hidden));
    if (!panel.hidden) {
      panel.scrollIntoView({block:'nearest',behavior:'instant'});
      (choice || panel.querySelector('button'))?.focus({preventScroll:true});
    }
  }
  new MutationObserver(changes => {
    for (const change of changes) {
      if (change.target.matches('.nv-reactions')) sync(change.target);
    }
  }).observe(document.body, {subtree:true, attributes:true, attributeFilter:['hidden']});
  document.addEventListener('click', event => {
    const close = event.target.closest('[data-close-thread]');
    if (close) {
      const button = close.closest('.homepage-post-card').querySelector('[data-testid=homepage-post-comment]');
      button.click();
      button.focus();
    }
    const trigger = event.target.closest('.nv-reaction-trigger');
    if (trigger) {
      const card = trigger.closest('.homepage-post-card');
      document.querySelectorAll('.nv-reactions:not([hidden])').forEach(panel => {
        if (!card.contains(panel)) panel.hidden = true;
      });
    }
  });
  document.addEventListener('input', event => {
    const input = event.target;
    if (!input.matches('[data-nv-comment-form] textarea')) return;
    input.style.height = 'auto';
    input.style.height = Math.min(144, input.scrollHeight + 2) + 'px';
    const counter = input.closest('.nv-inline-comments').querySelector('[data-length]');
    if (counter) counter.textContent = input.value.length ? input.value.length + ' / ' + input.maxLength : '';
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && event.target.closest('.nv-reactions')) {
      event.target.closest('.homepage-post-card').querySelector('.nv-reaction-trigger').focus();
    }
    if (event.key === 'Enter' && !event.isComposing && (event.ctrlKey || event.metaKey) &&
        event.target.matches('[data-nv-comment-form] textarea')) {
      event.preventDefault();
      event.target.form.requestSubmit();
    }
  });
})();
