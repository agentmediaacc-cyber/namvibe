/* NamVibe Calls JavaScript (LiveKit / WebRTC) */

(function () {
  'use strict';

  var room = null;
  var ending = false;
  var localTrack = null;
  var screenTrack = null;
  var micMuted = false;
  var videoOff = false;
  var sharing = false;
  var recording = false;
  var recordingId = null;
  var speakerOn = true;
  var callTimer = null;
  var callStarted = null;
  var timerSeconds = 0;
  var currentCallId = null;
  var callType = 'voice';
  var publishingMedia = false;
  var videoAllowed = false, outgoingVideo = null, incomingVideo = null, hideRemoteVideo = false;
  var terminalStates = ['ended', 'cancelled', 'rejected', 'missed', 'declined'];

  function csrfToken() {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : (window.csrfToken || '');
  }

  function api(url, method, body, cb) {
    var opts = {
      method: method || 'GET',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() }
    };
    if (body) opts.body = JSON.stringify(body);
    var controller = new AbortController();
    opts.signal = controller.signal;
    var timeout = setTimeout(function () { controller.abort(); }, 12000);
    fetch(url, opts)
      .then(function (r) { return r.json(); })
      .then(function (data) { if (cb) cb(data); })
      .catch(function () { if (cb) cb({ok:false,error:'Network unavailable. Please try again.'}); })
      .finally(function () { clearTimeout(timeout); });
  }

  /* ---------------------------------------------------------------- */
  /* Active call page                                                  */
  /* ---------------------------------------------------------------- */
  function initActiveCall() {
    var page = document.querySelector('[data-testid="call-active-page"]');
    if (!page) return;
    currentCallId = parseInt(page.getAttribute('data-call-id'), 10);
    callType = page.getAttribute('data-call-type') || 'voice';
    if (callType === 'voice') {
      videoOff = true;
      var videoBtns = document.querySelectorAll('#btn-switch-camera');
      videoBtns.forEach(function (b) { b.style.display = 'none'; });
    }

    videoAllowed = callType !== 'voice';
    if (window.livekitConfig && window.livekitConfig.token) {
      joinRoom(window.livekitConfig.token, window.livekitConfig.wsUrl);
    }
    var retry = document.getElementById('call-media-retry');
    if (retry) retry.addEventListener('click', function () {
      if (!room) return;
      if(videoAllowed && videoOff && !room.localParticipant.getTrackPublication('camera')) window.toggleCamera();
      else publishLocalTracks();
      recoverRemoteVideo();
      document.querySelectorAll('.call-tile video').forEach(function (v) { v.play().catch(function () {}); });
    });
    loadDevices();
    wireSocket();
    var checkingStatus = false;
    var statusPoll = setInterval(function () {
      if (checkingStatus) return;
      checkingStatus = true;
      fetch('/api/calls/' + currentCallId, {cache:'no-store'}).then(function(r){return r.json();}).then(function(d){var c=d.call || d; if (terminalStates.indexOf(c.status)>=0) { clearInterval(statusPoll); if(room) room.disconnect(); finishCall(); }}).catch(function(){}).finally(function(){ checkingStatus = false; });
    }, 3000);
    window.addEventListener('beforeunload', function () {
      if (room) room.disconnect();
    });
  }

  function recoverRemoteAudio() {
    if (!room || ending || !speakerOn || held || holdBusy) return;
    room.remoteParticipants.forEach(function (participant) {
      participant.audioTrackPublications.forEach(function (pub) {
        if (!pub.isSubscribed) pub.setSubscribed(true);
        if (pub.track) { try { attachTrack(pub.track, participant); } catch (_) { setMediaStatus("Incoming audio unavailable. Tap Speaker to retry.", false); } }
      });
    });
    room.startAudio().catch(function () { setMediaStatus('Tap Speaker to enable incoming audio', false); });
  }

  function joinRoom(token, wsUrl) {
    var LK = window.LivekitClient || window.LiveKitClient;
    if (!LK || !token || !wsUrl) { showQuality('Calling service unavailable. Reload to retry.'); return; }
    showQuality('Connecting…');
    room = new LK.Room({
      adaptiveStream: true,
      dynacast: true,
      videoCaptureDefaults: { resolution: {width: 640, height: 360, frameRate: 24} },
      audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
    });

    room
      .on(LK.RoomEvent.Reconnecting, function () { showQuality('Reconnecting…'); })
      .on(LK.RoomEvent.Reconnected, function () { outgoingVideo=null; incomingVideo=null; var prompt=document.getElementById('nv-video-request'); if(prompt) prompt.hidden=true; recoverRemoteAudio(); applyLowData(); showQuality(room.remoteParticipants.size ? 'Connected' : 'Waiting for the other member…'); })
      .on(LK.RoomEvent.AudioPlaybackStatusChanged, function () {
        if (speakerOn && !room.canPlaybackAudio) setMediaStatus('Tap Speaker to enable incoming audio', false);
      })
      .on(LK.RoomEvent.DataReceived, receiveVideoRequest)
      .on(LK.RoomEvent.TrackSubscribed, function (track, publication, participant) {
        attachTrack(track, participant);
        if (lowData) applyLowData();
      })
      .on(LK.RoomEvent.TrackUnsubscribed, function (track, publication, participant) {
        detachTrack(track);
        if (track.kind === 'video') setCameraTile(participant, false);
      })
      .on(LK.RoomEvent.TrackMuted, function (publication, participant) {
        if (publication.kind === 'video') setCameraTile(participant, false);
      })
      .on(LK.RoomEvent.TrackUnmuted, function (publication, participant) {
        if (publication.kind === 'video' && publication.track) {
          attachTrack(publication.track, participant);
          setCameraTile(participant, true);
        }
      })
      .on(LK.RoomEvent.ParticipantConnected, function (p) { ensureParticipantTile(p); startTimer(); showQuality('Connected'); })
      .on(LK.RoomEvent.ParticipantDisconnected, function (p) { removeParticipantTile(p); if (!room.remoteParticipants.size) { stopTimer(); showQuality('Waiting for the other member…'); } })
      .on(LK.RoomEvent.Disconnected, function () { if (!ending) showQuality('Disconnected — reload to reconnect'); })
      .on(LK.RoomEvent.ConnectionQualityChanged, function (quality, p) {
        if (!p || !room.remoteParticipants.size || ending) return;
        var rank = {excellent:4,good:3,poor:1,lost:0};
        var qualities = [room.localParticipant].concat(Array.from(room.remoteParticipants.values())).map(function(member){return member.connectionQuality;}).filter(function(q){return Object.prototype.hasOwnProperty.call(rank,q);});
        if (qualities.length) updateQuality(qualities.reduce(function(a,b){return rank[a]<=rank[b]?a:b;}));
      })
      .on(LK.RoomEvent.ActiveSpeakersChanged, function (speakers) {
        var voiceIdentity = document.querySelector('.nv-voice-identity');
        if (voiceIdentity) voiceIdentity.classList.toggle('is-speaking', !!(speakers && speakers.some(function (p) { return !p.isLocal; })));
        if (!speakers || !speakers.length) return;
        var p = speakers[0];
        if (p.isLocal) {
          updateSpeakerUI(true);
        } else {
          updateSpeakerUI(false);
        }
      });

    room.connect(wsUrl, token).then(function () {
      if (ending) { room.disconnect(); return; }
      showQuality(room.remoteParticipants.size ? 'Connected' : 'Ringing · waiting for answer');
      room.remoteParticipants.forEach(function (p) { ensureParticipantTile(p); startTimer(); });
      recoverRemoteAudio();
      recoverRemoteVideo();
      var audioWatch = setInterval(function () {
        if (ending || !room || room.state === 'disconnected') { clearInterval(audioWatch); return; }
        if (room.state !== 'connected') return;
        recoverRemoteVideo();
        var diag=document.getElementById('nv-media-diagnostics');if(diag && diag.parentElement.open)window.inspectCallMedia();
        if (held || holdBusy || !speakerOn) return;
        room.remoteParticipants.forEach(function(p) {
          p.audioTrackPublications.forEach(function(pub) {
            if (!pub.isSubscribed) pub.setSubscribed(true);
            if (pub.track) {
              try { attachTrack(pub.track,p); } catch (_) { setMediaStatus('Incoming audio unavailable. Tap Speaker to retry.',false); }
            }
          });
        });
      }, 4000);
      publishLocalTracks();
    }).catch(function (err) {
      showQuality('Connection failed — try again');
    });
  }

  function setMediaStatus(message, retry) {
    var el = document.getElementById('call-media-status');
    var btn = document.getElementById('call-media-retry');
    if (el) { el.textContent = message || ''; el.hidden = !message; }
    if (btn) btn.hidden = !retry;
  }

  async function publishLocalTracks() {
    if (!room || ending || publishingMedia || held || holdBusy) return;
    publishingMedia = true;
    var errors = [];
    setMediaStatus('Starting microphone' + (callType !== 'voice' ? ' and camera…' : '…'), false);
    try {
      if (!micMuted) {
        try { await room.localParticipant.setMicrophoneEnabled(true); }
        catch (_) { errors.push('Microphone unavailable — check browser permission'); }
      }
      if (!speakerOn) { /* preserve explicit speaker preference */ }
      else { try { await room.startAudio(); } catch (_) { errors.push('Tap Speaker to enable audio'); } }
      if (videoAllowed && !videoOff) {
        try {
          var published = await room.localParticipant.setCameraEnabled(true);
          if (published && published.track) attachLocalVideo(published.track);
          else room.localParticipant.videoTrackPublications.forEach(function (pub) { if (pub.track) attachLocalVideo(pub.track); });
        } catch (err) {
          videoOff = true;
          var cameraButton = document.getElementById('btn-toggle-video');
          if(cameraButton){cameraButton.classList.add('call-control--active');cameraButton.setAttribute('aria-pressed','false');}
          errors.push(cameraFailure(err));
        }
      }
      setMediaStatus(errors.join(' · '), errors.length > 0);
    } finally { publishingMedia = false; }
  }

  function setCameraTile(participant, visible) {
    if (!participant) return;
    var tile = participant.isLocal ? document.getElementById('participant-self') : findParticipantTile(participant.identity);
    if (!tile) return;
    var avatar = tile.querySelector('.call-tile__avatar');
    var video = tile.querySelector('.call-tile__video');
    if (avatar) avatar.style.display = visible ? 'none' : '';
    if (video) video.style.visibility = visible ? 'visible' : 'hidden';
  }

  window.inspectCallMedia = function () {
    var panel=document.getElementById('nv-media-diagnostics');
    if(!panel)return;
    if(!room){panel.textContent='Call connection not ready';return;}
    var lines=['Connection: '+room.state];
    function inspect(p,label){
      ['audio','video'].forEach(function(kind){
        var pubs=Array.from((kind==='audio'?p.audioTrackPublications:p.videoTrackPublications).values());
        if(!pubs.length){lines.push(label+' '+kind+': no published track');return;}
        pubs.forEach(function(pub){
          var t=pub.track, m=t&&t.mediaStreamTrack;
          lines.push(label+' '+kind+': '+(pub.isMuted?'muted':!t?'not attached':m?m.readyState:'track present')+(p.isLocal?'':pub.isSubscribed?' / subscribed':' / not subscribed'));
          if(t&&kind==='video')Array.from(t.attachedElements||[]).filter(function(e){return e.isConnected;}).forEach(function(e){lines.push('  Playback: '+e.videoWidth+' x '+e.videoHeight+(e.paused?' / paused':''));});
        });
      });
    }
    inspect(room.localParticipant,'My device');
    room.remoteParticipants.forEach(function(p){inspect(p,'Other device');});
    panel.textContent=lines.join('\n');
  };
  function recoverRemoteVideo() {
    if(!room || ending || !videoAllowed || hideRemoteVideo) return;
    room.remoteParticipants.forEach(function(p){
      p.videoTrackPublications.forEach(function(pub){
        if(pub.isMuted)return;
        if(!pub.isSubscribed)pub.setSubscribed(true);
        if(pub.track)attachTrack(pub.track,p);
      });
    });
  }
  function mountVideo(track, holder, participant) {
    if (!track || !holder) return;
    var existing=Array.from(track.attachedElements||[]).find(function(el){return el.parentNode===holder;});
    if(existing){if(participant)setCameraTile(participant,true);if(existing.paused)existing.play().catch(function(){});return;}
    holder.innerHTML = '';
    var el = document.createElement('video');
    // Remote audio is a separate element. Muted, inline playback works with
    // mobile autoplay policies and keeps the video inside the call surface.
    el.autoplay = true; el.muted = true; el.playsInline = true;
    el.setAttribute('playsinline', ''); el.setAttribute('webkit-playsinline', '');
    el.style.width = '100%'; el.style.height = '100%';
    holder.appendChild(el); track.attach(el);
    if (participant) setCameraTile(participant, true);
    el.play().catch(function () { setMediaStatus('Video is paused by your browser. Tap Enable media.', true); });
  }

  function attachLocalVideo(track) {
    if (!room) return;
    mountVideo(track, document.getElementById('self-video'), room.localParticipant);
  }

  function attachTrack(track, participant) {
    if (!participant) return;
    if (participant.isLocal) {
      if (track.kind === 'video') attachLocalVideo(track);
      return;
    }
    var identity = participant.identity;
    var tile = ensureParticipantTile(participant);
    if (track.kind === 'audio') {
      var existing = track.attachedElements && track.attachedElements.find(function (el) {
        return el.classList.contains('namvibe-remote-audio') && el.isConnected;
      });
      if (existing) {
        existing.muted = !speakerOn || held;
        if (speakerOn && !held && existing.paused) existing.play().catch(function () { setMediaStatus('Tap Speaker to enable incoming audio', false); });
        return;
      }
      var audioEl = document.createElement('audio');
      audioEl.autoplay = true;
      audioEl.muted = !speakerOn || held;
      audioEl.className = 'namvibe-remote-audio';
      audioEl.style.display = 'none';
      audioEl.volume = 1;
      document.body.appendChild(audioEl);
      track.attach(audioEl);
      if (speakerOn && !held) audioEl.play().catch(function () { showQuality('Tap speaker to hear the call'); });
      return;
    }
    if (track.kind === 'video' && !videoAllowed) return;
    if (track.source === 'screen_share') {
      var holder = tile.querySelector('.call-tile__video');
      if (!holder) return;
      mountVideo(track, holder, participant);
      tile.classList.add('call-tile--screenshare');
    } else if (track.kind === 'video') {
      var vHolder = tile.querySelector('.call-tile__video');
      if (!vHolder) return;
      mountVideo(track, vHolder, participant);
    }
  }

  function detachTrack(track) {
    try { track.detach().forEach(function (el) { el.remove(); }); } catch (e) { /* already detached */ }
  }

  function ensureParticipantTile(participant) {
    var grid = document.getElementById('call-grid');
    if (!grid) return null;
    var id = participant.identity;
    var existing = findParticipantTile(id);
    if (existing) return existing;

    var tile = document.createElement('div');
    tile.className = 'call-tile';
    tile.setAttribute('data-participant', id);
    tile.setAttribute('data-testid', 'participant-tile');
    var name = participant.name || id;
    tile.innerHTML =
      '<div class="call-tile__video"></div>' +
      '<div class="call-tile__avatar">' + escapeHtml((name || '?').charAt(0).toUpperCase()) + '</div>' +
      '<div class="call-tile__label">' + escapeHtml(name) + '</div>';

    var waiting = grid.querySelector('.call-tile--placeholder');
    if (waiting) waiting.remove();
    grid.appendChild(tile);
    grid.classList.remove('call-grid--single');
    return tile;
  }

  function removeParticipantTile(participant) {
    var tile = findParticipantTile(participant.identity);
    if (tile) tile.remove();
    var grid = document.getElementById('call-grid');
    if (grid && !grid.querySelector('[data-participant]')) {
      grid.classList.add('call-grid--single');
      var ph = document.createElement('div');
      ph.className = 'call-tile call-tile--placeholder';
      ph.setAttribute('data-testid', 'participant-waiting');
      ph.innerHTML = '<div class="call-tile__avatar"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6 19.8 19.8 0 0 1-3.1-8.7A2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7l.5 2.8a2 2 0 0 1-.6 2.1L7.7 10a16 16 0 0 0 6.3 6.3l1.4-1.3a2 2 0 0 1 2.1-.6l2.8.5a2 2 0 0 1 1.7 2z"/></svg></div><div class="call-tile__label">Waiting for others…</div>';
      grid.appendChild(ph);
    }
  }

  function findParticipantTile(identity) {
    return document.querySelector('[data-participant="' + CSS.escape(identity) + '"]');
  }

  function escapeHtml(text) {
    if (!text) return '';
    var d = document.createElement('div');
    d.appendChild(document.createTextNode(text));
    return d.innerHTML;
  }

  /* Timer */
  function startTimer() {
    if (ending) return;
    var quality = document.getElementById('call-quality');
    if (quality && quality.textContent.indexOf('waiting') >= 0) {
      showQuality('Connected');
    }
    if (callTimer) return;
    var el = document.getElementById('call-timer');
    if (!el) return;
    el.style.display = 'block';
    callStarted = Date.now();
    callTimer = setInterval(function () {
      timerSeconds = Math.floor((Date.now() - callStarted) / 1000);
      var m = String(Math.floor(timerSeconds / 60)).padStart(2, '0');
      var s = String(timerSeconds % 60).padStart(2, '0');
      el.textContent = m + ':' + s;
    }, 1000);
  }

  /* Quality */
  function updateQuality(q) {
    var el = document.getElementById('call-quality');
    if (!el) return;
    var labels = { excellent: 'Excellent', good: 'Good', poor: 'Poor', lost: 'Lost', error: 'Offline' };
    el.textContent = 'Connected · ' + (labels[q] || q);
    el.className = 'call-quality';
    el.dataset.signal = ({excellent:4,good:3,poor:1,lost:0,error:0})[q] || 0;
    if (q === 'poor') el.classList.add('call-quality--poor');
    if (q === 'lost' || q === 'error') el.classList.add('call-quality--bad');
  }

  function showQuality(label) {
    var el = document.getElementById('call-quality');
    if (el) { el.textContent = label || '—'; el.dataset.signal = '0'; el.className = 'call-quality'; }
  }

  function updateSpeakerUI(isLocalSpeaking) {
    var tiles = document.querySelectorAll('.call-tile');
    tiles.forEach(function (t) { t.classList.remove('call-tile--speaking'); });
    if (isLocalSpeaking) {
      var self = document.getElementById('participant-self');
      if (self) self.classList.add('call-tile--speaking');
    }
  }

  /* Controls */
  window.toggleMicrophone = async function () {
    if (!room || publishingMedia || held || holdBusy) return;
    var nextMuted = !micMuted;
    try { await room.localParticipant.setMicrophoneEnabled(!nextMuted); }
    catch (_) { setMediaStatus('Microphone change failed — check permission and retry', true); return; }
    micMuted = nextMuted;
    api('/api/calls/' + currentCallId + '/mute-audio', 'POST', { muted: micMuted });
    document.getElementById('btn-toggle-mic').classList.toggle('call-control--active', micMuted);
  };

  function sendVideoMessage(peer, type, id) {
    return room.localParticipant.publishData(new TextEncoder().encode(JSON.stringify({type:type,id:id})), {reliable:true,destinationIdentities:[peer]});
  }
  function enableVideoLayout() {
    videoAllowed = true;
    var page = document.querySelector('.call-active');
    page.classList.add('nv-video-enabled');
    document.getElementById('btn-switch-camera').style.display = '';
    room.remoteParticipants.forEach(function(p) { p.videoTrackPublications.forEach(function(pub) { if(pub.track) attachTrack(pub.track,p); }); });
  }
  var lowData = false, held = false, holdBusy = false;
  function applyLowData() {
    var LK = window.LivekitClient || window.LiveKitClient;
    if (!room || !LK || !LK.VideoQuality) return;
    room.remoteParticipants.forEach(function(p) {
      p.videoTrackPublications.forEach(function(pub) {
        if (pub.source === 'camera' && pub.setVideoQuality) pub.setVideoQuality(lowData ? LK.VideoQuality.LOW : LK.VideoQuality.HIGH);
      });
    });
  }
  window.toggleLowData = function(btn) {
    lowData = !lowData;
    applyLowData();
    btn.setAttribute('aria-pressed',String(lowData));
    btn.textContent = lowData ? 'Low data: on' : 'Low data: off';
  };
  window.chooseCallDevice = async function(kind,select) {
    if (!room || ending || !select.value) return;
    try {
      if (!await room.switchActiveDevice(kind,select.value)) throw Error('Device unavailable');
      setMediaStatus('',false);
    } catch (_) { setMediaStatus('Device switch unavailable on this browser. Use system audio settings.',false); }
  };
  function appendCallChat(name,text) {
    var log=document.getElementById('nv-call-chat-log');if(!log)return;
    var line=document.createElement('p');line.textContent=name+': '+text;log.appendChild(line);
    while(log.children.length>100)log.firstChild.remove();
    log.scrollTop=log.scrollHeight;
  }
  window.sendCallChat = async function(event) {
    event.preventDefault();
    var field=document.getElementById('nv-call-chat-input'), message=field.value.trim();
    if(!room||ending||!message||message.length>500||!room.remoteParticipants.size)return;
    try {await room.localParticipant.publishData(new TextEncoder().encode(JSON.stringify({type:'nv-chat',text:message})),{reliable:true});appendCallChat('You',message);field.value='';}
    catch(_){setMediaStatus('Message not sent. Try again.',false);}
  };
  window.toggleCallHold = async function(btn) {
    if(!room||ending||holdBusy||publishingMedia)return;
    holdBusy=true;btn.disabled=true;
    try {
      if(!held){

        await room.localParticipant.setMicrophoneEnabled(false);micMuted=true;
        if(!videoOff){await room.localParticipant.setCameraEnabled(false);videoOff=true;setCameraTile(room.localParticipant,false);}
        held=true;document.querySelectorAll('.namvibe-remote-audio').forEach(function(el){el.muted=true;});setMediaStatus('On hold: microphone and camera off',false);
      }else{
        held=false;recoverRemoteAudio();
        setMediaStatus('Resumed. Tap microphone or Video to enable media.',false);
      }
    }catch(_){setMediaStatus('Could not complete hold. Check microphone and camera controls.',false);}
    finally{holdBusy=false;btn.disabled=false;btn.textContent=held?'Resume call':'Hold call';btn.setAttribute('aria-pressed',String(held));document.getElementById('btn-toggle-mic').classList.toggle('call-control--active',micMuted);document.getElementById('btn-toggle-video').classList.toggle('call-control--active',videoOff);}
  };
  window.requestVideo = async function() {
    if (!room || ending || held || holdBusy) return;
    if (videoAllowed) return window.toggleCamera();
    if (outgoingVideo || incomingVideo || room.remoteParticipants.size !== 1) { setMediaStatus('Video request unavailable or already pending',false); return; }
    var peer = Array.from(room.remoteParticipants.values())[0].identity;
    var req = {peer:peer,id:crypto.randomUUID()};
    outgoingVideo = req;
    try { await sendVideoMessage(peer,'nv-video-request',req.id); setMediaStatus('Waiting for video acceptance',false); }
    catch (_) { outgoingVideo=null; setMediaStatus('Could not send video request',false); }
    setTimeout(function(){if(outgoingVideo===req){outgoingVideo=null;setMediaStatus('Video request expired',false);}},30000);
  };
  function receiveVideoRequest(bytes, participant) {
    if (!participant || !room || ending || !room.remoteParticipants.has(participant.identity)) return;
    var msg; try { msg=JSON.parse(new TextDecoder().decode(bytes)); } catch (_) { return; }
    if(msg && msg.type==='nv-chat' && typeof msg.text==='string' && msg.text.length<=500){appendCallChat(participant.name || 'Other participant',msg.text);return;}
    if (held || holdBusy || room.remoteParticipants.size !== 1) return;
    if (!msg || typeof msg.id !== 'string' || msg.id.length > 80) return;
    if(msg.type==='nv-video-request' && !videoAllowed && !incomingVideo && !outgoingVideo){
      var req={peer:participant.identity,id:msg.id}; incomingVideo=req;
      document.getElementById('nv-video-request').hidden=false;
      setTimeout(function(){if(incomingVideo===req){incomingVideo=null;document.getElementById('nv-video-request').hidden=true;}},25000);
    } else if(outgoingVideo && outgoingVideo.peer===participant.identity && outgoingVideo.id===msg.id){
      if(msg.type!=='nv-video-accept' && msg.type!=='nv-video-decline') return;
      outgoingVideo=null;
      if(msg.type==='nv-video-accept'){enableVideoLayout();setMediaStatus('Video accepted. Tap Video to turn on your camera.',false);}
      else setMediaStatus('Video declined. Voice call continues.',false);
    }
  }
  window.respondVideo = async function(accept,camera) {
    var req=incomingVideo; if(!req || !room || ending) return;
    incomingVideo=null;document.getElementById('nv-video-request').hidden=true;
    try { await sendVideoMessage(req.peer,accept?'nv-video-accept':'nv-video-decline',req.id); }
    catch (_) {setMediaStatus('Could not send response',false);return;}
    if(accept){enableVideoLayout();if(camera && videoOff) await window.toggleCamera();}
  };
  window.hideIncomingVideo = function(btn) {
    hideRemoteVideo=!hideRemoteVideo;
    document.querySelector('.call-active').classList.toggle('nv-hide-remote-video',hideRemoteVideo);
    btn.textContent=hideRemoteVideo?'Show incoming video':'Hide incoming video';
  };

  function cameraFailure(err) {
    var name=err && err.name;
    if(name==='NotAllowedError') return 'Camera permission denied — check Chrome and macOS privacy settings';
    if(name==='NotReadableError') return 'Camera busy or unavailable — close other camera apps and retry';
    if(name==='NotFoundError') return 'No camera detected by the browser';
    if(name==='OverconstrainedError') return 'Camera settings unsupported — retry with default camera';
    return 'Camera could not start ('+(name||'unknown error')+') — tap Video to retry';
  }
  window.toggleCamera = async function () {
    if (!room || ending || !videoAllowed || held || holdBusy) return;
    var btn = document.getElementById('btn-toggle-video');
    btn.disabled = true;
    try {
      var publication = await room.localParticipant.setCameraEnabled(videoOff);
      videoOff = !videoOff;
      if (videoOff) setCameraTile(room.localParticipant, false);
      else if (publication && publication.track) attachLocalVideo(publication.track);
      btn.classList.toggle('call-control--active', videoOff);
      btn.setAttribute('aria-pressed', String(!videoOff));
      api('/api/calls/' + currentCallId + '/mute-video', 'POST', { muted: videoOff });
      setMediaStatus('', false);
    } catch (err) { setMediaStatus(cameraFailure(err), true); }
    finally { btn.disabled = false; }
  };

  window.switchCamera = async function () {
    if (!room || videoOff || !navigator.mediaDevices) return;
    var pubs = Array.from(room.localParticipant.videoTrackPublications.values());
    var track = pubs[0] && pubs[0].track;
    if (!track) { setMediaStatus('Enable your camera first', true); return; }
    try {
      var settings = track.mediaStreamTrack.getSettings();
      var devices = (await navigator.mediaDevices.enumerateDevices()).filter(function (d) { return d.kind === 'videoinput'; });
      if (devices.length > 1) {
        var i = devices.findIndex(function (d) { return d.deviceId === settings.deviceId; });
        await room.switchActiveDevice('videoinput', devices[(i+1)%devices.length].deviceId);
      } else { await track.restartTrack({facingMode: settings.facingMode === 'environment' ? 'user' : 'environment'}); }
      attachLocalVideo(track); setMediaStatus('',false);
    } catch (_) { setMediaStatus('Could not switch cameras', true); }
  };

  window.toggleScreenShare = function () {
    if (!room) return;
    sharing = !sharing;
    var btn = document.getElementById('btn-share-screen');
    if (!sharing) {
      room.localParticipant.setScreenShareEnabled(false);
      btn.classList.remove('call-control--active');
      api('/api/calls/' + currentCallId + '/screen-share', 'POST', { sharing: false });
      return;
    }
    if (navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia) {
      navigator.mediaDevices.getDisplayMedia({ video: true }).then(function (stream) {
        return room.localParticipant.setScreenShareEnabled(true, { captureScreen: true });
      }).catch(function () {
        sharing = false;
      });
    }
    btn.classList.add('call-control--active');
    api('/api/calls/' + currentCallId + '/screen-share', 'POST', { sharing: true });
  };

  window.toggleRecording = function () {
    var btn = document.getElementById('btn-record');
    if (!recording) {
      api('/api/calls/' + currentCallId + '/record', 'POST', null, function (data) {
        if (data.ok) {
          recording = true;
          recordingId = data.recording_id;
          btn.classList.add('call-control--active');
        }
      });
    } else {
      api('/api/calls/' + currentCallId + '/record/stop', 'POST', { recording_id: recordingId }, function () {
        recording = false;
        recordingId = null;
        btn.classList.remove('call-control--active');
      });
    }
  };

  window.toggleSpeaker = function () {
    // A mobile browser may require a gesture before the first remote track.
    // A tap in that state should unlock playback, not switch the speaker off.
    var blocked = speakerOn && room && (room.canPlaybackAudio === false ||
      Array.from(document.querySelectorAll('.namvibe-remote-audio')).some(function (el) { return el.paused; }));
    speakerOn = blocked || !speakerOn;
    document.querySelectorAll('.namvibe-remote-audio').forEach(function (el) { el.muted = !speakerOn || held; });
    if (room && speakerOn && !held) {
      recoverRemoteAudio();
      room.startAudio().catch(function () { showQuality('Audio unavailable'); });
      document.querySelectorAll('.namvibe-remote-audio').forEach(function (el) {
        el.play().catch(function () { showQuality('Tap speaker to hear the call'); });
      });
    }
    var btn = document.getElementById('btn-speaker');
    btn.classList.toggle('call-control--active', speakerOn);
  };

  function finishCall() {
    ending = true; stopTimer();
    window.location.replace('/calls/history?ended=' + encodeURIComponent(currentCallId));
  }

  window.hangUp = function () {
    if (ending) return;
    ending = true;
    stopTimer();
    showQuality('Ending call…');
    var end = document.querySelector('[data-testid="call-end"]');
    if (end) end.disabled = true;
    // Release capture immediately, even on a slow link.
    if (room) {
      room.localParticipant.trackPublications.forEach(function (publication) {
        if (publication.track) publication.track.stop();
      });
      room.disconnect();
    }
    api('/api/calls/' + currentCallId + '/end', 'POST', null, function (data) {
      if (!data.ok) {
        ending = false;
        if (end) end.disabled = false;
        showQuality('Disconnected. Tap end again to finish the call.');
        return;
      }
      finishCall();
    });
  };

  function stopTimer() {
    if (callTimer) { clearInterval(callTimer); callTimer = null; }
  }

  /* Leave (without ending) when navigating away */
  function leaveCall() {
    api('/api/calls/' + currentCallId + '/leave', 'POST', null, function () { /* noop */ });
  }

  /* ---------------------------------------------------------------- */
  /* Devices                                                           */
  /* ---------------------------------------------------------------- */
  function loadDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    navigator.mediaDevices.enumerateDevices().then(function (devices) {
      var audioIn = document.getElementById('device-audio-input');
      var audioOut = document.getElementById('device-audio-output');
      var camera = document.getElementById('device-camera');
      devices.forEach(function (d) {
        if (d.kind === 'audioinput' && audioIn) {
          var opt = new Option(d.label || 'Microphone', d.deviceId);
          audioIn.appendChild(opt);
        } else if (d.kind === 'audiooutput' && audioOut) {
          var opt2 = new Option(d.label || 'Speaker', d.deviceId);
          audioOut.appendChild(opt2);
        } else if (d.kind === 'videoinput' && camera) {
          var opt3 = new Option(d.label || 'Camera', d.deviceId);
          camera.appendChild(opt3);
        }
      });
      persistDevices(devices);
    }).catch(function () { /* permissions required */ });
  }

  function persistDevices(devices) {
    var saved = {};
    devices.forEach(function (d) {
      var key = d.kind === 'audioinput' ? 'audio_input' : d.kind === 'audiooutput' ? 'audio_output' : 'video';
      if (d.deviceId && !saved[key]) saved[key] = d.deviceId;
    });
    Object.keys(saved).forEach(function (kind) {
      api('/api/calls/devices', 'POST', { device_type: kind, device_id: saved[kind], device_label: kind });
    });
  }

  /* ---------------------------------------------------------------- */
  /* Incoming call page                                                */
  /* ---------------------------------------------------------------- */
  window.answerCall = function (callId, action) {
    if (window.nvAnswerPending) return;
    window.nvAnswerPending = true;
    window.dispatchEvent(new Event('namvibe:answering'));
    var buttons = document.querySelectorAll('.call-incoming__actions button');
    buttons.forEach(function (button) { button.disabled = true; });
    var endpoint = action === 'accept' ? 'accept' : 'reject';
    api('/api/calls/' + callId + '/' + endpoint, 'POST', null, function (data) {
      if (data.ok && action === 'accept') {
        try { localStorage.setItem('namvibe.alerts.'+window.currentUserId+'.handled', String(callId)); } catch (_) {}
        window.location.replace('/calls/active/' + callId);
      } else if (data.ok) {
        window.location.href = '/calls/history';
      } else {
        window.nvAnswerPending = false;
        buttons.forEach(function (button) { button.disabled = false; });
        alert(data.error || 'Unable to answer call. Please try again.');
      }
    });
  };

  /* ---------------------------------------------------------------- */
  /* Incoming call socket popup (active page + chat)                   */
  /* ---------------------------------------------------------------- */
  function wireSocket() {
    if (!window.io) return;
    var socket = window.io({ reconnection: true });
    socket.on('connect', function () {
      socket.emit('call:join', { user_id: window.currentUserId, call_id: currentCallId });
    });
    socket.on('call:incoming', function (payload) {
      if (!payload || payload.caller_id === window.currentUserId) return;
      showIncomingPopup(payload);
    });
    socket.on('call:state', function (payload) {
      if (!payload) return;
      if (payload.status === 'ended' || payload.status === 'cancelled' || payload.status === 'rejected') {
        if (payload.call_id === currentCallId) {
          if (room) room.disconnect();
          stopTimer();
          finishCall();
        }
      }
    });
  }

  var popupCall = null;

  function showIncomingPopup(payload) {
    popupCall = payload;
    var popup = document.getElementById('call-incoming-popup');
    if (!popup) return;
    document.getElementById('call-incoming-popup-meta').textContent =
      (payload.call_type === 'video' ? 'Video call' : 'Voice call') + ' #' + payload.call_id;
    popup.style.display = 'block';
  }

  window.acceptPopup = function () {
    if (!popupCall) return;
    var callId = popupCall.call_id;
    var popup = document.getElementById('call-incoming-popup');
    if (popup) popup.style.display = 'none';
    answerCall(callId, 'accept');
  };

  window.declinePopup = function () {
    if (!popupCall) return;
    var callId = popupCall.call_id;
    var popup = document.getElementById('call-incoming-popup');
    if (popup) popup.style.display = 'none';
    answerCall(callId, 'reject');
  };

  /* Bootstrap */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initActiveCall);
  } else {
    initActiveCall();
  }

})();
