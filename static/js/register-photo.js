// Quality guidance only. The profile photo still goes through private review.
(() => {
  const input = document.getElementById('photo-input');
  const preview = document.getElementById('photo-preview');
  const submit = document.getElementById('use-photo');
  const accept = document.getElementById('accept-photo');
  const form = input.form;
  let revision = 0, url;
  function ready(message) {
    preview.querySelector('span').textContent = message;
    submit.disabled = false;
    accept.value = '1';
  }
  input.addEventListener('change', async () => {
    const request = ++revision;
    if(url) URL.revokeObjectURL(url);
    submit.disabled = true;
    accept.value = '0';
    const file = input.files[0];
    if(!file || file.size > 10*1024*1024 || !['image/jpeg','image/png','image/webp'].includes(file.type)){
      preview.textContent='Choose a JPEG, PNG or WebP up to 10 MB.';
      return;
    }
    const img = new Image(), note = document.createElement('span');
    img.alt = 'Your selected profile photo';
    img.src = url = URL.createObjectURL(file);
    note.textContent = 'Checking photo on this device…';
    preview.replaceChildren(img,note);
    try { await img.decode(); }
    catch { if(request===revision) preview.textContent='Unable to open this image. Choose another.'; return; }
    if(request!==revision)return;
    if(Math.min(img.naturalWidth,img.naturalHeight)<160 || Math.max(img.naturalWidth,img.naturalHeight)>5000){
      note.textContent='Choose a photo between 160 and 5000 pixels on each side.';
      return;
    }
    try {
      const model = window.NamVibeLocalLandmarker;
      await model.initialize();
      if(request!==revision)return;
      const canvas=document.createElement('canvas');
      const scale=Math.min(1,800/Math.max(img.naturalWidth,img.naturalHeight));
      canvas.width=Math.round(img.naturalWidth*scale);
      canvas.height=Math.round(img.naturalHeight*scale);
      canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);
      const pose=model.analyze(canvas,Math.floor(performance.now()));
      model.dispose();
      if(!pose.faceCount) note.textContent='No face found. Tap to choose a brighter, front-facing photo.';
      else if(pose.faceCount>1) note.textContent='Multiple faces found. Tap to choose a photo of just you.';
      else if(!pose.landmarksPresent||pose.faceSizeRatio<0.16) note.textContent='Tap to choose a closer photo with both eyes visible.';
      else ready('One face detected. Ready for private review.');
    } catch {
      if(request===revision)ready('Automatic preview check unavailable. Your photo will need manual review.');
    }
  });
  form.addEventListener('submit',event=>{
    if(submit.disabled || accept.value!=='1')return event.preventDefault();
    submit.disabled=true;
    submit.textContent='Saving your profile…';
  });
})();
