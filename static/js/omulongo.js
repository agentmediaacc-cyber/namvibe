(()=>{
'use strict';
const $=id=>document.getElementById(id),code=document.body.dataset.code;
const el=(tag,text='',cls='')=>{const n=document.createElement(tag);n.textContent=text;n.className=cls;return n};
let state,busy=false,until=0,botTimer,selected,noticeTimer,voice,connecting=false,emoji;
function notice(msg){
  $('notice').textContent=msg;$('notice').hidden=false;clearTimeout(noticeTimer);
  noticeTimer=setTimeout(()=>$('notice').hidden=true,4800);
}
async function api(data,path=code?'/'+code:''){
  const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),12000);
  try{
    const r=await fetch('/api/omulongo'+path,{cache:'no-store',method:data?'POST':'GET',signal:ctrl.signal,
      headers:{'X-CSRF-Token':document.querySelector('meta[name=csrf-token]').content},
      body:data?new URLSearchParams(data):undefined});
    if(r.status===401||r.redirected){location.assign('/auth/login?next='+encodeURIComponent(location.pathname));throw Error('Sign in again.')}
    const g=await r.json().catch(()=>({}));
    if(!r.ok)throw Error(g.error||({403:'This table is unavailable.',429:'Please wait a moment.'}[r.status])||'Table unavailable.');
    return g;
  }finally{clearTimeout(timer)}
}
$('rules').onclick=()=>$('help').showModal();
function leaveVoice(){
  const room=voice;voice=null;
  if(room)room.disconnect();
  $('audio').replaceChildren();$('audioStatus').textContent='';$('voice').textContent='Join voice';$('mic').hidden=true;
}
async function joinVoice(){
  if(connecting)return;
  if(voice){leaveVoice();return}
  connecting=true;$('voice').disabled=true;
  const round=state.round;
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
    if(room!==voice||state.phase==='finished'||state.round!==round){room.disconnect();return}
    $('voice').textContent='Leave voice';$('mic').hidden=false;$('mic').textContent='Unmute';
    $('audioStatus').textContent='Listening · muted';
    await room.startAudio();
  }catch{leaveVoice();notice('Voice could not connect. You can keep playing.')}
  finally{connecting=false;$('voice').disabled=false}
}
const ranks=['A','2','3','4','5','6','7','8','9','10','J','Q','K'],suits=['♠','♦','♥','♣'];
const seats=['South','West','North','East'];
const rank=c=>ranks[c%13],symbol=c=>suits[Math.floor(c/13)],label=c=>rank(c)+symbol(c);
const button=(text,fn,cls='')=>{const b=el('button',text,cls);b.onclick=fn;return b};
function card(c,fn){
  const n=el(fn?'button':'div','','playing'+(c>=13&&c<39?' red':''));
  n.dataset.rank=rank(c);n.setAttribute('aria-label',label(c));n.append(el('b',rank(c)),el('i',symbol(c)));
  if(fn)n.onclick=fn;return n;
}
function lobby(g){
  $('rooms').replaceChildren();
  for(const [id,host,phase,count,mine,size,bots] of g.rooms){
    const a=el('a',bots?'AI · '+size+' seats':'@'+host+' · '+count+'/'+size,'row');
    a.href='/games/omulongo/'+id;a.append(el('span',mine?(phase==='finished'?'Result':'Open')+' →':'Join →'));
    $('rooms').append(a);
  }
  if(!g.rooms.length)$('rooms').textContent='No open tables. Invite friends or play AI.';
}
let order=[],tiles=[],steal=false,holdUntil=0,epoch=0,reading=false,drag=null;
const team=(g,i)=>g.size===2?(i?'North':'South'):(i?'West + East':'South + North');
const name=(g,i)=>g.size===2&&i===1?'North':seats[i];
const actions=$('actions');
function offer(text,act,cls='',extra={}){
  const n=button(text,()=>send(act,extra),cls);actions.append(n);return n;
}
function args(){return {card:selected,tiles,steal,order}}
function reset(){tiles=[];selected=null;steal=false;order=[]}
async function send(action,extra={}){
  if(busy)return;
  busy=true;epoch++;
  try{
    const data=await api({action,round:state?.round,revision:state?.revision,move:JSON.stringify(args()),...extra});
    if(data.left){location.assign('/games/omulongo');return}
    render(data);
  }catch(e){notice(e.message);botTimer=Date.now()+3000;setTimeout(poll,400)}
  finally{busy=false}
}
async function poll(){
  if(busy||reading||document.hidden)return;
  const version=epoch;reading=true;
  try{const g=await api();if(version===epoch){if(code)render(g);else lobby(g)}}
  catch(e){notice(e.message)}
  finally{reading=false}
}
function clock(){
  const g=state;
  if(!g||['waiting','finished'].includes(g.phase))return;
  const left=Math.max(0,Math.ceil((until-Date.now())/1000)),hold=Math.max(0,Math.ceil((holdUntil-Date.now())/1000));
  $('clock').textContent=left+'s';
  const b=$('park');
  if(b){b.disabled=!!hold;b.textContent=hold?'Capture · '+hold+'s':'Park in Home'}
  if(document.hidden||busy)return;
  if(!left||(g.bots&&g.turn!==0&&Date.now()>botTimer&&hold===0))send('tick');
}
let photoKey='',portraits=[];
async function showPeople(g){
  const key=JSON.stringify(g.names);
  if(key!==photoKey){
    photoKey=key;portraits=[];
    try{
      const r=await fetch('/api/omulongo/'+code+'/photos',{cache:'no-store'});
      if(!r.ok)return;
      const data=await r.json();
      if(photoKey!==key)return;
      portraits=data.photos;
    }catch{return}
  }
  portraits.forEach((src,i)=>{
    const frame=$('seats').querySelector('[data-seat="'+i+'"] .portrait');
    if(!frame||!src)return;
    const img=el('img');img.alt='';img.referrerPolicy='no-referrer';
    img.onload=()=>frame.replaceChildren(img);
    img.src=src;
  });
}
function paint(){
  const g=state,me=g.me,t=me%2,mine=me===g.turn,playing=g.phase==='playing',can=mine&&playing;
  const info=$('instructions'),hand=$('hand'),board=$('board'),homes=$('homes');
  for(const n of [actions,hand,board,homes])n.replaceChildren();
  g.homes.forEach((h,i)=>{
    const mine=i===t, chosen=steal&&!mine, take=mine===false&&g.phase==='support'&&me===g.turn;
    const n=button('',()=>{
      if(take){send('take');return}
      steal=!steal;paint();
    },'home team'+i+(chosen?' selected':''));
    const cap=team(g,i)+' Home';
    n.setAttribute('aria-label',cap+', '+h.count+' cards'+(h.top===null?'':', exposed '+label(h.top)));
    n.setAttribute('aria-pressed',String(chosen));
    n.append(el('b',g.size===4?(i?'E/W Home':'N/S Home'):cap));
    if(can&&!mine&&h.top!==null&&g.hand.filter(c=>rank(c)===rank(h.top)).length>=2&&!g.temp[me]){
      n.classList.add('ready');n.append(el('span',h.top%13<10?'Remove':'Pair ready'));
    }
    if(h.top===null)n.append(el('span','Empty','outlineCard'));
    else{
      const face=card(h.top);face.classList.add('exposed');
      n.append(face);
    }
    n.append(el('span',h.count+' cards'));
    g.temp.forEach((count,k)=>{
      if(count&&k%2===i)n.append(el('span',name(g,k)+' · '+count+' aside','asidePile'));
    });
    n.disabled=!take&&(!can||mine||!h.count);n.title=n.getAttribute('aria-label');homes.append(n);
    if(take)n.classList.add('ready');
    n.ondragover=e=>e.preventDefault();
    n.ondrop=e=>{e.preventDefault();if(!n.disabled&&can&&drag!=null){selected=drag;steal=true;paint()}};
  });
  g.table.forEach((p,j)=>{
    const toggle=()=>{if(!can)return;tiles=tiles.includes(j)?tiles.filter(x=>x!==j):[...tiles,j];paint()};
    const n=p.owner===null?card(p.cards[0],toggle):button((p.locked?'🔒 ':'')+ranks[p.value-1]+' · '+team(g,p.owner),toggle,'pile team'+p.owner);
    if(p.owner!==null){
      const faces=el('span','','spread');
      for(const c of p.cards){
        const face=el('span','','mini'+(c%52>=13&&c<39?' red':''));
        face.setAttribute('aria-label',label(c));
        face.append(el('b',rank(c)),el('i',symbol(c)));faces.append(face);
      }
      n.append(faces);
      if(p.held!=null)n.append(el('span','Held for '+name(g,p.held)));
    }
    if(tiles.includes(j))n.classList.add('selected');
    n.disabled=!can||p.held!=null&&p.held!==me;
    n.ondragover=e=>e.preventDefault();
    n.ondrop=e=>{e.preventDefault();if(can&&drag!=null&&!n.disabled){selected=drag;if(!tiles.includes(j))tiles.push(j);paint()}};
    board.append(n);
  });
  if(g.phase==='parking'){
    const move=g.history?.[g.history.length-1];
    if(move?.action==='eat'){
      const strip=el('div','','captureStrip');
      strip.append(el('b',g.names[move.seat]+' captures'));
      for(const c of [...move.played,...move.table])strip.append(card(c));
      board.append(strip);
    }
  }
  if(!board.children.length)board.append(el('span','Table is clear'));
  if(g.phase==='finished'){
    const [a,b]=g.result;
    $('turn').textContent=a.total===b.total?'Draw':team(g,a.total>b.total?0:1)+' won!';
    $('score').replaceChildren();
    g.result.forEach((r,i)=>$('score').append(el('p',team(g,i)+' · '+r.total+' pts · '+r.count+' cards | Aces '+r.aces+' · 10♦ '+r.diamond+' · 2♠ '+r.two+' · Spades '+r.spades+' · Most '+r.most)));
    info.textContent=g.again.length+' ready for another game';
    if(!g.again.includes(me))offer('Play again','again','main');
    return;
  }
  if(mine&&g.arrange){
    info.textContent='Arrange bottom → top. Tap a card to bring it to the top. Finish with '+ranks[g.value-1]+'.';
    order.forEach((c,j)=>{
      const n=card(c,()=>{order.splice(j,1);order.push(c);paint()});
      if(j===order.length-1)n.classList.add('selected');hand.append(n);
    });
    offer('Park in Home','park','main').id='park';
    actions.append(button('Reset order',()=>{order=g.arrange.slice();paint()}));clock();return;
  }
  g.hand.forEach((c,j)=>{
    const n=card(c,()=>{selected=selected===c?null:c;paint()});
    n.style.setProperty('--delay',j*25+'ms');n.disabled=!can;
    if(selected===c)n.classList.add('selected');
    n.draggable=can;n.ondragstart=()=>{drag=c};n.ondragend=()=>{drag=null};
    hand.append(n);
  });
  if(g.hold){info.textContent='Keep this number on the table until your next turn.';offer('Hold for me','hold','main');return}
  if(!mine){info.textContent='Your hand · '+g.hand.length+' cards';return}
  if(g.phase==='support'){
    info.textContent='Take another exposed match or finish this turn.';
    offer('Take top card','take','main');offer('End turn','end');return;
  }
  const temp=g.temp[me];
  info.textContent=temp?'Beside Home · '+temp+' cards. Settle, capture, drop or support.':'Choose a hand card, then tap table cards or the opposing Home.';
  if(temp)offer('Settle '+temp+' cards','settle');
  const exposed=g.homes[1-t].top;
  const matching=g.hand.filter(c=>exposed!==null&&rank(c)===rank(exposed));
  const numericPair=exposed!==null&&exposed%13<10&&matching.length>=2;
  const triple=numericPair&&matching.length===3;
  const targets=tiles.map(i=>g.table[i]);
  const hasBuild=targets.some(p=>p.owner===t);
  if(steal){
    info.textContent='Exposed '+label(exposed)+' · '+matching.length+' matching in hand. ';
    if(!tiles.length&&!temp&&matching.length>=2){
      info.textContent+=numericPair?'Pick one '+rank(exposed)+' from your hand to put both cards face up in the middle.':'Remove a pair to park beside Home.';
      if(numericPair)[...hand.children].forEach((n,j)=>n.classList.toggle('match',matching.includes(g.hand[j])));
      if(selected==null&&!triple){
        offer('Remove with a pair','double','main',{move:JSON.stringify({card:matching[0],steal:true})});

      }
    }else info.textContent+='Choose a hand card and any table cards to combine.';
  }
  if(selected==null){
    if(tiles.length||steal)actions.append(button('Clear',()=>{reset();paint()}));
    return;
  }
  if(!tiles.length&&!steal)offer('Drop '+label(selected),'drop','main');
  if(tiles.length&&!steal)offer('Eat','eat','main');
  const total=selected%13+1+targets.reduce((sum,p)=>sum+p.value,0)+(steal?exposed%13+1:0);
  if((tiles.length||steal)&&!temp&&total<=10&&!targets.some(p=>p.locked)&&targets.filter(p=>p.owner!==null).length<=1&&g.hand.some(c=>c!==selected&&c%13+1===total)){
    offer('Build '+total,'build');
  }
  if(hasBuild){offer('Support','support');if(!steal&&tiles.length>1)offer('Drop + support','side')}
  if(steal&&!temp){
    if(!tiles.length&&numericPair&&matching.includes(selected)){
      offer('Remove '+label(exposed)+' → middle','remove','main');
    }else if(exposed%13<10&&targets.every(p=>p.owner===null)&&total===2*(exposed%13+1))offer('Restore '+rank(exposed),'rebuild');
    if(!tiles.length&&!triple&&matching.includes(selected)&&matching.length>=2){
      offer('Remove with a pair','double','main');
    }
    if(!actions.children.length)info.textContent+='No match yet. Try another card or a team build.';
  }
  actions.append(button('Clear',()=>{reset();paint()}));
}
function describe(g,e){
  const verbs={drop:'dropped',build:'built',eat:'captured',double:'took a pair',side:'dropped and supported',support:'supported',rebuild:'restored',remove:'removed',park:'parked in Home',settle:'settled the temporary pile',take:'took from Home',hold:'called Hold'};
  const cards=(e.played||[]).map(label).join(' + ');
  const target=(e.table||[]).map(label).join(' + ');
  const who=g.names[e.seat]+' ('+name(g,e.seat)+')';
  return who+(e.auto?' · Auto':'')+' '+verbs[e.action]+(cards?' '+cards:'')+
    (target?(e.action==='eat'?' to eat ':' with ')+target:'')+
    (e.home!=null?' · Home '+label(e.home):'')+(e.value?' → '+e.value:'')+
    (e.top!=null?' · Top '+label(e.top):'');
}
function showRecord(g){
  const h=g.history||[],last=h[h.length-1];
  $('latest').hidden=$('record').hidden=!last;
  if(!last)return;
  const recent=last.action==='park'&&h.length>1?h.slice(-2):[last];
  $('latest').replaceChildren();
  for(const e of recent){
    const line=el('div',describe(g,e),'team'+e.seat%2);
    $('latest').append(line);
  }
  $('moves').replaceChildren();
  for(const e of h.slice().reverse())$('moves').append(el('li','Deal '+e.deal+' · '+describe(g,e),'team'+e.seat%2));
  $('record').querySelector('summary').textContent='Play history · '+h.length;
}
function showOpening(g){
  const box=$('opening'),o=g.opening;
  box.replaceChildren();
  box.hidden=!o||g.names.length!==g.size;
  if(box.hidden)return;
  const who=i=>g.names[i]+' ('+name(g,i)+')';
  if(o.asked!=null)box.append(el('b',who(o.asked)+' asks — Who starts?'));
  const losing=g.phase==='finished'&&o.choices.length<g.size;
  box.append(el('div',(losing?'Losing side opens · ':'')+who(o.opener)+' plays first · '+who(o.dealer)+' deals and plays last'));
  if(g.bots)return;
  const buttons=el('div','','ballot');
  buttons.append(button('Who starts?',()=>send('ask')));
  for(const seat of o.choices){
    const count=Object.values(o.votes).filter(i=>i===seat).length;
    const b=button('Vote '+name(g,seat)+' · '+count,()=>send('vote',{seat}));
    b.setAttribute('aria-pressed',String(o.votes[g.me]===seat));b.title=who(seat);buttons.append(b);
  }
  box.append(buttons);
}
function render(g){
  if(g.join){$('turn').textContent=g.count+' of '+g.size+' seated';actions.replaceChildren();offer('Join table','join','main');return}
  if(g.reaction&&g.now-g.reaction[2]<5){
    $('reactions').textContent=g.names[g.reaction[0]]+' '+g.reaction[1];
    clearTimeout(emoji);emoji=setTimeout(()=>$('reactions').textContent='',(5+g.reaction[2]-g.now)*1000);
  }
  if(state?.revision===g.revision)return;
  const old=state;state=g;reset();order=g.arrange?.slice()||[];
  until=Date.now()+(g.deadline-g.now)*1000;holdUntil=Date.now()+((g.until||0)-g.now)*1000;botTimer=Date.now()+2800;
  const waiting=g.phase==='waiting',done=g.phase==='finished';
  if(done&&voice)leaveVoice();
  $('mode').textContent='OMULONGO · '+code+(g.deal?' · Deal '+g.deal:'');
  $('social').hidden=!!g.bots;$('voice').hidden=waiting||done;$('invite').hidden=!waiting;$('exit').hidden=done||(!waiting&&!g.bots);
  showOpening(g);showRecord(g);
  $('event').textContent=g.event;$('clock').textContent='';$('score').replaceChildren();
  $('seats').replaceChildren();actions.replaceChildren();
  for(let i=0;i<g.size;i++){
    const p=el('div','','seat team'+i%2+' s'+(g.size===2?i*2:i)+(!waiting&&!done&&g.turn===i?' active':''));
    const player=g.names[i],role=g.me===i?'You':g.size===4&&i%2===g.me%2?'Partner':'';
    const title=name(g,i)+' · '+(player||'Open');
    p.dataset.seat=i;p.title=title;
    const frame=el('div','','portrait look'+i);
    if(player){
      frame.append(el('i','','shoulders'),el('i','','head'));
      if(!waiting&&g.counts[i]){
        const fan=el('div','','fan');
        for(let k=0;k<Math.min(3,g.counts[i]);k++)fan.append(el('i'));
        frame.append(fan);
      }
    }else frame.append(el('strong','+'));
    const text=el('div','','identity');
    text.append(el('span',name(g,i)+(role?' · '+role:''),'direction'),el('b',player||'Open seat'));
    if(!waiting)text.append(el('span',g.counts[i]+' cards'));
    const roles=waiting?g.opening:g;
    if(roles&&g.names.length===g.size&&(roles.dealer===i||roles.opener===i))
      text.append(el('span',roles.dealer===i?'Dealer · last':'Opens','seatRole'));
    p.append(frame,text);
    if(waiting&&g.size===4&&g.me===0&&g.names.length>=3&&i%2===1&&g.names[i]){
      p.append(button('Partner',()=>send('partner',{seat:i})));
    }
    $('seats').append(p);
  }
  $('arena').classList.toggle('duel',g.size===2);
  showPeople(g);
  if(waiting){
    $('turn').textContent=g.names.length+'/'+g.size+' seated';
    $('instructions').textContent=g.me===0?'Invite friends. In teams, choose your North partner before dealing.':'Waiting for the host to deal.';
    if(g.me===0&&g.names.length===g.size)offer('Deal 13 each','start','main');
    return;
  }
  const current=g.names[g.turn]+' · '+name(g,g.turn);
  $('turn').textContent=current+(g.phase==='parking'?' · Arranging capture':g.phase==='support'?' · Supporting':g.me===g.turn?' · Your turn':' · Playing');
  $('hand').classList.toggle('deal',!old||old.deal!==g.deal||old.round!==g.round);
  paint();clock();
}
if(!code){
  [0,13,1,22].forEach((c,i)=>{const n=card(c);n.style.setProperty('--angle',(i-1.5)*18+'deg');$('fan').append(n)});
  for(const n of document.querySelectorAll('[data-mode]'))n.onclick=async()=>{
    if(busy)return;busy=true;
    try{const g=await api({mode:n.dataset.mode,size:$('size').value});location.assign('/games/omulongo/'+g.code)}
    catch(e){notice(e.message);busy=false}
  };
  $('find').onsubmit=e=>{
    e.preventDefault();const id=e.target.elements[0].value.trim().toUpperCase();
    if(!/^[A-HJ-NP-Z2-9]{8}$/.test(id))return notice('Enter the eight-character room code.');
    location.assign('/games/omulongo/'+id);
  };
  api(null,'/standings').then(g=>{
    for(const [name,wins,pts] of g.leaders)$('leaders').append(el('li',name+' · '+wins+' wins · '+pts+' pts'));
    if(!g.leaders.length)$('leaders').textContent='No member matches completed this week.';
  }).catch(()=>{$('leaders').textContent='Standings unavailable.'});
}else{
  $('invite').onclick=async()=>{
    try{if(navigator.share)await navigator.share({title:'Omulongo Live',url:location.href});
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
}
document.addEventListener('visibilitychange',poll);
poll();setInterval(()=>{if(!state?.bots||state.phase==='waiting')poll()},code?1700:12000);
})();
