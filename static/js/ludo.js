(() => {
'use strict';
const $=id=>document.getElementById(id);
const code=document.body.dataset.code;
const colors=['#ff758b','#78acff','#5cdeb4','#ffcd56'];
const names=['Coral','Blue','Mint','Gold'];
const corners=[0,2,1,3];
const token=document.querySelector('meta[name=csrf-token]').content;
let aiTimer, current, pending=false, reading=false, epoch=0, ends=0, messageTimer, failure=false;
const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n};
const paint=(n,i)=>n.style.setProperty('--c',colors[i]);
function notice(text){
  clearTimeout(messageTimer);
  $('notice').textContent=text;$('notice').hidden=false;
  messageTimer=setTimeout(()=>$('notice').hidden=true,5500);
}
$('rules').onclick=()=>$('help').showModal();
const rotate=([x,y],n)=>n?rotate([14-y,x],n-1):[x,y];
const quarter=[[1,6],[2,6],[3,6],[4,6],[5,6],[6,5],[6,4],[6,3],[6,2],[6,1],[6,0],[7,0],[8,0]];
const track=[0,1,2,3].flatMap(n=>quarter.map(p=>rotate(p,n)));
function square(board,point,w,cls,label,i){
  const n=el('div',label,cls);
  n.style.gridArea=(point[1]+1)+' / '+(point[0]+1)+' / span '+w+' / span '+w;
  if(i!==undefined)paint(n,i);
  board.append(n);
  return n;
}
function draw(board,g,preview=false){
  board.replaceChildren();
  track.forEach((p,k)=>{
    const start=k%13===0, safe=k%13===8;
    square(board,p,1,start?'tile path':'tile',start||safe?'★':'',corners.indexOf(Math.floor(k/13)));
  });
  square(board,[6,6],3,'goal','◆');
  corners.forEach((c,i)=>{
    const yard=square(board,[[0,0],[9,0],[9,9],[0,9]][c],6,'yard','',i);
    const nest=el('div','','nest');
    for(let j=0;j<4;j++)nest.append(el('div','','slot'));
    yard.append(nest);
    for(let j=1;j<=5;j++)square(board,rotate([j,7],c),1,'tile path','',i);
  });
  const groups=new Map();
  g.positions.forEach((row,i)=>{
    if(g.out.includes(i))return;
    const c=corners[i];
    row.forEach((pos,j)=>{
      if(pos===56)return;
      const pt=pos<0?rotate([1.45+2.1*(j%2),1.45+2.1*Math.floor(j/2)],c):
        pos>50?rotate([pos-50,7],c):track[(pos+13*c)%52];
      const key=pt.join();
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push({i,j,pt,yard:pos<0});
    });
  });
  for(const group of groups.values()){
    group.forEach(({i,j,pt,yard},idx)=>{
      const ok=!preview&&i===g.me&&i===g.turn&&g.legal.includes(j);
      const n=el(ok?'button':'span',String(j+1),'pawn'+(ok?' playable':''));
      paint(n,i);
      const angle=idx*2*Math.PI/group.length;
      const offset=group.length>1?.23:0;
      n.style.setProperty('--x',(pt[0]+.5+Math.cos(angle)*offset)*100/15+'%');
      n.style.setProperty('--y',(pt[1]+.5+Math.sin(angle)*offset)*100/15+'%');
      n.style.setProperty('--size',yard?'9.4%':group.length>1?'5%':'6.6%');
      n.setAttribute('aria-label',names[i]+' piece '+(j+1));
      if(ok)n.onclick=()=>act('move',{piece:j});
      board.append(n);
    });
  }
}
async function api(path,data){
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),15000);
  try{
    const r=await fetch('/api/ludo'+path,{method:data?'POST':'GET',headers:{'X-CSRF-Token':token},body:data?new URLSearchParams(data):undefined,cache:'no-store',signal:controller.signal});
    if(r.redirected||r.status===401){location.assign('/auth/login?next='+encodeURIComponent(location.pathname));throw Error('Sign in again.');}
    const body=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(body.error||(r.status===429?'Slow down and try again.':'Could not update the table.'));
    return body;
  }finally{clearTimeout(timer)}
}
function problem(err){notice(err.name==='AbortError'||err instanceof TypeError?'Connection interrupted. Reconnecting…':err.message)}
function lobby(data){
  $('rooms').replaceChildren();
  if(!data.rooms.length)$('rooms').textContent='No open tables yet. Start one and invite friends.';
  for(const [id,host,phase,pieces,count,mine,open,bots] of data.rooms){
    const a=el('a',bots?'NamVibe AI · '+bots+' opponent'+(bots==='1'?'':'s')+' →':(mine?'Open':'Join')+' · @'+host+' →');
    a.href='/games/ludo/'+id;
    a.append(el('small',[pieces==='1'?'Quick':'Classic',bots?'Solo':count+'/4',phase,open?'Public':'Invite only'].join(' · ')));
    $('rooms').append(a);
  }
}
function dice(value){
  const pips=[[],[4],[0,8],[0,4,8],[0,2,6,8],[0,2,4,6,8],[0,2,3,5,6,8]][value];
  const box=$('die');box.replaceChildren();
  for(let i=0;i<9;i++)box.append(el('i','',pips.includes(i)?'':'off'));
  box.classList.remove('rolled');void box.offsetWidth;box.classList.add('rolled');
}
function chat(data){
  const list=$('messages'),bottom=list.scrollHeight-list.scrollTop-list.clientHeight<36;
  list.replaceChildren();
  if(!data.length)list.textContent='Say hello to the table.';
  for(const [who,msg] of data){
    const p=el('p');p.append(el('b','@'+who+' '),document.createTextNode(msg));list.append(p);
  }
  if(bottom)list.scrollTop=list.scrollHeight;
}
function render(g){
  if(g.left){location.assign('/games/ludo');return}
  if(g.join){
    $('entryNote').textContent=(g.pieces===1?'Quick':'Classic')+' · '+g.count+' of 4 seated';
    $('join').hidden=false;return;
  }
  $('entry').hidden=true;$('game').hidden=false;
  const old=current;current=g;
  ends=Date.now()+(g.deadline-g.now)*1000;
  if(!old||JSON.stringify(old.messages)!==JSON.stringify(g.messages))chat(g.messages);
  if(old&&old.revision===g.revision)return;
  clearTimeout(aiTimer);
  if(g.bots){
    document.body.classList.add('solo');
    $('chatTitle').textContent='AI reactions';
    $('send').hidden=true;
    $('hint').textContent='Solo · '+g.level+' difficulty. These are computer players. Return to Lobby to pause. Resume within 12 hours.';
    $('leave').textContent='End';
    if(g.phase==='playing'&&g.turn!==g.me)scheduleAI();
  }
  const playing=g.phase==='playing',waiting=g.phase==='waiting',mine=g.turn===g.me;
  $('invite').hidden=!waiting;$('leave').hidden=g.phase==='finished'||g.out.includes(g.me);
  $('players').replaceChildren();
  g.names.forEach((name,i)=>{
    const p=el('div','','player'+(playing&&g.turn===i?' up':'')+(g.out.includes(i)?' out':''));
    paint(p,i);
    const score=g.positions[i]?.filter(v=>v===56).length||0;
    p.append(el('b',names[i]+' '),document.createTextNode((i===g.me?'You':name)+(waiting?'':g.out.includes(i)?' · Out':' · '+score+'/'+g.pieces)));
    p.title=name;$('players').append(p);
  });
  if(waiting)draw($('board'),{...g,positions:g.names.map(()=>Array(g.pieces).fill(-1))});
  else draw($('board'),g);
  dice(g.last||6);
  const button=$('action'),choices=$('choices');
  choices.replaceChildren();button.hidden=true;
  function set(label,action){button.hidden=false;button.textContent=label;button.onclick=()=>act(action)}
  $('event').textContent=g.event;
  if(waiting){
    $('turn').textContent=(g.public?'Open':'Private')+' · '+code;
    $('event').textContent=g.names.length<2?'Share your code to invite a friend.':g.me===0?'Start now or invite more players.':'Waiting for the host to start.';
    if(g.me===0&&g.names.length>=2)set('Start game','start');
  }else if(playing){
    $('turn').textContent=(mine?(g.die?'Move '+g.die:'Your roll'):g.names[g.turn]+'’s turn')+' · '+names[g.turn];
    if(mine&&!g.die)set('Roll dice','roll');
    if(mine)for(const j of g.legal){
      const n=el('button','Move '+(j+1));n.onclick=()=>act('move',{piece:j});choices.append(n);
    }
  }else{
    $('turn').textContent=g.winner===g.me?'You won!':g.names[g.winner]+' won!';
    $('event').textContent=g.bots?'Play again with the same opponents':g.again.length+' of '+g.names.length+' ready for another game';
    if(!g.again.includes(g.me))set('Rematch','again');
  }
  clock();
}
function scheduleAI(){
  clearTimeout(aiTimer);
  aiTimer=setTimeout(()=>{
    if(!current?.bots||current.phase!=='playing'||current.turn===current.me)return;
    if(document.hidden||pending||reading||$('help').open){scheduleAI();return}
    act('auto');
  },(current.die?700:980)+Math.random()*600);
}
function clock(){
  if(!current)return;
  if(current.bots){
    $('clock').textContent=current.phase!=='playing'?'':current.turn===current.me?'Take your time':current.die?'Choosing a piece…':'Rolling…';
    return;
  }
  const left=Math.max(0,Math.ceil((ends-Date.now())/1000));
  $('clock').textContent=current.phase==='playing'?left+'s remaining':'';
  if(!left&&current.phase==='playing'&&!document.hidden&&!pending&&!reading)act('timeout');
}
async function poll(){
  if(pending||reading||document.hidden)return;
  reading=true;const v=epoch;
  try{
    const data=await api(code?'/'+code:'');
    if(v!==epoch)return;
    if(failure){$('notice').hidden=true;failure=false;}
    if(code)render(data);else lobby(data);
  }catch(e){
    if(v===epoch){failure=true;problem(e);if(!code)$('rooms').textContent='Tables unavailable.';else if(!current)$('entryNote').textContent=e.message;}
  }finally{reading=false;}
}
async function act(action,extra={}){
  if(pending)return;
  pending=true;epoch++;
  try{
    const data=await api('/'+code,{action,revision:current?.revision,...extra});
    render(data);
    if(action==='chat')$('send').reset();
  }catch(e){problem(e);ends=Date.now()+4000;setTimeout(poll,250);if(action==='auto')scheduleAI()}
  finally{pending=false}
}
if(!code){
  draw($('sample'),{positions:[[4,-1,18,-1],[-1,8,-1,32],[2,-1,11,25],[-1,0,13,-1]],out:[]},true);
  function mode(){
    const fields=$('make').elements;
    const ai=fields.mode.value==='solo';
    $('solo').hidden=!ai;fields.bots.disabled=!ai;
    fields.open.disabled=ai;fields.open.closest('label').hidden=ai;
    $('create').textContent=ai?'Play NamVibe AI':'Create room';
    $('rivals').textContent=['Kito hunts captures','Nala defends','Zuri races home'].slice(0,Number(fields.bots.value)).join(' · ');
  }
  $('make').onchange=mode;mode();
  $('make').onsubmit=async e=>{
    e.preventDefault();if(pending)return;pending=true;
    try{const room=await api('',new FormData(e.target));location.assign('/games/ludo/'+room.code)}
    catch(e){pending=false;problem(e)}
  };
  $('find').onsubmit=e=>{
    e.preventDefault();const id=e.target.elements.code.value.trim().toUpperCase();
    if(!/^[A-HJ-NP-Z2-9]{8}$/.test(id))return notice('Enter an eight-character room code.');
    location.assign('/games/ludo/'+id);
  };
  $('refresh').onclick=poll;
}else{
  $('join').onclick=()=>act('join');
  $('leave').onclick=()=>{if(confirm(current?.bots?'End this solo game? Use Lobby to pause instead.':'Leave this table? During a game this forfeits your place.'))act('leave')};
  $('invite').onclick=async()=>{
    try{
      if(navigator.share)await navigator.share({title:'Play NamVibe Ludo',url:location.href});
      else {await navigator.clipboard.writeText(location.href);notice('Invite link copied.')}
    }catch(e){if(e.name!=='AbortError')prompt('Share this link',location.href)}
  };
  $('send').onsubmit=e=>{e.preventDefault();act('chat',{message:e.target.elements.message.value})};
  $('emotes').onclick=e=>{if(e.target.tagName==='BUTTON')act('chat',{message:e.target.textContent})};
  $('mute').onclick=()=>{const box=$('conversation');box.hidden=!box.hidden;$('mute').textContent=box.hidden?'Show chat':'Hide chat'};
  setInterval(clock,1000);
}
document.addEventListener('visibilitychange',poll);
poll();setInterval(()=>{if(!current?.bots||failure)poll()},code?2200:14000);
})();
