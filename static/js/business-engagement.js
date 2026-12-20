(() => {
  const el=document.querySelector('[data-business-engagement]');
  if(!el)return;
  const sent=new Set();
  function record(event){
    if(sent.has(event))return;
    sent.add(event);
    fetch(el.dataset.businessEngagement,{method:'POST',credentials:'same-origin',keepalive:true,
      body:new URLSearchParams({_csrf_token:el.dataset.csrf,event})}).catch(()=>{});
  }
  function viewed(){if(document.visibilityState==='visible')record('view');}
  viewed();document.addEventListener('visibilitychange',viewed);
  document.addEventListener('click',e=>{const link=e.target.closest('[data-business-metric]');if(link)record(link.dataset.businessMetric);});
})();