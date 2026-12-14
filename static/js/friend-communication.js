(() => {
 const status = document.querySelector('[data-communication-status]');
 const say = text => { if(status) status.textContent=text; };
 document.querySelectorAll('[data-friend-call]').forEach(btn => btn.addEventListener('click', async () => {
   btn.disabled=true;
   try {
     const r=await fetch('/api/calls/create',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name="csrf-token"]').content},body:JSON.stringify({callee_id:Number(btn.dataset.friendCall),call_type:btn.dataset.callType || 'voice'})});
     const d=await r.json();
     if(!r.ok || !d.ok) throw Error(d.error || 'Call unavailable');
     location.assign('/calls/active/'+encodeURIComponent(d.call_id));
   } catch(e) { alert(e.message || 'Unable to call'); btn.disabled=false; }
 }));
 document.querySelector('[data-test-mic]')?.addEventListener('click',async()=>{
   let stream;
   try { stream=await navigator.mediaDevices.getUserMedia({audio:true}); say('Microphone permission granted. A real call is needed to verify sound.'); }
   catch(e){say('Microphone unavailable: check browser permissions and device settings.');}
   finally {stream?.getTracks().forEach(t=>t.stop());}
 });
 document.querySelector('[data-test-connection]')?.addEventListener('click',async()=>{
   try {const r=await fetch('/api/calls/webrtc-config',{cache:'no-store'}); const d=await r.json(); say(r.ok && d.configured?'Call service configured. Actual audio connectivity requires a two-device call.':'Call service is not configured or unavailable.');}
   catch(e){say('Cannot reach call service.');}
 });
})();
