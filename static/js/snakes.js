(()=>{
'use strict';
const $=id=>document.getElementById(id),code=document.body.dataset.code;
const jumps=JSON.parse(document.body.dataset.jumps),board=$('board');
const colors=['#ff8075','#70caff','#ffd056','#c4a2ff'];
const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
const wait=ms=>new Promise(r=>setTimeout(r,reduced?0:ms));
function el(tag,text='',cls=''){const n=document.createElement(tag);n.textContent=text;n.className=cls;return n}
function point(n){
  const row=Math.floor((n-1)/10),column=(n-1)%10;
  return [(row%2?9-column:column)*10+5.6,96-row*10];
}
for(let n=1;n<=100;n++){
  const [x,y]=point(n),cell=el('div',n,'cell'+(n===1||n===100?' end':''));
  cell.style.gridArea=(1+Math.floor(y/10))+'/'+(1+Math.floor(x/10));
  if(jumps[n])cell.title=n+' → '+jumps[n];
  board.append(cell);
}
function svg(parent,tag,attrs){
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
  parent.append(node);return node;
}
const art=svg(board,'svg',{viewBox:'0 0 100 100','aria-hidden':'true'});
for(const [key,to] of Object.entries(jumps)){
  const from=Number(key),up=to>from;
  $('routes').append(el('span',from+(up?' ↗ ':' ↘ ')+to,up?'up':'down'));
  const [x,y]=point(from),[u,v]=point(to),len=Math.hypot(u-x,v-y);
  const g=svg(art,'g',{transform:'translate('+x+' '+y+') rotate('+Math.atan2(v-y,u-x)*180/Math.PI+')'});
  if(up){
    const line=(x1,y1,x2,y2,w,color)=>svg(g,'line',{x1,y1,x2,y2,stroke:color,'stroke-width':w,'stroke-linecap':'round'});
    for(let t=1;t<len;t+=2.8)line(t,-1.45,t,1.45,.75,'#995120');
    for(const a of [-1.45,1.45]){
      line(0,a,len,a,1.15,'#793f20');line(0,a,len,a,.58,'#ffb443');
    }
    svg(g,'path',{d:'M-1.8 -1.4 L-.25 0 L-1.8 1.4',fill:'none',stroke:'#2f654f','stroke-width':.85});
  }else{
    const d='M0 0 C'+len*.24+' -6 '+len*.64+' 6 '+len+' 0';
    for(const [w,c] of [[2.45,'#702b36'],[1.85,'#ec5960'],[.55,'#ffd785']])
      svg(g,'path',{d,fill:'none',stroke:c,'stroke-width':w,'stroke-linecap':'round','stroke-dasharray':w<1?'0.5 2.2':'none'});
    svg(g,'path',{d:'M-1 0 H-2.8 l-.8 -.65 M-2.8 0 l-.8 .65',stroke:'#b12036','stroke-width':.36,fill:'none'});
    svg(g,'ellipse',{cx:0,cy:0,rx:2.1,ry:1.85,fill:'#dd4450',stroke:'#702b36','stroke-width':.35});
    for(const cy of [-.85,.85]){
      svg(g,'circle',{cx:-.62,cy,r:.65,fill:'white'});
      svg(g,'circle',{cx:-.8,cy,r:.33,fill:'#132336'});
    }
  }
}
$('rules').onclick=()=>$('help').showModal();
let state,busy=false,ends=0,next=0,refreshing=false,queued=null;
function error(message){$('error').textContent=message;$('error').hidden=false}
async function api(data){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),12000);
  try{
    const r=await fetch('/api/snakes'+(code?'/'+code:''),{method:data?'POST':'GET',
      signal:controller.signal,cache:'no-store',headers:{'X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content},
      body:data?new URLSearchParams(data):undefined});
    if(r.redirected||r.status===401){location.assign('/auth/login?next='+encodeURIComponent(location.pathname));throw Error('Sign in again.')}
    const body=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(body.error||({403:'Table unavailable.',429:'Please wait a moment.'}[r.status])||'Unable to load this table.');
    return body;
  }finally{clearTimeout(timer)}
}
function lobby(data){
  $('rooms').replaceChildren();
  for(const [id,host,phase,count,mine,open,solo] of data.rooms){
    const a=el('a',solo?'Solo':(mine?'Your table':'@'+host)+' · '+count+'/4','room');
    a.href='/games/snakes/'+id;
    a.append(el('span',!mine?'Join →':phase==='finished'?'Result →':phase==='waiting'?'Waiting →':'Resume →'));
    $('rooms').append(a);
  }
  if(!data.rooms.length)$('rooms').textContent='No tables yet. Start your own above.';
}
function die(d){
  const pips=[[],[4],[0,8],[0,4,8],[0,2,6,8],[0,2,4,6,8],[0,2,3,5,6,8]][d];
  $('die').replaceChildren();$('die').setAttribute('aria-label','Die showing '+d);
  for(let i=0;i<9;i++)$('die').append(el('i','',pips.includes(i)?'':'off'));
}
const tokens=[];
function place(t,x,y){t.style.left=x+'%';t.style.top=y+'%'}
function position(g){
  tokens.forEach(t=>t.hidden=true);
  g.positions.forEach((n,i)=>{
    if(g.out.includes(i))return;
    if(!tokens[i]){
      const t=el('div',i+1,'token');tokens[i]=t;t.style.setProperty('--c',colors[i]);board.append(t);
    }
    const t=tokens[i],same=g.positions.map((p,j)=>p===n&&!g.out.includes(j)?j:-1).filter(j=>j>=0);
    const j=same.indexOf(i),shared=same.length>1;
    const [x,y]=point(n);
    t.hidden=false;t.title=g.names[i]+' · '+n;t.classList.toggle('shared',shared);
    place(t,x-.6+(shared?(j%2?2.3:-2.3):0),y-1+(same.length>2?(j>1?2.3:-2.3):0));
  });
}
async function animate(m){
  const t=tokens[m.seat];if(!t||reduced||m.landing>100)return;
  t.style.zIndex=5;t.classList.remove('shared');
  for(let n=m.origin+1;n<=m.landing;n++){place(t,...point(n));await wait(95)}
  if(m.end!==m.landing){
    const a=point(m.landing),b=point(m.end);
    const frames=Array.from({length:19},(_,i)=>{
      const f=i/18;
      const dx=b[0]-a[0],dy=b[1]-a[1],length=Math.hypot(dx,dy);
      const slide=m.end<m.landing;
      const along=slide?3*(1-f)**2*f*.24+3*(1-f)*f*f*.64+f**3:f;
      const bend=slide?18*f*(1-f)*(2*f-1):0;
      return {left:a[0]+dx*along-dy*bend/length+'%',top:a[1]+dy*along+dx*bend/length+'%',scale:(slide&&i<4) ? .45 : 1};
    });
    place(t,...b);
    await t.animate(frames,{duration:470,easing:'ease-in-out'}).finished;
  }
  t.style.zIndex='';
}
function clock(){
  if(!state||state.phase!=='playing'||state.solo)return;
  const left=Math.max(0,Math.ceil((ends-Date.now())/1000));
  $('timer').textContent=left+'s';
  if(!left&&!busy&&!document.hidden&&Date.now()>=next)sync('timeout');
}
async function render(g){
  if(g.left){location.assign('/games/snakes');return}
  if(g.join){$('title').textContent=g.count+' of 4 seated';$('action').hidden=false;$('action').textContent='Join table';$('action').onclick=()=>sync('join');return}
  ends=Date.now()+(g.deadline-g.now)*1000;
  if(state?.revision===g.revision)return;
  const prev=state,m=g.last;
  state=g;
  const waiting=g.phase==='waiting',done=g.phase==='finished',mine=g.turn===g.me;
  const who=i=>i===g.me?'You':g.names[i];
  $('mode').textContent=g.solo?'SOLO · RACE TO 100':(g.public?'PUBLIC':'PRIVATE')+' · '+code;
  $('invite').hidden=!waiting;$('leave').hidden=done;
  $('leave').textContent=g.solo?'End solo game':'Leave table';
  $('timer').textContent='';
  const button=$('action');button.hidden=true;
  die(m?.die||1);
  if(m&&prev&&g.revision===prev.revision+1&&g.rolls[m.seat]>prev.rolls[m.seat]){
    $('title').textContent=who(m.seat)+' rolled '+m.die;
    await animate(m);
  }
  position(g);
  $('players').replaceChildren();
  g.names.forEach((name,i)=>{
    const p=el('div','','player'+(!done&&g.turn===i?' active':''));
    p.style.setProperty('--c',colors[i]);
    p.append(el('b',(i+1)+' · '+who(i)),el('span',g.out.includes(i)?'Left':g.solo?g.rolls[i]+' rolls · '+g.positions[i]+'/100':g.positions[i]+'/100'));
    $('players').append(p);
  });
  $('title').textContent=waiting?'Waiting for players':done?who(g.winner)+' won!':mine?'Your turn':who(g.turn)+'’s turn';
  $('event').textContent=waiting?(g.me===0?'Invite up to three friends. Start with at least two players.':'Waiting for the host to start.'):
    !m?'Start on 1. Roll to move.':who(m.seat)+' rolled '+m.die+' · '+(m.landing>100?'Too high. Stay on '+m.origin:m.landing===m.end?'Square '+m.end:(m.end>m.landing?'Ladder! ':'Snake! ')+m.landing+' → '+m.end);
  function action(text,fn){button.hidden=false;button.textContent=text;button.onclick=fn}
  if(waiting&&g.me===0&&g.names.length>=2)action('Start game',()=>sync('start'));
  if(!waiting&&!done&&mine)action('Roll dice',()=>sync('roll'));
  if(done)action(g.solo?'Play again':'Back to lobby',()=>g.solo?create('solo'):location.assign('/games/snakes'));
  clock();
}
async function sync(action){
  if(busy){
    if(refreshing&&action&&action!=='timeout'&&!queued)queued={action,revision:state?.revision};
    return;
  }
  refreshing=!action;
  busy=true;
  const spin=action==='roll'||action==='timeout';
  let ticker;
  if(spin){$('die').classList.add('rolling');ticker=setInterval(()=>die(1+Math.floor(Math.random()*6)),65)}
  try{
    const [data]=await Promise.all([api(action?{action,revision:state?.revision}:null),wait(spin?240:0)]);
    clearInterval(ticker);$('error').hidden=true;
    if(code){$('die').classList.remove('rolling');await render(data)}
    else lobby(data);
  }catch(e){error(e.message)}
  finally{
    clearInterval(ticker);
    if(code){$('die').classList.remove('rolling');die(state?.last?.die||1)}
    busy=false;refreshing=false;next=Date.now()+900;
    const intent=queued;queued=null;
    if(intent&&intent.revision===state?.revision){
      if(intent.action.startsWith('create:'))create(intent.action.slice(7));
      else sync(intent.action);
    }
  }
}
async function create(mode){
  if(busy){
    if(refreshing&&!queued)queued={action:'create:'+mode,revision:state?.revision};
    return;
  }
  busy=true;
  try{const r=await api({mode});location.assign('/games/snakes/'+r.code)}
  catch(e){error(e.message);busy=false}
}
if(!code){
  document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>create(b.dataset.mode));
  $('find').onsubmit=e=>{
    e.preventDefault();const id=e.target.querySelector('input').value.trim().toUpperCase();
    if(!/^[A-HJ-NP-Z2-9]{8}$/.test(id))return error('Enter an eight-character table code.');
    location.assign('/games/snakes/'+id);
  };
}else{
  $('invite').onclick=async()=>{
    try{if(navigator.share)await navigator.share({title:'NamVibe Snakes & Ladders',url:location.href});
      else{await navigator.clipboard.writeText(location.href);$('invite').textContent='Link copied · '+code}}
    catch(e){if(e.name!=='AbortError')prompt('Copy your invite link',location.href)}
  };
  $('leave').onclick=()=>{if(confirm('Leave this game? To resume later, use Lobby instead.'))sync('leave')};
  setInterval(clock,300);
}
sync();
setInterval(()=>{if(!document.hidden&&!state?.solo&&state?.phase!=='finished'&&Date.now()>=next)sync()},code?1800:12000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)sync()});
})();
