document.querySelectorAll('[name=photo]').forEach(el=>el.onchange=()=>document.querySelector('#hero').src=el.previousElementSibling.src);
const select=document.querySelector('[name=placement]');
if(select)select.onchange=()=>document.querySelector('#duration').hidden=select.value==='story';
