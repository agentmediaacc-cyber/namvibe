(() => {
  document.documentElement.classList.add('nv-shop-js');
  const dialog=document.querySelector('[data-shop-dialog]');
  // The main header and filters always stay in document flow. Only a small, temporary
  // shortcut appears after upward scrolling stops; never cover products while scrolling.
  const returnNav=document.querySelector('[data-shop-return-nav]');
  const controls=document.querySelector('[data-shop-controls]');
  const menu=document.querySelector('[data-shop-header-menu]');
  if(returnNav&&controls){
    let lastY=Math.max(0,window.scrollY),rise=0,idleTimer,hideTimer;
    const clear=()=>{clearTimeout(idleTimer);clearTimeout(hideTimer);};
    function hide(){clear();returnNav.hidden=true;}
    function canShow(){
      return controls.getBoundingClientRect().bottom<0&&window.scrollY>100&&
        !dialog?.open&&document.visibilityState==='visible';
    }
    function show(){
      if(!canShow())return;
      returnNav.hidden=false;
      hideTimer=setTimeout(()=>{if(!returnNav.contains(document.activeElement))hide();},2400);
    }
    window.addEventListener('scroll',()=>{
      const current=Math.max(0,window.scrollY),delta=current-lastY;lastY=current;
      if(!delta)return;
      if(menu?.open)menu.open=false;
      if(!returnNav.contains(document.activeElement))hide();
      else clear();
      if(delta>0||!canShow()){rise=0;return;}
      rise+=-delta;
      if(rise>=30)idleTimer=setTimeout(show,160);
    },{passive:true});
    returnNav.addEventListener('focusout',()=>setTimeout(()=>{if(!returnNav.contains(document.activeElement))hide();},0));
    returnNav.addEventListener('click',hide);
    document.addEventListener('visibilitychange',hide);
    document.addEventListener('click',e=>{if(e.target.closest('[data-shop-preview]'))hide();});
    if(dialog)new MutationObserver(()=>{if(dialog.open)hide();}).observe(dialog,{attributes:true,attributeFilter:['open']});
    window.addEventListener('pageshow',()=>{lastY=Math.max(0,window.scrollY);rise=0;hide();});
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&menu?.open)menu.open=false;});
    document.addEventListener('pointerdown',e=>{if(menu?.open&&!menu.contains(e.target))menu.open=false;});
  }

  const content=dialog?.querySelector('[data-shop-dialog-content]');
  let controller,trigger;
  const sent=new Set();
  function metric(el,event){if(!el)return;const key=el.dataset.shopBusinessEngagement+':'+event;if(sent.has(key))return;sent.add(key);fetch(el.dataset.shopBusinessEngagement,{method:'POST',credentials:'same-origin',keepalive:true,body:new URLSearchParams({_csrf_token:el.dataset.shopCsrf,event})}).catch(()=>{});}
  const directProduct=document.querySelector('[data-shop-business-engagement]');
  if(directProduct&&document.visibilityState==='visible')metric(directProduct,'view');
  document.addEventListener('visibilitychange',()=>{if(directProduct&&document.visibilityState==='visible')metric(directProduct,'view');});
  function closePreview(){controller?.abort();dialog?.close();}
  dialog?.querySelector('[data-shop-close]')?.addEventListener('click',closePreview);
  dialog?.addEventListener('close',()=>{controller?.abort();content.replaceChildren();trigger?.focus();});
  document.addEventListener('click',async e=>{
    const eventLink=e.target.closest('[data-shop-metric]');if(eventLink)metric(eventLink.closest('[data-shop-business-engagement]'),eventLink.dataset.shopMetric);
    const shift=e.target.closest('[data-photo-shift]');
    if(shift){const slider=shift.closest('.nv-product-media')?.querySelector('[data-photo-slider]');if(slider)slider.scrollBy({left:Number(shift.dataset.photoShift)*slider.clientWidth,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});return;}
    const card=e.target.closest('[data-shop-preview]');
    if(!card||!dialog||typeof dialog.showModal!=='function'||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    e.preventDefault();trigger=card;controller?.abort();controller=new AbortController();const current=controller;
    content.textContent='Loading product…';if(!dialog.open)dialog.showModal();
    try{const response=await fetch(card.dataset.shopPreview,{credentials:'same-origin',signal:current.signal});
      if(!response.ok)throw new Error('Unavailable');const html=await response.text();if(controller!==current)return;
      content.innerHTML=html;metric(content.querySelector("[data-shop-business-engagement]"),"view");
    }catch(err){if(err.name!=='AbortError'){dialog.close();location.href=card.href;}}
  });
  document.querySelector('[data-shop-region]')?.addEventListener('change',e=>e.target.form.requestSubmit());
  const grid=document.querySelector('[data-shop-grid]');let more=document.querySelector('[data-shop-more]');let busy=false,observer;
  async function load(link){
    if(busy||!grid||!more)return;busy=true;const previous=link.textContent;link.textContent='Loading…';link.setAttribute('aria-busy','true');
    try{const res=await fetch(link.dataset.shopNext,{credentials:'same-origin'});if(!res.ok)throw new Error('Unavailable');
      const doc=new DOMParser().parseFromString(await res.text(),'text/html'),nextGrid=doc.querySelector('[data-shop-grid]'),nextMore=doc.querySelector('[data-shop-more]');
      if(!nextGrid||!nextMore)throw new Error('Invalid response');
      grid.append(...nextGrid.children);observer?.disconnect();more.replaceWith(nextMore);more=nextMore;watch();
    }catch(err){link.textContent=previous;link.removeAttribute('aria-busy');link.removeAttribute('data-shop-next');observer?.disconnect();}
    finally{busy=false;}
  }
  function watch(){const next=more?.querySelector('[data-shop-next]');if(!next||!('IntersectionObserver'in window))return;
    observer=new IntersectionObserver(entries=>{if(entries.some(x=>x.isIntersecting)){observer.disconnect();load(next);}}, {rootMargin:'120px'});observer.observe(next);}
  document.addEventListener('click',e=>{const link=e.target.closest('[data-shop-next]');if(link&&grid&&!e.metaKey&&!e.ctrlKey){e.preventDefault();load(link);}});
  watch();
})();