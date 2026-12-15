(() => {
  const $ = id => document.getElementById(id);
  const gifts = [...document.querySelectorAll('.w-gift')];
  const fmt = n => Number(n).toLocaleString('en-US');
  const date = t => new Date(t).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'});
  const text = (id,value) => { $(id).textContent = value; $(id).hidden = !value; };
  let balance, cursor, busy=false, loading=false, choice, person, request, timer, seq=0;
  const dialog = $('gift');
  async function api(path,body) {
    const options = {cache:'no-store',headers:{Accept:'application/json'}};
    if (body) {
      options.method='POST';
      options.headers['Content-Type']='application/json';
      options.headers['X-CSRF-Token']=document.querySelector('meta[name="csrf-token"]').content;
      options.body=JSON.stringify(body);
    }
    const ctrl=new AbortController(), timeout=setTimeout(()=>ctrl.abort(),25000);
    try {
      const r=await fetch('/api/wallet'+path,{...options,signal:ctrl.signal});
      if (r.status===401 || r.redirected) {location.assign('/auth/login?next=/wallet'); throw Error();}
      const data=await r.json();
      if(!r.ok) {
        const err=Error(data.error || 'Request failed.');
        err.declined=r.status>=400&&r.status<500;
        throw err;
      }
      return data;
    } finally {clearTimeout(timeout);}
  }
  function history(data,append=false) {
    if(!append) $('entries').replaceChildren();
    for(const row of data.transactions) {
      const li=document.createElement('li'), label=document.createElement('div'), value=document.createElement('div');
      const stamp=document.createElement('small'), after=document.createElement('small'), amount=document.createElement('b');
      const delta=row.balance_after-row.balance_before;
      const kind=({gift_sent:'Sent',gift_received:'Received'})[row.reference_type];
      label.textContent=(kind ? kind+' · ' : '')+(row.description || row.type)+(row.counterpart?' · @'+row.counterpart:'');
      stamp.textContent=date(row.created_at)+' · '+row.status+(row.reference_type==='transfer'?' · '+row.reference_id:'');
      amount.className=delta>0?'plus':delta<0?'minus':'';
      amount.textContent=(delta>0?'+':'')+fmt(delta)+' coins';
      after.textContent='Balance '+fmt(row.balance_after);
      label.append(stamp);value.append(amount,after);li.append(label,value);$('entries').append(li);
      cursor=row.id;
    }
    $('empty').hidden=!!$('entries').childElementCount;
    $('older').hidden=!data.more;
  }
  async function refresh(){
    if(loading||busy||dialog.open)return;
    loading=true;
    $('refresh').disabled=true;
    $('older').disabled=true;
    $('send-coins').disabled=true;gifts.forEach(b=>b.disabled=true);
    text('fresh','Updating…');
    try {
      const data=await api('');
      balance=data.balance.coins;
      text('coins',fmt(balance));text('diamonds',fmt(data.balance.diamonds));
      history(data);
      const sub=data.subscription;
      $('plan').hidden=false;
      $('cancel-plan').hidden=!sub||sub.provider!=='manual';
      text('plan-info',sub ? (data.plans[sub.plan_type]?.name||sub.plan_type)+' · Active'+(sub.end_date?' until '+date(sub.end_date):'') : 'Premium checkout is currently unavailable.');
      text('fresh','Updated '+new Date().toLocaleTimeString());
      $('send-coins').disabled=false;gifts.forEach(b=>b.disabled=false);
    } catch(err) {
      if(err.message?.includes('unlock')){location.replace('/wallet/vault');return;}
      text('coins','—');text('fresh',err.declined ? err.message : 'Couldn’t update your wallet. Refresh to try again.');
    }
    finally{loading=false;$('refresh').disabled=false;$('older').disabled=false;}
  }
  $('refresh').onclick=refresh;
  $('older').onclick=async()=>{
    if(loading)return;
    loading=true;$('older').disabled=true;
    try{history(await api('/history?limit=20&before='+cursor),true);}
    catch{text('wallet-note','Couldn’t load older transactions. Try again.');}
    finally{loading=false;$('older').disabled=false;}
  };
  $('cancel-plan').onclick=async()=>{
    if(busy||loading||!confirm('Cancel this membership immediately? Premium access will end now.'))return;
    busy=true;
    try{await api('/cancel',{});text('wallet-note','Membership cancelled.');}
    catch{text('wallet-note','Couldn’t confirm cancellation. Check membership below.');}
    finally{busy=false;refresh();}
  };
  function reset() {
    clearTimeout(timer);seq++;person=null;request=null;
    $('matches').replaceChildren();$('picker').hidden=false;
    $('review').hidden=true;$('change').hidden=true;$('confirm').disabled=true;
    $('pin-label').hidden=true;$('gift-pin').value='';
    $('confirm').textContent=choice?'Review gift':'Review transfer';text('gift-note','');
  }
  function transferMode(enabled){
    $('coin-label').hidden=$('coin-amount').disabled=!enabled;
    $('message-label').hidden=$('message').hidden=enabled;
  }
  $('send-coins').onclick=()=>{
    if(busy||loading)return;
    choice=null;reset();$('send-form').reset();transferMode(true);
    $('coin-amount').max=balance;
    text('gift-title','Send coins');text('cost',fmt(balance)+' available · No transfer fee');
    if(balance<1){$('picker').hidden=true;text('gift-note','Load coins before sending.');}
    dialog.showModal();
  };
  gifts.forEach(b=>b.onclick=()=>{
    if(busy||loading)return;
    choice=b.dataset;reset();$('send-form').reset();transferMode(false);
    text('gift-title','Send '+choice.name);
    text('cost',fmt(choice.price)+' coins · '+fmt(balance)+' available');
    if(balance<Number(choice.price)) {
      $('picker').hidden=true;
      text('gift-note','You need '+fmt(Number(choice.price)-balance)+' more coins for this gift.');
    }
    dialog.showModal();
  });
  $('close').onclick=()=>{if(!busy)dialog.close();};
  dialog.oncancel=e=>{if(busy)e.preventDefault();};
  dialog.onclose=()=>{reset();refresh();};
  $('recipient').oninput=()=>{
    reset();
    const id=seq,term=$('recipient').value.trim().replace(/^@/,'');
    if(term.length<2){text('gift-note','Enter at least two characters.');return;}
    text('gift-note','Searching…');
    timer=setTimeout(async()=>{
      try{
        const {people}=await api('/people?q='+encodeURIComponent(term));
        if(id!==seq)return;
        text('gift-note',people.length?'Choose the recipient above.':'No matching members.');
        for(const p of people){
          const b=document.createElement('button');
          b.type='button';b.textContent='@'+p.username;
          b.onclick=()=>{person=p;$('recipient').value=b.textContent;$('matches').replaceChildren();$('confirm').disabled=false;text('gift-note','');};
          $('matches').append(b);
        }
      }catch{if(id===seq)text('gift-note','Search failed. Please try again.');}
    },260);
  };
  $('change').onclick=()=>{$('pin-label').hidden=true;$('gift-pin').value='';request=null;$('picker').hidden=false;$('review').hidden=true;$('change').hidden=true;$('confirm').textContent=choice?'Review gift':'Review transfer';};
  $('send-form').onsubmit=async e=>{
    e.preventDefault();
    if(busy||!person)return;
    if(!request){
      const n=choice?Number(choice.price):$('coin-amount').valueAsNumber;
      if(!Number.isSafeInteger(n)||n<1||n>balance){text('gift-note','Enter a whole amount within your balance.');return;}
      request={request_id:crypto.randomUUID(),receiver_id:person.id,username:person.username};
      if(choice) Object.assign(request,{gift_id:choice.id,price:n,message:$('message').value.trim()});
      else request.amount=n;
      $('picker').hidden=true;$('change').hidden=false;
      text('review','Send '+(choice?choice.name+' for ':'')+fmt(n)+' coins to @'+person.username+'? Remaining balance '+fmt(balance-n)+' coins.'+(request.message?'\n'+request.message:'')+(choice?'':' Check the username carefully. Transfers are immediate.'));
      $('pin-label').hidden=false;
      $('confirm').textContent='Confirm and send';
      return;
    }
    if(!/^[0-9]{5}$/.test($('gift-pin').value)){text('gift-note','Enter your wallet PIN.');return;}
    busy=true;$('confirm').disabled=true;$('close').disabled=true;$('change').hidden=true;
    text('gift-note','Sending…');
    try{
      const pin=$('gift-pin').value;$('gift-pin').value='';
      const result=await api(choice?'/gift':'/transfer',{...request,pin});
      text('wallet-note',choice ? choice.name+' sent to @'+person.username+' · '+fmt(choice.price)+' coins.' : fmt(request.amount)+' coins sent to @'+person.username+' · Reference '+result.reference);
      dialog.close();
    }catch(err){
      if(err.declined)text('gift-note',err.message+' Close to refresh your wallet.');
      else{
        text('gift-note','Delivery unconfirmed. Retry this same payment safely or close to check activity.');
        $('confirm').disabled=false;$('confirm').textContent='Retry same payment';
      }
    }finally{busy=false;$('close').disabled=false;}
  };
  window.addEventListener('pageshow',refresh);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
  setInterval(()=>{if(!document.hidden&&$('entries').childElementCount<=20)refresh();},60000);
  refresh();
})();
