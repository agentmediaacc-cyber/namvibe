(()=>{'use strict';
const form=document.querySelector('[data-friend-search]');if(!form)return;
const results=document.querySelector('[data-friend-results]'), count=document.querySelector('[data-friend-count]');
const csrf=document.querySelector('meta[name="csrf-token"]')?.content||'';
let generation=0;
async function request(url,body,encoded=false){let r=await fetch(url,body?{method:'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':encoded?'application/x-www-form-urlencoded':'application/json','Accept':'application/json'},body:encoded?new URLSearchParams(body):JSON.stringify(body)}:{cache:'no-store'});if(!body && [502,503,504].includes(r.status)){await new Promise(done=>setTimeout(done,450));r=await fetch(url,{cache:'no-store'});}if(!r.ok)throw Error('Request failed');return r.json();}
function action(label,fn){const b=document.createElement('button');b.type='button';b.textContent=label;b.addEventListener('click',async()=>{b.disabled=true;try{await fn();await load();}catch{b.textContent='Try again';b.disabled=false;}});return b;}
async function load(){const seq=++generation;try{const data=await request('/api/friends/find?q='+encodeURIComponent(form.querySelector('input').value));if(seq!==generation)return;results.replaceChildren();for(const person of data.people){const row=document.createElement('div');row.className='nv-friend-row';const a=document.createElement('a');a.href='/profile/@'+encodeURIComponent(person.username);a.textContent='@'+person.username;
const pic=document.createElement('span');pic.className='nv-member-pic';
pic.textContent=person.username.slice(0,1).toUpperCase();
if(person.avatar){const img=new Image();img.alt='';img.loading='lazy';img.onerror=()=>img.remove();img.src=person.avatar;pic.append(img);}
a.prepend(pic);row.append(a);if(person.status==='request_received')row.append(action('Accept',()=>request('/api/friends/accept',{request_id:person.request_id})));else if(person.status==='request_sent'||person.status==='friends'){const span=document.createElement('span');span.textContent=person.status==='friends'?'Friends':'Requested';row.append(span);}else row.append(action('Add friend',()=>request('/api/friends/request',{receiver_id:person.id})));if(person.follow==='none'&&person.can_follow)row.append(action('Follow',()=>request('/profile/action/follow',{target_id:person.id},true)));else if(person.follow!=='none'){const span=document.createElement('span');span.textContent=person.follow==='following'?'Following':'Follow requested';row.append(span);}results.append(row);}if(!data.people.length)results.textContent=form.querySelector('input').value.trim()?'No matching members. Try another name.':'Search for someone by name or username.';}catch{if(seq===generation)results.textContent='Could not load members. Try Find again.';}}
async function refresh(){try{const d=await request('/api/friends/requests?limit=50');count.textContent=d.received.length?'('+d.received.length+(d.received.length===50?'+':'')+')':'';}catch{}}
const suggestions=document.querySelector('[data-friend-suggestions]');
let loadedSuggestions=false;
async function suggest(){
 if(loadedSuggestions)return;loadedSuggestions=true;
 try{
 const d=await request('/api/friends/suggestions?limit=8');
 const list=suggestions.querySelector('[data-suggestion-items]');
 for(const person of d.suggestions){
 const row=document.createElement('div');row.className='nv-friend-row';
 const a=document.createElement('a');a.href='/profile/@'+encodeURIComponent(person.username);a.textContent=person.first_name||person.username;
 const reason=document.createElement('small');reason.textContent=person.mutual_friends?person.mutual_friends+' mutual friend(s)':'Discover member';
 const add=document.createElement('button');add.type='button';add.textContent='Add friend';
 add.onclick=async()=>{add.disabled=true;try{const r=await request('/api/friends/request',{receiver_id:person.id});if(!r.ok)throw Error();add.textContent='Requested';}catch{add.disabled=false;add.textContent='Try again';}};
 const dismiss=document.createElement('button');dismiss.type='button';dismiss.textContent='Dismiss';dismiss.onclick=()=>{row.remove();if(!list.children.length)suggestions.hidden=true;};
 row.append(a,reason,add,dismiss);list.append(row);
 }suggestions.hidden=!list.children.length;
 }catch{loadedSuggestions=false;}
}
form.addEventListener('focusin',suggest);
form.addEventListener('submit',e=>{e.preventDefault();load();});
const slow=()=>navigator.connection?.saveData||/^(slow-2g|2g)$/.test(navigator.connection?.effectiveType||'');
function later(fn,normal,low){setTimeout(async()=>{try{if(!document.hidden&&navigator.onLine)await fn();}finally{later(fn,normal,low);}},slow()?low:normal);}
setTimeout(()=>{if(!document.hidden&&navigator.onLine)refresh();},2500);later(refresh,30000,120000);
const active=document.querySelector('[data-active-friends]');
let activeBusy=false;
async function activeFriends(){
 if(!active||document.hidden||!navigator.onLine||activeBusy)return;
 activeBusy=true;
 try{
 const d=await request('/api/home/active-friends');
 const list=active.querySelector('[data-active-friend-items]');
 list.replaceChildren();
 for(const p of d.people){
 const a=document.createElement('a');a.href='/messages/'+encodeURIComponent(p.username);
 a.style.cssText='flex:0 0 90px;text-align:center;text-decoration:none;overflow-wrap:anywhere';
 const avatar=document.createElement('span');avatar.style.cssText='display:grid;place-items:center;margin:0 auto 6px;width:44px;height:44px;border:2px solid #22a06b;border-radius:50%;font-weight:bold';avatar.textContent=p.name[0].toUpperCase();
 avatar.className='nv-member-pic';
 if(p.avatar){const img=new Image();img.alt='';img.onerror=()=>img.remove();img.src=p.avatar;avatar.append(img);}
 const name=document.createElement('span');name.textContent=p.name;
 const status=document.createElement('small');status.style.display='block';status.textContent='Recently active';
 a.append(avatar,name,status);list.append(a);
 }active.hidden=!list.children.length;
 }catch{active.hidden=true;}finally{activeBusy=false;}
}
setTimeout(activeFriends,3500);later(activeFriends,30000,120000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)activeFriends();});
window.addEventListener('offline',()=>{if(active)active.hidden=true;});
const trending=document.querySelector('[data-home-trending]');
async function loadTrending(){
 if(!trending||document.hidden||!navigator.onLine)return;
 try{
 const d=await request('/api/home/trending');
 const list=trending.querySelector('[data-trending-items]');list.replaceChildren();
 for(const t of d.topics){
 const row=document.createElement('div');row.className='nv-friend-row';
 const a=document.createElement('a');a.href='/explore?type=hashtags&q='+encodeURIComponent(t.tag);a.textContent='#'+t.tag;
 const count=document.createElement('small');count.textContent=t.posts+' recent posts';
 row.append(a,count);list.append(row);
 }trending.hidden=!list.children.length;
 }catch{trending.hidden=true;}
}
if(trending&&matchMedia('(max-width: 768px)').matches)trending.open=false;
setTimeout(loadTrending,5000);later(loadTrending,120000,300000);
})();
