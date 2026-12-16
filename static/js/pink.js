(() => {
  const card = document.querySelector('[data-pink-card]');
  const board = document.querySelector('[data-pf-board]');
  const stream = board?.dataset.stream;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
  let running=false, last=null, saving=false;
  async function poll() {
    if (document.hidden || running || saving || (!card && !board)) return;
    running=true;
    try {
      const url='/pink-friday/status'+(card?'?card=1':stream?'?stream='+stream:'');
      const response=await fetch(url,{cache:'no-store',signal:window.AbortSignal?.timeout?.(12000)});
      if (!response.ok) throw Error();
      if (response.status===204) {
        if (board) board.replaceChildren();
        last=null;
        return;
      }
      const data=await response.json();
      if (card) {
        card.querySelector('[data-pf-label]').textContent=data.on?'● On air':data.phase==='closed'?'Episode closed':data.phase==='live'?'Paused':data.date||'Applications open';
        card.querySelector('[data-pf-link]').textContent=data.on?'Watch now →':data.phase==='casting'?'Join the lineup →':'Event page →';
      } else if (!saving) {
        if (!stream && JSON.stringify(data.key)!==board.dataset.key.replace(/ /g,'')) {
          if (!document.querySelector('textarea')?.value) location.reload();
          return;
        }
        if (data.html!==last) {board.innerHTML=data.html;last=data.html;}
      }
    } catch {
      if (card) card.querySelector('[data-pf-link]').textContent="Explore the show →";
      if (card) card.querySelector('[data-pf-label]').textContent='National dating show';
      if (board && last) {board.textContent='Reconnecting to Pink Friday…';last=null;}
    } finally {running=false;}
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
    saving=true;
    board.querySelectorAll('button').forEach(b=>b.disabled=true);
    try {
      const response=await fetch('/pink-friday',{method:'POST',headers:{'X-CSRF-Token':csrf},
        body:new URLSearchParams({show:button.dataset.show,action:button.dataset.decision})});
      if (!response.ok || !(await response.json()).ok) throw Error();
    } catch {alert('Could not confirm your choice. Check the live round and try again.');}
    finally {saving=false;last=null;poll();}
  });
  document.querySelectorAll('form[data-check]').forEach(f=>f.onsubmit=()=>confirm(f.dataset.check));
  const share=document.querySelector('[data-pf-share]');
  if (share) share.onclick=async()=>{
    const url=location.origin+'/pink-friday';
    try {
      if(navigator.share) await navigator.share({title:'NamVibe Pink Friday',url});
      else {await navigator.clipboard.writeText(url);share.textContent='Link copied';}
    } catch(e) {if(e.name!=='AbortError') prompt('Copy the event link',url);}
  };
})();
