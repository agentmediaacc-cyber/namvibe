(function () {
  'use strict';

  function getCsrfToken() {
    var el = document.querySelector('input[name="_csrf_token"]');
    return el ? el.value : '';
  }

  function getExt(filename) {
    return filename.split('.').pop().toLowerCase();
  }

  function getMimeType(file) {
    if (file.type) return file.type;
    var ext = getExt(file.name);
    var map = {
      'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png',
      'webp': 'image/webp', 'mp4': 'video/mp4', 'webm': 'video/webm',
      'mov': 'video/quicktime', 'mp3': 'audio/mpeg', 'm4a': 'audio/mp4',
      'wav': 'audio/wav', 'ogg': 'audio/ogg'
    };
    return map[ext] || 'application/octet-stream';
  }

  function editImageBeforeUpload(file, mediaType, done) {
    if (!/^image\/(jpeg|png|webp)$/.test(getMimeType(file))) { done(file); return; }
    window.NamVibePhotoEditor.open(file, {mediaType: mediaType}).then(done, function () {
      done(null);
    });
  }

  function getCsrfHeader() {
    return { 'X-CSRF-Token': window.__CSRF_TOKEN__ || getCsrfToken() || '' };
  }

  function trapDialogFocus(dialog) {
    dialog.addEventListener('keydown', function (event) {
      if (event.key !== 'Tab') return;
      var controls = Array.from(dialog.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex="0"]')).filter(function (el) { return el.getClientRects().length; });
      if (!controls.length) return;
      var first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    });
  }

  function selectionError(file, mediaType) {
    if (!file || !file.size) return 'Choose a photo, video or audio file first.';
    var mime = getMimeType(file);
    var formats = {
      'image/jpeg': ['jpg', 'jpeg'], 'image/png': ['png'], 'image/webp': ['webp'],
      'video/mp4': ['mp4'], 'video/webm': ['webm'], 'video/quicktime': ['mov'],
      'audio/mpeg': ['mp3'], 'audio/mp4': ['m4a'], 'audio/wav': ['wav'], 'audio/x-wav': ['wav'], 'audio/ogg': ['ogg']
    };
    var extensions = formats[mime];
    if (!extensions || extensions.indexOf(getExt(file.name)) === -1) return 'Choose a supported JPG, PNG, WebP, MP4, WebM, MOV or audio file.';
    if (mediaType === 'profile_photo' && mime.indexOf('image/') !== 0) return 'Use a JPG, PNG or WebP image for your profile photo.';
    if (mediaType === 'voice_intro' && mime.indexOf('audio/') !== 0) return 'Choose an audio file for your voice introduction.';
    if (mediaType === 'video_intro' && mime.indexOf('video/') !== 0) return 'Choose a video for your video introduction.';
    if ((mediaType === 'photo' || mediaType === 'cover_photo') && mime.indexOf('audio/') === 0) return 'Choose a photo or video for this upload.';
    var limit = mime.indexOf('image/') === 0 ? 10 : (mime.indexOf('audio/') === 0 ? 15 : 50);
    if (file.size > limit * 1048576) return 'This file exceeds the ' + limit + 'MB limit.';
    return '';
  }

  function clearSelection(form, message) {
    var input = form.querySelector('input[name="media_file"]');
    input.value = '';
    if (form._previewUrl) { URL.revokeObjectURL(form._previewUrl); form._previewUrl = null; }
    var preview = form.querySelector('.media-selected-preview');
    if (preview) preview.remove();
    var label = form.querySelector('.media-file-selection');
    if (label) label.textContent = message || '';
    var submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = true;
  }

  function selectFile(file, mediaType, dropZone) {
    var form = dropZone.closest('form');
    var error = selectionError(file, mediaType);
    clearSelection(form, error);
    if (error) return;
    editImageBeforeUpload(file, mediaType, function (editedFile) {
      if (editedFile) handleFileUpload(editedFile, mediaType, dropZone);
    });
  }

  function setupDropZone(dropZoneId, fileInputId, mediaType) {
    var dropZone = document.getElementById(dropZoneId);
    var input = document.getElementById(fileInputId);
    if (!dropZone || !input) return;
    var form = input.closest('form');
    input.dataset.originalAccept = input.accept;
    dropZone.setAttribute('role', 'button');
    dropZone.setAttribute('tabindex', '0');
    dropZone.setAttribute('aria-label', 'Choose ' + mediaType.replace(/_/g, ' '));
    function chooseFile() { input.accept = input.dataset.originalAccept; input.removeAttribute('capture'); input.click(); }
    dropZone.addEventListener('click', function (event) { if (event.target !== input) chooseFile(); });
    dropZone.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); chooseFile(); }
    });
    ['dragover', 'dragleave', 'drop'].forEach(function (name) {
      dropZone.addEventListener(name, function (event) {
        event.preventDefault(); event.stopPropagation();
        dropZone.classList.toggle('dragover', name === 'dragover');
        if (name === 'drop' && event.dataTransfer.files.length) selectFile(event.dataTransfer.files[0], mediaType, dropZone);
      });
    });
    input.addEventListener('change', function () {
      var file = input.files[0];
      input.accept = input.dataset.originalAccept;
      input.removeAttribute('capture');
      if (file) selectFile(file, mediaType, dropZone);
    });
    input.addEventListener('cancel', function () {
      input.accept = input.dataset.originalAccept;
      input.removeAttribute('capture');
    });
    if (!form.querySelector('.media-file-selection')) {
      var selection = document.createElement('p');
      selection.className = 'media-file-selection'; selection.setAttribute('aria-live', 'polite');
      dropZone.insertAdjacentElement('afterend', selection);
    }
    clearSelection(form);
    form.addEventListener('submit', function (event) {
      var error = selectionError(input.files[0], mediaType);
      if (error) { event.preventDefault(); clearSelection(form, error); dropZone.focus(); return; }
      var submit = form.querySelector('button[type="submit"]');
      if (submit) { submit.disabled = true; submit.textContent = 'Uploading…'; }
      form.setAttribute('aria-busy', 'true');
      var progress = form.querySelector('.upload-progress');
      if (progress) progress.classList.add('active');
    });
  }

  function handleFileUpload(file, mediaType, dropZone) {
    var form = dropZone && dropZone.closest('form');
    if (!form) return;
    var error = selectionError(file, mediaType);
    if (error) { clearSelection(form, error); return; }
    var input = form.querySelector('input[name="media_file"]');
    try {
      var transfer = new DataTransfer(); transfer.items.add(file); input.files = transfer.files;
    } catch (err) {
      clearSelection(form, 'This browser cannot prepare the edited file. Choose a file from your device instead.');
      return;
    }
    if (form._previewUrl) URL.revokeObjectURL(form._previewUrl);
    var oldPreview = form.querySelector('.media-selected-preview');
    if (oldPreview) oldPreview.remove();
    var label = form.querySelector('.media-file-selection');
    if (label) label.textContent = file.name + ' — ready to upload';
    var wrapper = document.createElement('div');
    wrapper.className = 'media-selected-preview';
    var mime = getMimeType(file);
    var preview = document.createElement(mime.indexOf('image/') === 0 ? 'img' : (mime.indexOf('video/') === 0 ? 'video' : 'audio'));
    form._previewUrl = URL.createObjectURL(file);
    preview.src = form._previewUrl;
    preview.style.cssText = 'display:block;max-width:100%;max-height:240px;margin:12px auto;object-fit:contain';
    if (preview.tagName === 'IMG') preview.alt = 'Selected photo preview';
    else { preview.controls = true; if (preview.tagName === 'VIDEO') {preview.playsInline = true; preview.setAttribute('controlslist','nofullscreen');} preview.preload = 'metadata'; preview.setAttribute('aria-label', 'Selected media preview'); }
    wrapper.appendChild(preview);
    var remove = document.createElement('button');
    remove.type = 'button'; remove.className = 'btn btn-secondary'; remove.textContent = 'Remove selection';
    remove.addEventListener('click', function () { clearSelection(form); dropZone.focus(); });
    if (mime.indexOf('image/') === 0) {
      var edit = document.createElement('button');
      edit.type = 'button'; edit.className = 'btn btn-secondary'; edit.textContent = 'Edit photo';
      edit.addEventListener('click', function () {
        editImageBeforeUpload(file, mediaType, function (replacement) {
          if (replacement) handleFileUpload(replacement, mediaType, dropZone);
        });
      });
      wrapper.appendChild(edit);
    }
    wrapper.appendChild(remove);
    (label || dropZone).insertAdjacentElement('afterend', wrapper);
    var submit = form.querySelector('button[type="submit"]');
    if (submit) submit.disabled = false;
  }

  function setupNativeCapture() {
    document.querySelectorAll('[data-native-capture]').forEach(function (button) {
      button.addEventListener('click', function () {
        var input = document.getElementById(button.dataset.nativeCapture);
        if (!input) return;
        input.accept = button.dataset.captureType;
        input.setAttribute('capture', button.dataset.captureType === 'video/*' ? 'environment' : 'user');
        input.click();
      });
    });
  }

  function setupMediaActions() {
    document.querySelectorAll('[data-action="set-audience"]').forEach(function (select) {
      var previous = select.value;
      select.addEventListener('change', function () {
        select.disabled = true;
        fetch('/profile/media/api/' + select.dataset.mediaId + '/update', {
          method: 'POST',
          headers: Object.assign({ 'Content-Type': 'application/json', 'Accept': 'application/json' }, getCsrfHeader()),
          body: JSON.stringify({ visibility_level: select.value })
        }).then(function (r) { return r.json().then(function (data) {
          if (!r.ok || !data.ok) throw new Error(data.error || 'Unable to save the audience.');
          window.location.reload();
        }); }).catch(function (error) {
          select.value = previous; select.disabled = false; alert(error.message);
        });
      });
    });
    document.querySelectorAll('[data-action="move-album"]').forEach(function (select) {
      select.addEventListener('change', function (e) {
        e.stopPropagation();
        var mediaId = select.getAttribute('data-media-id');
        fetch('/profile/media/api/media/' + mediaId + '/album', {
          method: 'POST',
          headers: Object.assign({ 'Content-Type': 'application/json', 'Accept': 'application/json' }, getCsrfHeader()),
          body: JSON.stringify({ album_id: select.value || null })
        }).then(function (r) { return r.json().then(function (data) { return { ok: r.ok, data: data }; }); }).then(function (result) {
          if (!result.ok || !result.data.ok) throw new Error(result.data.error || 'Unable to update album.');
        }).catch(function (error) { alert(error.message); window.location.reload(); });
      });
    });
    document.querySelectorAll('.media-action-btn').forEach(function (btn) {
      var action = btn.getAttribute('data-action');
      var actionCard = btn.closest('.media-card');
      if (action === 'set-primary' && actionCard) {
        var mediaType = actionCard.getAttribute('data-type') || '';
        var roleLabel = mediaType.indexOf('cover') === 0 ? 'cover photo' : 'profile photo';
        btn.setAttribute('title', 'Use as ' + roleLabel);
        btn.setAttribute('aria-label', 'Use as ' + roleLabel);
      }
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        var card = btn.closest('.media-card');
        var mediaId = card ? card.getAttribute('data-id') : null;
        var action = btn.getAttribute('data-action');
        if (!mediaId || !action) return;

        if (action === 'delete') {
          if (!confirm('Delete this media item?')) return;
          fetch('/profile/media/api/' + mediaId + '/delete', {
            method: 'DELETE',
            headers: Object.assign({ 'Accept': 'application/json' }, getCsrfHeader())
          }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.ok) {
              card.style.transition = 'opacity .3s, transform .3s';
              card.style.opacity = '0';
              card.style.transform = 'scale(.8)';
              setTimeout(function () { card.remove(); }, 300);
            } else {
              alert(data.error || 'Delete failed.');
            }
          }).catch(function () { alert('Network error.'); });
        } else if (action === 'set-primary') {
          fetch('/profile/media/api/' + mediaId + '/primary', {
            method: 'POST',
            headers: Object.assign({ 'Accept': 'application/json' }, getCsrfHeader())
          }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.ok) window.location.reload();
            else alert(data.error || 'Failed to set primary photo.');
          }).catch(function () { alert('Network error.'); });
        } else if (action === 'toggle-vis') {
          fetch('/profile/media/api/' + mediaId + '/toggle-visibility', {
            method: 'POST',
            headers: Object.assign({ 'Accept': 'application/json' }, getCsrfHeader())
          }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.ok) window.location.reload();
            else alert(data.error || 'Failed to change visibility.');
          }).catch(function () { alert('Network error.'); });
        }
      });
    });
  }

  function setupPreview() {
    var modal = document.getElementById('previewModal');
    var content = document.getElementById('previewContent');
    var info = document.getElementById('previewInfo');
    var closeBtn = document.getElementById('closePreview');
    var lastFocus = null;

    function openPreview() {
      if (!modal) return;
      modal.classList.add('active');
      modal.setAttribute('aria-hidden', 'false');
      if (closeBtn && closeBtn.focus) window.requestAnimationFrame(function () { closeBtn.focus(); });
    }

    function closePreview() {
      if (!modal) return;
      modal.classList.remove('active');
      modal.setAttribute('aria-hidden', 'true');
      if (content) content.innerHTML = '';
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    document.querySelectorAll('.media-card').forEach(function (card) {
      card.tabIndex = 0;
      card.setAttribute('aria-label', 'Preview media');
      card.addEventListener('keydown', function (event) { if (event.target === card && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); card.click(); } });
      card.addEventListener('click', function (e) {
        if (e.target.closest('button, a, input, select, label, audio[controls], video[controls]')) return;
        var url = card.getAttribute('data-url');
        var type = card.getAttribute('data-type');
        if (!url) return;
        if (!modal || !content) return;
        lastFocus = card;
        content.replaceChildren();
        var element = document.createElement(type && type.indexOf('video') !== -1 ? 'video' : (type && type.indexOf('voice') !== -1 ? 'audio' : 'img'));
        element.src = url;
        element.style.cssText = 'max-width:90vw;max-height:85vh;object-fit:contain';
        if (element.tagName === 'IMG') element.alt = 'Media preview';
        else { element.controls = true; element.preload = 'metadata'; element.setAttribute('playsinline', ''); }
        content.appendChild(element);
        if (info) {
          var caption = card.querySelector('.media-card-overlay');
          info.textContent = caption ? caption.textContent.trim() : '';
        }
        openPreview();
      });
    });

    if (closeBtn) {
      closeBtn.addEventListener('click', closePreview);
    }
    if (modal) {
      modal.addEventListener('click', function (e) {
        if (e.target === modal) closePreview();
      });
      modal.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closePreview();
      });
    }
  }

  function setupTabs() {
    var tabs = Array.from(document.querySelectorAll('.mm-tab'));
    function activate(tab, updateHash) {
      if (!tab) return;
      tabs.forEach(function (item) {
        var selected = item === tab;
        item.classList.toggle('active', selected);
        item.setAttribute('aria-selected', String(selected));
        item.tabIndex = selected ? 0 : -1;
        item.id = 'media-tab-' + item.dataset.tab;
        item.setAttribute('aria-controls', 'media-panel-' + item.dataset.tab);
      });
      document.querySelectorAll('.tab-panel').forEach(function (panel) {
        var selected = panel.dataset.panel === tab.dataset.tab;
        panel.id = 'media-panel-' + panel.dataset.panel;
        panel.setAttribute('role', 'tabpanel');
        panel.setAttribute('aria-labelledby', 'media-tab-' + panel.dataset.panel);
        panel.classList.toggle('active', selected);
        panel.hidden = !selected;
        panel.style.display = selected ? 'block' : 'none';
      });
      if (updateHash) history.replaceState(null, '', '#' + tab.dataset.tab);
    }
    tabs.forEach(function (tab, index) {
      tab.addEventListener('click', function () { activate(tab, true); });
      tab.addEventListener('keydown', function (event) {
        var next;
        if (event.key === 'ArrowRight') next = tabs[(index + 1) % tabs.length];
        else if (event.key === 'ArrowLeft') next = tabs[(index - 1 + tabs.length) % tabs.length];
        else if (event.key === 'Home') next = tabs[0];
        else if (event.key === 'End') next = tabs[tabs.length - 1];
        if (next) { event.preventDefault(); activate(next, true); next.focus(); }
      });
    });
    activate(tabs.find(function (tab) { return '#' + tab.dataset.tab === window.location.hash; }) || tabs[0], false);
  }

  function setupAlbumModal() {
    var modal = document.getElementById('albumModal');
    var createBtn = document.getElementById('createAlbumBtn');
    var cancelBtn = document.getElementById('cancelAlbumBtn');
    var saveBtn = document.getElementById('saveAlbumBtn');
    var lastFocus = null;
    var editAlbumId = null;

    function openAlbumModal() {
      if (!modal) return;
      lastFocus = createBtn;
      editAlbumId = null;
      document.getElementById('albumModalTitle').textContent = 'Create Album';
      saveBtn.textContent = 'Create Album';
      document.getElementById('albumName').value = '';
      document.getElementById('albumDesc').value = '';
      document.getElementById('albumVis').value = 'public';
      document.getElementById('albumCover').value = '';
      document.getElementById('albumCover').querySelectorAll('[data-cover-album]').forEach(function (option) { option.disabled = true; });
      modal.classList.add('active');
      modal.setAttribute('aria-hidden', 'false');
      var nameInput = document.getElementById('albumName');
      if (nameInput && nameInput.focus) window.requestAnimationFrame(function () { nameInput.focus(); });
    }

    function closeAlbumModal() {
      if (!modal) return;
      modal.classList.remove('active');
      modal.setAttribute('aria-hidden', 'true');
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    if (createBtn) {
      createBtn.addEventListener('click', openAlbumModal);
    }
    if (cancelBtn) {
      cancelBtn.addEventListener('click', closeAlbumModal);
    }
    if (modal) {
      modal.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closeAlbumModal();
      });
    }
    if (saveBtn) {
      saveBtn.addEventListener('click', function () {
        var name = (document.getElementById('albumName') || {}).value || '';
        var desc = (document.getElementById('albumDesc') || {}).value || '';
        var vis = (document.getElementById('albumVis') || {}).value || 'public';
        var cover = (document.getElementById('albumCover') || {}).value || null;
        if (!name.trim()) { alert('Album name is required.'); return; }
        var endpoint = editAlbumId ? '/profile/media/api/albums/' + editAlbumId : '/profile/media/api/albums';
        fetch(endpoint, {
          method: editAlbumId ? 'PUT' : 'POST',
          headers: Object.assign({ 'Content-Type': 'application/json', 'Accept': 'application/json' }, getCsrfHeader()),
          body: JSON.stringify({ name: name.trim(), description: desc.trim(), visibility: vis, visibility_level: vis, cover_media_id: cover })
        }).then(function (r) { return r.json(); }).then(function (data) {
          if (data.ok) {
            window.location.reload();
          } else {
            alert(data.error || 'Failed to create album.');
          }
        }).catch(function () { alert('Network error.'); });
      });
    }

    document.querySelectorAll('[data-action="edit-album"]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        lastFocus = btn;
        editAlbumId = btn.getAttribute('data-album-id');
        document.getElementById('albumCover').querySelectorAll('[data-cover-album]').forEach(function (option) { option.disabled = option.dataset.coverAlbum !== editAlbumId; });
        document.getElementById('albumModalTitle').textContent = 'Edit Album';
        saveBtn.textContent = 'Save changes';
        document.getElementById('albumName').value = btn.getAttribute('data-album-name') || '';
        document.getElementById('albumDesc').value = btn.getAttribute('data-album-description') || '';
        document.getElementById('albumVis').value = btn.getAttribute('data-album-visibility') || 'public';
        document.getElementById('albumCover').value = btn.getAttribute('data-album-cover') || '';
        modal.classList.add('active'); modal.setAttribute('aria-hidden', 'false');
        document.getElementById('albumName').focus();
      });
    });
    document.querySelectorAll('[data-action="delete-album"]').forEach(function (btn) {
      btn.addEventListener('click', function (e) {
        e.stopPropagation();
        var albumId = btn.getAttribute('data-album-id');
        if (!albumId || !confirm('Delete this album? Media will not be deleted.')) return;
        fetch('/profile/media/api/albums/' + albumId, {
          method: 'DELETE',
          headers: Object.assign({ 'Accept': 'application/json' }, getCsrfHeader())
        }).then(function (r) { return r.json(); }).then(function (data) {
          if (data.ok) window.location.reload();
          else alert(data.error || 'Failed to delete album.');
        }).catch(function () { alert('Network error.'); });
      });
    });
  }

  function setupOpenUpload() {
    var btn = document.getElementById('openUploadBtn');
    if (btn) {
      btn.addEventListener('click', function () {
        var firstInput = document.querySelector('.tab-panel.active input[type="file"]');
        if (!firstInput) { var galleryTab = document.querySelector('[data-tab="gallery"]'); if (galleryTab) galleryTab.click(); firstInput = document.getElementById('fileInputGallery'); }
        if (firstInput) { firstInput.accept = firstInput.dataset.originalAccept || firstInput.accept; firstInput.removeAttribute('capture'); firstInput.click(); }
      });
    }
  }

  function canUseCamera() {
    return window.isSecureContext &&
      !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia) &&
      typeof HTMLCanvasElement !== 'undefined';
  }

  function setupCameraCapture() {
    var cameraBtn = document.getElementById('cameraBtnProfile');
    if (!cameraBtn) return;
    if (!canUseCamera()) {
      cameraBtn.addEventListener('click', function () {
        var input = document.getElementById('fileInputProfile');
        if (!input) return;
        input.accept = 'image/*'; input.setAttribute('capture', 'user'); input.click();
      });
      return;
    }
    cameraBtn.style.display = '';
    var modal = document.getElementById('cameraModal');
    var video = document.getElementById('cameraVideo');
    var preview = document.getElementById('cameraCapturePreview');
    var captureBtn = document.getElementById('cameraCaptureBtn');
    var closeBtn = document.getElementById('cameraCloseBtn');
    var errorEl = document.getElementById('cameraError');
    var stream = null;
    var cameraRequest = 0;
    var lastFocus = null;

    function stopStream() {
      if (stream) {
        stream.getTracks().forEach(function (t) { t.stop(); });
        stream = null;
      }
    }

    function openCamera() {
      if (!modal) return;
      lastFocus = cameraBtn;
      modal.classList.add('active');
      modal.setAttribute('aria-hidden', 'false');
      if (closeBtn && closeBtn.focus) window.requestAnimationFrame(function () { closeBtn.focus(); });
    }

    function closeCamera() {
      cameraRequest += 1;
      stopStream();
      if (video) { video.srcObject = null; video.classList.remove('ready'); }
      if (captureBtn) captureBtn.disabled = true;
      if (!modal) return;
      modal.classList.remove('active');
      modal.setAttribute('aria-hidden', 'true');
      if (lastFocus && lastFocus.focus) lastFocus.focus();
    }

    cameraBtn.addEventListener('click', function () {
      if (errorEl) errorEl.textContent = '';
      if (preview) preview.style.display = 'none';
      openCamera();
      var requestId = ++cameraRequest;
      if (captureBtn) captureBtn.disabled = true;
      if (video) video.style.display = '';
      if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
        navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' }, audio: false })
          .then(function (s) {
            if (requestId !== cameraRequest) { s.getTracks().forEach(function (track) { track.stop(); }); return; }
            stream = s;
            if (video) {
              video.srcObject = s;
              video.classList.add('ready');
              video.onloadeddata = function () { if (captureBtn && stream) captureBtn.disabled = false; };
            }
          })
          .catch(function (err) {
            if (requestId !== cameraRequest) return;
            if (errorEl) {
              errorEl.textContent = 'Camera unavailable: ' + (err && err.name ? err.name : 'permission denied') +
                '. You can still upload a photo from your device.';
            }
            if (video) video.style.display = 'none';
          });
      }
    });

    if (captureBtn) {
      captureBtn.addEventListener('click', function () {
        if (!stream || !video || !video.videoWidth || !video.videoHeight) return;
        captureBtn.disabled = true;
        var canvas = document.createElement('canvas');
        canvas.width = video.videoWidth || 1280;
        canvas.height = video.videoHeight || 720;
        canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(function (blob) {
          captureBtn.disabled = false;
          if (!blob) {
            if (errorEl) errorEl.textContent = 'Capture failed. Try again or upload a photo instead.';
            return;
          }
          var file = new File([blob], 'camera-capture.png', { type: 'image/png' });
          closeCamera();
          selectFile(file, 'profile_photo', document.getElementById('dropZoneProfile'));
        }, 'image/png');
      });
    }

    if (closeBtn) {
      closeBtn.addEventListener('click', closeCamera);
    }
    if (modal) {
      modal.addEventListener('click', function (e) {
        if (e.target === modal || e.target.getAttribute('data-camera-close')) {
          closeCamera();
        }
      });
      modal.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') closeCamera();
      });
    }
  }

  document.addEventListener('DOMContentLoaded', function () {
    setupDropZone('dropZoneProfile', 'fileInputProfile', 'profile_photo');
    setupDropZone('dropZoneCover', 'fileInputCover', 'cover_photo');
    setupDropZone('dropZoneVoice', 'fileInputVoice', 'voice_intro');
    setupDropZone('dropZoneVideoIntro', 'fileInputVideoIntro', 'video_intro');
    setupDropZone('dropZoneGallery', 'fileInputGallery', 'photo');
    setupNativeCapture();
    document.querySelectorAll('[role="dialog"]').forEach(trapDialogFocus);
    setupMediaActions();
    setupPreview();
    setupTabs();
    setupAlbumModal();
    setupOpenUpload();
    setupCameraCapture();
    window.addEventListener('pagehide', function () { document.querySelectorAll('.media-upload-form').forEach(function (form) { if (form._previewUrl) URL.revokeObjectURL(form._previewUrl); }); });
  });
})();
