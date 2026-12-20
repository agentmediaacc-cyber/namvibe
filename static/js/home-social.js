/* Social home interactions: stories, safe media preview, and realtime refresh. */
(function () {
  'use strict';
  // The photo can become restricted between rendering and image loading.
  function replaceUnavailablePhoto(img) {
    if (!(img instanceof HTMLImageElement) || !img.matches('.post-card__avatar,.story-tile__avatar img,.home-person__avatar img')) return;
    var card = img.closest('.post-card__user,.story-tile,.home-person');
    var label = card && card.querySelector('strong');
    var initial = document.createElement('span');
    initial.className = img.matches('.post-card__avatar') ? 'post-card__avatar-placeholder' : 'nv-initial';
    initial.textContent = ((label && label.textContent.trim()) || 'N').replace(/^@/, '').slice(0,1).toUpperCase();
    img.replaceWith(initial);
  }
  document.addEventListener('error', function (event) { replaceUnavailablePhoto(event.target); }, true);
  document.querySelectorAll('.post-card__avatar,.story-tile__avatar img,.home-person__avatar img').forEach(function (img) {
    if (img.complete && !img.naturalWidth) replaceUnavailablePhoto(img);
  });
  var rail = document.querySelector('[data-story-rail]');
  if (!rail) return;
  var viewer = document.querySelector('[data-story-viewer]');
  var editor = document.querySelector('[data-media-editor]');
  var guest = document.body.classList.contains("social-home--guest");
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  // The API returns stories oldest first. Group each author's latest first
  // so opening a cover also gives access to all of their earlier slides.
  function storyButtons() {
    var groups = new Map();
    Array.from(rail.querySelectorAll('[data-story-id]')).reverse().forEach(function (button) {
      var author = button.dataset.storyAuthor;
      if (!groups.has(author)) groups.set(author, []);
      groups.get(author).push(button);
    });
    return Array.from(groups.values()).flat();
  }

  function loadPreview(media) {
    if (media.hasAttribute('src') || !media.closest('.nv-story-cover')) return;
    if (media.tagName === 'VIDEO') {
      media.muted = true;
      media.playsInline = true;
      media.preload = 'metadata';
      media.onloadedmetadata = function () {
        if (media.duration > 0) media.currentTime = Math.min(0.3, media.duration / 2);
      };
      media.onloadeddata = function () { media.classList.add('ready'); };
    } else {
      media.alt = '';
      media.decoding = 'async';
      media.onload = function () { media.classList.add('ready'); };
    }
    media.onerror = function () {
      if (!media.closest('.nv-story-cover')) return;
      media.parentElement.querySelector('.nv-story-copy').textContent =
        media.parentElement.dataset.fallback || 'Open story';
      media.remove();
    };
    media.src = media.dataset.src;
  }
  var previewObserver = window.IntersectionObserver && new IntersectionObserver(function (entries, observer) {
    entries.forEach(function (entry) {
      if (!entry.isIntersecting) return;
      observer.unobserve(entry.target);
      loadPreview(entry.target);
    });
  }, {rootMargin: '80px 140px'});

  function showCover(button, source, count) {
    var item = payload(source);
    if (!item) return;
    var key = JSON.stringify([item.id,item.media,item.caption,count]);
    if (button.dataset.coverKey === key) return;
    clearCover(button);
    button.dataset.coverKey = key;
    var cover = document.createElement('span');
    cover.className = 'nv-story-cover';
    cover.setAttribute('aria-hidden','true');
    cover.dataset.fallback = item.caption;
    var copy = document.createElement('span');
    copy.className = 'nv-story-copy';
    copy.textContent = item.media ? 'Loading…' : item.caption;
    cover.appendChild(copy);
    button.prepend(cover);
    var video = item.type === 'video';
    if (item.media) {
      var early = !video && window.nvFirstCover && window.nvFirstCover.getAttribute('src') === item.media;
      var media = early ? window.nvFirstCover : document.createElement(video ? 'video' : 'img');
      if (early) {
        window.nvFirstCover = null;
        media.alt = '';
        media.onload = function () { media.classList.add('ready'); };
        media.onerror = function () { copy.textContent = item.caption || 'Open story'; media.remove(); };
        if (media.complete && media.naturalWidth) media.classList.add('ready');
        else if (media.complete) media.removeAttribute('src');
      }
      media.dataset.src = item.media;
      media.tabIndex = -1;
      cover.appendChild(media);
      if (previewObserver) previewObserver.observe(media);
      else loadPreview(media);
    }
    if (count > 1 || video) {
      var badge = document.createElement('span');
      badge.className = 'nv-story-count';
      badge.textContent = (video ? '▶ ' : '') + (count > 1 ? count : '');
      cover.appendChild(badge);
    }
    if (button !== source) return;
    button.setAttribute('aria-label', 'View ' + item.name + ' · ' +
      (video ? 'Video' : item.media ? 'Photo' : 'Text') + (count > 1 ? ' · ' + count + ' stories' : '') +
      (item.caption ? ' · ' + item.caption.slice(0,100) : ''));
  }

  function clearCover(button) {
    var cover = button.querySelector('.nv-story-cover');
    if (!cover) return;
    var media = cover.querySelector('img,video');
    if (media && previewObserver) previewObserver.unobserve(media);
    cover.remove();
    delete button.dataset.coverKey;
  }
  var expiryTimer;
  function storyStats(button) {
    var views = Number(button.dataset.storyViews) || 0;
    var shares = Number(button.dataset.storyShares) || 0;
    return views + (views === 1 ? ' viewer' : ' viewers') + ' · ' + shares + (shares === 1 ? ' sharer' : ' sharers');
  }
  var strip = rail.querySelector('.home-stories__rail');
  var watchAll = rail.querySelector('[data-play-stories]');
  watchAll.onclick = function () { if (storyButtons().length) openStory(0); };
  function updateSteps() {
    rail.querySelectorAll('[data-rail-step]').forEach(function (step) {
      step.hidden = strip.scrollWidth <= strip.clientWidth + 1;
      step.disabled = Number(step.dataset.railStep) < 0 ? strip.scrollLeft <= 1 :
        strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1;
    });
  }
  rail.querySelectorAll('[data-rail-step]').forEach(function (step) {
    step.onclick = function () {
      strip.scrollBy({left:Number(step.dataset.railStep)*strip.clientWidth*0.82,
        behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
    };
  });
  strip.addEventListener('scroll',updateSteps,{passive:true});
  if (window.ResizeObserver) new ResizeObserver(updateSteps).observe(strip);
  function syncOwnStory() {
    window.clearTimeout(expiryTimer);
    var nearest = Infinity;
    var authors = new Map();
    storyButtons().forEach(function (button) {
      var expiry = Number(button.dataset.storyExpiry);
      if (expiry <= Date.now()) { clearCover(button); button.remove(); return; }
      if (Number.isFinite(expiry)) nearest = Math.min(nearest, expiry);
      var author = button.dataset.storyAuthor;
      button.hidden = authors.has(author) || button.hasAttribute('data-story-own');
      if (!authors.has(author)) authors.set(author, []);
      authors.get(author).push(button);
      if (button.hidden) clearCover(button);
    });
    var rank = 0;
    authors.forEach(function (group) {
      if (group[0].hidden) return;
      group[0].style.order = ++rank;
      showCover(group[0], group[0], group.length);
    });
    if (Number.isFinite(nearest)) expiryTimer = window.setTimeout(syncOwnStory, Math.max(1, nearest - Date.now() + 1));
    var buttons = storyButtons();
    watchAll.hidden = !buttons.length;
    requestAnimationFrame(updateSteps);
    var empty = rail.querySelector('.home-stories__empty');
    if (empty) empty.hidden = buttons.length > 0;
    if (viewer && viewer.open) {
      var active = buttons.find(function (b) { return b.dataset.storyId === viewer.dataset.activeStory; });
      if (!active) openStory(current + 1);
      else if (active.hasAttribute('data-story-own')) viewer.querySelector('[data-story-stats]').textContent = storyStats(active);
    }
    var own = rail.querySelector('.story-tile--own');
    if (!own) return;
    var stories = rail.querySelectorAll('[data-story-own]');
    var latest = stories[stories.length - 1];
    var summary = own.querySelector('.own-story-summary');
    if (latest) showCover(own, latest, stories.length);
    else clearCover(own);
    own.dataset.preview = latest ? latest.dataset.storyId : '';
    rail.querySelector('.own-story-add').hidden = !latest;
    own.classList.toggle('has-story', Boolean(latest));
    own.setAttribute('aria-label', latest ? 'View your latest story, ' + storyStats(latest) : 'Create your story');
    summary.textContent = latest ? storyStats(latest) : '';
  }
  syncOwnStory();
  var current = -1;

  var paused = false;

  function payload(button) {
    var node = button && button.querySelector('[data-story-media]');
    return node ? {
      id: button.getAttribute('data-story-id'),
      media: window.nvScreenMedia(node.getAttribute('data-story-media') || '', node.getAttribute('data-story-type')),
      type: node.getAttribute('data-story-type') || 'text',
      caption: node.getAttribute('data-story-caption') || '',
      name: node.getAttribute('data-story-name') || 'NamVibe member',
      avatar: node.getAttribute('data-story-avatar') || ''
    } : null;
  }
  // Keep a single pass through the visible stories, starting at the chosen card.
  var queue = [];
  var frameId, elapsed = 0, started = 0, ready = false, generation = 0;
  var video = viewer.querySelector('[data-story-viewer-video]');
  var img = viewer.querySelector('[data-story-viewer-image]');
  var caption = viewer.querySelector('[data-story-viewer-caption]');
  var pauseButton = viewer.querySelector('[data-story-pause]');
  var soundButton = viewer.querySelector('[data-story-sound]');
  var progress = viewer.querySelector('[data-story-progress]');
  var muted = true;
  // Borrow the already decoded cover node. Assigning the protected URL to
  // a second element forces another authorization, redirect and download.
  var borrowed = null, prepared = null;
  function coverFor(button) {
    if (button.hasAttribute('data-story-own')) {
      var own = rail.querySelector('.story-tile--own');
      if (own && own.dataset.preview === button.dataset.storyId) button = own;
    }
    return button.querySelector('.nv-story-cover img,.nv-story-cover video');
  }
  function prepareNext() {
    if (!viewer.open || document.hidden || navigator.connection?.saveData) return;
    var next = storyButtons().find(function (b) {return b.dataset.storyId === queue[current+1];});
    if (!next) return;
    var item = payload(next);
    if (!item.media) return;
    var cover = coverFor(next);
    if (cover) {loadPreview(cover); return;}
    if (prepared && prepared.dataset.src === item.media) return;
    prepared = document.createElement(item.type === 'video' ? 'video' : 'img');
    prepared.dataset.src = item.media;
    prepared.fetchPriority = 'low';
    if (item.type === 'video') {prepared.muted=true;prepared.preload='metadata';prepared.playsInline=true;}
    prepared.src = item.media;
  }
  function useReadyMedia(button, item) {
    var media = coverFor(button);
    if (!media && prepared && prepared.dataset.src === item.media) media = prepared;
    if (!media || media.dataset.src !== item.media || media.error || !media.isConnected && media !== prepared) return false;
    var isVideo = item.type === 'video';
    if (isVideo !== (media.tagName === 'VIDEO')) return false;
    if (previewObserver) previewObserver.unobserve(media);
    var original = isVideo ? video : img;
    var marker = document.createComment('cover');
    if (media.parentNode) media.replaceWith(marker);
    if (media === prepared) prepared = null;
    borrowed = {original:original,marker:marker,media:media};
    media.onload = media.onloadedmetadata = media.onerror = media.onloadeddata = null;
    media.hidden = true;
    media.fetchPriority = 'high';
    original.replaceWith(media);
    if (isVideo) {video = media;media.setAttribute('data-story-viewer-video','');}
    else {img = media;media.setAttribute('data-story-viewer-image','');}
    return media.hasAttribute('src');
  }
  function stopPlayback() {
    generation++;
    cancelAnimationFrame(frameId);
    img.onload = img.onerror = video.onloadeddata = video.onended = video.onerror = null;
    video.pause();
    if (borrowed) {
      var media = borrowed.media;
      var original = borrowed.original;
      media.replaceWith(original);
      if (media === video) {video=original;media.removeAttribute('data-story-viewer-video');}
      else {img=original;media.removeAttribute('data-story-viewer-image');}
      media.hidden=false;
      if (borrowed.marker.isConnected) {
        borrowed.marker.replaceWith(media);
        if (media.tagName==='VIDEO') {
          media.muted=true;
          if (media.readyState) media.currentTime=0;
          media.onloadeddata=function(){media.classList.add('ready');};
        } else media.onload=function(){media.classList.add('ready');};
        if (media.naturalWidth || media.readyState>=2) media.classList.add('ready');
      } else if (media.tagName==='VIDEO') {media.removeAttribute('src');media.load();}
      borrowed=null;
    }
    img.removeAttribute('src');
    if (video.hasAttribute('src')) {video.removeAttribute('src');video.load();}
    img.hidden = video.hidden = true;
    ready = paused = false;
    elapsed = 0;
  }
  function tick(now) {
    if (!viewer.open || !ready || paused) return;
    var fraction = video.hidden ? (elapsed + now - started) / 5000 :
      (video.duration ? video.currentTime / video.duration : 0);
    var active = progress.children[current];
    if (active) active.style.setProperty('--played', Math.max(0,Math.min(100,fraction * 100)) + '%');
    if (video.hidden && fraction >= 1) { openStory(current + 1); return; }
    frameId = requestAnimationFrame(tick);
  }
  function playSlide() {
    if (!ready || paused) return;
    started = performance.now();
    cancelAnimationFrame(frameId);
    frameId = requestAnimationFrame(tick);
    var token = generation;
    if (!video.hidden) video.play().catch(function () {
      if (token === generation && !video.hidden) setPaused(true);
    });
  }
  function setPaused(value) {
    if (paused === value) return;
    paused = value;
    pauseButton.textContent = paused ? 'Resume' : 'Pause';
    if (paused) {
      cancelAnimationFrame(frameId);
      if (ready && video.hidden) elapsed += performance.now() - started;
      video.pause();
    } else playSlide();
  }
  function openStory(index) {
    if (!viewer.open) {
      var all = storyButtons();
      if (!all[index]) return;
      queue = all.slice(index).concat(all.slice(0,index)).map(function (b) {return b.dataset.storyId;});
      index = 0;
      document.querySelectorAll('video,audio').forEach(function (media) { if (!media.paused) media.pause(); });
      document.documentElement.classList.add('nv-watching');
      viewer.showModal();
    }
    if (index < 0) return;
    var available = new Map(storyButtons().map(function (b) { return [b.dataset.storyId,b]; }));
    var button = available.get(queue[index]);
    while (!button && index < queue.length) button = available.get(queue[++index]);
    if (!button) { closeStory(); return; }
    current = index;
    var item = payload(button);
    stopPlayback();
    var token = generation;
    viewer.dataset.activeStory = item.id;
    viewer.querySelector('[data-story-stats]').textContent = button.hasAttribute('data-story-own') ? storyStats(button) : '';
    viewer.querySelector('[data-story-share]').hidden = guest || button.dataset.storyPrivate === '1';
    viewer.querySelector('[data-story-prev]').disabled = current === 0;
    viewer.querySelector('[data-story-position]').textContent = (current + 1) + ' / ' + queue.length;
    pauseButton.textContent = 'Pause';
    soundButton.hidden = item.type !== 'video' || !item.media;
    soundButton.textContent = muted ? 'Unmute' : 'Mute';
    progress.replaceChildren();
    queue.forEach(function (_, position) {
      var segment = document.createElement('span');
      segment.className = position === current ? 'is-active' : (position < current ? 'is-complete' : '');
      progress.appendChild(segment);
    });
    viewer.querySelector('[data-story-viewer-name]').textContent = item.name;
    var avatar = viewer.querySelector('[data-story-viewer-avatar]');
    avatar.textContent = item.avatar ? '' : item.name.slice(0,1).toUpperCase();
    avatar.style.backgroundImage = item.avatar ? 'url("' + encodeURI(item.avatar) + '")' : '';
    caption.textContent = item.caption;
    caption.scrollTop = 0;
    viewer.classList.toggle('nv-text-story',!item.media);
    function begin() {
      if (token !== generation || ready) return;
      ready = true;
      playSlide();
      prepareNext();
      if (!guest) fetch('/api/stories/' + encodeURIComponent(item.id) + '/view', {
        method:'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/json'},body:'{}',credentials:'same-origin'
      }).catch(function () {});
    }
    function unavailable() {
      if (token !== generation) return;
      img.hidden = video.hidden = soundButton.hidden = true;
      caption.textContent = 'This story is unavailable.';
      viewer.classList.add('nv-text-story');
      ready = true;
      elapsed = 2500;
      playSlide();
    }
    var reused = item.media && useReadyMedia(button,item);
    video.onloadeddata = null;
    if (item.type === 'video' && item.media) {
      video.hidden = false;
      video.muted = muted;
      video.onended = function () { if (token === generation) openStory(current + 1); };
      video.onerror = unavailable;
      video.onloadeddata = begin;
      video.preload='auto';
      if (!reused) { video.src = item.media; video.load(); }
      else {
        if (video.readyState) video.currentTime=0;
        if (video.readyState>=2) begin();
      }
      if (!ready && !paused) video.play().catch(function () {
        if (token===generation && !ready) setPaused(true);
      });
    } else if (item.media) {
      caption.textContent = 'Loading story…';
      img.onload = function () {
        img.hidden = false;
        caption.textContent = item.caption;
        begin();
      };
      img.onerror = unavailable;
      if (!reused) img.src = item.media;
      else if (img.complete && img.naturalWidth) img.onload();
    } else begin();
    if (document.hidden) setPaused(true);
  }
  function closeStory() {
    stopPlayback();
    queue = [];
    prepared = null;
    document.documentElement.classList.remove('nv-watching');
    if (viewer.open) viewer.close();
  }
  rail.addEventListener('click',function (event) {
    var story = event.target.closest('[data-story-id]');
    if (story) openStory(storyButtons().indexOf(story));
  });
  viewer.querySelector('[data-story-close]').onclick = closeStory;
  viewer.querySelector('[data-story-prev]').onclick = function () {openStory(current - 1);};
  viewer.querySelector('[data-story-next]').onclick = function () {openStory(current + 1);};
  soundButton.onclick = function () {
    muted = !muted;
    video.muted = muted;
    soundButton.textContent = muted ? 'Unmute' : 'Mute';
  };
  pauseButton.onclick = function () { setPaused(!paused); };
  viewer.addEventListener('cancel',function (event) {event.preventDefault();closeStory();});
  viewer.addEventListener('keydown',function (event) {
    if (event.key === 'ArrowRight') openStory(current+1);
    else if (event.key === 'ArrowLeft') openStory(current-1);
    else if (event.key === ' ' && event.target.tagName !== 'BUTTON') setPaused(!paused);
    else return;
    event.preventDefault();
  });
  var storyContent = viewer.querySelector('.story-viewer__content');
  var touch, ignoreUntil = 0;
  storyContent.addEventListener('click',function (event) {
    if (performance.now() < ignoreUntil || event.target.closest('button,.story-viewer__controls,p')) return;
    openStory(current + (event.clientX < window.innerWidth / 2 ? -1 : 1));
  });
  storyContent.addEventListener('touchstart',function (event) {
    touch = event.target.closest('button,.story-viewer__controls') ? null : event.touches[0];
  },{passive:true});
  storyContent.addEventListener('touchend',function (event) {
    if (!touch) return;
    var dx = event.changedTouches[0].clientX - touch.clientX;
    var dy = event.changedTouches[0].clientY - touch.clientY;
    if (Math.abs(dx) > Math.max(45,Math.abs(dy))) {
      ignoreUntil = performance.now()+450;
      openStory(current + (dx > 0 ? -1 : 1));
    }
    touch = null;
  },{passive:true});
  document.addEventListener('visibilitychange',function () { if (document.hidden && viewer.open) setPaused(true); });
  var editorMode = 'post';
  var storyMode = 'image';

  var input = editor && editor.querySelector('[data-media-input]');
  var preview = editor && editor.querySelector('[data-media-preview]');
  var editorTools = editor && editor.querySelector('[data-editor-tools]');
  var editorItems = editor && editor.querySelector('[data-editor-items]');
  var editorAspect = editor && editor.querySelector('[data-editor-aspect]');
  var editorZoom = editor && editor.querySelector('[data-editor-zoom]');
  var mediaItems = [];
  var activeMedia = 0;

  function revokeMedia(item) {
    if (item && item.url) URL.revokeObjectURL(item.url);
  }
  function aspectValue(value, width, height) {
    if (value === 'original') return width / height;
    var parts = value.split(':');
    return Number(parts[0]) / Number(parts[1]);
  }
  function decodeEditorImage(item) {
    if (window.createImageBitmap) {
      return createImageBitmap(item.file, {imageOrientation: 'from-image'}).catch(function () {
        return decodeEditorImageFallback(item.url);
      });
    }
    return decodeEditorImageFallback(item.url);
  }
  function decodeEditorImageFallback(url) {
    return new Promise(function (resolve, reject) {
      var image = new Image(); image.onload = function () { resolve(image); }; image.onerror = reject; image.src = url;
    });
  }
  var studioLoader;
  function ensureStudio() {
    if (window.NamVibePhotoEditor) return Promise.resolve();
    if (!studioLoader) {
      studioLoader = Promise.all([
        new Promise(function (resolve, reject) {
          var link = document.createElement('link'); link.rel = 'stylesheet';
          link.href = '/static/css/photo-editor.css?v=studio20261208r4';
          link.onload = resolve; link.onerror = function () { link.remove(); reject(new Error()); };
          document.head.appendChild(link);
        }),
        import('/static/js/photo-editor.js?v=studio20261208r4')
      ]).catch(function (error) { studioLoader = null; throw error; });
    }
    return studioLoader;
  }
  async function openPhotoStudio(item, button) {
    button.disabled = true;
    try {
      await ensureStudio();
      if (!editor.open || mediaItems.indexOf(item) === -1) return;
      editor.close('studio');
      var edited = await window.NamVibePhotoEditor.open(item.file, {mediaType:'gallery',saveLabel:'Use this photo'});
      if (edited) {
        revokeMedia(item); item.file = edited; item.url = URL.createObjectURL(edited);
        item.studioEdit = true; item.transform = {aspect:'original',zoom:1,rotation:0};
      }
    } catch (_) { button.textContent = 'Retry photo studio'; }
    finally {
      button.disabled = false;
      if (!editor.open && editor.returnValue === 'studio') { editor.showModal(); renderEditor(); }
    }
  }
  function renderImagePreview(item, node) {
    if (item.studioEdit && item.transform.aspect === 'original' && item.transform.rotation === 0 && item.transform.zoom === 1) {
      var img = document.createElement('img'); img.src = item.url; img.alt = 'Edited photo preview'; node.replaceChildren(img);
      item.editedBlob = item.file; item.editedBlobPromise = Promise.resolve(item.file); return;
    }
    var transform = item.transform;
    item.editedBlobPromise = decodeEditorImage(item).then(function (image) {
      var width = image.naturalWidth || image.width;
      var height = image.naturalHeight || image.height;
      var ratio = aspectValue(transform.aspect, width, height);
      var baseW = width;
      var baseH = height;
      if (baseW / baseH > ratio) baseW = baseH * ratio;
      else baseH = baseW / ratio;
      var cropW = baseW / transform.zoom;
      var cropH = baseH / transform.zoom;
      var cropX = (width - cropW) / 2;
      var cropY = (height - cropH) / 2;
      var scale = Math.min(1, 2048 / Math.max(cropW, cropH));
      var rotated = transform.rotation === 90 || transform.rotation === 270;
      var canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round((rotated ? cropH : cropW) * scale));
      canvas.height = Math.max(1, Math.round((rotated ? cropW : cropH) * scale));
      var ctx = canvas.getContext('2d');
      ctx.translate(canvas.width / 2, canvas.height / 2);
      ctx.rotate(transform.rotation * Math.PI / 180);
      ctx.drawImage(image, (-cropX - cropW / 2) * scale, (-cropY - cropH / 2) * scale, width * scale, height * scale);
      node.replaceChildren(canvas);
      item.output = {width: canvas.width, height: canvas.height, aspect: transform.aspect,
        rotation: transform.rotation, zoom: transform.zoom, cropX: cropX, cropY: cropY,
        cropWidth: cropW, cropHeight: cropH};
      return new Promise(function (resolve, reject) {
        canvas.toBlob(function (blob) { if (!blob) return reject(new Error('image_encode_failed')); item.editedBlob = blob; resolve(blob); }, 'image/jpeg', .9);
      });
    });
    item.editedBlobPromise.catch(function () {});
  }
  function renderEditor() {
    if (!preview) return;
    preview.replaceChildren();
    if (editor) editor.classList.toggle('has-media', mediaItems.length > 0);
    if (!mediaItems.length) {
      if (editorTools) editorTools.hidden = true;
      if (editorItems) editorItems.replaceChildren();
      return;
    }
    if (editorAspect) editorAspect.value = mediaItems[activeMedia].transform.aspect;
    if (editorZoom) editorZoom.value = String(mediaItems[activeMedia].transform.zoom);
    if (editorTools) editorTools.hidden = false;
    mediaItems.forEach(function (item, index) {
      var wrap = document.createElement('div');
      wrap.className = 'media-editor__item-preview';
      wrap.hidden = index !== activeMedia;
      if (item.file.type.indexOf('video/') === 0) {
        var video = document.createElement('video');
        video.src = item.url; video.controls = true; video.playsInline = true; video.setAttribute("controlslist","nofullscreen");
        video.preload = 'metadata'; video.muted = true; video.setAttribute('aria-label', 'Selected video preview');
        wrap.appendChild(video);
      } else {
        renderImagePreview(item, wrap);
      }
      preview.appendChild(wrap);
    });
    if (editorItems) {
      editorItems.replaceChildren();
      mediaItems.forEach(function (item, index) {
        var row = document.createElement('div'); row.className = 'media-editor__item'; row.draggable = true;
        var label = document.createElement('span'); label.textContent = (index + 1) + '. ' + item.file.name; row.appendChild(label);
        if (['image/jpeg','image/webp','image/png'].includes(item.file.type)) {
          var edit = document.createElement('button'); edit.type = 'button'; edit.textContent = 'Photo studio';
          edit.addEventListener('click', function (event) { event.stopPropagation(); openPhotoStudio(item, edit); }); row.appendChild(edit);
        }
        var up = document.createElement('button'); up.type = 'button'; up.textContent = '↑'; up.setAttribute('aria-label', 'Move media up'); up.disabled = index === 0; up.onclick = function () { moveMedia(index, -1); }; row.appendChild(up);
        var down = document.createElement('button'); down.type = 'button'; down.textContent = '↓'; down.setAttribute('aria-label', 'Move media down'); down.disabled = index === mediaItems.length - 1; down.onclick = function () { moveMedia(index, 1); }; row.appendChild(down);
        var remove = document.createElement('button'); remove.type = 'button'; remove.textContent = 'Remove'; remove.onclick = function () { revokeMedia(mediaItems[index]); mediaItems.splice(index, 1); activeMedia = Math.min(activeMedia, Math.max(0, mediaItems.length - 1)); renderEditor(); }; row.appendChild(remove);
        row.onclick = function () { activeMedia = index; renderEditor(); };
        row.addEventListener('dragstart', function (event) { event.dataTransfer.setData('text/plain', String(index)); });
        row.addEventListener('dragover', function (event) { event.preventDefault(); });
        row.addEventListener('drop', function (event) { event.preventDefault(); var from = Number(event.dataTransfer.getData('text/plain')); if (Number.isInteger(from) && from !== index) { var item = mediaItems.splice(from, 1)[0]; mediaItems.splice(index, 0, item); activeMedia = index; renderEditor(); } });
        editorItems.appendChild(row);
      });
    }
  }
  function moveMedia(index, delta) {
    var target = index + delta;
    if (target < 0 || target >= mediaItems.length) return;
    var item = mediaItems.splice(index, 1)[0]; mediaItems.splice(target, 0, item); activeMedia = target; renderEditor();
  }
  function resetEditorTransform() {
    var item = mediaItems[activeMedia];
    if (!item) return;
    item.transform = { aspect: 'original', zoom: 1, rotation: 0 };
    if (editorAspect) editorAspect.value = item.transform.aspect;
    if (editorZoom) editorZoom.value = '1';
    renderEditor();
  }
  function showEditor(kind) {
    if (!editor) return;
    if (input && kind) input.accept = kind === 'video' ? 'video/*' : 'image/*,video/*';
    var modes = editor.querySelector('[data-story-modes]');
    if (modes) modes.hidden = editorMode !== 'story';
    editor.classList.toggle('is-story-create', editorMode === 'story');
    editor.querySelector('h2').textContent = editorMode === 'story' ? 'Create story' : 'Preview your vibe';
    if (input) { input.hidden = editorMode === 'story'; input.multiple = editorMode !== 'story'; }
    if (modes) modes.querySelectorAll('[data-story-mode]').forEach(function(b){b.setAttribute('aria-pressed',String(b.dataset.storyMode === storyMode));});
    var pick = editor.querySelector('[data-story-pick]'); if (pick) pick.hidden = editorMode !== 'story';
    if (postButton) postButton.textContent = editorMode === 'story' ? 'Share story' : 'Continue to publish';
    if (!editor.open) editor.showModal();
  }
  document.querySelectorAll('[data-open-editor]').forEach(function (el) { el.addEventListener('click', function (event) { event.preventDefault(); editorMode = 'post'; showEditor(el.getAttribute('data-media-kind') || 'image'); }); });
  document.querySelectorAll('[data-story-create]').forEach(function (el) { el.addEventListener('click', function () { if (el.classList.contains('story-tile--own') && el.classList.contains('has-story')) { var own = rail.querySelector('[data-story-id="' + el.dataset.preview + '"]'); if (own) { openStory(storyButtons().indexOf(own)); return; } } editorMode = 'story'; storyMode = 'image'; showEditor('image'); }); });
  if (editor) editor.querySelectorAll('[data-story-mode]').forEach(function (button) {
    button.addEventListener('click', function () {
      storyMode = button.dataset.storyMode;
      mediaItems.forEach(revokeMedia); mediaItems = []; activeMedia = 0;
      input.value = ''; input.hidden = true;
      var pick = editor.querySelector('[data-story-pick]'); if(pick) pick.hidden = storyMode === 'text';
      input.accept = storyMode === 'video' ? 'video/*' : 'image/*';
      editor.querySelectorAll('[data-story-mode]').forEach(function (b) { b.setAttribute('aria-pressed', String(b === button)); });
      renderEditor();
      if (storyMode === 'text') editor.querySelector('[data-media-caption]').focus(); else input.click();
    });
  });
  if (editor) editor.querySelector('[data-story-pick]').addEventListener('click', function(){input.click();});
  if (input) input.addEventListener('change', function () {
    var selected = Array.prototype.slice.call(input.files || []);
    if (editorMode === 'story') { selected = selected.slice(0, 1); if (selected.length) { mediaItems.forEach(revokeMedia); mediaItems = []; } }
    selected.forEach(function (file) {
      mediaItems.push({file: file, url: URL.createObjectURL(file), editedBlob: null,
        transform: {aspect: 'original', zoom: 1, rotation: 0}});
    });
    activeMedia = Math.max(0, mediaItems.length - 1);
    renderEditor();
  });
  if (editorAspect) editorAspect.addEventListener('change', function () { if (mediaItems[activeMedia]) mediaItems[activeMedia].transform.aspect = editorAspect.value; renderEditor(); });
  if (editorZoom) editorZoom.addEventListener('input', function () { if (mediaItems[activeMedia]) mediaItems[activeMedia].transform.zoom = Number(editorZoom.value) || 1; renderEditor(); });
  var rotateLeft = editor && editor.querySelector('[data-editor-rotate-left]');
  var rotateRight = editor && editor.querySelector('[data-editor-rotate-right]');
  var reset = editor && editor.querySelector('[data-editor-reset]');
  if (rotateLeft) rotateLeft.addEventListener('click', function () { if (mediaItems[activeMedia]) mediaItems[activeMedia].transform.rotation = (mediaItems[activeMedia].transform.rotation + 270) % 360; renderEditor(); });
  if (rotateRight) rotateRight.addEventListener('click', function () { if (mediaItems[activeMedia]) mediaItems[activeMedia].transform.rotation = (mediaItems[activeMedia].transform.rotation + 90) % 360; renderEditor(); });
  if (reset) reset.addEventListener('click', resetEditorTransform);
  if (editor) editor.addEventListener('cancel', function () { editor.returnValue = 'cancel'; });
  if (editor) editor.addEventListener('close', function () {
    if (editor.returnValue === 'studio' || editor.open) return;
    mediaItems.forEach(revokeMedia);
    mediaItems = []; activeMedia = 0;
    if (input) input.value = '';
    editor.querySelector('[data-media-caption]').value = '';
    renderEditor();
  });
  function finishStory(result) {
    editor.close('shared');
    return refreshStories().then(function () {
      var index = storyButtons().findIndex(function (button) {
        return button.dataset.storyId === String(result.story_id);
      });
      postButton.disabled = false;
      if (index >= 0) openStory(index);
      else window.location.reload();
    });
  }

  function uploadAndPublish() {
    if (!postButton || postButton.disabled) return;
    if (editorMode === 'story' && storyMode === 'text') {
      var text = editor.querySelector('[data-media-caption]').value.trim();
      if (!text || text.length > 500) { window.alert('Enter a story between 1 and 500 characters.'); return; }
      postButton.disabled = true;
      fetch('/api/stories', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}, body:JSON.stringify({caption:text,privacy:editor.querySelector('[data-media-privacy]').value})})
      .then(function(r){if(!r.ok) throw new Error('publish'); return r.json();}).then(finishStory)
      .catch(function(){postButton.disabled=false;window.alert('Your story could not be published. Please try again.');});
      return;
    }
    if (!mediaItems.length) { window.alert('Choose a photo or video first.'); return; }
    postButton.disabled = true; postButton.textContent = 'Preparing media…';
    var key = (window.crypto && crypto.randomUUID) ? crypto.randomUUID() : String(Date.now()) + '-' + Math.random();
    var uploadedIds = [];
    var publishItems = editorMode === 'story' ? mediaItems.slice(0, 1) : mediaItems.slice();
    var uploads = Promise.all(publishItems.map(function (item) {
      return new Promise(function (resolve, reject) {
        function send(blob, name) {
          var form = new FormData(); form.append('media', blob, name);
          form.append('original_filename', item.file.name);
          if (editorMode === 'story') form.append('destination', 'story');
          form.append('aspect_ratio', item.transform.aspect);
          form.append('rotation_degrees', String(item.transform.rotation));
          form.append('zoom', String(item.transform.zoom));
          postButton.textContent = 'Uploading…';
          fetch('/api/social/media-upload', {method: 'POST', credentials: 'same-origin', headers: {'X-CSRF-Token': csrf}, body: form})
            .then(function (response) { return response.json().then(function (data) { if (!response.ok) throw new Error(data.error || 'upload'); return data; }); })
            .then(function (data) { uploadedIds.push(data.upload_id); resolve(data); }).catch(reject);
        }
        if (item.file.type.indexOf('image/') === 0) {
          (item.editedBlobPromise || Promise.resolve(item.editedBlob || item.file)).then(function (blob) {
            send(blob, blob === item.file ? item.file.name : item.file.name.replace(/\.[^.]+$/, '') + '-edited.jpg');
          }).catch(reject);
        } else send(item.file, item.file.name);
      });
    }));
    uploads.then(function (items) {
      var caption = (editor.querySelector('[data-media-caption]') || {}).value || '';
      var privacy = (editor.querySelector('[data-media-privacy]') || {}).value || 'public';
      if (editorMode === 'story') {
        var form = new FormData(); form.append('upload_id', items[0].upload_id); form.append('caption', caption); form.append('privacy', privacy); form.append('publish_request_key', key);
        return fetch('/api/stories', {method: 'POST', credentials: 'same-origin', headers: {'X-CSRF-Token': csrf}, body: form});
      }
      return fetch('/api/posts/create', {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf}, body: JSON.stringify({content: caption, visibility: privacy, publish_request_key: key, media_items: items.map(function (item) { return {upload_id: item.upload_id, media_type: item.media_type}; })})});
    }).then(function (response) { return response.json().then(function (data) { if (!response.ok) throw new Error(data.error || 'publish'); return data; }); })
      .then(function (result) { if (result.story_id) return finishStory(result); postButton.textContent = 'Published'; window.setTimeout(function () { window.location.reload(); }, 250); })
      .catch(function () {
        uploadedIds.forEach(function (id) { fetch('/api/social/media-upload/' + encodeURIComponent(id), {method: 'DELETE', credentials: 'same-origin', headers: {'X-CSRF-Token': csrf}}).catch(function () {}); });
        postButton.disabled = false; postButton.textContent = 'Publish'; window.alert('Your media could not be published. Nothing was posted.');
      });
  }
  var postButton = editor && editor.querySelector('[data-editor-post]');
  if (postButton) postButton.addEventListener('click', uploadAndPublish);

  var welcome = document.querySelector('[data-welcome-bar]');
  if (welcome && sessionStorage.getItem('namvibe.home.welcome.dismissed') === '1') welcome.hidden = true;
  var dismiss = document.querySelector('[data-dismiss-welcome]');
  if (dismiss) dismiss.addEventListener('click', function () { sessionStorage.setItem('namvibe.home.welcome.dismissed', '1'); welcome.hidden = true; });
  var collapsed = false;
  window.addEventListener('scroll', function () { if (!collapsed && window.scrollY > 220 && welcome) { welcome.classList.add('home-welcome--collapsed'); collapsed = true; } }, {passive: true});

  function createStoryButton(story) {
    var button = document.createElement('button'); button.type = 'button'; button.className = 'story-tile' + (story.viewer_seen ? ' story-tile--seen' : ''); button.setAttribute('data-story-id', story.id); if(story.is_own) button.setAttribute('data-story-own',''); button.setAttribute('role', 'listitem');
    var avatar = document.createElement('span'); avatar.className = 'story-tile__avatar';
    var image = story.avatar_url ? document.createElement('img') : document.createElement('span');
    if (story.avatar_url) { image.src = story.avatar_url; image.alt = ''; image.loading = 'lazy'; } else image.textContent = (story.first_name || story.username || 'U').slice(0, 1).toUpperCase();
    avatar.appendChild(image); button.appendChild(avatar);
    var strong = document.createElement('strong'); strong.textContent = story.first_name || story.username; button.appendChild(strong);
    var small = document.createElement('small'); small.textContent = story.caption || 'New vibe'; button.appendChild(small);
    var hidden = document.createElement('span'); hidden.hidden = true; hidden.setAttribute('data-story-media', story.media_url || ''); hidden.setAttribute('data-story-type', story.media_type || 'text'); hidden.setAttribute('data-story-caption', story.caption || ''); hidden.setAttribute('data-story-name', story.first_name || story.username || 'NamVibe member'); hidden.setAttribute('data-story-avatar', story.avatar_url || ''); button.appendChild(hidden);
    button.dataset.storyExpiry = story.expiry_ms;
    button.dataset.storyAuthor = story.user_id;
    button.dataset.storyPrivate = story.privacy === 'private' ? '1' : '0';
    button.dataset.storyViews = story.views || 0;
    button.dataset.storyShares = story.shares || 0;
    return button;
  }
  var lastRail;
  function refreshStories() {
    if (rail.hasAttribute('data-story-setup')) return Promise.resolve();
    var initial = window.nvFirstStories;
    window.nvFirstStories = null;
    return Promise.resolve(initial).then(function (data) {
      return data || fetch('/api/stories', {credentials:'same-origin',cache:'no-store'}).then(function (r) {return r.json();});
    }).then(function (data) {
      if (!Array.isArray(data.stories)) throw Error();
      var empty = rail.querySelector('.home-stories__empty');
      if (empty) empty.textContent = 'No new stories yet.';
      var existing = rail.querySelector('.home-stories__rail');
      if (!existing) return;
      // Keep decoded covers and keyboard focus when a polling response is unchanged.
      var signature = JSON.stringify(data.stories.map(function (s) {
        return [s.id,s.media_url,s.caption,s.avatar_url,s.first_name,s.privacy,s.views,s.shares,s.viewer_seen,s.expiry_ms];
      }));
      if (signature === lastRail && existing.querySelectorAll('[data-story-id]').length === data.stories.length) return;
      lastRail = signature;
      existing.querySelectorAll('[data-story-id]').forEach(function (node) { clearCover(node); node.remove(); });
      var ids = new Set();
      data.stories.forEach(function (story) {
        if (ids.has(String(story.id))) return; ids.add(String(story.id));
        existing.appendChild(createStoryButton(story));
      });
      syncOwnStory();
    }).catch(function () {
      var empty = rail.querySelector('.home-stories__empty');
      if (empty) empty.textContent = 'Stories unavailable. Retrying shortly…';
    });
  }
  viewer.querySelector('[data-story-share]').addEventListener('click', async function () {
    var id = viewer.dataset.activeStory;
    var url = new URL('/', location.origin);
    url.searchParams.set('story', id);
    try {
      if (navigator.share) await navigator.share({title:'NamVibe story', url:url.href});
      else await navigator.clipboard.writeText(url.href);
    } catch (error) {
      if (error.name !== 'AbortError') window.alert('Sharing is unavailable in this browser.');
      return;
    }
    await fetch('/api/stories/' + id + '/share', {method:'POST', headers:{'X-CSRF-Token':csrf}});
    if (!navigator.share) window.alert('Story link copied.');
  });
  // Server-rendered stories already reflect the current viewer.
  syncOwnStory();
  (guest ? refreshStories() : Promise.resolve()).then(async function () {
    var id = new URLSearchParams(location.search).get('story');
    if (rail.hasAttribute('data-story-setup') || !id || !/^\d+$/.test(id)) return;
    var index = storyButtons().findIndex(function(b){return b.dataset.storyId === id;});
    if (index < 0) {
      var response = await fetch('/api/stories/' + id);
      if (!response.ok) { window.alert('This story has expired or is unavailable to you.'); return; }
      rail.querySelector('.home-stories__rail').appendChild(createStoryButton(await response.json()));
      syncOwnStory();
      index = storyButtons().findIndex(function(b){return b.dataset.storyId === id;});
    }
    if (index >= 0) openStory(index);
  });
  window.setInterval(function () { if (!document.hidden && !viewer.open) refreshStories(); }, 30000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { syncOwnStory(); refreshStories(); } });
  if (window.io) {
    var socket = window.io({transports: ['websocket', 'polling']});
    socket.on('connect', function () { socket.emit('stories:join'); socket.emit('notifications:join'); });
    ['call:incoming','call:state','connect'].forEach(function (event) {
      socket.on(event, function () { window.dispatchEvent(new Event('namvibe:call-change')); });
    });
    socket.on('story_created', refreshStories);
    socket.on('notification:new', function (event) {
      if (event?.id) window.dispatchEvent(new CustomEvent('namvibe:notification',{detail:event.id}));
    });
  }
})();
