(()=>{
const feed=document.querySelector('[data-spot-feed]');
if(!feed)return;
const own=document.querySelector('.own-story-wrap');
const el=(tag,cls,text)=>{const node=document.createElement(tag);node.className=cls;if(text)node.textContent=text;return node};
const picture=a=>{const img=el('img','nvsp-img');img.src='/static/cast/'+a.image+'.webp';img.alt=a.name;return img};
const details=a=>{
 const link=el('a','nvsp-link','View '+a.name+' →');link.href='/spotlight/'+encodeURIComponent(a.slug);
 const body=el('div','nvsp-copy');body.append(el('small','','Sponsored · AI · '+a.name),el('strong','',a.title),el('p','',a.copy),link);
 return body;
};
let timer,busy=false,ads=[],index=0,signature='',dialog,timeout;
function show(){
 const a=ads[index];feed.hidden=!a;feed.replaceChildren();
 if(!a)return;
 const card=el('article','nvsp-card');card.dataset.spotId=a.id;
 card.append(picture(a),details(a));feed.append(card);
 if(ads.length>1){
 const bar=el('div','nvsp-nav');
 for(const d of [-1,1]){
 const b=el('button','',d<0?'‹ Previous':'Next ›');b.type='button';
 b.onclick=()=>{index=(index+d+ads.length)%ads.length;show();feed.querySelectorAll('button')[d<0?0:1].focus({preventScroll:true})};
 bar.append(b);if(d<0)bar.append(el('span','',(index+1)+' / '+ads.length));
 }feed.append(bar)}
}
function open(a){
 dialog?.close();
 const box=dialog=el('dialog','nvsp-view');box.dataset.spotId=a.id;box.setAttribute('aria-label','Sponsored story by '+a.name);
 const close=el('button','nvsp-x','×');close.setAttribute('aria-label','Close sponsored story');close.onclick=()=>box.close();
 const pause=el('button','nvsp-pause','Pause'),progress=el('progress','');progress.max=15000;
 let left=15000,at=performance.now(),paused=false;
 pause.onclick=()=>{paused=!paused;pause.textContent=paused?'Resume':'Pause'};
 box.append(close,picture(a),progress,pause,details(a));document.body.append(box);
 box.onclose=()=>{box.remove();if(dialog===box)dialog=null};box.showModal();
 const tick=now=>{if(!box.open)return;if(!paused&&!document.hidden)left-=now-at;at=now;progress.value=15000-left;if(left<=0)box.close();else requestAnimationFrame(tick)};
 requestAnimationFrame(tick);
}
function render(data){
 const stories=own?data.filter(a=>a.story&&a.sttl>0):[];
 if(dialog&&!stories.some(a=>String(a.id)===dialog.dataset.spotId))dialog.close();
 const sig=JSON.stringify(data.map(({ttl,sttl,...a})=>a));
 if(sig===signature)return;signature=sig;
 const last=ads[index]?.id;ads=data.filter(a=>a.home);index=Math.max(0,ads.findIndex(a=>a.id===last));show();
 document.querySelectorAll('.nvsp-story').forEach(b=>b.remove());
 if(own){
 const frag=document.createDocumentFragment();
 for(const a of stories){
 const btn=el('button','story-tile nvsp-story');btn.type='button';btn.dataset.spotId=a.id;
 const ring=el('span','story-tile__avatar');ring.append(picture(a));btn.append(ring,el('strong','',a.name),el('small','','Ad · AI'));
 btn.setAttribute('aria-label','Sponsored AI story by '+a.name);btn.onclick=()=>open(a);frag.append(btn)}
 own.after(frag)}
}
async function load(){
 if(busy||document.hidden)return;busy=true;
 try{
 const res=await fetch('/api/spotlight/active',{cache:'no-store',signal:AbortSignal.timeout(15000)});
 if(!res.ok)throw Error();
 const rows=await res.json(),start=Date.now();
 clearTimeout(timeout);
 const update=()=>{
 const age=(Date.now()-start)/1000;
 const data=rows.filter(a=>a.ttl>age).map(a=>({...a,story:a.story&&a.sttl>age}));
 render(data);
 const next=Math.min(...data.flatMap(a=>a.story?[a.sttl,a.ttl]:[a.ttl]));
 if(Number.isFinite(next))timeout=setTimeout(update,Math.min(86400000,1000*(next-age)+50))};
 update();
 }catch{}finally{busy=false;clearTimeout(timer);timer=setTimeout(load,60000)}
}
load();document.addEventListener('visibilitychange',load);window.addEventListener('pageshow',e=>{if(e.persisted)load()});
})();
