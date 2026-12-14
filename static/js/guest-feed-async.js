(() => {
  const slot=document.getElementById('guest-feed-async');
  if(!slot)return;
  const allowed=['/static/js/discover-status.js','/static/js/ads.js'];
  async function load(){
    slot.setAttribute('aria-busy','true');
    slot.replaceChildren();
    const message=document.createElement('p');
    message.setAttribute('role','status');
    message.textContent='Loading latest posts…';
    slot.append(message);
    const controller=window.nvGuestController||new AbortController();
    const early=window.nvGuestFeed;
    delete window.nvGuestController;
    delete window.nvGuestFeed;
    const timeout=setTimeout(()=>controller.abort(),20000);
    try{
      const requestFeed=()=>fetch('/api/home/guest-feed?post_offset='+encodeURIComponent(slot.dataset.offset),{
        credentials:'same-origin',signal:controller.signal,cache:'no-store'
      });
      let response=await (early||requestFeed());
      if(!response||[502,503,504].includes(response.status)){
        await new Promise(done=>setTimeout(done,450));
        response=await requestFeed();
      }
      if(!response?.ok||response.redirected)throw Error();
      const template=document.createElement('template');
      template.innerHTML=await response.text();
      if(!template.content.querySelector('#discover-stream'))throw Error();
      const scripts=[];
      for(const script of template.content.querySelectorAll('script')){
        script.remove();
        if(!script.getAttribute('src'))continue;
        const url=new URL(script.getAttribute('src'),location.origin);
        if(url.origin===location.origin&&allowed.includes(url.pathname))scripts.push(url.href);
      }
      slot.replaceChildren(template.content);
      for(const src of scripts){
        const active=document.createElement('script');
        active.src=src;
        active.async=false;
        active.onerror=()=>{
          const fallback=document.createElement('a');
          fallback.href='/?full=1&post_offset='+encodeURIComponent(slot.dataset.offset);
          fallback.textContent='Reload feed controls';
          slot.prepend(fallback);
        };
        document.head.append(active);
      }
      document.dispatchEvent(new CustomEvent('namvibe:guest-feed-loaded'));
    }catch{
      message.textContent='Couldn’t load posts. Check your connection and try again.';
      const retry=document.createElement('button');
      retry.type='button';
      retry.className='nv-retry';
      retry.textContent='Try again';
      retry.onclick=load;
      slot.replaceChildren(message,retry);
    }finally{
      clearTimeout(timeout);
      slot.setAttribute('aria-busy','false');
    }
  }
  load();
})();
