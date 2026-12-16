/* Reels JavaScript */

(function () {
  'use strict';

  const viewport = document.getElementById('reels-viewport');
  const seen = new Set(Array.from(document.querySelectorAll('.reels__item'), el => el.dataset.reelId));
  let offset = seen.size;
  let hasMore = offset >= 20;
  let loading = false;
  let observer;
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
      .then(async response => {
        if (response.status === 401 || response.redirected) {
          location.assign('/auth/login?next=' + encodeURIComponent(location.pathname + location.search));
          return;
        }
        const result = await response.json();
        if (!response.ok || result.ok === false) throw new Error(result.error || 'Unable to save changes.');
        cb(result);
      })
      .catch(error => alert(error.message || 'Check your connection and try again.'));
  }

  async function loadReels() {
    if (!viewport || loading || !hasMore) return;
    loading = true;
    const loader = document.getElementById('reels-loader');
    loader.style.display = 'block';
    try {
      const url = new URL(location.href);
      url.searchParams.set('cards','1');
      url.searchParams.set('offset',offset);
      const response = await fetch(url);
      if (!response.ok || response.redirected) throw new Error();
      const template = document.createElement('template');
      template.innerHTML = await response.text();
      const items = template.content.querySelectorAll('.reels__item');
      hasMore = items.length === 5;
      offset += items.length;
      for (const item of items) {
        if (seen.has(item.dataset.reelId)) continue;
        seen.add(item.dataset.reelId);
        viewport.append(item);
      }
      initPlayer();
      loader.style.display = 'none';
    } catch {
      const retry = document.createElement('button');
      retry.textContent = 'Retry loading reels';
      retry.onclick = () => { hasMore = true; loadReels(); };
      loader.replaceChildren(retry);
      hasMore = false;
    } finally {
      loading = false;
    }
  }

  /* Player */
  function initPlayer() {
    document.querySelectorAll('.reel-card__video, .reel-player__video').forEach(media => {
      if (media.dataset.checked) return;
      media.dataset.checked = '1';
      const mute = media.closest('.reel-card')?.querySelector('.reel-card__mute');
      if (mute && !media.closest('.reel-card').querySelector('video')) mute.remove();
      const unavailable = () => {
        if (!media.isConnected) return;
        const note = document.createElement('p');
        note.textContent = 'Media unavailable';
        note.setAttribute('role','status');
        media.replaceWith(note);
        mute?.remove();
      };
      media.addEventListener('error', unavailable, {once:true});
      if (media.error || (media.complete && !media.naturalWidth)) unavailable();
    });
    var videos = document.querySelectorAll('video.reel-card__video, video.reel-player__video');
    videos.forEach(function (video) {
      if (video.dataset.bound) return;
      video.dataset.bound = '1';
      if (video.controls) return;
      video.muted = muted;
      const control = video.closest('.reel-card')?.querySelector('.reel-card__mute');
      if (control) control.textContent = muted ? '🔇' : '🔊';
      video.addEventListener('click', function () {
        if (video.paused) video.play().catch(() => {video.controls = true;});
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
    if (observer) observer.disconnect();
    var videos = document.querySelectorAll('video.reel-card__video');
    var playActive = function (video) {
      videos.forEach(function (other) { if (other !== video) other.pause(); });
      var playPromise = video.play();
      if (playPromise) playPromise.catch(function () { /* browser policy */ });
    };
    if ('IntersectionObserver' in window) {
      observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting && entry.intersectionRatio >= 0.6) playActive(entry.target);
          else entry.target.pause();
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
    document.querySelectorAll('.reel-card__mute').forEach(b => b.textContent = muted ? '🔇' : '🔊');
  };

  viewport?.addEventListener('scroll', () => {
    if (viewport.scrollTop + viewport.clientHeight >= viewport.scrollHeight - 400) loadReels();
  }, {passive:true});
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
        navigator.clipboard.writeText(url).then(function () { alert('Link copied!'); }).catch(() => prompt('Copy link', url));
      } else {
        prompt('Copy link:', url);
      }
    }
  };

  window.closeReelShare = function () {
    var modal = document.getElementById('reel-share-modal');
    if (modal) modal.style.display = 'none';
  };

  const nativeShare = document.getElementById('native-share');
  if (nativeShare && navigator.share) {
    nativeShare.hidden = false;
    nativeShare.onclick = async () => {
      const id = document.getElementById('reel-share-modal').dataset.reelId;
      try {
        await navigator.share({url: location.origin + '/reels/' + id});
        closeReelShare();
      } catch (error) {
        if (error.name !== 'AbortError') copyReelLink();
      }
    };
  }

  window.copyReelLink = function () {
    var modal = document.getElementById('reel-share-modal');
    var reelId = modal ? modal.getAttribute('data-reel-id') : null;
    if (reelId) {
      var url = window.location.origin + '/reels/' + reelId;
      if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(function () {
          closeReelShare();
          alert('Link copied!');
        }).catch(() => prompt('Copy link', url));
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
    api('/api/reels/' + reelId + '/comments', 'POST', { content: input.value, parent_id: Number(input.dataset.replyTo) || null }, function (data) {
      if (data.ok) location.reload();
      else alert(data.error || 'Failed to comment');
    });
  };

  window.replyComment = function (commentId) {
    var input = document.getElementById('reel-comment-input');
    if (input) {
      input.focus();
      input.dataset.replyTo = commentId;
      input.placeholder = 'Write a reply…';
      const cancel = document.getElementById('cancel-reply');
      cancel.hidden = false;
      cancel.onclick = () => {
        delete input.dataset.replyTo;
        input.placeholder = 'Write a comment…';
        cancel.hidden = true;
        input.focus();
      };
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
