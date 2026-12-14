const photos=document.querySelectorAll('.thumbs button');
photos.forEach((el,i)=>el.onclick=()=>{
 document.querySelector('#hero').src=el.querySelector('img').src;
 photos.forEach(x=>x.setAttribute('aria-pressed',String(x===el)));
 const cover=document.querySelector('[name=cover]');
 if(cover)cover.value=i;
});
const choices=document.querySelectorAll('.choice');
choices.forEach(el=>el.onclick=()=>{
 choices.forEach(x=>x.setAttribute('aria-pressed',String(x===el)));
 document.querySelector('[role=status]').textContent='Your practice reply: “'+el.textContent+'! What would you choose?” Nothing was sent.';
});
