/* Reels JavaScript */

(function () {
  'use strict';

  var currentTab = 'feed';
  var loading = false;
  var hasMore = true;
  var offset = 0;
  var muted = true;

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

  function escapeHtml(text) {
    if (!text) return '';
    var d = document.createElement('div');
    d.appendChild(document.createTextNode(text));
    return d.innerHTML;
  }

  /* Tab switching */
  var tabs = document.querySelectorAll('.reels__tab');
  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      tabs.forEach(function (t) { t.classList.remove('reels__tab--active'); });
      tab.classList.add('reels__tab--active');
      currentTab = tab.getAttribute('data-tab');
      offset = 0;
      hasMore = true;
      var viewport = document.getElementById('reels-viewport');
      if (viewport) viewport.innerHTML = '';
      loadReels();
    });
  });

  function loadReels() {
    if (loading || !hasMore) return;
    loading = true;
    var loader = document.getElementById('reels-loader');
    if (loader) loader.style.display = 'block';

    var url = '/api/reels/' + currentTab + '?limit=5&offset=' + offset;
    api(url, 'GET', null, function (data) {
      loading = false;
      if (loader) loader.style.display = 'none';
      var reels = data.reels || [];
      if (reels.length < 5) hasMore = false;
      offset += reels.length;
      var viewport = document.getElementById('reels-viewport');
      if (viewport && reels.length) {
        var container = document.createElement('div');
        container.className = 'reels__item';
        reels.forEach(function (reel) {
          container.setAttribute('data-reel-id', reel.id);
          container.innerHTML = buildReelCard(reel);
          viewport.appendChild(container.cloneNode(true));
        });
      }
      if (viewport && !viewport.children.length) {
        viewport.innerHTML = '<div class="reels__empty"><div class="empty-state"><div class="empty-state__icon">🎬</div><div class="empty-state__message">No reels here yet.</div></div></div>';
      }
      initPlayer();
    });
  }

  function buildReelCard(reel) {
    var media = reel.media && reel.media.length ? reel.media[0] : null;
    if (!media) return '';
    var isVideo = media.media_type === 'video';
    var mediaUrl = media.media_url || media.storage_path || '';
    var mediaHtml = isVideo
      ? '<video class="reel-card__video" src="' + escapeHtml(mediaUrl) + '" muted loop playsinline preload="metadata"></video>'
      : '<img class="reel-card__video" src="' + escapeHtml(mediaUrl) + '" alt="">';

    var avatarHtml = reel.avatar
      ? '<img src="' + escapeHtml(reel.avatar) + '" alt="" class="reel-card__avatar">'
      : '<div class="reel-card__avatar-placeholder">' + escapeHtml((reel.first_name || '?').charAt(0)) + '</div>';

    var captionHtml = reel.caption_html || escapeHtml(reel.caption || '');
    var musicHtml = reel.music ? '<div class="reel-card__music">🎵 ' + escapeHtml(reel.music.title) + '</div>' : '';

    return (
      '<div class="reel-card" data-testid="reel-card">' +
        mediaHtml +
        '<div class="reel-card__overlay">' +
          '<div class="reel-card__info">' +
            '<a href="/profile/@' + escapeHtml(reel.username) + '" class="reel-card__user">' +
              avatarHtml +
              '<span class="reel-card__username">@' + escapeHtml(reel.username) + '</span>' +
            '</a>' +
            '<div class="reel-card__caption">' + captionHtml + '</div>' +
            musicHtml +
          '</div>' +
          '<div class="reel-card__actions">' +
            '<button class="reel-action' + (reel.viewer_liked ? ' reel-action--active' : '') + '" onclick="window.likeReel(' + reel.id + ')" data-testid="reel-like">❤️<span>' + (reel.like_count || 0) + '</span></button>' +
            '<button class="reel-action" onclick="window.showComments(' + reel.id + ')" data-testid="reel-comment">💬<span>' + (reel.comment_count || 0) + '</span></button>' +
            '<button class="reel-action' + (reel.viewer_saved ? ' reel-action--active' : '') + '" onclick="window.saveReel(' + reel.id + ')" data-testid="reel-save">🔖<span>' + (reel.save_count || 0) + '</span></button>' +
            '<button class="reel-action" onclick="window.shareReel(' + reel.id + ')" data-testid="reel-share">↗<span>' + (reel.share_count || 0) + '</span></button>' +
          '</div>' +
        '</div>' +
        '<button class="reel-card__mute" onclick="window.toggleMute(this)" data-testid="reel-mute">🔇</button>' +
      '</div>'
    );
  }

  /* Player */
  function initPlayer() {
    var videos = document.querySelectorAll('.reel-card__video, .reel-player__video');
    videos.forEach(function (video) {
      video.muted = true;
      video.addEventListener('click', function () {
        if (video.paused) video.play();
        else video.pause();
      });
      video.addEventListener('dblclick', function (e) {
        var reelId = video.getAttribute('data-reel-id');
        if (reelId) likeReel(parseInt(reelId, 10));
        else {
          var card = video.closest('[data-reel-id]');
          if (card) likeReel(parseInt(card.getAttribute('data-reel-id'), 10));
        }
      });
    });
    autoplay();
  }

  function autoplay() {
    var videos = document.querySelectorAll('.reel-card__video');
    var playActive = function (video) {
      videos.forEach(function (other) { if (other !== video) other.pause(); });
      var playPromise = video.play();
      if (playPromise) playPromise.catch(function () { /* browser policy */ });
    };
    if ('IntersectionObserver' in window) {
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting && entry.intersectionRatio >= 0.6) playActive(entry.target);
          else if (!entry.isIntersecting) entry.target.pause();
        });
      }, { threshold: [0.6] });
      videos.forEach(function (video) { observer.observe(video); });
    } else if (videos[0]) playActive(videos[0]);
  }

  window.toggleMute = function (btn) {
    muted = !muted;
    document.querySelectorAll('.reel-card__video, .reel-player__video').forEach(function (video) {
      video.muted = muted;
    });
    if (btn) btn.textContent = muted ? '🔇' : '🔊';
  };

  /* Infinite scroll */
  window.addEventListener('scroll', function () {
    if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 400) {
      loadReels();
    }
  });

  /* Keyboard shortcuts */
  window.addEventListener('keydown', function (e) {
    if (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT') return;
    if (e.key === 'm') toggleMute(document.querySelector('.reel-card__mute'));
  });

  /* Like */
  window.likeReel = function (reelId) {
    var btns = document.querySelectorAll('[onclick*="likeReel(' + reelId + ')"]');
    var wasLiked = btns.length > 0 && btns[0].classList.contains('reel-action--active');
    var url = wasLiked ? '/api/reels/' + reelId + '/unlike' : '/api/reels/' + reelId + '/like';
    api(url, 'POST', null, function () {
      location.reload();
    });
  };

  /* Save */
  window.saveReel = function (reelId) {
    var btns = document.querySelectorAll('[onclick*="saveReel(' + reelId + ')"]');
    var wasSaved = btns.length > 0 && btns[0].classList.contains('reel-action--active');
    var url = wasSaved ? '/api/reels/' + reelId + '/unsave' : '/api/reels/' + reelId + '/save';
    api(url, 'POST', null, function () {
      location.reload();
    });
  };

  /* Share */
  window.shareReel = function (reelId) {
    var modal = document.getElementById('reel-share-modal');
    if (modal) {
      modal.setAttribute('data-reel-id', reelId);
      modal.style.display = 'flex';
    } else {
      var url = window.location.origin + '/reels/' + reelId;
      if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(function () { alert('Link copied!'); });
      } else {
        prompt('Copy link:', url);
      }
    }
  };

  window.closeReelShare = function () {
    var modal = document.getElementById('reel-share-modal');
    if (modal) modal.style.display = 'none';
  };

  window.shareReelToFeed = function () {
    var modal = document.getElementById('reel-share-modal');
    var reelId = modal ? modal.getAttribute('data-reel-id') : null;
    if (reelId) {
      api('/api/reels/' + reelId + '/share', 'POST', { shared_to: 'feed' }, function () {
        closeReelShare();
        location.reload();
      });
    }
  };

  window.copyReelLink = function () {
    var modal = document.getElementById('reel-share-modal');
    var reelId = modal ? modal.getAttribute('data-reel-id') : null;
    if (reelId) {
      var url = window.location.origin + '/reels/' + reelId;
      if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(function () {
          closeReelShare();
          alert('Link copied!');
        });
      } else {
        closeReelShare();
        prompt('Copy link:', url);
      }
    }
  };

  /* Comments */
  window.showComments = function (reelId) {
    window.location.href = '/reels/' + reelId;
  };

  window.focusComment = function (reelId) {
    var input = document.getElementById('reel-comment-input');
    if (input) input.focus();
  };

  window.addComment = function (reelId) {
    var input = document.getElementById('reel-comment-input');
    if (!input || !input.value.trim()) return;
    api('/api/reels/' + reelId + '/comments', 'POST', { content: input.value }, function (data) {
      if (data.ok) location.reload();
      else alert(data.error || 'Failed to comment');
    });
  };

  window.replyComment = function (commentId) {
    var input = document.getElementById('reel-comment-input');
    if (input) {
      input.focus();
      input.setAttribute('data-reply-to', commentId);
    }
  };

  window.likeComment = function (commentId) {
    var btns = document.querySelectorAll('[onclick*="likeComment(' + commentId + ')"]');
    var wasLiked = btns.length > 0 && btns[0].classList.contains('reel-comment__action--active');
    var url = wasLiked ? '/api/reel-comments/' + commentId + '/unlike' : '/api/reel-comments/' + commentId + '/like';
    api(url, 'POST', null, function () {
      location.reload();
    });
  };

  /* Upload */
  var dropzone = document.querySelector('.reel-upload__dropzone');
  var fileInput = document.getElementById('reel-media-input');
  if (dropzone && fileInput) {
    dropzone.addEventListener('click', function () { fileInput.click(); });
    fileInput.addEventListener('change', function () {
      var file = fileInput.files[0];
      if (!file) return;
      if (file.size > 50 * 1024 * 1024) {
        alert('File is too large. Max 50MB.');
        return;
      }
      var preview = document.getElementById('reel-preview-video');
      if (preview) {
        preview.src = URL.createObjectURL(file);
        document.getElementById('reel-media-preview').style.display = 'block';
      }
    });
  }

  window.uploadReel = function () {
    var input = document.getElementById('reel-media-input');
    if (!input || !input.files.length) {
      alert('Please select a video file.');
      return;
    }
    var file = input.files[0];
    var fd = new FormData();
    fd.append('media', file);
    fd.append('caption', document.getElementById('reel-caption') ? document.getElementById('reel-caption').value : '');
    fd.append('visibility', document.getElementById('reel-visibility') ? document.getElementById('reel-visibility').value : 'public');
    fd.append('music_id', document.getElementById('reel-music') ? document.getElementById('reel-music').value : '');
    fd.append('is_nsfw', document.getElementById('reel-nsfw') ? document.getElementById('reel-nsfw').checked : false);

    fetch('/api/reels/create', {
      method: 'POST',
      headers: { 'X-CSRF-Token': csrfToken() },
      body: fd
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.ok) window.location.href = '/reels/' + data.reel_id;
        else alert(data.error || 'Failed to upload reel');
      })
      .catch(function () { alert('Upload failed'); });
  };

  window.editReel = function (reelId) {
    var data = {
      caption: document.getElementById('reel-caption') ? document.getElementById('reel-caption').value : '',
      visibility: document.getElementById('reel-visibility') ? document.getElementById('reel-visibility').value : 'public',
      is_nsfw: document.getElementById('reel-nsfw') ? document.getElementById('reel-nsfw').checked : false
    };
    api('/api/reels/' + reelId + '/edit', 'POST', data, function (result) {
      if (result.ok) window.location.href = '/reels/' + reelId;
      else alert(result.error || 'Failed to edit reel');
    });
  };

  if (document.querySelector('.reel-player__video')) initPlayer();
  else if (document.querySelector('.reels')) initPlayer();

})();
