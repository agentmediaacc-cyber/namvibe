/* NamVibe Live JavaScript (LiveKit streaming + realtime chat/gifts) */

(function () {
  'use strict';

  var room = null;
  var streamId = null;
  var isHost = false;
  var isGuest = false;
  var micMuted = false;
  var videoOff = false;
  var joinedViewer = false;
  var timerHandle = null;
  var timerSeconds = 0;
  var giftAnimating = false;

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
      .catch(function () { /* silent */ });
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function fmtDuration(total) {
    total = total || 0;
    var s = total % 60, m = Math.floor(total / 60) % 60, h = Math.floor(total / 3600);
    return String(h).padStart(2, '0') + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  /* ---------------------------------------------------------------- */
  /* Socket                                                            */
  /* ---------------------------------------------------------------- */
  var socket = null;

  function wireSocket() {
    if (!streamId || !window.io) return;
    socket = window.io({ reconnection: true });
    socket.on('connect', function () {
      socket.emit('live:join', { stream_id: streamId });
    });
    socket.on('live:chat_message', function (p) {
      if (p && p.stream_id === streamId) appendChat(p);
    });
    socket.on('live:chat_deleted', function (p) {
      if (p && p.stream_id === streamId) removeChat(p.chat_id);
    });
    socket.on('live:gift', function (p) {
      if (p && p.stream_id === streamId) showGiftAnimation(p);
    });
    socket.on('live:viewer_joined', function (p) {
      if (p && p.stream_id === streamId) bumpViewerCount(1);
    });
    socket.on('live:viewer_left', function (p) {
      if (p && p.stream_id === streamId) bumpViewerCount(-1);
    });
    socket.on('live:like', function (p) {
      if (p && p.stream_id === streamId) bumpLikeCount(1);
    });
    socket.on('live:guest_requested', function (p) {
      if (p && p.stream_id === streamId && isHost) refreshHostPanel();
    });
    socket.on('live:guest_joined', function (p) {
      if (p && p.stream_id === streamId && isHost) refreshHostPanel();
    });
    socket.on('live:stream_ended', function (p) {
      if (p && p.stream_id === streamId) onStreamEnded();
    });
    socket.on('live:guest_invited', function (p) {
      if (p && p.stream_id === streamId) showGuestInvite();
    });
    socket.on('live:guest_approved', function (p) {
      if (p && p.stream_id === streamId) showToast('You are approved to go live as a guest 🎤');
    });
    socket.on('live:guest_removed', function (p) {
      if (p && p.stream_id === streamId) showToast('The host ended your guest role');
    });
    socket.on('live:banned', function (p) {
      if (p && p.stream_id === streamId) onBanned();
    });
    window.addEventListener('beforeunload', function () {
      if (room) room.disconnect();
      leaveViewer();
    });
  }

  function bumpViewerCount(delta) {
    var el = document.querySelector('[data-testid="live-viewer-count"], [data-testid="live-broadcast-viewers"]');
    if (!el) return;
    var m = el.textContent.match(/(\d+)/);
    var n = m ? parseInt(m[1], 10) : 0;
    el.textContent = el.textContent.replace(/(\d+)/, String(Math.max(0, n + delta)));
  }

  function bumpLikeCount(delta) {
    var el = document.getElementById('live-like-count');
    if (!el) return;
    var n = parseInt(el.textContent || '0', 10) || 0;
    el.textContent = n + delta;
  }

  function onStreamEnded() {
    var statusEl = document.querySelector('.live-watch');
    if (!statusEl) return;
    if (!isHost) {
      if (room) room.disconnect();
      window.location.href = '/live/' + streamId + '?ended=1';
    }
  }

  function onBanned() {
    var banner = document.querySelector('[data-testid="live-banned-banner"]');
    if (banner) banner.style.display = 'block';
    if (room) room.disconnect();
  }

  function showToast(msg) {
    var el = document.createElement('div');
    el.className = 'live-toast';
    el.textContent = msg;
    el.style.cssText = 'position:fixed;bottom:24px;left:50%;transform:translateX(-50%);' +
      'background:#111;color:#fff;padding:12px 18px;border-radius:999px;z-index:200;' +
      'font-size:14px;box-shadow:0 8px 24px rgba(0,0,0,.3)';
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 3500);
  }

  /* ---------------------------------------------------------------- */
  /* LiveKit                                                           */
  /* ---------------------------------------------------------------- */
  function connectRoom(token, wsUrl, publish) {
    if (!window.LivekitClient || !token || !wsUrl) return;
    var LK = window.LivekitClient;
    room = new LK.Room({
      adaptiveStream: true,
      dynacast: true,
      reconnectPolicy: { maxRetries: 8, maxReconnectSpeed: 4, minReconnectSpeed: 0.5 }
    });

    room.on(LK.RoomEvent.TrackSubscribed, function (track) {
      attachStreamTrack(track);
    });
    room.on(LK.RoomEvent.ParticipantDisconnected, function () {
      var ph = document.getElementById(isHost ? 'live-broadcast-placeholder' : 'live-host-placeholder');
      if (ph) ph.style.display = 'flex';
    });
    room.on(LK.RoomEvent.TrackMuted, function (pub) {
      var ph = document.getElementById(isHost ? 'live-broadcast-placeholder' : 'live-host-placeholder');
      if (ph && pub && pub.kind === 'video') ph.style.display = 'flex';
    });
    room.on(LK.RoomEvent.TrackUnmuted, function (pub) {
      var ph = document.getElementById(isHost ? 'live-broadcast-placeholder' : 'live-host-placeholder');
      if (ph && pub && pub.kind === 'video') ph.style.display = 'none';
    });

    room.connect(wsUrl, token).then(function () {
      if (publish) publishLocal();
      joinViewer();
    }).catch(function () {
      if (publish) {
        var err = document.querySelector('[data-testid="live-studio-error"]');
        if (err) err.textContent = 'Could not connect to the streaming service.';
      }
    });
  }

  function attachStreamTrack(track) {
    var el = document.createElement('video');
    el.className = 'live-remote-video';
    el.autoplay = true;
    el.playsInline = true;
    track.attach(el);
    var host = document.getElementById(isHost ? 'live-broadcast-video' : 'live-host-video');
    if (host) {
      host.innerHTML = '';
      host.appendChild(el);
    }
    var ph = document.getElementById(isHost ? 'live-broadcast-placeholder' : 'live-host-placeholder');
    if (ph) ph.style.display = 'none';
  }

  function publishLocal() {
    if (!room) return;
    room.localParticipant.setMicrophoneEnabled(true);
    room.localParticipant.setCameraEnabled(true).then(function () {
      var pubs = room.localParticipant.videoTrackPublications;
      if (pubs && pubs.size) {
        pubs.forEach(function (pub) {
          var v = document.createElement('video');
          v.className = 'live-local-video';
          v.autoplay = true;
          v.playsInline = true;
          v.muted = true;
          pub.track.attach(v);
          var stage = document.getElementById('live-broadcast-video');
          if (stage) {
            stage.innerHTML = '';
            stage.appendChild(v);
          }
        });
      }
      var ph = document.getElementById('live-broadcast-placeholder');
      if (ph) ph.style.display = 'none';
    });
  }

  /* ---------------------------------------------------------------- */
  /* Watch page                                                        */
  /* ---------------------------------------------------------------- */
  function initWatch() {
    var page = document.querySelector('[data-testid="live-watch-page"]');
    if (!page) return;
    streamId = parseInt(page.getAttribute('data-stream-id'), 10);
    var cfg = window.livePage || {};
    isHost = !!(cfg.stream && cfg.stream.is_host);

    if (cfg.stream && cfg.stream.status === 'live' && cfg.token) {
      var publish = false;
      var role = cfg.stream.my_role || 'viewer';
      var status = cfg.stream.my_status || 'none';
      if (isHost) { publish = true; }
      else if ((role === 'guest' || role === 'cohost') && (status === 'joined' || status === 'approved')) {
        publish = true;
        isGuest = true;
      }
      connectRoom(cfg.token, cfg.wsUrl, publish);
      startWatchTimer();
    }

    wireSocket();
    wireChat();
    wireGiftBar();
    wireLikeShareReport();
    wireGuestActions();
    loadWalletBalance();
    if (isHost) refreshHostPanel();
  }

  function startWatchTimer() {
    var t0 = Date.now();
    var el = document.getElementById('live-broadcast-timer');
    if (!el) return;
    timerHandle = setInterval(function () {
      timerSeconds = Math.floor((Date.now() - t0) / 1000);
      if (el) el.textContent = fmtDuration(timerSeconds);
    }, 1000);
  }

  function joinViewer() {
    if (joinedViewer) return;
    joinedViewer = true;
    api('/api/live/' + streamId + '/join', 'POST', {});
  }

  function leaveViewer() {
    if (!joinedViewer || !streamId) return;
    joinedViewer = false;
    api('/api/live/' + streamId + '/leave', 'POST', {});
  }

  function wireChat() {
    var form = document.getElementById('live-chat-form');
    var list = document.getElementById('live-chat-list');
    if (!form || !list) return;
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var input = document.getElementById('live-chat-input');
      var msg = (input.value || '').trim();
      if (!msg) return;
      input.value = '';
      api('/api/live/' + streamId + '/chat', 'POST', { message: msg }, function (res) {
        if (res && res.ok) {
          var count = document.querySelector('[data-testid="live-chat-count"]');
          if (count) count.textContent = (parseInt(count.textContent, 10) || 0) + 1;
        }
      });
    });
  }

  function appendChat(p) {
    var list = document.getElementById('live-chat-list');
    if (!list) return;
    var div = document.createElement('div');
    div.className = 'live-chat-msg';
    div.setAttribute('data-testid', 'live-chat-message');
    div.setAttribute('data-chat-id', p.id);
    var badge = p.is_moderator ? '<span class="live-chat-msg__badge">mod</span>' : '';
    div.innerHTML =
      '<span class="live-chat-msg__name">' + escapeHtml(p.username) + '</span>' +
      '<span class="live-chat-msg__text">' + escapeHtml(p.message) + '</span>' + badge;
    list.appendChild(div);
    list.scrollTop = list.scrollHeight;
    var count = document.querySelector('[data-testid="live-chat-count"]');
    if (count) count.textContent = (parseInt(count.textContent, 10) || 0) + 1;
    while (list.children.length > 200) list.removeChild(list.firstChild);
  }

  function removeChat(chatId) {
    var list = document.getElementById('live-chat-list');
    if (!list) return;
    var items = list.querySelectorAll('[data-chat-id="' + chatId + '"]');
    items.forEach(function (it) {
      it.classList.add('live-chat-msg--deleted');
      var text = it.querySelector('.live-chat-msg__text');
      if (text) text.textContent = 'message deleted';
    });
  }

  function wireGiftBar() {
    var btn = document.getElementById('live-gift-btn');
    var modal = document.getElementById('live-gift-modal');
    if (!btn || !modal) return;
    btn.addEventListener('click', function () { openGiftModal(); });
    document.getElementById('live-gift-modal-close').addEventListener('click', function () {
      modal.hidden = true;
    });
    modal.addEventListener('click', function (e) {
      if (e.target === modal) modal.hidden = true;
    });
  }

  function openGiftModal() {
    var modal = document.getElementById('live-gift-modal');
    var grid = document.getElementById('live-gift-grid');
    if (!modal || !grid) return;
    grid.innerHTML = '<div class="live-studio__hint">Loading…</div>';
    modal.hidden = false;
    api('/api/live/gifts/catalog', 'GET', null, function (data) {
      var gifts = (data && data.gifts) || [];
      grid.innerHTML = '';
      if (!gifts.length) {
        grid.innerHTML = '<div class="live-studio__hint">No gifts available.</div>';
        return;
      }
      gifts.forEach(function (g) {
        var btn = document.createElement('button');
        btn.className = 'live-gift-item';
        btn.setAttribute('data-testid', 'live-gift-item');
        btn.setAttribute('data-gift-id', g.id);
        btn.innerHTML =
          '<span class="live-gift-item__icon">' + (g.icon || '🎁') + '</span>' +
          '<span class="live-gift-item__name">' + escapeHtml(g.name) + '</span>' +
          '<span class="live-gift-item__price">' + g.price + ' 🪙</span>';
        btn.addEventListener('click', function () { sendGift(g); });
        grid.appendChild(btn);
      });
    });
  }

  function sendGift(gift) {
    const dlg = document.createElement('dialog');
    dlg.innerHTML = '<form method="dialog"><p></p><label>Wallet PIN <input type="password" autocomplete="off" pattern="[0-9]{5}" maxlength="5" inputmode="numeric" required></label><button value="send">Send gift</button><button formnovalidate value="cancel">Cancel</button></form>';
    dlg.querySelector('p').textContent = gift.name + ' · ' + gift.price + ' coins at N$10 each. Gift earnings incur 10% on withdrawal. Unlock your wallet first.';
    document.body.append(dlg);
    dlg.showModal();
    dlg.onclose = function () {
      const pin = dlg.querySelector('input').value;
      dlg.remove();
      if (dlg.returnValue !== 'send') return;
      api('/api/live/' + streamId + '/gifts', 'POST', { gift_id: gift.id, pin:pin, request_id:crypto.randomUUID() }, function (res) {
      if (res && res.ok) {
        showGiftAnimation({ gift: gift, sender_username: 'You' });
        var modal = document.getElementById('live-gift-modal');
        if (modal) modal.hidden = true;
        loadWalletBalance();
      } else {
        showToast(res && res.error === 'insufficient_balance'
          ? 'Not enough coins — top up in your wallet' : 'Check wallet verification, unlock and PIN');
      }
    });
    };
  }

  function showGiftAnimation(p) {
    var stage = document.querySelector('.live-stage');
    if (!stage || giftAnimating) return;
    giftAnimating = true;
    var el = document.createElement('div');
    el.className = 'live-gift-burst';
    el.textContent = (p.gift && p.gift.icon) || '🎁';
    el.style.cssText = 'position:absolute;left:50%;top:45%;transform:translate(-50%,-50%);' +
      'font-size:72px;z-index:20;animation:liveGiftFloat 2.2s ease forwards;pointer-events:none;' +
      'text-shadow:0 6px 24px rgba(0,0,0,.5)';
    var style = document.createElement('style');
    style.textContent = '@keyframes liveGiftFloat{0%{opacity:0;transform:translate(-50%,-40%) scale(.4)}' +
      '20%{opacity:1}70%{opacity:1;transform:translate(-50%,-140%) scale(1.15)}' +
      '100%{opacity:0;transform:translate(-50%,-200%) scale(1.3)}}';
    document.head.appendChild(style);
    stage.appendChild(el);
    setTimeout(function () {
      el.remove();
      style.remove();
      giftAnimating = false;
    }, 2300);
  }

  function wireLikeShareReport() {
    var likeBtn = document.getElementById('live-like-btn');
    if (likeBtn) {
      likeBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/like', 'POST', {});
      });
    }
    var shareBtn = document.getElementById('live-share-btn');
    if (shareBtn) {
      shareBtn.addEventListener('click', function () {
        var url = window.location.origin + '/live/' + streamId;
        if (navigator.share) {
          navigator.share({ title: 'NamVibe Live', url: url }).catch(function () {});
        } else if (navigator.clipboard) {
          navigator.clipboard.writeText(url);
          showToast('Link copied to clipboard');
        }
      });
    }
    var reportBtn = document.getElementById('live-report-btn');
    var reportModal = document.getElementById('live-report-modal');
    if (reportBtn && reportModal) {
      reportBtn.addEventListener('click', function () { reportModal.hidden = false; });
      var close = document.getElementById('live-report-modal-close');
      if (close) close.addEventListener('click', function () { reportModal.hidden = true; });
      var form = document.getElementById('live-report-form');
      if (form) {
        form.addEventListener('submit', function (e) {
          e.preventDefault();
          var reason = document.getElementById('live-report-reason').value;
          var desc = document.getElementById('live-report-description').value || '';
          api('/api/live/' + streamId + '/report', 'POST',
              { reason: reason, description: desc }, function (res) {
            reportModal.hidden = true;
            showToast(res && res.ok ? 'Report submitted. Thank you.' : 'Could not submit report');
          });
        });
      }
    }
  }

  function wireGuestActions() {
    var requestBtn = document.getElementById('live-request-guest');
    if (requestBtn) {
      requestBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/guests/request', 'POST', {}, function (res) {
          if (res && res.ok) {
            showToast('Request sent — waiting for the host');
            requestBtn.disabled = true;
            requestBtn.textContent = 'Request pending…';
          } else {
            showToast(res && res.error === 'requests_disabled'
              ? 'The host is not accepting requests' : 'Could not send request');
          }
        });
      });
    }
    var acceptBtn = document.getElementById('live-accept-invite');
    if (acceptBtn) {
      acceptBtn.addEventListener('click', function () {
        api('/api/live/' + streamId + '/guests/accept-invite', 'POST', {}, function (res) {
          if (res && res.ok) {
            showToast('You joined the live 🎤');
            window.location.reload();
          }
        });
      });
    }
  }

  function showGuestInvite() {
    var box = document.querySelector('[data-testid="live-guest-invite"]');
    if (box) return;
    showToast('The host invited you to go live 🎤');
  }

  function loadWalletBalance() {
    var el = document.getElementById('live-wallet-balance');
    if (!el) return;
    api('/api/wallet', 'GET', null, function (data) {
      if (data && data.balance) {
        el.textContent = '🪙 ' + data.balance.coins;
      }
    });
  }

  /* ---------------------------------------------------------------- */
  /* Host panel                                                        */
  /* ---------------------------------------------------------------- */
  function refreshHostPanel() {
    if (!isHost || !streamId) return;
    api('/api/live/' + streamId + '/guests', 'GET', null, function (data) {
      renderGuestList((data && data.guests) || []);
    });
    api('/api/live/' + streamId + '/moderators', 'GET', null, function (data) {
      renderModList((data && data.moderators) || []);
    });
    api('/api/live/' + streamId + '/bans', 'GET', null, function (data) {
      renderBanList((data && data.bans) || []);
    });
  }

  function renderGuestList(guests) {
    var list = document.getElementById('live-guest-list');
    if (!list) return;
    list.innerHTML = '';
    var pending = guests.filter(function (g) { return g.status === 'requested'; }).length;
    var badge = document.getElementById('live-guest-request-count');
    if (badge) badge.textContent = pending ? String(pending) : '';
    if (!guests.length) {
      list.innerHTML = '<div class="live-studio__hint">No guests yet.</div>';
      return;
    }
    guests.forEach(function (g) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-guest-row');
      var avatar = g.avatar
        ? '<img src="' + escapeHtml(g.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((g.first_name || g.username || '?')[0]) + '</span>';
      var actions = '';
      if (g.status === 'requested') {
        actions += '<button class="btn btn--action btn--small" data-action="approve" data-uid="' + g.user_id + '">Approve</button>';
      }
      actions += '<button class="btn btn--outline btn--small" data-action="invite" data-uid="' + g.user_id + '">Invite</button>';
      if (g.status === 'invited' || g.status === 'requested' || g.status === 'approved' || g.status === 'joined') {
        actions += '<button class="btn btn--outline btn--small" data-action="remove" data-uid="' + g.user_id + '">Remove</button>';
      }
      if (g.status === 'approved' || g.status === 'joined') {
        actions += '<button class="btn btn--outline btn--small" data-action="mute" data-uid="' + g.user_id + '">' +
          (g.is_muted ? 'Unmute' : 'Mute') + '</button>';
      }
      actions += '<button class="btn btn--outline btn--small" data-action="promote" data-uid="' + g.user_id + '">Mod</button>';
      actions += '<button class="btn btn--outline btn--small" data-action="ban" data-uid="' + g.user_id + '">Ban</button>';
      row.innerHTML =
        avatar +
        '<span class="live-guest-row__name">' + escapeHtml(g.first_name || g.username) + '</span>' +
        '<span class="live-guest-row__status">' + escapeHtml(g.status) + '</span>' +
        '<span class="live-guest-row__actions">' + actions + '</span>';
      list.appendChild(row);
    });
  }

  function renderModList(mods) {
    var list = document.getElementById('live-mod-list');
    if (!list) return;
    list.innerHTML = '';
    if (!mods.length) {
      list.innerHTML = '<div class="live-studio__hint">No moderators.</div>';
      return;
    }
    mods.forEach(function (m) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-mod-row');
      var avatar = m.avatar
        ? '<img src="' + escapeHtml(m.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((m.first_name || m.username || '?')[0]) + '</span>';
      row.innerHTML = avatar +
        '<span class="live-guest-row__name">' + escapeHtml(m.first_name || m.username) + '</span>' +
        '<span class="live-guest-row__actions">' +
        '<button class="btn btn--outline btn--small" data-action="unmod" data-uid="' + m.user_id + '">Remove</button>' +
        '</span>';
      list.appendChild(row);
    });
  }

  function renderBanList(bans) {
    var list = document.getElementById('live-ban-list');
    if (!list) return;
    list.innerHTML = '';
    if (!bans.length) {
      list.innerHTML = '<div class="live-studio__hint">No bans.</div>';
      return;
    }
    bans.forEach(function (b) {
      var row = document.createElement('div');
      row.className = 'live-guest-row';
      row.setAttribute('data-testid', 'live-ban-row');
      var avatar = b.avatar
        ? '<img src="' + escapeHtml(b.avatar) + '" alt="" class="live-guest-row__avatar">'
        : '<span class="live-guest-row__avatar-ph">' + escapeHtml((b.first_name || b.username || '?')[0]) + '</span>';
      row.innerHTML = avatar +
        '<span class="live-guest-row__name">' + escapeHtml(b.first_name || b.username) + '</span>' +
        '<span class="live-guest-row__status">' + escapeHtml(b.is_permanent ? 'permanent' : 'banned') + '</span>' +
        '<span class="live-guest-row__actions">' +
        '<button class="btn btn--outline btn--small" data-action="unban" data-uid="' + b.user_id + '">Unban</button>' +
        '</span>';
      list.appendChild(row);
    });
  }

  function wireHostActions() {
    var pages = document.querySelectorAll('[data-testid="live-watch-page"], [data-testid="live-broadcast-page"]');
    if (!pages.length) return;

    document.addEventListener('click', function (e) {
      var btn = e.target.closest('[data-action]');
      if (!btn) return;
      var action = btn.getAttribute('data-action');
      var uid = parseInt(btn.getAttribute('data-uid'), 10);
      var guestList = document.getElementById('live-guest-list');
      var row = btn.closest('.live-guest-row');
      if (action === 'approve') {
        api('/api/live/' + streamId + '/guests/' + uid + '/approve', 'POST', {}, refreshHostPanel);
      } else if (action === 'invite') {
        api('/api/live/' + streamId + '/invite', 'POST', { user_id: uid }, refreshHostPanel);
      } else if (action === 'remove') {
        api('/api/live/' + streamId + '/guests/' + uid + '/remove', 'POST', {}, refreshHostPanel);
      } else if (action === 'promote') {
        api('/api/live/' + streamId + '/moderators', 'POST', { user_id: uid }, refreshHostPanel);
      } else if (action === 'unmod') {
        api('/api/live/' + streamId + '/moderators/' + uid, 'DELETE', {}, refreshHostPanel);
      } else if (action === 'mute') {
        var muted = btn.textContent === 'Mute';
        api('/api/live/' + streamId + '/mute', 'POST', { user_id: uid, muted: muted }, refreshHostPanel);
      } else if (action === 'ban') {
        api('/api/live/' + streamId + '/ban', 'POST', { user_id: uid, duration_seconds: 3600 }, refreshHostPanel);
      } else if (action === 'unban') {
        api('/api/live/' + streamId + '/unban', 'POST', { user_id: uid }, refreshHostPanel);
      }
    });

    var inviteForm = document.getElementById('live-invite-form');
    if (inviteForm) {
      inviteForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var username = (document.getElementById('live-invite-username').value || '').trim();
        if (!username) return;
        resolveUsername(username, function (uid) {
          if (!uid) { showToast('User not found'); return; }
          api('/api/live/' + streamId + '/invite', 'POST', { user_id: uid }, refreshHostPanel);
          document.getElementById('live-invite-username').value = '';
        });
      });
    }
    var modForm = document.getElementById('live-mod-form');
    if (modForm) {
      modForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var username = (document.getElementById('live-mod-username').value || '').trim();
        if (!username) return;
        resolveUsername(username, function (uid) {
          if (!uid) { showToast('User not found'); return; }
          api('/api/live/' + streamId + '/moderators', 'POST', { user_id: uid }, refreshHostPanel);
          document.getElementById('live-mod-username').value = '';
        });
      });
    }
  }

  function resolveUsername(username, cb) {
    api('/api/users/by-username/' + encodeURIComponent(username), 'GET', null, function (res) {
      cb(res && res.id ? res.id : null);
    });
  }

  /* ---------------------------------------------------------------- */
  /* Broadcast page (host)                                             */
  /* ---------------------------------------------------------------- */
  function initBroadcast() {
    var page = document.querySelector('[data-testid="live-broadcast-page"]');
    if (!page) return;
    streamId = parseInt(page.getAttribute('data-stream-id'), 10);
    isHost = true;
    var cfg = window.livePage || {};

    if (cfg.token && cfg.wsUrl) {
      connectRoom(cfg.token, cfg.wsUrl, true);
      startWatchTimer();
    }
    wireSocket();
    wireHostActions();
    refreshHostPanel();

    document.getElementById('live-broadcast-mic').addEventListener('click', toggleMic);
    document.getElementById('live-broadcast-cam').addEventListener('click', toggleCam);
    document.getElementById('live-broadcast-switch').addEventListener('click', switchCam);
    document.getElementById('live-broadcast-end').addEventListener('click', endStream);
  }

  function toggleMic() {
    micMuted = !micMuted;
    if (room && room.localParticipant) room.localParticipant.setMicrophoneEnabled(!micMuted);
    var btn = document.getElementById('live-broadcast-mic');
    if (btn) btn.classList.toggle('live-control--active', micMuted);
  }

  function toggleCam() {
    videoOff = !videoOff;
    if (room && room.localParticipant) room.localParticipant.setCameraEnabled(!videoOff);
    var btn = document.getElementById('live-broadcast-cam');
    if (btn) btn.classList.toggle('live-control--active', videoOff);
    var ph = document.getElementById('live-broadcast-placeholder');
    if (ph) ph.style.display = videoOff ? 'flex' : 'none';
  }

  function switchCam() {
    if (!room || !room.localParticipant) return;
    room.switchActiveDevice('camera').catch(function () {});
  }

  function endStream() {
    if (!confirm('End this live stream?')) return;
    api('/api/live/' + streamId + '/end', 'POST', {}, function (res) {
      if (room) room.disconnect();
      window.location.href = '/live/' + streamId;
    });
  }

  /* ---------------------------------------------------------------- */
  /* Studio page                                                       */
  /* ---------------------------------------------------------------- */
  function initStudio() {
    var form = document.getElementById('live-studio-form');
    if (!form) return;
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var err = document.querySelector('[data-testid="live-studio-error"]');
      var payload = {
        title: document.getElementById('live-title').value.trim(),
        category: document.getElementById('live-category').value,
        description: document.getElementById('live-description').value.trim(),
        tags: document.getElementById('live-tags').value.trim(),
        allow_requests: document.getElementById('live-allow-requests').checked,
        chat_enabled: document.getElementById('live-chat-enabled').checked,
        mature: document.getElementById('live-mature').checked,
        slow_mode_seconds: parseInt(document.getElementById('live-slow-mode').value, 10) || 0
      };
      if (!payload.title) {
        if (err) { err.hidden = false; err.textContent = 'A title is required.'; }
        return;
      }
      api('/api/live/start', 'POST', payload, function (res) {
        if (res && res.ok) {
          window.location.href = '/live/' + res.stream_id + '/broadcast';
        } else if (err) {
          err.hidden = false;
          err.textContent = res && res.error === 'already_live'
            ? 'You already have a live stream running.' : 'Could not start the stream.';
        }
      });
    });
  }

  /* ---------------------------------------------------------------- */
  /* Init                                                              */
  /* ---------------------------------------------------------------- */
  function init() {
    if (document.querySelector('[data-testid="live-studio-page"]')) initStudio();
    if (document.querySelector('[data-testid="live-watch-page"]')) initWatch();
    if (document.querySelector('[data-testid="live-broadcast-page"]')) {
      initBroadcast();
      wireHostActions();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
