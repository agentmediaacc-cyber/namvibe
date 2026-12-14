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
  var stream = null, running = false, challenge = null, objectSent = false;
  var streak = 0, streakStep = null, lastInference = 0, latestPose = null;
  var baseline = null, movementStarted = 0, peakDelta = 0, maxSupport = 0, sampleCount = 0;
  var REQUIRED_CENTER_FRAMES = 5, REQUIRED_MOTION_FRAMES = 4, MIN_CONFIDENCE = 0.6;

  function csrfToken() { var el = document.querySelector('meta[name="csrf-token"]'); return el ? el.getAttribute("content") : ""; }
  function status(text, kind) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.classList.remove("is-error", "is-ok");
    if (kind) statusEl.classList.add("is-" + kind);
  }
  function stopCamera() {
    running = false;
    if (stream) { stream.getTracks().forEach(function (track) { track.stop(); }); stream = null; }
    baseline = null; latestPose = null;
    if (window.NamVibeLocalLandmarker && window.NamVibeLocalLandmarker.dispose) window.NamVibeLocalLandmarker.dispose();
  }
  function resetMotion() { streak = 0; streakStep = null; movementStarted = 0; peakDelta = 0; maxSupport = 0; sampleCount = 0; }
  function postEvidence(action, evidence) {
    return fetch("/auth/register/human/challenge", {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
      credentials: "same-origin",
      body: JSON.stringify({ action: action, challenge_nonce: challenge.challenge_nonce,
        step_index: challenge.step_index, evidence: evidence || {} })
    }).then(function (res) { return res.json().then(function (body) { return { status: res.status, body: body }; }); });
  }
  function uploadCenterSnapshot() {
    var canvas = document.createElement("canvas");
    canvas.width = 640; canvas.height = 480;
    var ctx = canvas.getContext("2d", { alpha: false }); ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (blob) {
        if (!blob) { reject(new Error("Could not capture the private security photo.")); return; }
        var data = new FormData(); data.append("evidence_type", "center");
        data.append("challenge_nonce", challenge.challenge_nonce); data.append("snapshot", blob, "center.jpg");
        fetch("/auth/register/human/evidence", { method: "POST", headers: { "X-CSRF-Token": csrfToken() },
          credentials: "same-origin", body: data
        }).then(function (res) { return res.json().then(function (body) { return { status: res.status, body: body }; }); })
          .then(function (result) { if (result.body.ok) resolve(result.body); else reject(new Error(result.body.error || "Security photo upload failed.")); })
          .catch(reject);
      }, "image/jpeg", 0.84);
    });
  }
  function applyActionResult(result) {
    if (result.body.ok && result.body.pending_evidence_type === "center") {
      status("Face locked — capturing private security photo…", "ok");
      uploadCenterSnapshot().then(function () {
        status("Front security photo captured ✓", "ok");
        setTimeout(function () { applyChallenge(result.body); }, 350);
      }).catch(function (err) { status(err.message || "Security photo upload failed. Please retry.", "error"); });
      return;
    }
    if (result.body.ok) applyChallenge(result.body);
    else { resetMotion(); status(result.body.error || "The challenge step was rejected.", "error"); }
  }
  function validFace(pose) {
    return pose && pose.faceCount === 1 && pose.landmarksPresent === true &&
      pose.leftEyeVisible === true && pose.rightEyeVisible === true && pose.confidence >= MIN_CONFIDENCE;
  }
  function drawObjectChallenge() {
    if (!objectGrid || !challenge || challenge.step !== "OBJECT") return;
    objectGrid.innerHTML = ""; objectGrid.hidden = false;
    ["circle", "triangle", "square", "star", "diamond", "heart", "hexagon", "pentagon"].sort(function () { return Math.random() - 0.5; }).forEach(function (shape) {
      var button = document.createElement("button"); button.type = "button";
      button.className = "shape-target shape-target--" + shape; button.setAttribute("aria-label", "Tap the " + shape);
      button.addEventListener("click", function () {
        if (objectSent) return; objectSent = true;
        postEvidence("OBJECT", { detector: "local_landmarker", object: shape }).then(function (result) {
          if (result.body.ok) applyChallenge(result.body);
          else { objectSent = false; status(result.body.error || "That was not the requested shape. Try again.", "error"); }
        }).catch(function () { objectSent = false; status("Could not submit the challenge.", "error"); });
      });
      objectGrid.appendChild(button);
    });
  }
  function applyChallenge(next) {
    challenge = next; resetMotion();
    if (progress && challenge.step_count) {
      progress.textContent = "Step " + Math.min(challenge.step_index + 1, challenge.step_count) + " of " + challenge.step_count;
      if (progressBar) progressBar.style.width = Math.min(100, (challenge.step_index / challenge.step_count) * 100) + "%";
    }
    if (challenge.human_passed || challenge.status === "passed") {
      status("Human verified ✓", "ok"); stopCamera();
      setTimeout(function () { window.location.href = "/auth/verify"; }, 700); return;
    }
    if (challenge.status !== "pending") { status("This verification attempt has ended. Please retry.", "error"); stopCamera(); return; }
    if (challenge.step === "RECENTER") status("Return to the center and hold still.", "");
    else if (challenge.step === "TURN_LEFT" || challenge.step === "TURN_RIGHT") status(challenge.instruction + " — tracking movement…", "");
    else status(challenge.instruction || "Follow the instruction on screen.", "");
    objectSent = false; drawObjectChallenge();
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
  async function loop() {
    if (!running || !challenge || challenge.step === "OBJECT") return;
    var now = performance.now();
    if (now - lastInference < 80) { window.setTimeout(loop, 30); return; }
    lastInference = now;
    var pose;
    try { pose = window.NamVibeLocalLandmarker.analyze(video, Math.floor(now)); }
    catch (e) { status("Local human verification stopped. Please retry.", "error"); stopCamera(); return; }
    latestPose = pose;
    if (pose.faceCount === 0) { resetMotion(); status("Position your face inside the frame.", ""); }
    else if (pose.faceCount > 1) { resetMotion(); status("Only one person can be in the camera.", "error"); }
    else if (!validFace(pose)) { resetMotion(); status("Keep your eyes and face visible in the frame.", ""); }
    else {
      var movement = baseline ? window.NamVibeLandmarkGeometry.compareToBaseline(pose, baseline) : null;
      var qualifies = false;
      if (challenge.step === "CENTER") qualifies = pose.centered && Math.abs(pose.yaw) <= 0.14;
      else if (challenge.step === "RECENTER") qualifies = pose.centered && movement && Math.abs(movement.deltaYaw) <= 0.14 && movement.continuity;
      else if (challenge.step === "TURN_LEFT" || challenge.step === "TURN_RIGHT") {
        qualifies = movement && movement.continuity && movement.direction === challenge.step.replace("TURN_", "") && movement.supportingSignals >= 2;
        if (qualifies) { peakDelta = movement.deltaYaw; maxSupport = Math.max(maxSupport, movement.supportingSignals); sampleCount++; if (!movementStarted) movementStarted = performance.now(); }
        else { streak = 0; sampleCount = 0; movementStarted = 0; peakDelta = 0; maxSupport = 0; }
      }
      if (streakStep !== challenge.step) { streakStep = challenge.step; streak = 0; }
      if (qualifies) streak++; else if (challenge.step !== "TURN_LEFT" && challenge.step !== "TURN_RIGHT") streak = 0;
      status(qualifies ? (challenge.step === "CENTER" ? "Hold still — scanning…" : "Hold…") : (challenge.instruction || "Follow the instruction."), qualifies ? "ok" : "");
      var needed = challenge.step === "CENTER" ? REQUIRED_CENTER_FRAMES : REQUIRED_MOTION_FRAMES;
      if (streak >= needed) {
        if (challenge.step === "CENTER") baseline = pose;
        var result = await postEvidence(challenge.step, evidenceFor(challenge.step, pose, movement || { deltaYaw: 0 }));
        applyActionResult(result);
      }
    }
    window.setTimeout(loop, 30);
  }
  function getCamera() { return navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }, audio: false }).then(function (s) { stream = s; video.srcObject = s; }); }
  function initialize() {
    submitBtn.disabled = true; retryBtn.hidden = true; status("Initializing secure scan…", "");
    if (!window.NamVibeLocalLandmarker || !window.NamVibeLocalLandmarker.initialize) throw new Error("Local face-landmark engine is not available.");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("Camera is not supported on this browser.");
    return Promise.all([window.NamVibeLocalLandmarker.initialize(), getCamera()]).then(function () {
      status("Camera ready — approve the private snapshot notice to begin.", "ok");
      submitBtn.disabled = !evidenceConsent || !evidenceConsent.checked;
    });
  }
  function startChallenge() {
    submitBtn.disabled = true; status("Starting secure human challenge…", "");
    fetch("/auth/register/human/submit", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() }, credentials: "same-origin", body: "{}" })
      .then(function (res) { return res.json(); }).then(function (body) { if (!body.ok || !body.challenge) throw new Error(body.error || "Challenge unavailable"); running = true; applyChallenge(body.challenge); loop(); })
      .catch(function (err) { status(err.message || "Could not start human verification.", "error"); submitBtn.disabled = false; });
  }
  function retry() { stopCamera(); initialize().catch(function (err) { status(err.message, "error"); retryBtn.hidden = false; }); }
  if (submitBtn) submitBtn.addEventListener("click", startChallenge);
  if (evidenceConsent) evidenceConsent.addEventListener("change", function () { submitBtn.disabled = !evidenceConsent.checked; });
  if (retryBtn) retryBtn.addEventListener("click", retry);
  initialize().catch(function (err) { status(err.message || "Human verification could not start. Please retry.", "error"); retryBtn.hidden = false; });
  window.addEventListener("pagehide", stopCamera); window.addEventListener("beforeunload", stopCamera);
})();
