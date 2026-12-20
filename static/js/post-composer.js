(function () {
  'use strict';
  const form = document.getElementById('composer-form');
  const input = form.querySelector('#media-input');
  const stage = form.querySelector('#media-preview');
  const strip = form.querySelector('#post-strip');
  const tools = form.querySelector('#post-tools');
  const status = form.querySelector('#post-status');
  const edit = form.querySelector('#post-photo-edit');
  const headers = {'X-CSRF-Token': document.querySelector('meta[name="csrf-token"]').content};
  const caption=form.querySelector('#composer-content');
  const creative=form.querySelector('#nv-creative-panel');
  const count=form.querySelector('#nv-compose-count');
  const choices={emoji:['😀','😂','😍','🥰','🔥','❤️','🙌','🎉','😎','💯','✨','🇳🇦','💃','🎶','🌍','🙏'],feeling:['😊 Feeling happy','❤️ Feeling loved','😌 Feeling relaxed','💪 Feeling motivated','🎉 Feeling excited','😔 Feeling sad','🙏 Feeling grateful'],activity:['🎵 Listening to music','🍽️ Eating','✈️ Travelling','🎮 Gaming','📚 Studying','🏋️ Working out','🎬 Watching a movie','🎉 Celebrating'],style:['✨','★','♡','•','—','✦','❝','❞']};
  function updateCount(){count.textContent=caption.value.length+' characters';}
  caption.addEventListener('input',updateCount);updateCount();
  form.querySelectorAll('[data-creative]').forEach(button=>button.addEventListener('click',()=>{
    const kind=button.dataset.creative;
    if(!creative.hidden&&creative.dataset.kind===kind){creative.hidden=true;button.setAttribute('aria-expanded','false');return;}
    form.querySelectorAll('[data-creative]').forEach(b=>b.setAttribute('aria-expanded',String(b===button)));
    creative.dataset.kind=kind;creative.hidden=false;creative.replaceChildren();
    const ideas=kind==='caption'?(caption.value.trim()?['A little moment worth sharing: '+caption.value.trim(),caption.value.trim()+' ✨','What do you think? '+caption.value.trim()]:['Making memories, one moment at a time. ✨','Good vibes and new beginnings.','A little piece of my day.','What is everyone up to today?','Grateful for the little things.']):choices[kind];
    ideas.forEach(value=>{const option=document.createElement('button');option.type='button';option.textContent=value;option.addEventListener('click',()=>{const start=caption.selectionStart,end=caption.selectionEnd;if(kind==='caption'){caption.value=value;}else caption.setRangeText(value+(kind==='feeling'||kind==='activity'?'\n':''),start,end,'end');caption.dispatchEvent(new Event('input'));caption.focus();if(kind!=='emoji'){creative.hidden=true;button.setAttribute('aria-expanded','false');}});creative.append(option);});
  }));
  const items = [];
  let selected = 0;
  let busy = false;
  let key = crypto.randomUUID();

  function media(item, thumb) {
    const video = item.file.type.startsWith('video/');
    const el = document.createElement(video ? 'video' : 'img');
    if (video) {
      el.playsInline = true; el.setAttribute("controlslist","nofullscreen");
      el.controls = !thumb;
      el.muted = thumb;
      el.preload = 'metadata';
    } else el.alt = thumb ? '' : item.file.name;
    el.src = item.url;
    return el;
  }
  const cardCanvas=form.querySelector('#nv-card-preview');
  const cardTheme=form.querySelector('#nv-card-theme');
  const cardSticker=form.querySelector('#nv-card-sticker');
  const themes={berry:['#702050','#d34276'],ocean:['#064b80','#087b91'],sunset:['#8c284b','#c75b21'],forest:['#124638','#397444'],night:['#14192f','#39305d']};
  function drawCard(){
    const ctx=cardCanvas.getContext('2d'),g=ctx.createLinearGradient(0,0,1080,1080);
    themes[cardTheme.value].forEach((c,i)=>g.addColorStop(i,c));ctx.fillStyle=g;ctx.fillRect(0,0,1080,1080);
    ctx.fillStyle='#fff';ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='bold 58px sans-serif';
    const text=caption.value.trim()||'Your words here';let lines=[],line='';
    for(const word of text.split(/\s+/)){if(ctx.measureText(word).width>900)return false;const next=line?line+' '+word:word;if(ctx.measureText(next).width>900){lines.push(line);line=word;}else line=next;}
    if(line)lines.push(line);if(lines.length>10)return false;
    lines.forEach((l,i)=>ctx.fillText(l,540,540+(i-(lines.length-1)/2)*76));
    if(cardSticker.value){ctx.font='100px sans-serif';ctx.fillText(cardSticker.value,540,100);}
    return true;
  }
  const addCard=form.querySelector('#nv-card-add');
  function refreshCard(){const valid=drawCard();addCard.disabled=!valid||!caption.value.trim()||items.length>=10;}
  [cardTheme,cardSticker].forEach(el=>el.addEventListener('change',refreshCard));caption.addEventListener('input',refreshCard);
  form.querySelector('.nv-text-card').addEventListener('toggle',refreshCard);
  addCard.onclick=async()=>{if(!drawCard()||!caption.value.trim()||items.length>=10)return;addCard.disabled=true;const blob=await new Promise(r=>cardCanvas.toBlob(r,'image/jpeg',.92));if(blob&&items.length<10){const file=new File([blob],'namvibe-text-card.jpg',{type:'image/jpeg'});items.push({file,url:URL.createObjectURL(file)});selected=items.length-1;render();status.textContent='Text card added. Your original caption is preserved.';}refreshCard();};
  const collage=form.querySelector('#post-collage');
  collage.onclick=async()=>{
    const photos=items.filter(i=>['image/jpeg','image/png','image/webp'].includes(i.file.type)).slice(0,4);
    if(photos.length<2||items.length>=10)return;
    collage.disabled=true;
    try{
      const canvas=document.createElement('canvas');canvas.width=1080;canvas.height=1080;
      const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,1080,1080);
      const cols=2,rows=Math.ceil(photos.length/2),w=540,h=1080/rows;
      for(let i=0;i<photos.length;i++){
        const img=new Image();img.src=photos[i].url;await img.decode();
        const x=i%cols*w+6,y=Math.floor(i/cols)*h+6,tw=w-12,th=h-12;
        const scale=Math.max(tw/img.naturalWidth,th/img.naturalHeight);
        const sw=tw/scale,sh=th/scale;
        ctx.drawImage(img,(img.naturalWidth-sw)/2,(img.naturalHeight-sh)/2,sw,sh,x,y,tw,th);
      }
      const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',.9));
      if(!blob)throw Error();
      const file=new File([blob],'namvibe-collage.jpg',{type:'image/jpeg'});
      items.push({file,url:URL.createObjectURL(file)});selected=items.length-1;render();
      status.textContent='Collage added. Original photos kept; remove any you do not want to share.';
    }catch{status.textContent='Could not create collage. Try different photos.';}finally{collage.disabled=false;}
  };
  function render() {
    collage.hidden=items.filter(i=>['image/jpeg','image/png','image/webp'].includes(i.file.type)).length<2||items.length>=10;
    stage.replaceChildren();
    strip.replaceChildren();
    const item = items[selected];
    stage.hidden = tools.hidden = !item;
    form.querySelector('[data-testid=composer-draft]').hidden = !!item;
    if (!item) return;
    stage.append(media(item, false));
    items.forEach((entry, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('aria-label', 'Preview item ' + (index + 1));
      button.setAttribute('aria-pressed', String(index === selected));
      button.append(media(entry, true));
      button.onclick = () => { selected = index; render(); };
      strip.append(button);
    });
    tools.querySelector('#post-position').textContent = (selected + 1) + ' / ' + items.length;
    tools.querySelector('[data-move="-1"]').disabled = selected === 0;
    tools.querySelector('[data-move="1"]').disabled = selected === items.length - 1;
    edit.hidden = !['image/jpeg','image/webp','image/png'].includes(item.file.type);
  }
  const gifInput=form.querySelector('#nv-gif-input');
  form.querySelector('#nv-add-gif').onclick=()=>gifInput.click();
  gifInput.onchange=()=>{
    const file=gifInput.files[0];gifInput.value='';
    if(!file)return;
    if(file.type!=='image/gif'||file.size>5*1024*1024||items.length>=10){status.textContent='Choose a GIF up to 5 MB, within the 10 attachment limit.';return;}
    items.push({file,url:URL.createObjectURL(file)});selected=items.length-1;render();
  };
  input.onchange = () => {
    const files = Array.from(input.files);
    input.value = '';
    if (items.length + files.length > 10) { status.textContent = 'Choose up to 10 photos and videos per post.'; return; }
    selected = files.length ? items.length : selected;
    files.forEach(file => items.push({file, url: URL.createObjectURL(file)}));
    status.textContent = '';
    render();
  };
  tools.querySelectorAll('[data-move]').forEach(button => {
    button.onclick = () => {
      const target = selected + Number(button.dataset.move);
      if (target < 0 || target >= items.length) return;
      items.splice(target, 0, items.splice(selected, 1)[0]);
      selected = target;
      render();
    };
  });
  tools.querySelector('#post-remove').onclick = () => {
    URL.revokeObjectURL(items.splice(selected, 1)[0].url);
    selected = Math.max(0, Math.min(selected, items.length - 1));
    render();
  };
  edit.onclick = async () => {
    const item = items[selected];
    try {
      const file = await window.NamVibePhotoEditor.open(item.file, {mediaType:'gallery',saveLabel:'Use this photo'});
      if (file) {
        URL.revokeObjectURL(item.url);
        item.file = file; item.url = URL.createObjectURL(file);
        render();
      }
    } catch { status.textContent = 'Could not open the photo editor.'; }
  };
  const schedule=form.querySelector('#nv-schedule-submit');
  schedule.onclick=async()=>{
    if(busy)return;
    if(items.length||form.querySelector('#poll-section').style.display!=='none'){status.textContent='Scheduling currently supports text posts only. Remove attachments and close the poll first.';return;}
    const date=new Date(form.querySelector('#nv-schedule-date').value);
    if(!caption.value.trim()||!Number.isFinite(date.getTime())||date.getTime()<=Date.now()){status.textContent='Enter a caption and choose a future date.';return;}
    busy=true;form.inert=true;
    try{
      const r=await fetch('/api/posts/schedule',{method:'POST',headers:{...headers,'Content-Type':'application/json'},body:JSON.stringify({content:caption.value,scheduled_at:date.toISOString(),visibility:form.querySelector('#composer-visibility').value,is_nsfw:form.querySelector('#composer-nsfw').checked})});
      const result=await r.json();if(!r.ok||!result.ok)throw Error(result.error||'Scheduling failed.');
      caption.value='';updateCount();status.textContent='Post scheduled for '+date.toLocaleString()+'.';form.querySelector('#nv-schedule-date').value='';
    }catch(e){status.textContent=e.message;}finally{busy=false;form.inert=false;}
  };
  const uploads = [];
  async function failed(message) {
    const pending = uploads.splice(0);
    await Promise.allSettled(pending.map(id => fetch('/api/social/media-upload/' + id, {method:'DELETE', headers})));
    busy = false; form.inert = false;
    status.textContent = message || 'Could not share. Your selection is ready to retry.';
  }
  window.postAttachments = {
    failed,
    async prepare(data) {
      if (busy) return false;
      if (!items.length && !data.content.trim() && !data.poll_data) {
        status.textContent = 'Add a caption, photo, video or poll first.'; return false;
      }
      busy = true; form.inert = true;
      data.publish_request_key = key;
      data.media_items = [];
      try {
        for (const item of items) {
          status.textContent = 'Uploading ' + (uploads.length + 1) + ' of ' + items.length + '…';
          const body = new FormData();
          body.append('media', item.file);
          body.append('destination', 'post');
          const response = await fetch('/api/social/media-upload', {method:'POST', headers, body});
          const result = await response.json();
          if (!response.ok || !result.upload_id) throw new Error(result.error || 'Upload failed.');
          uploads.push(result.upload_id);
          data.media_items.push({upload_id:result.upload_id,media_type:result.media_type});
        }
        status.textContent = 'Sharing post…';
        return true;
      } catch (error) { await failed(error.message); return false; }
    }
  };
  if (new URLSearchParams(location.search).has('media')) {
    form.querySelector('[data-testid=composer-add-media]').focus();
  }
})();
