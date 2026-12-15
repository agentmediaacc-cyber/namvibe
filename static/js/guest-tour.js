(() => {
  const root = document.querySelector('.nv-tour');
  if (!root) return;
  const find = selector => root.querySelector(selector);
  const dialog = find('dialog'), stage = find('.tour-stage'), nav = find('nav');
  const [prev, pause, next] = root.querySelectorAll('.tour-controls button');
  const features = [
    ['Live','Go live from anywhere','Host a show or cheer on your favourite creators.'],
    ['Calls','Hear a familiar voice','Try an audio or video call with a friend.'],
    ['Dating','Meet someone nearby','Discover shared interests and send an introduction. For adults 18+.'],
    ['Profiles','Find your people','Browse a demo profile, follow and try a chat.'],
    ['Wallet','Give a little joy','Try sending a gift with 1,000 demo coins.'],
    ['Gifts','Celebrate a creator','Send a virtual rose or a star in the demo.'],
    ['Pink Friday','Pink Friday','A first look at upcoming themed events and promotions.'],
    ['Groups','Find your community','Explore the groups that share your interests.'],
    ['Games','Games are coming','Get a first look at what’s planned for play on NamVibe.']
  ];
  const upcoming = key => ['Pink Friday','Games'].includes(key);
  const state = {coins:1000, gifts:[], following:new Set(), liked:new Set()};
  let items = [], index = 0, current, timer, callTimer, opened, active = true;
  let paused = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const add = (parent, tag, text) => {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    parent.append(el);
    return el;
  };
  function button(parent, text, action) {
    const el = add(parent,'button',text);
    el.type = 'button';
    el.onclick = () => action(el);
    return el;
  }
  const options = features.map(([key], i) => button(nav,key,()=>select(i,true)));
  function schedule() {
    clearTimeout(timer);
    pause.textContent = paused ? '▶' : 'Ⅱ';
    pause.setAttribute('aria-label',paused?'Resume rotation':'Pause rotation');
    if (!paused && active && !document.hidden && !dialog.open)
      timer = setTimeout(()=>select(index+1),8500);
  }
  const seen = new Set();
  let viewTimer;
  function countView(key) {
    clearTimeout(viewTimer);
    const token=document.querySelector('meta[name="csrf-token"]')?.content || document.querySelector('input[name="_csrf_token"]')?.value;
    if(!token || seen.has(key)) return;
    viewTimer=setTimeout(()=>{
      if(!active || document.hidden || seen.has(key)) return;
      seen.add(key);
      fetch('/api/guest-tour/view',{method:'POST',body:new URLSearchParams({feature:key,_csrf_token:token})}).catch(()=>{});
    },1000);
  }
  function select(i, manual=false) {
    index = (i+features.length)%features.length;
    const [key,title,caption] = features[index];
    countView(key);
    current = items.find(x=>x.key===key);
    find('small').textContent = (upcoming(key)?'Coming soon':'Explore NamVibe')+' · '+key;
    find('h2').textContent = current?.name || title;
    find('.tour-banner p').textContent = current?.caption || caption;
    find('.tour-try').textContent = upcoming(key)?'Preview →':'Try a demo →';
    root.style.setProperty('--hue', (index*37)+'deg');
    options.forEach((el,n)=>el.setAttribute('aria-pressed',String(n===index)));
    const el = options[index];
    nav.scrollLeft += el.getBoundingClientRect().left-nav.getBoundingClientRect().left-(nav.clientWidth-el.offsetWidth)/2;
    if (manual) paused = true;
    schedule();
  }
  prev.onclick = ()=>select(index-1,true);
  next.onclick = ()=>select(index+1,true);
  pause.onclick = ()=>{paused=!paused;schedule()};
  document.addEventListener('visibilitychange',schedule);
  function demo(item=current) {
    clearInterval(callTimer);
    opened = item;
    const [key,title,caption] = features[index];
    const name = item?.name || (key==='Profiles'?'NamVibe Studio':title);
    const id = item?.id || key;
    stage.replaceChildren();
    const heading = add(stage,'h2',name);
    heading.id='tour-title';
    if(item?.mime) {
      const video = item.mime==='video/mp4';
      const media = add(stage,video?'video':'img');
      if(video){media.controls=true;media.playsInline=true;media.preload='metadata'}
      else media.alt = name;
      media.src='/editions/'+item.id+'/media';
    } else {
      add(stage,'div',key==='Profiles'?'NamVibe · Demo profile':key+' · Preview').className='demo-cover';
    }
    add(stage,'p',item?.caption || caption);
    const output = add(stage,'output');
    const act = (text,fn)=>button(stage,text,fn);
    const say = msg=>{output.textContent=msg};
    const gift = (label,cost)=>act(label+' · '+cost,()=>{
      if(state.coins<cost) return say('Not enough demo coins. Close this page to reset.');
      state.coins-=cost;
      state.gifts.unshift(label+'  −'+cost);
      balance();
    });
    const balance = ()=>say(state.coins.toLocaleString('en-US')+' demo coins\n'+state.gifts.slice(0,3).join('\n'));
    if(key==='Wallet'||key==='Gifts'||key==='Live'){
      if(key==='Live'){
        let hearts=0;
        act('Send a heart',b=>{b.textContent='♥ '+(++hearts)});
        act('Try hosting',host=>{
          if (host.dataset.hosting) {
            delete host.dataset.hosting;
            host.textContent='Try hosting';
            balance();
            return;
          }
          host.dataset.hosting='yes';
          host.textContent='End preview';
          say('On air · Simulation only\nSunset sessions · Windhoek\nCamera off · No broadcast is being sent.');
        });
      }
      balance(); gift('Rose',25); gift('Star',100);
      add(stage,'p','Practice only. No real payments, earnings or withdrawals.');
    } else if(key==='Calls'){
      say('Call simulation · Camera and microphone off');
      const screen=add(stage,'div','Video preview · Camera off');
      screen.className='demo-cover';
      screen.hidden=true;
      function start(mode){
        screen.hidden=mode!=='Video';
        clearInterval(callTimer);
        let secs=0, muted=false;
        const tick=()=>say(mode+' demo · '+Math.floor(secs/60)+':'+String(secs%60).padStart(2,'0')+(muted?' · Muted':''));
        tick(); callTimer=setInterval(()=>{secs++;tick()},1000);
        mute.disabled=end.disabled=false;
        mute.textContent='Mute';
        mute.onclick=()=>{muted=!muted;mute.textContent=muted?'Unmute':'Mute';tick()};
      }
      act('Audio call',()=>start('Audio')); act('Video call',()=>start('Video'));
      const mute=act('Mute',()=>{}), end=act('End',()=>{
        clearInterval(callTimer);screen.hidden=true;say('Demo call ended');mute.disabled=end.disabled=true;
      });
      mute.disabled=end.disabled=true;
    } else if(key==='Profiles'||key==='Dating'){
      const set = key==='Dating'?state.liked:state.following;
      const label=()=>key==='Dating'?(set.has(id)?'Interest sent':'Show interest'):(set.has(id)?'Following':'Follow');
      act(label(),el=>{if(set.has(id)) set.delete(id);else set.add(id);el.textContent=label();say('Demo only · '+label())});
      if(key==='Profiles'){
        act('View story',el=>{
          const expanded=el.textContent==='View story';
          el.textContent=expanded?'Close story':'View story';
          story.hidden=!expanded;
        });
        const story=add(stage,'div',item?.caption || 'Sunset sessions · Where would you go live tonight?');
        story.className='demo-cover';
        story.hidden=true;
        const input=add(stage,'input');
        input.placeholder='Write a practice message';input.maxLength=140;
        input.setAttribute('aria-label',input.placeholder);
        const send=()=>{if(input.value.trim()){say('You · '+input.value.trim()+'\nDemo reply · Thanks for saying hello!');input.value=''}};
        act('Send demo message',send);
        input.onkeydown=e=>{if(e.key==='Enter') send()};
        add(stage,'p','Only visible on this page. No message leaves your device.');
      } else add(stage,'p','Simulated interest only. Dating is for adults aged 18 and over.');
    } else if(key==='Groups') {
      add(stage,'a','Browse communities →').href='/communities';
    } else say('Coming soon · This preview is for information only.');
    const others=items.filter(x=>x.key===key && x.id!==item?.id);
    if(others.length){
      add(stage,'p','More demos');
      others.forEach(x=>act(x.name,()=>demo(x)));
    }
    find('footer a').href='/tour/join/'+encodeURIComponent(key);
    if(!dialog.open) dialog.showModal();
    dialog.scrollTop=0;
    schedule();
  }
  find('.tour-try').onclick=()=>demo();
  find('dialog header button').onclick=()=>dialog.close();
  dialog.onclose=()=>{clearInterval(callTimer);stage.replaceChildren();opened=null;schedule()};
  find('footer a:last-child').onclick=e=>{if(location.pathname==='/'){e.preventDefault();dialog.close()}};
  async function update(){
    if(document.hidden||(!active&&!dialog.open))return;
    try{
      const r=await fetch('/api/guest-tour',{cache:'no-store'});
      if(!r.ok)return;
      items=await r.json();
      if(opened&&!items.some(x=>x.id===opened.id)) dialog.close();
      if(!dialog.open)select(index);
    }catch{/* Keep the built-in tour available offline. */}
  }
  new IntersectionObserver(([entry])=>{
    active=entry.isIntersecting;
    if(active)update();
    schedule();
  }).observe(root);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)update()});
  setInterval(update,60000);
  select(0);
})();
