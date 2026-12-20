(function(){
const root=document.querySelector('.call-log');if(!root)return;
const rows=Array.from(root.querySelectorAll('[data-call-id]'));
const byId=id=>document.getElementById(id);
let editing=false,busy=false;
function mode(on){editing=on;byId('history-selection').hidden=!on;rows.forEach(r=>{const c=r.querySelector('input');c.hidden=!on;if(!on)c.checked=false;});}
function select(r){mode(true);r.querySelector('input').checked=true;}
async function remove(ids,all){if(busy||(!all&&!ids.length))return;if(!confirm(all?'Clear your entire call history?':'Delete selected calls from your history?'))return;busy=true;try{const res=await fetch('/api/calls/history/delete',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':document.querySelector('meta[name="csrf-token"]').content},body:JSON.stringify({ids,all})});if(!res.ok||!(await res.json()).ok)throw Error();location.reload();}catch(e){alert('Unable to delete call history. Please try again.');busy=false;}}
byId('history-select').onclick=()=>mode(true);byId('history-cancel').onclick=()=>mode(false);byId('history-mark').onclick=()=>rows.forEach(r=>r.querySelector('input').checked=true);byId('history-delete').onclick=()=>remove(rows.filter(r=>r.querySelector('input').checked).map(r=>Number(r.dataset.callId)),false);byId('history-clear').onclick=()=>remove([],true);
rows.forEach(r=>{r.querySelector('.nv-history-one').onclick=()=>remove([Number(r.dataset.callId)],false);r.querySelector('.nv-history-select-one').onclick=()=>{select(r);r.querySelector('details').open=false;};let timer,x,y,long=false;const stop=()=>clearTimeout(timer);r.addEventListener('pointerdown',e=>{if(e.pointerType!=='touch'||e.target.closest('button,input,summary,details'))return;long=false;x=e.clientX;y=e.clientY;timer=setTimeout(()=>{long=true;select(r);},550);});r.addEventListener('pointermove',e=>{if(Math.abs(e.clientX-x)>10||Math.abs(e.clientY-y)>10)stop();});['pointerup','pointercancel','pointerleave'].forEach(t=>r.addEventListener(t,stop));r.addEventListener('click',e=>{if(long){e.preventDefault();e.stopImmediatePropagation();long=false;}},true);});
})();
