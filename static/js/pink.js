(() => {
  const card = document.querySelector('[data-pink-card]');
  const board = document.querySelector('[data-pf-board]');
  const stream = board?.dataset.stream;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  let audio;
  if(board && window.AudioContext){
    const toggle=document.createElement('button');
    toggle.type='button'; toggle.textContent='Pop sound off';toggle.className='quiet pf-audio';
    board.after(toggle);
    toggle.onclick=async()=>{
      if(!audio)audio=new AudioContext();
      if(toggle.textContent==='Pop sound off'){await audio.resume();toggle.textContent='Pop sound on';}
      else{await audio.suspend();toggle.textContent='Pop sound off';}
    };
  }
  let running=false, last=null, saving=false, revision=0, latest=false;
  async function poll() {
    if (document.hidden || running || saving || (!card && !board)) return;
    running=true;
    const version=revision;
    try {
      const url='/pink-friday/status'+(card?'?card=1':stream?'?stream='+stream:board.dataset.episode?'?episode='+board.dataset.episode:'');
      const response=await fetch(url,{cache:'no-store',signal:window.AbortSignal?.timeout?.(12000)});
      if(version!==revision)return;
      if (!response.ok) throw Error();
      if (response.status===204) {
        if (board) board.replaceChildren();
        last=null;
        return;
      }
      const data=await response.json();
      if(version!==revision)return;
      if (card) {
        const second=document.querySelector('[data-episode-link]');
        card.href=data.url;
        if(second){
          second.hidden=!data.extra;
          if(data.extra){
            second.href=data.extra.url;
            second.textContent='S'+data.extra.season+'  E'+data.extra.episode+'   ·   '+data.extra.title+'   ·   Apply →';
          }
        }
        card.querySelector('[data-pf-label]').textContent=data.on?("● "+data.audience+" watching"):data.phase==='closed'?'Episode closed':data.phase==='live'?'Paused':(data.date||'Applications open');
        if(data.phase==='casting' && data.starts){
          const mins=Math.ceil((Date.parse(data.starts)-Date.now())/60000);
          const countdown=mins<=0?'Waiting for host':(mins>=1440?Math.floor(mins/1440)+'d ':'')+Math.floor(mins/60%24)+'h '+mins%60+'m';
          card.querySelector('[data-pf-label]').textContent=countdown;
          card.title=data.date;
        }
        card.querySelector('[data-pf-link]').textContent=data.on?'Watch now →':data.phase==='casting'?(data.edition==='National'?data.edition:data.title)+' · 30 questions →':'Event page →';
      } else if (!saving) {
        if (!stream && JSON.stringify(data.key)!==board.dataset.key.replace(/ /g,'')) {
          if (!document.querySelector('textarea')?.value) location.reload();
          return;
        }
        if (data.html!==last && last && board.querySelectorAll('.pf-person.pop').length<(data.html.match(/pf-person pop/g)||[]).length && audio?.state==='running'){
          const osc=audio.createOscillator(),gain=audio.createGain();
          osc.connect(gain);gain.connect(audio.destination);
          osc.frequency.setValueAtTime(540,audio.currentTime);osc.frequency.exponentialRampToValueAtTime(65,audio.currentTime+.11);
          gain.gain.setValueAtTime(.11,audio.currentTime);gain.gain.exponentialRampToValueAtTime(.001,audio.currentTime+.12);
          osc.start();osc.stop(audio.currentTime+.13);
        }
        if (data.html!==last || board.querySelector('button:disabled')) {
          const top=board.querySelector('.pf-lineup')?.scrollTop||0;
          board.innerHTML=data.html;last=data.html;
          const list=board.querySelector('.pf-lineup');
          if(list)list.scrollTop=top;
        }
      }
    } catch {
      if (card) card.querySelector('[data-pf-link]').textContent="Explore the show →";
      if (card) card.querySelector('[data-pf-label]').textContent='National dating show';
      if (board && version===revision && (last || board.querySelector("button:disabled"))) {board.textContent='Reconnecting to Pink Friday…';last=null;}
    } finally {running=false;if(latest){latest=false;poll();}}
  }
  if (card || board) {
    poll();
    setInterval(poll,card?45000:stream?5500:10000);
    document.addEventListener('visibilitychange',poll);
  }
  board?.addEventListener('click',async e=>{
    const button=e.target.closest('[data-decision]');
    if (!button || saving) return;
    if (button.dataset.decision==='pop' && !confirm('Pop your balloon? You cannot undo this for this round.')) return;
    saving=true;revision++;
    board.querySelectorAll('button').forEach(b=>b.disabled=true);
    try {
      const response=await fetch('/pink-friday',{method:'POST',signal:window.AbortSignal?.timeout?.(15000),headers:{'X-CSRF-Token':csrf},
        body:new URLSearchParams({show:button.dataset.show,action:button.dataset.decision,player:button.dataset.player||""})});
      if (!response.ok || !(await response.json()).ok) throw Error();
    } catch {alert('Could not confirm your choice. Check the live round and try again.');}
    finally {saving=false;revision++;if(running)latest=true;else poll();}
  });
  document.querySelectorAll('form[data-check]').forEach(f=>f.onsubmit=()=>confirm(f.dataset.check));
  const share=document.querySelector('[data-pf-share]');
  if (share) share.onclick=async()=>{
    const url=location.origin+document.body.dataset.episodeUrl;
    try {
      if(navigator.share) await navigator.share({title:'NamVibe Pink Friday',url});
      else {await navigator.clipboard.writeText(url);share.textContent='Link copied';}
    } catch(e) {if(e.name!=='AbortError') prompt('Copy the event link',url);}
  };
})();

(() => {
  const timer=document.querySelector('[data-until]');
  if(timer){
    const tick=()=>{
      const t=Math.floor((Date.parse(timer.dataset.until)-Date.now())/1000);
      timer.textContent=t<=0?'Waiting for the host to start':Math.floor(t/86400)+'d '+Math.floor(t/3600%24)+'h '+Math.floor(t/60%60)+'m '+t%60+'s until showtime';
    };
    tick();setInterval(tick,1000);
  }
  const form=document.querySelector('[data-quiz]');
  if(!form)return;
  const all=[...form.querySelectorAll('[data-step]')], back=form.querySelector('[data-back]'),next=form.querySelector('[data-next]');
  let step=0;
  const progress=()=>{
    const count=form.querySelectorAll('input[type=radio]:checked').length;
    form.querySelector('progress').value=count;
    form.querySelector('[data-progress]').textContent=step===0?'Your preferences · 30 questions ahead':count+' of 30 answered';
  };
  function display(i,scroll=true){
    step=i;
    all.forEach((el,n)=>el.hidden=n!==i);
    back.hidden=i===0;
    next.hidden=i===all.length-1;
    form.querySelector('[value=apply]').hidden=!next.hidden;
    progress();
    if(scroll) form.scrollIntoView({block:'start'});
  }
  function validate(i){
    const lo=form.elements.min_age,hi=form.elements.max_age;
    hi.setCustomValidity(hi.value && +lo.value>+hi.value?'Choose an age at least as high as the minimum.':'');
    const invalid=all[i].querySelector(':invalid');
    if(invalid){if(i!==step)display(i);invalid.reportValidity();return false;}
    return true;
  }
  form.noValidate=true;
  form.onchange=progress;
  next.onclick=()=>{if(validate(step))display(step+1);};
  back.onclick=()=>display(step-1);
  form.onsubmit=e=>{
    if(!next.hidden){e.preventDefault();next.click();return;}
    for(let i=0;i<all.length;i++)if(!validate(i)){e.preventDefault();return;}
  };
  display(0,false);
})();
