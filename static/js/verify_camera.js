/* First-party NamVibe human challenge. Camera inference stays in-browser;
 * only bounded challenge summaries and one approved frontal snapshot leave it.
 */
(function () {
  "use strict";
  var video = document.getElementById("camera-view");
  var statusEl = document.getElementById("camera-status");
  var submitBtn = document.getElementById("btn-human-submit");
  var retryBtn = document.getElementById("btn-camera-retry");
  var objectGrid = document.getElementById("object-grid");
  var evidenceConsent = document.getElementById("human-evidence-consent");
  var progressBar = document.getElementById("challenge-progress-bar");
  var progress = document.getElementById("challenge-progress");
  var stream = null, running = false, challenge = null;
  var streak = 0;
  var baseline = null, movementStarted = 0, peakDelta = 0, maxSupport = 0, sampleCount = 0;
  var MIN_CONFIDENCE = 0.70;

  function csrfToken() { var el = document.querySelector('meta[name="csrf-token"]'); return el ? el.getAttribute("content") : ""; }
  function status(text, kind) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.classList.remove("is-error", "is-ok");
    if (kind) statusEl.classList.add("is-" + kind);
  }
  function resetMotion() { streak=movementStarted=peakDelta=maxSupport=sampleCount=0; }
  const stage = video.closest('.camera-stage');
  const stopBtn = document.getElementById('btn-camera-stop');
  const consentRow = evidenceConsent.closest('label');
  let generation = 0, lastVideoTime = -1, changedAt = 0, turnStarted = 0;
  let requestController;
  function release() {
    if (stream) stream.getTracks().forEach(t => t.stop());
    stream = null;
    video.srcObject = null;
    stage.classList.remove('detected');
    stopBtn.hidden = true;
    window.NamVibeLocalLandmarker?.dispose();
  }
  function halt(message) {
    generation++;
    running = false;
    requestController?.abort();
    release();
    resetMotion();
    challenge = baseline = null;
    evidenceConsent.checked = false;
    consentRow.hidden = false;
    objectGrid.hidden = true;
    retryBtn.hidden = false;
    retryBtn.disabled = true;
    submitBtn.hidden = true;
    progress.textContent = 'Confirm the photo notice to try again.';
    status(message, 'error');
  }
  function syncControls() {
    submitBtn.disabled = retryBtn.disabled = running || !evidenceConsent.checked;
  }
  async function send(path, body) {
    const headers = {'X-CSRF-Token':csrfToken()};
    if (!(body instanceof FormData)) {
      headers['Content-Type']='application/json';
      body=JSON.stringify(body);
    }
    const controller = requestController = new AbortController();
    const timeout=setTimeout(()=>controller.abort(),20000);
    try {
      const res=await fetch('/auth/register/human/'+path,{method:'POST',headers,body,
        credentials:'same-origin',signal:controller.signal});
      const data=await res.json();
      if(!res.ok || !data.ok) throw new Error(data.error || 'Check interrupted. Please retry.');
      return data;
    } catch(e) {
      if (e instanceof TypeError || e.name==='AbortError' || e instanceof SyntaxError)
        throw new Error('Connection interrupted. Check your signal and retry.');
      throw e;
    } finally { clearTimeout(timeout); }
  }
  function postEvidence(action,evidence) {
    return send('challenge',{action,evidence,challenge_nonce:challenge.challenge_nonce,step_index:challenge.step_index});
  }
  function capture() {
    const c=document.createElement('canvas');
    const scale=Math.min(1,640/Math.max(video.videoWidth,video.videoHeight));
    c.width=Math.round(video.videoWidth*scale);
    c.height=Math.round(video.videoHeight*scale);
    c.getContext('2d',{alpha:false}).drawImage(video,0,0,c.width,c.height);
    return new Promise(resolve=>c.toBlob(resolve,'image/jpeg',0.84));
  }
  async function upload(blob) {
    if (!blob) throw new Error('No photo captured. Please try again.');
    const data=new FormData();
    data.append('challenge_nonce',challenge.challenge_nonce);
    data.append('evidence_type','center');
    data.append('snapshot',blob,'center.jpg');
    await send('evidence',data);
  }
  function applyChallenge(next,run) {
    challenge=next;
    resetMotion();
    stage.classList.remove('detected');
    if(next.human_passed || next.status==='passed'){
      running=false;
      release();
      objectGrid.hidden=true;
      status('Camera check complete','ok');
      progress.textContent='Opening account review…';
      progressBar.style.width='100%';
      setTimeout(()=>location.replace('/auth/verify'),500);
      return;
    }
    if(next.status!=='pending'||!next.step) throw new Error('This attempt ended. Please retry.');
    progress.textContent='Step '+(next.step_index+1)+' of '+next.step_count;
    progressBar.style.width=(next.step_index/next.step_count*100)+'%';
    turnStarted=performance.now();
    status(next.step==='TURN_LEFT'?'Turn your head right →':next.step==='TURN_RIGHT'?'← Turn your head left':next.instruction,'');
    if(next.step!=='OBJECT') return;
    release();
    objectGrid.replaceChildren();
    objectGrid.hidden=false;
    stage.classList.add('shapes');
    let sent=false;
    for(const shape of ['circle','triangle','square','star','diamond','heart','hexagon','pentagon'].sort(()=>Math.random()-.5)) {
      const button=document.createElement('button');
      button.type='button';
      button.className='shape-target shape-target--'+shape;
      button.setAttribute('aria-label','Tap the '+shape);
      button.onclick=async()=>{
        if(sent || generation!==run)return;
        sent=true;
        try {
          const result=await postEvidence('OBJECT',{detector:'local_landmarker',object:shape});
          if(run===generation)applyChallenge(result,run);
        } catch(e) {
          if(run!==generation)return;
          if(e.message.includes('did not satisfy')){
            sent=false;
            status('Try again. '+challenge.instruction,'error');
          } else halt(e.message);
        }
      };
      objectGrid.appendChild(button);
    }
    objectGrid.scrollIntoView({block:'center'});
  }
  function validFace(pose) {
    return pose && pose.faceCount === 1 && pose.landmarksPresent === true &&
      pose.leftEyeVisible === true && pose.rightEyeVisible === true && pose.confidence >= MIN_CONFIDENCE;
  }
  function evidenceFor(step, pose, movement) {
    if (step === "CENTER") return { detector: "local_landmarker", face_count: 1, centered: pose.centered,
      yaw: Math.max(-1, Math.min(1, pose.yaw)), consecutive_frames: streak,
      landmarks_present: pose.landmarksPresent, confidence: pose.confidence };
    if (step === "RECENTER") return { detector: "local_landmarker", face_count: 1, centered: pose.centered,
      delta_yaw: movement.deltaYaw, consecutive_frames: streak, landmarks_present: pose.landmarksPresent, confidence: pose.confidence };
    return { detector: "local_landmarker", face_count: 1, baseline_yaw: Math.max(-1, Math.min(1, baseline.yaw)),
      peak_yaw_delta: Math.max(-1.25, Math.min(1.25, peakDelta)), supporting_signals: maxSupport,
      valid_frame_count: sampleCount, duration_ms: Math.max(0, Math.min(2500, performance.now() - movementStarted)),
      landmarks_present: pose.landmarksPresent, confidence: pose.confidence };
  }
  function guidance(pose) {
    if (!pose.faceCount) return 'No face detected. Look at the camera in good light.';
    if (pose.faceCount>1) return 'Only one face should be visible.';
    if (!validFace(pose)) return 'Keep your eyes and face visible.';
    if (pose.faceSizeRatio<0.22) return 'Face detected. Move closer.';
    if (pose.faceSizeRatio>0.86) return 'Face detected. Move back slightly.';
    if (!pose.centered) return 'Move your face into the oval.';
    return '';
  }
  async function scan(run) {
    while (generation===run && running && challenge.step!=='OBJECT') {
      await new Promise(resolve=>setTimeout(resolve,95));
      if(run!==generation)return;
      const now=performance.now();
      if (video.readyState<2 || video.currentTime===lastVideoTime) {
        if(now-changedAt>5500) throw new Error('Camera paused. Reopen this page in Safari or Chrome.');
        continue;
      }
      changedAt=now;
      lastVideoTime=video.currentTime;
      stage.classList.toggle('portrait',video.videoHeight>video.videoWidth);
      const pose=window.NamVibeLocalLandmarker.analyze(video,Math.floor(now));
      const hint=guidance(pose);
      stage.classList.toggle('detected',!hint);
      const step=challenge.step;
      const turning=step==='TURN_LEFT'||step==='TURN_RIGHT';
      const pending=challenge.pending_evidence_type==='center';
      if (turning && !pending && now-turnStarted>10500)
        throw new Error('Turn timed out. Retry and follow the arrow as soon as it appears.');
      if (hint) { resetMotion();status(hint,'');continue; }
      if (step==='CENTER'||pending||!baseline) {
        if(Math.abs(pose.yaw)>0.14){resetMotion();status('Look straight ahead.','');continue;}
        status('Face detected · Hold still','ok');
        if(++streak<5)continue;
        baseline=pose;
        if (step!=='CENTER'&&!pending){resetMotion();continue;}
        status('Saving your private photo…','ok');
        const blob=await capture();
        if(run!==generation)return;
        const next=pending ? challenge : await postEvidence('CENTER',evidenceFor('CENTER',pose,null));
        if(run!==generation)return;
        if(next.pending_evidence_type!=='center')throw new Error('Unexpected photo step. Retry.');
        await upload(blob);
        if(run!==generation)return;
        applyChallenge({...next,pending_evidence_type:null},run);
        continue;
      }
      const movement=window.NamVibeLandmarkGeometry.compareToBaseline(pose,baseline);
      if(step==='RECENTER'){
        if(!movement.continuity||Math.abs(movement.deltaYaw)>0.14){
          resetMotion();status('Return to the center.','');continue;
        }
        status('Centered · Hold still','ok');
        if(++streak<4)continue;
      } else if(turning) {
        // Video is mirrored. Raw image-left appears on the right of the preview.
        const expected=step.slice(5);
        if(!movement.continuity || movement.direction!==expected || movement.supportingSignals<2){
          resetMotion();
          status(expected==='LEFT'?'Turn your head right →':'← Turn your head left','');
          continue;
        }
        if(!movementStarted)movementStarted=now;
        if(now-movementStarted>2500){resetMotion();continue;}
        if(Math.abs(movement.deltaYaw)>Math.abs(peakDelta))peakDelta=movement.deltaYaw;
        maxSupport=Math.max(maxSupport,movement.supportingSignals);
        status('Turn detected · Hold still','ok');
        if(++sampleCount<4 || now-movementStarted<250) continue;
      } else throw new Error('Unknown step. Retry.');
      const result=await postEvidence(step,evidenceFor(step,pose,movement));
      if(run!==generation)return;
      applyChallenge(result,run);
    }
  }
  async function start() {
    if(running || !evidenceConsent.checked)return;
    const run=++generation;
    running=true;
    stage.classList.remove('shapes','detected');
    objectGrid.hidden=submitBtn.hidden=retryBtn.hidden=consentRow.hidden=true;
    stopBtn.hidden=false;
    progress.textContent='Preparing the camera…';
    progressBar.style.width='0%';
    stage.scrollIntoView({block:'center'});
    status('Allow access to the front camera.','');
    try {
      if(!navigator.mediaDevices?.getUserMedia)throw new Error('Open this page directly in Safari or Chrome.');
      const source=await navigator.mediaDevices.getUserMedia({video:{width:{ideal:640},height:{ideal:480},facingMode:'user'},audio:false});
      if(run!==generation){source.getTracks().forEach(t=>t.stop());return;}
      stream=source;
      video.srcObject=source;
      video.muted=true;
      source.getVideoTracks()[0].onended=()=>{if(run===generation&&stream===source)halt('Camera disconnected.');};
      await Promise.race([video.play(),new Promise((_,reject)=>setTimeout(()=>reject(new Error('Camera did not start. Close other camera apps and retry.')),12000))]);
      if(run!==generation)return;
      status('Loading face detection…','');
      progress.textContent='The first load can take a moment.';
      try {await Promise.race([window.NamVibeLocalLandmarker.initialize(),new Promise((_,reject)=>setTimeout(()=>reject(new Error('Timeout')),60000))]);}
      catch {throw new Error('Face detection could not load. Check your connection and retry.');}
      if(run!==generation)return;
      status('Starting check…','');
      const data=await send('submit',{});
      if(run!==generation)return;
      if(data.state==='passed'){location.replace('/auth/verify');return;}
      if(!data.challenge)throw new Error('Camera check unavailable. Please retry.');
      applyChallenge(data.challenge,run);
      lastVideoTime=-1;
      changedAt=performance.now();
      await scan(run);
    } catch(e) {
      if(run===generation)halt(e.name==='NotAllowedError'?'Allow camera access in browser settings and retry.':
        e.name==='NotReadableError'?'Close other camera apps and retry.':e.message||'Camera interrupted. Retry.');
    }
  }
  evidenceConsent.onchange=syncControls;
  retryBtn.onclick=submitBtn.onclick=start;
  stopBtn.onclick=()=>halt('Camera stopped.');
  window.addEventListener('pagehide',()=>{if(running)halt('Camera stopped.');});
  document.addEventListener('visibilitychange',()=>{if(document.hidden && running && stream)halt('Camera paused while away.');});
  syncControls();
})();
