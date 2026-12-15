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
    fetch(url, opts)
      .then(function (r) { return r.json(); })
      .then(function (data) { if (cb) cb(data); })
      .catch(function () { if (cb) cb({ok:false,error:'Network unavailable. Please try again.'}); });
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
      var videoBtns = document.querySelectorAll('#btn-toggle-video, #btn-switch-camera');
      videoBtns.forEach(function (b) { b.style.display = 'none'; });
    }

    if (window.livekitConfig && window.livekitConfig.token) {
      joinRoom(window.livekitConfig.token, window.livekitConfig.wsUrl);
    }
    loadDevices();
    wireSocket();
    var checkingStatus = false;
    var statusPoll = setInterval(function () {
      if (checkingStatus) return;
      checkingStatus = true;
      fetch('/api/calls/' + currentCallId, {cache:'no-store'}).then(function(r){return r.json();}).then(function(d){var c=d.call || d; if (['ended','cancelled','rejected','missed'].indexOf(c.status)>=0) { clearInterval(statusPoll); if(room) room.disconnect(); window.location.href='/calls/history'; }}).catch(function(){}).finally(function(){ checkingStatus = false; });
    }, 3000);
    window.addEventListener('beforeunload', function () {
      if (room) room.disconnect();
    });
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
      .on(LK.RoomEvent.TrackSubscribed, function (track, publication, participant) {
        attachTrack(track, participant);
      })
      .on(LK.RoomEvent.TrackUnsubscribed, function (track, publication, participant) {
        detachTrack(track);
      })
      .on(LK.RoomEvent.TrackMuted, function (publication, participant) {
        var t = participant && participant.identity;
        var tile = findParticipantTile(t);
        if (tile) tile.classList.add('call-tile--muted');
      })
      .on(LK.RoomEvent.TrackUnmuted, function (publication, participant) {
        var t = participant && participant.identity;
        var tile = findParticipantTile(t);
        if (tile) tile.classList.remove('call-tile--muted');
      })
      .on(LK.RoomEvent.ParticipantConnected, function (p) { ensureParticipantTile(p); startTimer(); })
      .on(LK.RoomEvent.ParticipantDisconnected, function (p) { removeParticipantTile(p); })
      .on(LK.RoomEvent.Disconnected, function () { if (!ending) showQuality('Disconnected — reload to reconnect'); })
      .on(LK.RoomEvent.ConnectionQualityChanged, function (quality, p) {
        if (p && p.isLocal) updateQuality(quality);
      })
      .on(LK.RoomEvent.ActiveSpeakersChanged, function (speakers) {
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
      showQuality(room.remoteParticipants.size ? 'Connected' : 'Connected — waiting for other member');
      room.remoteParticipants.forEach(function (p) { ensureParticipantTile(p); startTimer(); });
      publishLocalTracks();
    }).catch(function (err) {
      showQuality('Connection failed — try again');
    });
  }

  function publishLocalTracks() {
    if (!room) return;
    var options = {
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      video: callType !== 'voice'
    };
    room.localParticipant.setMicrophoneEnabled(true).catch(function () { showQuality('Microphone unavailable — check permissions'); });
    room.startAudio().catch(function () { showQuality('Tap speaker to enable audio'); });

    if (callType !== 'voice') {
      room.localParticipant.setCameraEnabled(true).then(function () {
        var v = room.localParticipant.videoTrackPublications;
        if (v && v.size) {
          v.forEach(function (pub) { if (pub.track) attachLocalVideo(pub.track); });
        }
      }).catch(function () { showQuality('Camera unavailable — check permissions'); });
    }
  }

  function attachLocalVideo(track) {
    var tile = document.getElementById('participant-self');
    if (!tile) return;
    var holder = document.getElementById('self-video');
    holder.innerHTML = '';
    var el = track.attach();
    el.style.width = '100%';
    el.style.height = '100%';
    holder.appendChild(el);
    document.getElementById('self-avatar').style.display = 'none';
  }

  function attachTrack(track, participant) {
    if (!participant) return;
    if (participant.isLocal) {
      attachLocalVideo(track);
      return;
    }
    var identity = participant.identity;
    var tile = ensureParticipantTile(participant);
    if (track.kind === 'audio') {
      var audioEl = document.createElement('audio');
      audioEl.autoplay = true;
      audioEl.muted = !speakerOn;
      audioEl.className = 'namvibe-remote-audio';
      audioEl.style.display = 'none';
      track.attach(audioEl);
      document.body.appendChild(audioEl);
      if (speakerOn) audioEl.play().catch(function () { showQuality('Tap speaker to hear the call'); });
      return;
    }
    if (track.source === 'screen_share') {
      var holder = tile.querySelector('.call-tile__video');
      if (!holder) return;
      holder.innerHTML = '';
      var el = track.attach();
      el.style.width = '100%';
      el.style.height = '100%';
      holder.appendChild(el);
      tile.classList.add('call-tile--screenshare');
    } else if (track.kind === 'video') {
      var vHolder = tile.querySelector('.call-tile__video');
      if (!vHolder) return;
      vHolder.innerHTML = '';
      var vEl = track.attach();
      vEl.style.width = '100%';
      vEl.style.height = '100%';
      vHolder.appendChild(vEl);
      var avatar = tile.querySelector('.call-tile__avatar');
      if (avatar) avatar.style.display = 'none';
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
    if (quality && quality.textContent === 'Connected — waiting for other member') {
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
    el.textContent = labels[q] || q;
    el.className = 'call-quality';
    if (q === 'poor') el.classList.add('call-quality--poor');
    if (q === 'lost' || q === 'error') el.classList.add('call-quality--bad');
  }

  function showQuality(label) {
    var el = document.getElementById('call-quality');
    if (el) el.textContent = label || '—';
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
  window.toggleMicrophone = function () {
    micMuted = !micMuted;
    if (room) room.localParticipant.setMicrophoneEnabled(!micMuted);
    api('/api/calls/' + currentCallId + '/mute-audio', 'POST', { muted: micMuted });
    document.getElementById('btn-toggle-mic').classList.toggle('call-control--active', micMuted);
  };

  window.toggleCamera = function () {
    videoOff = !videoOff;
    if (room) room.localParticipant.setCameraEnabled(!videoOff);
    api('/api/calls/' + currentCallId + '/mute-video', 'POST', { muted: videoOff });
    document.getElementById('btn-toggle-video').classList.toggle('call-control--active', videoOff);
  };

  window.switchCamera = function () {
    if (!room) return;
    var pubs = Array.from(room.localParticipant.videoTrackPublications.values());
    if (!pubs.length) return;
    var track = pubs[0].track;
    if (track && track.restartTrack) track.restartTrack();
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
    var blocked = room && (room.canPlaybackAudio === false ||
      Array.from(document.querySelectorAll('.namvibe-remote-audio')).some(function (el) { return el.paused; }));
    speakerOn = blocked || !speakerOn;
    document.querySelectorAll('.namvibe-remote-audio').forEach(function (el) { el.muted = !speakerOn; });
    if (room && speakerOn) {
      room.startAudio().catch(function () { showQuality('Audio unavailable'); });
      document.querySelectorAll('.namvibe-remote-audio').forEach(function (el) {
        el.play().catch(function () { showQuality('Tap speaker to hear the call'); });
      });
    }
    var btn = document.getElementById('btn-speaker');
    btn.classList.toggle('call-control--active', speakerOn);
  };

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
      window.location.href = '/calls/history';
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
          window.location.href = '/calls/history';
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
