(() => {
  const join=document.querySelector('#nd-join');
  if(join){
    const check=async(event)=>{
      event.preventDefault();
      const resume=event.currentTarget!==join;
      const alert=join.querySelector('[role=alert]');
      alert.hidden=false;
      alert.textContent='Checking your account…';
      try{
        const response=await fetch(resume?event.currentTarget.href:join.action,
          resume?{cache:'no-store'}:{method:'POST',body:new FormData(join),cache:'no-store'});
        const path=new URL(response.url).pathname;
        if(response.status===403){
          alert.textContent='Dating requires an eligible account with a registered birth date showing you are at least 18. Check your profile or contact support if your account details are incorrect.';
          const link=document.createElement('a');link.href='/help';link.textContent=' Get help';alert.append(link);
        }else if(resume && path==='/dating'){
          alert.textContent='Confirm your age and choose Set up my dating profile to get started.';
          join.querySelector('input[type=checkbox]').focus();
        }else if(response.ok) location.assign(response.url);
        else throw Error();
      }catch{alert.textContent='Unable to open Dating. Check your connection and try again.';}
    };
    join.addEventListener('submit',check);
    document.querySelector('[data-resume]').addEventListener('click',check);
  }
  const sort=document.querySelector('#nd-sort');
  if(sort) sort.onchange=()=>{
    const grid=document.querySelector('.ds-discover-grid');
    const cards=[...grid.children];
    cards.sort((a,b)=>sort.value==='age'?a.dataset.age-b.dataset.age:
      sort.value==='name'?a.dataset.name.localeCompare(b.dataset.name):b.dataset.rating-a.dataset.rating);
    grid.append(...cards);
  };
  for(const img of document.querySelectorAll('[data-portrait]')){
    const fail=()=>{img.hidden=true;img.parentElement.querySelector('span').textContent='♡';};
    img.addEventListener('error',fail);
    if(img.complete && !img.naturalWidth) fail();
  }
  for(const bio of document.querySelectorAll('.nd-bio')){
    const full=bio.textContent;
    if(full.length<=165)continue;
    const btn=document.createElement('button');
    btn.type='button';btn.className='nd-expand';bio.after(btn);
    const show=open=>{
      bio.textContent=open?full:full.slice(0,165)+'…';
      btn.textContent=open?'Show less':'Read more';
      btn.setAttribute('aria-expanded',String(open));
    };
    btn.onclick=()=>show(btn.getAttribute('aria-expanded')!=='true');show(false);
  }
  for(const form of document.querySelectorAll('.ds-member-card form')){
    form.addEventListener('submit',event=>{
      if(form.dataset.busy || (event.submitter?.value==='unmatch' && !confirm('End this match and close the conversation?'))){
        event.preventDefault();return;
      }
      form.dataset.busy='1';
      window.addEventListener('pageshow',()=>delete form.dataset.busy,{once:true});
    });
  }
  for(const [name,options] of Object.entries({interested_in:['male','female','non_binary','other'],interests:['Music','Travel','Cooking','Hiking','Football','Art','Dancing','Fitness','Reading']})){
    const field=document.querySelector('.ds-form input[name='+name+']');
    if(!field)continue;
    const chips=document.createElement('div');chips.className='nd-chips';
    field.closest('label').after(chips);
    const values=()=>field.value.split(',').map(x=>x.trim().toLowerCase()).filter(Boolean);
    for(const option of options){
      const key=option.toLowerCase(),btn=document.createElement('button');
      btn.type='button';btn.textContent=(option[0].toUpperCase()+option.slice(1)).replace('_',' ');
      const update=()=>btn.setAttribute('aria-pressed',String(values().includes(key)));
      btn.onclick=()=>{
        const set=new Set(values());set.has(key)?set.delete(key):set.add(key);
        field.value=[...set].join(', ');field.dispatchEvent(new Event('input',{bubbles:true}));
      };
      field.addEventListener('input',update);update();chips.append(btn);
    }
  }
  const sync=document.querySelector('#nd-sync');
  if(sync){
    const thread=document.querySelector('.nd-thread'),status=document.querySelector('#nd-sync-status');
    thread.scrollTop=thread.scrollHeight;
    sync.onclick=async()=>{
      sync.disabled=true;status.textContent='Updating…';
      try{
        const response=await fetch(location.href,{cache:'no-store'});
        if([401,403,404].includes(response.status)||response.redirected){location.replace('/matches/dating?tab=matches');return;}
        if(!response.ok)throw Error();
        const doc=new DOMParser().parseFromString(await response.text(),'text/html');
        const updated=doc.querySelector('.nd-thread');
        if(!updated)throw Error();
        thread.replaceChildren(...updated.childNodes);
        thread.scrollTop=thread.scrollHeight;status.textContent='Up to date';
      }catch{status.textContent='Unable to refresh. Try again.';}
      finally{sync.disabled=false;}
    };
  }
})();
