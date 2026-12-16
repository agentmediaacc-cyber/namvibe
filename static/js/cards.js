(()=>{
'use strict';
const $=id=>document.getElementById(id),code=document.body.dataset.code;
const colors=['#ff8e90','#80ccff','#70edb1','#ffda66'],names=['Coral','Sky','Jade','Gold'];
const modes={cup:'Weekly Cup',public:'Public',private:'Private',ai:'AI practice'};
const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n};
let state,busy=false,until=0,botTimer,selected,noticeTimer,voice,connecting=false,emoji;
function notice(msg){
  $('notice').textContent=msg;$('notice').hidden=false;clearTimeout(noticeTimer);
  noticeTimer=setTimeout(()=>$('notice').hidden=true,4800);
}
function card(id,button=false){
  const face=id.slice(1),n=el(button?'button':'div',({Skip:'⊘',Reverse:'⇄','Draw 2':'+2',Pulse:'✦'})[face]||face,'card');
  n.style.setProperty('--c',colors[id[0]]);n.dataset.mark=n.textContent;
  n.setAttribute('aria-label',names[id[0]]+' '+face);
  n.append(el('small',face.length>1?face:names[id[0]]));return n;
}
async function api(data,path=code?'/'+code:''){
  const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),12000);
  try{
    const r=await fetch('/api/cards'+path,{cache:'no-store',method:data?'POST':'GET',signal:ctrl.signal,
      headers:{'X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content},
      body:data?new URLSearchParams(data):undefined});
    if(r.status===401||r.redirected){location.assign('/auth/login?next='+encodeURIComponent(location.pathname));throw Error('Sign in again.')}
    const g=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(g.error||({403:'This table is unavailable.',429:'Please wait a moment.'}[r.status])||'Table unavailable.');
    return g;
  }finally{clearTimeout(timer)}
}
$('rules').onclick=()=>$('help').showModal();
function lobby(g){
  $('rooms').replaceChildren();
  for(const [id,host,phase,count,mine,mode] of g.rooms){
    const row=el('a',modes[mode]+(mode==='ai'?'':' · '+count+'/10 · @'+host),'row');
    row.href='/games/cards/'+id;
    row.append(el('span',mine?(phase==='finished'?'Result':'Open')+' →':'Join →'));$('rooms').append(row);
  }
  if(!g.rooms.length)$('rooms').textContent='No tables yet. Start one or play AI.';
}
async function create(mode){
  if(busy)return;busy=true;
  try{const g=await api({mode,bots:$('bots').value});location.assign('/games/cards/'+g.code)}
  catch(e){notice(e.message);busy=false}
}
async function stats(){
  try{
    const g=await api(null,'/standings'),[games,wins,xp]=g.stats;
    $('stats').textContent='Level '+(1+Math.floor(xp/500))+' · '+xp+' XP · '+wins+' wins / '+games+' games';
    for(const [name,pts,w] of g.leaders)$('leaders').append(el('li',name+' · '+pts+' pts · '+w+' wins'));
    if(!g.leaders.length)$('leaders').textContent='No completed Cup games this week.';
  }catch(e){$('stats').textContent=e.message}
}
function leaveVoice(){
  const room=voice;voice=null;
  if(room)room.disconnect();
  $('audio').replaceChildren();$('audioStatus').textContent='';$('voice').textContent='Join voice';$('mic').hidden=true;
}
async function joinVoice(){
  if(connecting)return;
  if(voice){leaveVoice();return}
  connecting=true;$('voice').disabled=true;
  const round=state.round,out=state.out.length;
  try{
    const data=await api({action:'voice'});
    const room=new LivekitClient.Room();
    voice=room;
    room.on('trackSubscribed',track=>{
      if(track.kind==='audio'&&room===voice)$('audio').append(track.attach());
    });
    room.on('trackUnsubscribed',track=>track.detach().forEach(n=>n.remove()));
    room.on('disconnected',()=>{if(room===voice)leaveVoice()});
    await room.connect(data.url,data.token);
    if(room!==voice||state.phase!=='playing'||state.round!==round||state.out.length!==out){room.disconnect();return}
    $('voice').textContent='Leave voice';$('mic').hidden=false;$('mic').textContent='Unmute';
    $('audioStatus').textContent='Listening · muted';
    await room.startAudio();
  }catch{leaveVoice();notice('Voice could not connect. You can keep playing.')}
  finally{connecting=false;$('voice').disabled=false}
}
function clock(){
  if(!state||state.phase!=='playing')return;
  const left=Math.max(0,Math.ceil((until-Date.now())/1000));
  $('clock').textContent=state.bot?'AI thinking…':left+'s';
  if(!left&&!state.bot&&!busy&&!document.hidden)send('tick');
}
function render(g){
  if(g.left){location.assign('/games/cards');return}
  const go=$('go');
  function offer(label,fn){go.hidden=false;go.textContent=label;go.onclick=fn}
  if(g.join){
    $('turn').textContent=modes[g.mode]+' · '+g.count+'/10 seated';
    offer('Join table',()=>send('join'));return;
  }
  until=Date.now()+(g.deadline-g.now)*1000;
  if(g.reaction&&g.now-g.reaction[2]<5){
    const [i,symbol]=g.reaction;$('reactions').textContent=g.names[i]+' '+symbol;
    clearTimeout(emoji);emoji=setTimeout(()=>$('reactions').textContent='',Math.max(0,5+g.reaction[2]-g.now)*1000);
  }
  if(state?.revision===g.revision)return;
  const old=state;state=g;clearTimeout(botTimer);
  if($('picker').open)$('picker').close();
  const waiting=g.phase==='waiting',done=g.phase==='finished',mine=g.turn===g.me,solo=g.mode==='ai';
  if(voice&&(done||old?.out.length!==g.out.length||old?.round!==g.round))leaveVoice();
  const who=i=>i===g.me?'You':g.names[i];
  $('mode').textContent=modes[g.mode]+' · '+code;
  $('invite').hidden=!waiting;$('exit').hidden=done;go.hidden=true;
  $('social').hidden=solo;$('voice').hidden=waiting||done;
  $('seats').replaceChildren();
  g.names.forEach((name,i)=>{
    const n=el('div','','seat'+(g.phase==='playing'&&g.turn===i?' active':''));
    const info=waiting?(i?'Ready':'Host'):g.out.includes(i)?'Left':g.counts[i]+' cards · '+g.points[i]+' pts';
    n.append(el('b',(i+1)+' '+who(i)),el('span',info));n.title=name;$('seats').append(n);
  });
  $('center').hidden=waiting;$('rail').hidden=waiting||done;
  $('event').textContent=g.event;
  if(waiting){
    $('turn').textContent=g.names.length+'/10 seated';
    $('label').textContent='Invite members using your room link.';
    if(g.me===0&&g.names.length>=2)offer('Deal cards',()=>send('start'));
    return;
  }
  $('discard').replaceChildren(card(g.top));
  $('turn').textContent=done?'🏆 '+who(g.winner)+' won!':mine?'Your turn':who(g.turn)+'’s turn';
  $('draw').disabled=!mine||done||!!g.legal.length;
  $('label').textContent=(g.direction===1?'↻ ':'↺ ')+names[g.color]+(mine&&!done?(g.legal.length?' · Play a highlighted card':' · Tap V to draw'):'');
  if(done){
    $('event').textContent=g.points[g.me]+' points · '+(solo?'Practice round':g.out.length?'Forfeit · unranked':'Round complete');
    if(!matchMedia('(prefers-reduced-motion:reduce)').matches)$('turn').animate([{transform:'scale(.6)'},{transform:'scale(1.12)'},{transform:'scale(1)'}],{duration:650});
    if(g.out.length)offer('Back to lobby',()=>location.assign('/games/cards'));
    else if(!g.again.includes(g.me))offer('Play again',()=>send('again',{round:g.round}));
    else $('label').textContent=g.again.length+'/'+g.names.length+' ready for rematch';
    return;
  }
  $('mine').textContent='Your hand · '+g.hand.length;
  const hand=$('hand');hand.replaceChildren();
  hand.classList.toggle('deal',!old||old.phase!=='playing'||old.round!==g.round);
  g.hand.forEach((id,i)=>{
    const n=card(id,true);n.disabled=!g.legal.includes(i);n.style.setProperty('--delay',i*38+'ms');
    n.onclick=()=>{if(id.slice(1)==='Pulse'){selected=i;$('picker').showModal()}else send('play',{index:i})};
    hand.append(n);
  });
  if(g.legal.length)hand.scrollLeft=Math.max(0,hand.children[g.legal[0]].offsetLeft-hand.offsetLeft-5);
  clock();
  if(g.bot)botTimer=setTimeout(()=>{if(!document.hidden)send('tick')},680);
}
let reading=false,epoch=0;
async function poll(){
  if(reading||busy||document.hidden)return;
  reading=true;const v=epoch;
  try{
    const g=await api();
    if(v===epoch){if(code)render(g);else lobby(g)}
  }catch(e){notice(e.message)}
  finally{reading=false}
}
async function send(action,extra={}){
  if(busy)return;
  busy=true;epoch++;
  try{render(await api({action,revision:state?.revision,...extra}))}
  catch(e){notice(e.message);until=Date.now()+3000;setTimeout(poll,300)}
  finally{busy=false}
}
if(!code){
  ['07','1Reverse','2Pulse','3Draw 2'].forEach((id,i)=>{
    const n=card(id);n.style.setProperty('--angle',(i-1.5)*17+'deg');$('fan').append(n);
  });
  document.querySelectorAll('[data-mode]').forEach(n=>n.onclick=()=>create(n.dataset.mode));
  $('find').onsubmit=e=>{
    e.preventDefault();const id=e.target.elements[0].value.trim().toUpperCase();
    if(!/^[A-HJ-NP-Z2-9]{8}$/.test(id))return notice('Enter an eight-character room code.');
    location.assign('/games/cards/'+id);
  };
  stats();
}else{
  $('draw').onclick=()=>send('draw');
  names.forEach((name,color)=>{
    const n=el('button',name);n.style.background=colors[color];
    n.onclick=()=>{$('picker').close();send('play',{index:selected,color})};$('colors').append(n);
  });
  $('invite').onclick=async()=>{
    try{if(navigator.share)await navigator.share({title:'NamVibe Vibe Cards',url:location.href});
    else{await navigator.clipboard.writeText(location.href);notice('Link copied.')}}
    catch(e){if(e.name!=='AbortError')prompt('Copy invite link',location.href)}
  };
  $('exit').onclick=()=>{if(confirm('Leave the table? Use Lobby to return later instead.'))send('leave')};
  $('emotes').onclick=e=>{if(e.target.tagName==='BUTTON')send('react',{symbol:e.target.textContent})};
  $('voice').onclick=joinVoice;
  $('mic').onclick=async()=>{
    if(!voice)return;
    try{
      const local=voice.localParticipant;
      await local.setMicrophoneEnabled(!local.isMicrophoneEnabled);
      $('mic').textContent=local.isMicrophoneEnabled?'Mute':'Unmute';
      $('audioStatus').textContent=local.isMicrophoneEnabled?'Mic on':'Listening · muted';
    }catch{notice('Microphone unavailable. Check your device permissions.')}
  };
  addEventListener('pagehide',leaveVoice);
  setInterval(clock,300);
  setInterval(()=>{if(state?.bot&&state.phase==='playing'&&!document.hidden&&!busy)send('tick')},2400);
}
document.addEventListener('visibilitychange',poll);
poll();setInterval(poll,code?2000:12000);
})();
