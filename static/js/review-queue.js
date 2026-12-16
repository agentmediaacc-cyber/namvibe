for(const media of document.querySelectorAll('[data-review-media]')){
  const button=media.closest('article')?.querySelector('[data-approve]');
  if(!button) continue;
  const reveal=()=>{button.disabled=false;};
  const missing=()=>{
    button.disabled=true;
    media.hidden=true;
    const note=document.createElement('p');
    note.textContent='Media unavailable. Approval is disabled.';
    media.after(note);
  };
  media.addEventListener('error',missing,{once:true});
  media.addEventListener(media.tagName==='VIDEO'?'loadeddata':'load',reveal);
  if(media.complete)media.naturalWidth?reveal():missing();
  if(media.readyState>=2) reveal();
  if(media.tagName==='VIDEO')media.addEventListener('playing',reveal);
}
document.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.method!=='post'||!form.action.startsWith(location.origin+'/admin/review/'))return;
  event.preventDefault();
  if(form.dataset.saving)return;
  if(!confirm('Confirm this review decision?'))return;
  form.dataset.saving='1';
  const note=form.querySelector('[role=status]')||document.createElement('p');
  note.role='status';
  form.append(note);
  note.textContent='Saving…';
  try{
    const response=await fetch(form.action,{method:'POST',body:new FormData(form),headers:{Accept:'application/json'}});
    const data=await response.json();
    if(response.ok&&data.ok){location.reload();return;}
    note.textContent=data.error||'Decision could not be saved.';
  }catch{note.textContent='Could not confirm the decision. Refresh to check the current status.';}
  delete form.dataset.saving;
});
