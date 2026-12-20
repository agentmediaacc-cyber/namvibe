/* NamVibe photo editor: local Canvas pixels, with no remote image processing. */
(function () {
  'use strict';

  var activeEditor = null;
  var serial = 0;
  var metadata = new WeakMap();
  var FILTERS = [
    { id: 'none', label: 'Original', saturation: 0, contrast: 0, warmth: 0, lift: 0 },
    { id: 'namibian', label: 'Namibian Glow', saturation: 0.14, contrast: 0.08, warmth: 0.34, lift: 3 },
    { id: 'windhoek', label: 'Windhoek Nights', saturation: -0.12, contrast: 0.26, warmth: -0.3, lift: -4 },
    { id: 'breeze', label: 'Swakopmund Breeze', saturation: -0.08, contrast: -0.08, warmth: -0.35, lift: 6 },
    { id: 'royalty', label: 'African Royalty', saturation: 0.18, contrast: 0.24, warmth: 0.22, lift: 0 },
    { id: 'december', label: 'December Vibes', saturation: 0.3, contrast: 0.09, warmth: 0.32, lift: 4 },
    { id: 'desert', label: 'Desert Gold', saturation: -0.12, contrast: 0.12, warmth: 0.72, lift: 4 },
    { id: 'luxury', label: 'Luxury', saturation: -0.22, contrast: 0.19, warmth: 0.16, lift: 1 },
    { id: 'retro', label: 'Retro 90s', saturation: -0.28, contrast: -0.21, warmth: 0.24, lift: 12 },
    { id: 'neon', label: 'Neon Glow', saturation: 0.42, contrast: 0.26, warmth: -0.38, lift: 3 },
    { id: 'vivid', label: 'Vivid', saturation: 0.28, contrast: 0.16, warmth: 0, lift: 0 },
    { id: 'golden', label: 'Golden Hour', saturation: 0.08, contrast: 0.04, warmth: 0.65, lift: 0 },
    { id: 'cool', label: 'Cool', saturation: 0.04, contrast: 0.08, warmth: -0.60, lift: 0 },
    { id: 'soft', label: 'Soft', saturation: -0.12, contrast: -0.20, warmth: 0.08, lift: 7 },
    { id: 'mono', label: 'Monochrome', saturation: -1, contrast: 0.14, warmth: 0, lift: 0 }
  ];
  var ASPECTS = { square: [1, 1], portrait: [4, 5], landscape: [16, 9], cover: [12, 5] };

  function clamp(value, min, max) { return Math.max(min, Math.min(max, value)); }
  function clone(value) { return Object.assign({}, value); }
  function kindFor(type) {
    type = String(type || '').toLowerCase();
    if (type === 'cover' || type.indexOf('cover_') === 0) return 'cover';
    if (type === 'avatar' || type === 'profile' || type.indexOf('profile_') === 0) return 'profile';
    return 'gallery';
  }
  function defaults(kind) {
    return { aspect: kind === 'cover' ? 'cover' : (kind === 'profile' ? 'square' : 'original'),
      zoom: 1, centerX: 0.5, centerY: 0.5, rotation: 0, flipX: false, flipY: false,
      backdrop: 'original', hair: 'original', smooth: 0, caption: '', vibrance: 0, sharpen: 0, noiseReduction: 0, grain: 0, vignette: 0, redMid: 0, greenMid: 0, blueMid: 0, filter: 'none', intensity: 100, exposure: 0, shadows: 0, highlights: 0, tint: 0, brightness: 0, contrast: 0, saturation: 0, warmth: 0, enhance: false };
  }
  function canvas(width, height) {
    var result = document.createElement('canvas');
    result.width = Math.max(1, Math.round(width)); result.height = Math.max(1, Math.round(height));
    return result;
  }
  function context2d(surface) { return surface.getContext('2d', { willReadFrequently: true }); }

  function enhancementFor(source) {
    var scale = Math.min(1, 256 / Math.max(source.width, source.height));
    var sample = canvas(source.width * scale, source.height * scale);
    var ctx = context2d(sample); ctx.drawImage(source, 0, 0, sample.width, sample.height);
    var pixels = ctx.getImageData(0, 0, sample.width, sample.height).data;
    var histogram = new Uint32Array(256), sums = [0, 0, 0], count = 0, luminance = 0;
    for (var i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] < 16) continue;
      var light = Math.round(pixels[i] * 0.2126 + pixels[i + 1] * 0.7152 + pixels[i + 2] * 0.0722);
      histogram[light]++; luminance += light; count++;
      sums[0] += pixels[i]; sums[1] += pixels[i + 1]; sums[2] += pixels[i + 2];
    }
    if (!count) return [null, null, null];
    function percentile(fraction) {
      var running = 0;
      for (var level = 0; level < 256; level++) {
        running += histogram[level];
        if (running >= count * fraction) return level;
      }
      return 255;
    }
    // Keep shadow detail: lifting a dim photo must not subtract its whole dark range.
    var black = Math.min(percentile(0.02), 24, luminance / count * 0.18);
    var white = Math.max(percentile(0.98), 210);
    var gain = Math.min(1.45, 255 / Math.max(1, white - black));
    var mean = clamp(luminance / count / 255, 0.04, 0.96);
    var gamma = clamp(Math.log(0.5) / Math.log(mean), 0.72, 1.32);
    var average = (sums[0] + sums[1] + sums[2]) / 3;
    return sums.map(function (sum) {
      var balance = clamp(average / Math.max(1, sum), 0.90, 1.10);
      var table = new Float32Array(256);
      for (var value = 0; value < 256; value++) {
        table[value] = 255 * Math.pow(clamp((value - black) * gain * balance / 255, 0, 1), gamma);
      }
      return table;
    });
  }

  function processPixels(surface, state, autoTables) {
    if (state.filter === 'none' && !state.enhance && !state.brightness && !state.contrast && !state.saturation && !state.warmth && !state.exposure && !state.shadows && !state.highlights && !state.tint && !state.vibrance && !state.sharpen && !state.noiseReduction && !state.redMid && !state.greenMid && !state.blueMid) return;
    var preset = FILTERS.find(function (item) { return item.id === state.filter; }) || FILTERS[0];
    var strength = state.intensity / 100;
    var exposureGain = Math.pow(2, state.exposure / 50);
    var saturation = Math.max(0, (1 + state.saturation / 100) * (1 + preset.saturation * strength) * (state.enhance ? 1.04 : 1));
    var contrast = Math.pow(2, state.contrast / 100 + preset.contrast * strength);
    var brightness = state.brightness * 1.27 + preset.lift * strength;
    var warmth = (state.warmth / 100 + preset.warmth * strength) * 28;
    var ctx = context2d(surface), image = ctx.getImageData(0, 0, surface.width, surface.height), p = image.data;
    var auto = state.enhance && autoTables && autoTables[0];
    for (var i = 0; i < p.length; i += 4) {
      if (!p[i + 3]) continue;
      var r = auto ? autoTables[0][p[i]] : p[i];
      var g = auto ? autoTables[1][p[i + 1]] : p[i + 1];
      var b = auto ? autoTables[2][p[i + 2]] : p[i + 2];
      var tone = clamp((r * .2126 + g * .7152 + b * .0722) / 255, 0, 1);
      var lightShift = state.shadows * (1 - tone) * (1 - tone) + state.highlights * tone * tone;
      r = r * exposureGain + lightShift + state.tint * .30;
      g = g * exposureGain + lightShift - state.tint * .30;
      b = b * exposureGain + lightShift + state.tint * .30;
      r = (r - 128) * contrast + 128 + brightness;
      g = (g - 128) * contrast + 128 + brightness;
      b = (b - 128) * contrast + 128 + brightness;
      var light = r * 0.2126 + g * 0.7152 + b * 0.0722;
      var chroma = (Math.max(r,g,b) - Math.min(r,g,b)) / 255;
      var sat = saturation * (1 + state.vibrance / 100 * (1 - clamp(chroma,0,1)));
      p[i] = light + (r - light) * sat + warmth + state.redMid * 4 * tone * (1-tone);
      p[i + 1] = light + (g - light) * sat + warmth * 0.12 + state.greenMid * 4 * tone * (1-tone);
      p[i + 2] = light + (b - light) * sat - warmth + state.blueMid * 4 * tone * (1-tone);
    }
    if (state.sharpen || state.noiseReduction || state.enhance) {
      var original = new Uint8ClampedArray(p), stride = surface.width * 4;
      var sharpening = state.sharpen / 80 + (state.enhance ? .22 : 0), smoothing = state.noiseReduction / 100 + (state.enhance ? .14 : 0);
      for (var y = 1; y < surface.height-1; y++) {
        for (var x = 1; x < surface.width-1; x++) {
          var k = y*stride + x*4;
          if (original[k+3] < 255 || original[k-stride+3] < 255 || original[k+stride+3] < 255 ||
              original[k-1] < 255 || original[k+7] < 255) continue;
          for (var c = k; c < k+3; c++) {
            var mean = (original[c-stride]+original[c+stride]+original[c-4]+original[c+4])/4;
            var detail = original[c]-mean;
            p[c] = original[c] + detail * (sharpening - smoothing * Math.max(0,1-Math.abs(detail)/35));
          }
        }
      }
    }
    ctx.putImageData(image, 0, 0);
  }

  function oriented(source, state, maximum) {
    var quarterTurn = state.rotation % 180 !== 0;
    var width = quarterTurn ? source.height : source.width;
    var height = quarterTurn ? source.width : source.height;
    var scale = Math.min(1, maximum / Math.max(width, height));
    var result = canvas(width * scale, height * scale), ctx = context2d(result);
    ctx.translate(result.width / 2, result.height / 2);
    ctx.scale(result.width / width, result.height / height);
    ctx.scale(state.flipX ? -1 : 1, state.flipY ? -1 : 1);
    ctx.rotate(state.rotation * Math.PI / 180);
    ctx.drawImage(source, -source.width / 2, -source.height / 2);
    return result;
  }

  function open(file, options) {
    options = options || {};
    if (!(file instanceof Blob)) return Promise.reject(new Error('Choose a photo to edit.'));
    if (activeEditor) {
      if (activeEditor.busy()) return Promise.reject(new Error('Your photo is still saving. Please wait.'));
      activeEditor.cancel();
    }
    return new Promise(function (resolve) {
      var previous = metadata.get(file) || file.__namvibePhotoEdit;
      var originalFile = previous && previous.originalFile instanceof Blob ? previous.originalFile : file;
      var kind = kindFor(options.mediaType), baseState = defaults(kind);
      var state = previous && previous.state ? Object.assign(defaults(kind), previous.state) : defaults(kind);
      if (previous && previous.mediaKind !== kind) {
        state.aspect = baseState.aspect; state.zoom = 1; state.centerX = 0.5; state.centerY = 0.5;
      }
      if (kind !== 'gallery') state.aspect = baseState.aspect;
      var history = [clone(state)], historyIndex = 0;
      var loaded = false, saving = false, closed = false, comparing = false;
      var source = null, previewBase = null, preview = null, tables = null;
      var objectURL = null, image = new Image(), resizeObserver = null, raf = 0;
      var orientationKey = '', colourKey = '', pointers = new Map(), pinch = null;
      var lastFocus = document.activeElement, oldOverflow = document.body.style.overflow;
      var draftKey = null, portraitAPI, maskPromise, masks;
      var backdrops = previous && previous.backdrops || new Map();
      function altered() { return state.smooth > 0 || state.hair !== 'original' || state.backdrop !== 'original'; }
      async function loadPortrait() {
        if (masks) return;
        if (!maskPromise) maskPromise = import('/static/js/photo-portrait.mjs?v=1').then(async function (api) {
          portraitAPI = api; masks = await api.portraitMasks(source);
        }).catch(function (error) { maskPromise = null; throw error; });
        await maskPromise;
      }
      function photoPixels(maximum) {
        if (!altered() || !masks) return source;
        var scale = Math.min(1, maximum / Math.max(source.width, source.height));
        var base = canvas(source.width * scale, source.height * scale);
        context2d(base).drawImage(source, 0, 0, base.width, base.height);
        var custom = backdrops.get(state.backdrop);
        var settings = Object.assign({}, state, {backdrop: custom ? 'custom' : state.backdrop});
        return portraitAPI.applyPortrait(base, masks, settings, custom);
      }
      function captions(ctx, w, h) {
        if (state.vignette) {
          var gradient = ctx.createRadialGradient(w/2,h/2,Math.min(w,h)*.2,w/2,h/2,Math.hypot(w,h)/2);
          gradient.addColorStop(0,'transparent'); gradient.addColorStop(1,'rgba(0,0,0,' + state.vignette/110 + ')');
          ctx.save(); ctx.globalCompositeOperation = 'source-atop'; ctx.fillStyle = gradient; ctx.fillRect(0,0,w,h); ctx.restore();
        }
        if (state.grain) {
          var pixels = ctx.getImageData(0,0,w,h), bytes = pixels.data, seed = 42;
          for (var i=0; i<bytes.length; i+=4) {
            seed = (Math.imul(seed,1664525)+1013904223)>>>0;
            var noise = (seed / 4294967296 - .5) * state.grain * .8;
            bytes[i]+=noise; bytes[i+1]+=noise; bytes[i+2]+=noise;
          }
          ctx.putImageData(pixels,0,0);
        }
        ctx.save(); ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
        if (state.caption) {
          ctx.font = 'bold ' + Math.max(1, Math.round(Math.min(w,h)*.065)) + 'px system-ui';
          ctx.lineWidth = Math.max(1,w*.004); ctx.strokeStyle = '#28202b'; ctx.fillStyle = 'white';
          ctx.strokeText(state.caption,w/2,h*.82,w*.9); ctx.fillText(state.caption,w/2,h*.82,w*.9);
        }
        if (altered()) {
          var size = Math.max(1, Math.min(w,h)*.035);
          ctx.font = '600 ' + size + 'px system-ui'; ctx.textAlign = 'left';
          var label = 'AI edited', padding = size*.48;
          ctx.fillStyle = 'rgba(0,0,0,.76)'; ctx.fillRect(padding,h-2.6*size,ctx.measureText(label).width+2*padding,2*size);
          ctx.fillStyle = 'white'; ctx.fillText(label,2*padding,h-1.6*size);
        }
        ctx.restore();
      }
      function storeDraft() {
        if (!draftKey || !loaded || closed) return;
        try { sessionStorage.setItem(draftKey, JSON.stringify(state)); } catch (_) {}
      }
      async function restoreDraft() {
        // Only the numeric settings and preset are retained. Reopening requires the same image bytes.
        if (!window.crypto || !crypto.subtle || !originalFile.arrayBuffer) return false;
        try {
          var digest = new Uint8Array(await crypto.subtle.digest('SHA-256', await originalFile.arrayBuffer()));
          if (closed) return false;
          draftKey = 'namvibe.photo.v2.' + (document.querySelector('[data-editor-owner]')?.dataset.editorOwner || 'local') + '.' + kind + '.' + Array.from(digest, function (n) { return n.toString(16).padStart(2, '0'); }).join('');
          var saved = JSON.parse(sessionStorage.getItem(draftKey));
          if (!saved || previous) return false;
          Object.keys(baseState).forEach(function (key) {
            var value = saved[key];
            if (typeof value === typeof baseState[key] && (typeof value !== 'number' || Number.isFinite(value))) state[key] = value;
          });
          if (kind !== 'gallery') state.aspect = baseState.aspect;
          if (state.backdrop.startsWith('file-')) state.backdrop = 'original';
          history = [clone(baseState), clone(state)]; historyIndex = 1;
          return true;
        } catch (_) { return false; }
      }
      var id = 'nvPhotoEditor' + (++serial), root = document.createElement('div');
      root.className = 'media-editor-modal nv-photo-editor';
      root.setAttribute('role', 'dialog'); root.setAttribute('aria-modal', 'true');
      root.setAttribute('aria-labelledby', id + 'Title'); root.setAttribute('aria-describedby', id + 'Hint');
      root.innerHTML = [
        '<div class="media-editor__dialog">',
          '<header class="media-editor__header"><div><span class="media-editor__eyebrow">NamVibe photo studio</span>',
            '<h2 id="' + id + 'Title"></h2></div><span class="media-editor__format"></span></header>',
          '<div class="media-editor__stage"><div class="media-editor__viewport" tabindex="0" role="img" aria-label="Photo crop preview. Drag to reposition, pinch to zoom, or use arrow keys.">',
            '<canvas class="media-editor__canvas"></canvas><span class="media-editor__compare-badge" hidden>Original</span>',
            '<div class="media-editor__grid" aria-hidden="true"><i></i><i></i><i></i><i></i></div></div>',
            '<p class="media-editor__loading">Opening your photo…</p></div>',
          '<div class="media-editor__history" aria-label="Edit history and comparison">',
            '<button type="button" data-editor-undo aria-label="Undo last change"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m9 5-5 5 5 5M4 10h10a6 6 0 0 1 6 6"/></svg> Undo</button>',
            '<button type="button" data-editor-redo aria-label="Redo last change"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m15 5 5 5-5 5m5-5H10a6 6 0 0 0-6 6"/></svg> Redo</button>',
            '<button type="button" data-editor-reset>Reset</button>',
            '<button type="button" data-editor-compare aria-pressed="false">Compare</button></div>',
          '<div class="media-editor__tabs" role="tablist" aria-label="Photo editing tools">',
            '<button type="button" role="tab" id="' + id + 'CropTab" aria-controls="' + id + 'Crop" aria-selected="true" data-editor-tab="crop"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14"/></svg>Crop</button>',
            '<button type="button" role="tab" id="' + id + 'ColourTab" aria-controls="' + id + 'Colour" aria-selected="false" tabindex="-1" data-editor-tab="colour"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="9" r="5"/><circle cx="16" cy="9" r="5"/><circle cx="12" cy="16" r="5"/></svg>Filters</button>',
            '<button type="button" role="tab" id="' + id + 'AdjustTab" aria-controls="' + id + 'Adjust" aria-selected="false" tabindex="-1" data-editor-tab="adjust"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2" fill="#171b29"/><circle cx="15" cy="17" r="2" fill="#171b29"/></svg>Adjust</button>',
            '<button type="button" role="tab" id="' + id + 'StudioTab" aria-controls="' + id + 'Studio" aria-selected="false" tabindex="-1" data-editor-tab="studio"><svg class="nv-studio-icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z"/></svg>Studio</button></div>',
          '<div class="media-editor__tools">',
            '<section class="media-editor__panel" role="tabpanel" id="' + id + 'Crop" aria-labelledby="' + id + 'CropTab" data-editor-panel="crop">',
              '<div class="media-editor__aspects" aria-label="Crop shape"></div>',
              '<div class="media-editor__transform"><button type="button" data-editor-rotate>Rotate 90°</button>',
                '<button type="button" data-editor-flip-x>Flip horizontal</button><button type="button" data-editor-flip-y>Flip vertical</button></div>',
              '<label class="media-editor__slider-label" for="' + id + 'Zoom">Zoom <output data-editor-zoom-value>1.0×</output></label>',
              '<input class="media-editor__zoom" id="' + id + 'Zoom" type="range" min="1" max="5" step="0.01" value="1"><button type="button" data-editor-download>Download HD copy</button></section>',
            '<section class="media-editor__panel" role="tabpanel" id="' + id + 'Colour" aria-labelledby="' + id + 'ColourTab" data-editor-panel="colour" hidden>',
              '<div class="media-editor__filters" aria-label="Colour filters"></div><div class="media-editor__intensity"></div><details><summary>Share or remix a preset</summary><button type="button" data-style-export>Download preset</button><label>Import preset <input type="file" accept=".json,application/json" data-style-import></label></details></section>',
            '<section class="media-editor__panel" role="tabpanel" id="' + id + 'Adjust" aria-labelledby="' + id + 'AdjustTab" data-editor-panel="adjust" hidden>',
              '<button type="button" class="media-editor__enhance" data-editor-enhance aria-pressed="false"><span aria-hidden="true">✧</span> NamVibe Clarity <span>Balance light, colour and detail</span></button>',
              '<div class="media-editor__adjustments"></div><details><summary>Detail, effects and RGB midtones</summary><div class="media-editor__advanced media-editor__adjustments"></div></details></section>',
            '<section class="media-editor__panel media-editor__studio" role="tabpanel" id="' + id + 'Studio" aria-labelledby="' + id + 'StudioTab" data-editor-panel="studio" hidden>',
              '<label>Text overlay<input type="text" maxlength="80" data-caption placeholder="Add a caption"></label>',
              '<label>Background<select data-portrait="backdrop"><option value="original">Original</option><option value="clear">Transparent</option><option value="studio">Slate studio</option><option value="sand">Desert studio</option></select></label>',
              '<label>Custom background<input type="file" accept="image/jpeg,image/png,image/webp" data-custom></label>',
              '<label>Hair colour<select data-portrait="hair"><option value="original">Original</option><option value="#914626">Copper</option><option value="#642f63">Plum</option><option value="#733544">Burgundy</option></select></label>',
              '<label>Skin smoothing<select data-portrait="smooth"><option value="0">Original</option><option value="30">Light</option><option value="60">Soft</option></select></label>',
              '<small>Portrait tools download a model once. Your photo stays on this device. Portrait changes carry an AI edited label.</small></section></div>',
          '<p class="media-editor__hint" id="' + id + 'Hint">Drag to reposition. Pinch or use Zoom for a closer crop.</p>',
          '<p class="media-editor__status" role="status" aria-live="polite" hidden></p>',
          '<footer class="media-editor__footer"><button type="button" data-editor-cancel>Cancel</button>',
            '<button type="button" class="media-editor__save" data-editor-save></button></footer>',
        '</div>'
      ].join('');
      var $ = function (selector) { return root.querySelector(selector); };
      var $$ = function (selector) { return Array.from(root.querySelectorAll(selector)); };
      var stage = $('.media-editor__stage'), viewport = $('.media-editor__viewport'), view = $('.media-editor__canvas');
      var saveButton = $('[data-editor-save]'), cancelButton = $('[data-editor-cancel]'), status = $('.media-editor__status');
      var saveLabel = options.saveLabel || 'Use this photo';
      $('h2').textContent = options.title || (kind === 'profile' ? 'Edit profile photo' : (kind === 'cover' ? 'Edit cover photo' : 'Edit photo'));
      saveButton.textContent = saveLabel;
      $('.media-editor__format').textContent = kind === 'cover' ? 'Cover · 12:5' : (kind === 'profile' ? 'Profile · 1:1' : 'Your photo');

      if (kind === 'gallery') {
        [['original', 'Original'], ['square', 'Square'], ['portrait', '4:5'], ['landscape', '16:9']].forEach(function (item) {
          var button = document.createElement('button');
          button.type = 'button'; button.dataset.editorAspect = item[0]; button.textContent = item[1];
          button.addEventListener('click', function () { change({ aspect: item[0], zoom: 1, centerX: 0.5, centerY: 0.5 }); });
          $('.media-editor__aspects').appendChild(button);
        });
      } else {
        $('.media-editor__aspects').textContent = kind === 'cover' ? 'A wide crop for your cover' : 'A square crop for your profile';
      }
      FILTERS.forEach(function (filter) {
        var button = document.createElement('button'), thumbnail = canvas(72, 48), label = document.createElement('span');
        button.type = 'button'; button.dataset.editorFilter = filter.id; button.className = 'media-editor__filter';
        thumbnail.setAttribute('aria-hidden', 'true'); label.textContent = filter.label;
        button.appendChild(thumbnail); button.appendChild(label);
        button.addEventListener('click', function () { change({ filter: filter.id }); });
        $('.media-editor__filters').appendChild(button);
      });
      [['brightness', 'Brightness'], ['contrast', 'Contrast'], ['saturation', 'Saturation'], ['warmth', 'Temperature'], ['exposure', 'Exposure'], ['shadows', 'Shadows'], ['highlights', 'Highlights'], ['tint', 'Tint'], ['intensity', 'Filter intensity'], ['vibrance','Vibrance'], ['sharpen','Sharpen'], ['noiseReduction','Noise reduction'], ['vignette','Vignette'], ['grain','Grain'], ['redMid','Red midtones'], ['greenMid','Green midtones'], ['blueMid','Blue midtones']].forEach(function (item) {
        var holder = document.createElement('div'), label = document.createElement('label'), input = document.createElement('input'), output = document.createElement('output');
        var controlId = id + item[0];
        label.htmlFor = controlId; label.textContent = item[1]; output.dataset.editorValue = item[0]; label.appendChild(output);
        input.type = 'range'; input.id = controlId; input.min = ['intensity','sharpen','noiseReduction','grain','vignette'].includes(item[0]) ? '0' : '-100'; input.max = '100'; input.step = '1';
        input.value = state[item[0]]; input.dataset.editorAdjust = item[0];
        input.addEventListener('input', function () { var value = {}; value[item[0]] = Number(input.value); change(value, false); });
        input.addEventListener('change', remember);
        holder.appendChild(label); holder.appendChild(input); var advanced = ['vibrance','sharpen','noiseReduction','vignette','grain','redMid','greenMid','blueMid'].includes(item[0]);
        $(item[0] === 'intensity' ? '.media-editor__intensity' : (advanced ? '.media-editor__advanced' : '.media-editor__adjustments')).appendChild(holder);
      });

      var portraitRequest = 0, portraitBusy = false;
      async function selectPortrait(key, value) {
        var request = ++portraitRequest;
        portraitBusy = true; sync(); showStatus('Preparing portrait tools on your device…');
        try {
          await loadPortrait();
          if (closed || request !== portraitRequest) return;
          var patch = {}; patch[key] = value; change(patch);
        } catch (_) { if (!closed) showStatus('Portrait tools could not load. Check your connection and try again.', true); }
        finally { if (request === portraitRequest) { portraitBusy = false; sync(); } }
      }
      $$('[data-portrait]').forEach(function (input) {
        input.addEventListener('change', function () {
          var key = input.dataset.portrait;
          selectPortrait(key, key === 'smooth' ? Number(input.value) : input.value);
        });
      });
      $('[data-caption]').addEventListener('input', function (e) { change({caption: e.target.value}, false); });
      $('[data-caption]').addEventListener('change', remember);
      $('[data-custom]').addEventListener('change', async function (e) {
        var file = e.target.files[0]; if (!file) return;
        if (file.size > 20*1024*1024) { showStatus('Choose a background under 20 MB.', true); return; }
        try {
          var bitmap = await createImageBitmap(file);
          if (closed || saving) { bitmap.close(); return; }
          var key = 'file-' + (backdrops.size + 1);
          backdrops.set(key, bitmap); await selectPortrait('backdrop', key);
        } catch (_) { showStatus('Choose a JPG, PNG or WebP background.', true); }
        e.target.value = '';
      });
      var styleKeys = ['intensity', 'brightness', 'exposure', 'saturation', 'contrast', 'tint', 'warmth', 'shadows', 'highlights',
        'vibrance','sharpen','noiseReduction','grain','vignette','redMid','greenMid','blueMid'];
      $('[data-style-export]').addEventListener('click', function () {
        var recipe = {version: 1, filter: state.filter, enhance: state.enhance, adjustments: {}};
        styleKeys.forEach(function (key) { recipe.adjustments[key] = state[key]; });
        var url = URL.createObjectURL(new Blob([JSON.stringify(recipe)], {type:'application/json'}));
        var link = document.createElement('a'); link.href = url; link.download = 'NamVibe-' + state.filter + '.json';
        root.appendChild(link); link.click(); link.remove(); setTimeout(function () { URL.revokeObjectURL(url); },1500);
      });
      $('[data-style-import]').addEventListener('change', async function (event) {
        var input = event.target, file = input.files[0]; if (!file) return;
        try {
          if (file.size > 8192) throw new Error();
          var recipe = JSON.parse(await file.text());
          if (recipe.version !== 1 || !FILTERS.some(function (f) { return f.id === recipe.filter; }) || typeof recipe.enhance !== 'boolean') throw new Error();
          var patch = {filter:recipe.filter,enhance:recipe.enhance};
          styleKeys.forEach(function (key) {
            var n = recipe.adjustments[key], control = $('[data-editor-adjust="' + key + '"]');
            if (!Number.isInteger(n) || n < Number(control.min) || n > Number(control.max)) throw new Error();
            patch[key] = n;
          });
          if (!closed && !saving) change(patch);
        } catch (_) { showStatus('Choose a valid NamVibe preset file.', true); }
        input.value = '';
      });
      var inertSiblings = Array.from(document.body.children).map(function (element) { return { element: element, inert: element.inert }; });
      document.body.appendChild(root); document.body.style.overflow = 'hidden';
      inertSiblings.forEach(function (item) { item.element.inert = true; });

      function aspect() {
        if (state.aspect === 'original') {
          return state.rotation % 180 ? source.height / source.width : source.width / source.height;
        }
        var pair = ASPECTS[state.aspect] || ASPECTS.square; return pair[0] / pair[1];
      }
      function cropFor(width, height) {
        var ratio = aspect(), cropWidth = width, cropHeight = width / ratio;
        if (cropHeight > height) { cropHeight = height; cropWidth = height * ratio; }
        cropWidth /= state.zoom; cropHeight /= state.zoom;
        state.centerX = clamp(state.centerX, cropWidth / width / 2, 1 - cropWidth / width / 2);
        state.centerY = clamp(state.centerY, cropHeight / height / 2, 1 - cropHeight / height / 2);
        return { x: state.centerX * width - cropWidth / 2, y: state.centerY * height - cropHeight / 2, width: cropWidth, height: cropHeight };
      }
      function showStatus(message, error) {
        status.hidden = !message; status.textContent = message || ''; status.classList.toggle('is-error', !!error);
      }
      function sync() {
        $$('button, input, select').forEach(function (element) { element.disabled = saving || portraitBusy || (!loaded && element !== cancelButton); });
        $('.media-editor__intensity').hidden = state.filter === 'none';
        cancelButton.disabled = saving;
        var select = $('[data-portrait="backdrop"]');
        backdrops.forEach(function (_, key) {
          if (!Array.from(select.options).some(function (o) { return o.value === key; })) select.add(new Option('Custom ' + key.slice(5), key));
        });
        $$('[data-portrait]').forEach(function (input) { input.value = state[input.dataset.portrait]; });
        $('[data-caption]').value = state.caption;
        $('[data-editor-undo]').disabled = saving || !loaded || historyIndex === 0;
        $('[data-editor-redo]').disabled = saving || !loaded || historyIndex >= history.length - 1;
        $('[data-editor-compare]').setAttribute('aria-pressed', String(comparing));
        $('[data-editor-enhance]').setAttribute('aria-pressed', String(state.enhance));
        $('[data-editor-flip-x]').setAttribute('aria-pressed', String(state.flipX));
        $('[data-editor-flip-y]').setAttribute('aria-pressed', String(state.flipY));
        $('.media-editor__zoom').value = state.zoom;
        $('[data-editor-zoom-value]').textContent = state.zoom.toFixed(1) + '×';
        $$('[data-editor-adjust]').forEach(function (input) {
          input.value = state[input.dataset.editorAdjust];
          $('[data-editor-value="' + input.dataset.editorAdjust + '"]').textContent = input.dataset.editorAdjust === 'intensity' ? input.value + '%' : (Number(input.value) > 0 ? '+' : '') + input.value;
        });
        $$('[data-editor-filter]').forEach(function (button) { button.setAttribute('aria-pressed', String(button.dataset.editorFilter === state.filter)); });
        $$('[data-editor-aspect]').forEach(function (button) { button.setAttribute('aria-pressed', String(button.dataset.editorAspect === state.aspect)); });
        $('.media-editor__compare-badge').hidden = !comparing;
        $('.media-editor__grid').hidden = comparing;
        root.setAttribute('aria-busy', String(saving));
        saveButton.textContent = saving ? 'Saving…' : saveLabel;
        viewport.setAttribute('aria-label', comparing ? 'Original photo for comparison.' : 'Photo crop preview. Drag to reposition, pinch to zoom, or use arrow keys.');
      }
      function thumbnails() {
        if (!previewBase) return;
        $$('[data-editor-filter]').forEach(function (button) {
          var thumb = button.querySelector('canvas'), ctx = context2d(thumb);
          var scale = Math.max(thumb.width / previewBase.width, thumb.height / previewBase.height);
          ctx.clearRect(0, 0, thumb.width, thumb.height);
          ctx.drawImage(previewBase, (thumb.width - previewBase.width * scale) / 2, (thumb.height - previewBase.height * scale) / 2, previewBase.width * scale, previewBase.height * scale);
          processPixels(thumb, Object.assign(defaults('gallery'), { filter: button.dataset.editorFilter }), tables);
        });
      }
      function render() {
        raf = 0;
        if (!loaded || closed) return;
        var ratio = aspect(), availableWidth = Math.max(40, stage.clientWidth - 32), availableHeight = Math.max(40, stage.clientHeight - 24);
        var width = Math.min(availableWidth, availableHeight * ratio), height = width / ratio;
        viewport.style.width = width + 'px'; viewport.style.height = height + 'px';
        var dpr = Math.min(window.devicePixelRatio || 1, 2);
        var pixelWidth = Math.max(1, Math.round(width * dpr)), pixelHeight = Math.max(1, Math.round(height * dpr));
        if (view.width !== pixelWidth || view.height !== pixelHeight) { view.width = pixelWidth; view.height = pixelHeight; }
        var ctx = context2d(view); ctx.clearRect(0, 0, view.width, view.height);
        if (comparing) {
          var fit = Math.min(view.width / source.width, view.height / source.height);
          ctx.drawImage(source, (view.width - source.width * fit) / 2, (view.height - source.height * fit) / 2, source.width * fit, source.height * fit);
          return;
        }
        var nextOrientation = [state.backdrop, state.smooth, state.hair, state.rotation, state.flipX, state.flipY].join(':');
        if (!previewBase || nextOrientation !== orientationKey) {
          previewBase = oriented(photoPixels(1400), state, 1400); orientationKey = nextOrientation; colourKey = ''; thumbnails();
        }
        var nextColour = [nextOrientation, state.filter, state.enhance, state.brightness, state.contrast, state.saturation, state.warmth, state.intensity, state.exposure, state.shadows, state.highlights, state.tint, state.vibrance, state.sharpen, state.noiseReduction, state.redMid, state.greenMid, state.blueMid].join(':');
        if (!preview || nextColour !== colourKey) {
          preview = canvas(previewBase.width, previewBase.height);
          context2d(preview).drawImage(previewBase, 0, 0); processPixels(preview, state, tables); colourKey = nextColour;
        }
        var crop = cropFor(preview.width, preview.height);
        ctx.drawImage(preview, crop.x, crop.y, crop.width, crop.height, 0, 0, view.width, view.height);
        captions(ctx,view.width,view.height);
      }
      function schedule() { if (!raf && !closed) raf = requestAnimationFrame(render); }
      function remember() {
        if (!loaded || saving) return;
        var current = clone(state);
        if (JSON.stringify(current) === JSON.stringify(history[historyIndex])) return;
        history = history.slice(0, historyIndex + 1); history.push(current);
        if (history.length > 50) history.shift();
        historyIndex = history.length - 1; storeDraft(); sync();
      }
      function change(values, record) {
        if (!loaded || saving) return;
        Object.assign(state, values); comparing = false;
        if (source) {
          var w = state.rotation % 180 ? source.height : source.width, h = state.rotation % 180 ? source.width : source.height;
          cropFor(w, h);
        }
        if (record !== false) remember();
        showStatus(''); sync(); schedule();
      }
      function stepHistory(direction) {
        if (saving || historyIndex + direction < 0 || historyIndex + direction >= history.length) return;
        historyIndex += direction; state = clone(history[historyIndex]); storeDraft(); comparing = false; showStatus(''); sync(); schedule();
      }
      function selectTab(name) {
        if (saving) return;
        $$('[data-editor-tab]').forEach(function (button) {
          var selected = button.dataset.editorTab === name;
          button.setAttribute('aria-selected', String(selected)); button.tabIndex = selected ? 0 : -1;
        });
        $$('[data-editor-panel]').forEach(function (panel) { panel.hidden = panel.dataset.editorPanel !== name; });
        $('.media-editor__tools').scrollTop = 0; schedule();
      }
      $$('[data-editor-tab]').forEach(function (button, index, items) {
        button.addEventListener('click', function () { selectTab(button.dataset.editorTab); });
        button.addEventListener('keydown', function (event) {
          var next = index;
          if (event.key === 'ArrowRight') next = (index + 1) % items.length;
          else if (event.key === 'ArrowLeft') next = (index + items.length - 1) % items.length;
          else if (event.key === 'Home') next = 0;
          else if (event.key === 'End') next = items.length - 1;
          else return;
          event.preventDefault(); selectTab(items[next].dataset.editorTab); items[next].focus();
        });
      });
      $('[data-editor-undo]').addEventListener('click', function () { stepHistory(-1); });
      $('[data-editor-redo]').addEventListener('click', function () { stepHistory(1); });
      $('[data-editor-reset]').addEventListener('click', function () { change(defaults(kind)); });
      var compareButton = $('[data-editor-compare]'), holdStart = null, skipCompareClick = false, priorCompare = false;
      compareButton.title = 'Hold to see the original, or tap to toggle';
      compareButton.addEventListener('pointerdown', function (event) {
        if (!loaded || saving || portraitBusy || !event.isPrimary || event.button !== 0) return;
        holdStart = performance.now(); priorCompare = comparing; skipCompareClick = false;
        compareButton.setPointerCapture(event.pointerId); comparing = true; sync(); schedule();
      });
      function releaseCompare(event) {
        if (holdStart === null) return;
        skipCompareClick = event.type === 'pointercancel' || performance.now() - holdStart >= 250;
        comparing = priorCompare; holdStart = null; sync(); schedule();
      }
      compareButton.addEventListener('pointerup', releaseCompare);
      compareButton.addEventListener('pointercancel', releaseCompare);
      compareButton.addEventListener('click', function (event) {
        if (!loaded || saving) return;
        if (skipCompareClick && event.detail) { skipCompareClick = false; return; }
        comparing = !comparing; sync(); schedule();
      });
      $('[data-editor-enhance]').addEventListener('click', function () { change({ enhance: !state.enhance }); });
      $('[data-editor-rotate]').addEventListener('click', function () {
        change({ rotation: (state.rotation + 90) % 360, flipX: state.flipY, flipY: state.flipX,
          centerX: 1 - state.centerY, centerY: state.centerX });
      });
      $('[data-editor-flip-x]').addEventListener('click', function () { change({ flipX: !state.flipX, centerX: 1 - state.centerX }); });
      $('[data-editor-flip-y]').addEventListener('click', function () { change({ flipY: !state.flipY, centerY: 1 - state.centerY }); });
      $('.media-editor__zoom').addEventListener('input', function (event) { change({ zoom: Number(event.target.value) }, false); });
      $('.media-editor__zoom').addEventListener('change', remember);

      viewport.addEventListener('pointerdown', function (event) {
        if (!loaded || saving || comparing || (event.pointerType === 'mouse' && event.button !== 0) || pointers.size >= 2) return;
        event.preventDefault(); viewport.focus({ preventScroll: true }); viewport.setPointerCapture(event.pointerId);
        pointers.set(event.pointerId, { x: event.clientX, y: event.clientY }); root.classList.add('is-dragging');
        if (pointers.size === 2) {
          var pair = Array.from(pointers.values()); pinch = { distance: Math.hypot(pair[0].x - pair[1].x, pair[0].y - pair[1].y), zoom: state.zoom };
        }
      });
      viewport.addEventListener('pointermove', function (event) {
        if (!pointers.has(event.pointerId) || saving || comparing) return;
        var last = pointers.get(event.pointerId); pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (pointers.size === 2 && pinch) {
          var pair = Array.from(pointers.values()), distance = Math.hypot(pair[0].x - pair[1].x, pair[0].y - pair[1].y);
          change({ zoom: clamp(pinch.zoom * distance / Math.max(1, pinch.distance), 1, 5) }, false);
        } else {
          var crop = cropFor(previewBase.width, previewBase.height), rect = viewport.getBoundingClientRect();
          change({ centerX: state.centerX - (event.clientX - last.x) * crop.width / rect.width / previewBase.width,
            centerY: state.centerY - (event.clientY - last.y) * crop.height / rect.height / previewBase.height }, false);
        }
      });
      function endPointer(event) {
        if (!pointers.has(event.pointerId)) return;
        pointers.delete(event.pointerId); pinch = null;
        if (!pointers.size) { root.classList.remove('is-dragging'); remember(); }
      }
      viewport.addEventListener('pointerup', endPointer); viewport.addEventListener('pointercancel', endPointer);
      viewport.addEventListener('keydown', function (event) {
        if (saving || comparing || !loaded || event.ctrlKey || event.metaKey) return;
        var amount = event.shiftKey ? 0.10 : 0.02, values = {};
        if (event.key === 'ArrowLeft') values.centerX = state.centerX - amount;
        else if (event.key === 'ArrowRight') values.centerX = state.centerX + amount;
        else if (event.key === 'ArrowUp') values.centerY = state.centerY - amount;
        else if (event.key === 'ArrowDown') values.centerY = state.centerY + amount;
        else if (event.key === '+' || event.key === '=') values.zoom = clamp(state.zoom + 0.1, 1, 5);
        else if (event.key === '-') values.zoom = clamp(state.zoom - 0.1, 1, 5);
        else return;
        event.preventDefault(); change(values);
      });

      function finish(result) {
        if (closed) return;
        closed = true;
        window.removeEventListener('pagehide', storeDraft);
        if (draftKey) { try { sessionStorage.removeItem(draftKey); } catch (_) {} }
        if (raf) cancelAnimationFrame(raf);
        if (resizeObserver) resizeObserver.disconnect();
        window.removeEventListener('resize', schedule); document.removeEventListener('keydown', keydown, true);
        image.onload = null; image.onerror = null;
        if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
        image.src = '';
        root.remove(); inertSiblings.forEach(function (item) { item.element.inert = item.inert; });
        document.body.style.overflow = oldOverflow; activeEditor = null;
        if (lastFocus && lastFocus.isConnected && lastFocus.focus) lastFocus.focus({ preventScroll: true });
        resolve(result);
      }
      function cancel() { if (!saving) finish(null); }
      function keydown(event) {
        if (closed) return;
        if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); cancel(); return; }
        if ((event.ctrlKey || event.metaKey) && !saving && event.key.toLowerCase() === 'z') {
          event.preventDefault(); stepHistory(event.shiftKey ? 1 : -1); return;
        }
        if ((event.ctrlKey || event.metaKey) && !saving && event.key.toLowerCase() === 'y') {
          event.preventDefault(); stepHistory(1); return;
        }
        if (event.key !== 'Tab') return;
        var focusable = $$('button:not([disabled]), input:not([disabled]), select:not([disabled]), summary, [tabindex="0"]').filter(function (element) { return element.getClientRects().length; });
        if (!focusable.length) { event.preventDefault(); return; }
        var first = focusable[0], last = focusable[focusable.length - 1];
        if (!root.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
        else if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
      document.addEventListener('keydown', keydown, true);
      cancelButton.addEventListener('click', cancel);
      activeEditor = { cancel: cancel, busy: function () { return saving; } };

      async function exportPhoto(hd) {
        var full = oriented(photoPixels(4096), state, 4096), crop = cropFor(full.width, full.height);
        var maximum = hd ? 4096 : (kind === 'cover' ? 1920 : 3072), pair = ASPECTS[state.aspect], width, height;
        if (pair) {
          var unit = Math.max(1, Math.floor(Math.min(crop.width / pair[0], crop.height / pair[1], maximum / Math.max(pair[0], pair[1]))));
          width = pair[0] * unit; height = pair[1] * unit;
        } else {
          var scale = Math.min(1, maximum / Math.max(crop.width, crop.height));
          width = Math.max(1, Math.round(crop.width * scale)); height = Math.max(1, Math.round(crop.height * scale));
        }
        var output = canvas(width, height), ctx = context2d(output);
        var type = String(originalFile.type || '').toLowerCase(), name = String(originalFile.name || 'photo');
        var preserveAlpha = state.backdrop === 'clear' || type === 'image/png' || type === 'image/webp' || (!type && /\.(png|webp)$/i.test(name));
        var mime = hd || preserveAlpha ? 'image/png' : 'image/jpeg';
        if (!preserveAlpha) { ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, width, height); }
        ctx.drawImage(full, crop.x, crop.y, crop.width, crop.height, 0, 0, width, height);
        processPixels(output, state, tables); captions(ctx,width,height);
        var blob = await new Promise(function (done, reject) {
          output.toBlob(function (value) { if (value) done(value); else reject(new Error('Unable to export photo.')); }, mime, 0.95);
        });
        if (!hd && blob.size > 9.5 * 1024 * 1024) {
          var candidate = output, attempts = 0;
          while (blob.size > 9.5 * 1024 * 1024 && attempts++ < 5) {
            if (mime === 'image/jpeg' && attempts === 1) {
              blob = await new Promise(function(resolve,reject){candidate.toBlob(function(v){if(v)resolve(v);else reject(new Error('Unable to export photo.'));},mime,0.92);});
              continue;
            }
            var smaller = canvas(Math.max(1,Math.round(candidate.width*.80)),Math.max(1,Math.round(candidate.height*.80)));
            context2d(smaller).drawImage(candidate,0,0,smaller.width,smaller.height);
            candidate = smaller;
            blob = await new Promise(function(resolve,reject){candidate.toBlob(function(v){if(v)resolve(v);else reject(new Error('Unable to export photo.'));},mime,0.94);});
          }
          if (blob.size > 9.5 * 1024 * 1024) throw new Error('Photo is still too large.');
        }
        var stem = name.replace(/\.[^.]+$/, '').replace(/[^a-z0-9_-]/gi, '_').slice(0, 80) || 'photo';
        var result = new File([blob], stem + '-edited.' + (mime === 'image/png' ? 'png' : 'jpg'), { type: mime, lastModified: Date.now() });
        var info = Object.freeze({ originalFile: originalFile, backdrops: backdrops, state: Object.freeze(clone(state)), mediaKind: kind });
        metadata.set(result, info);
        Object.defineProperty(result, '__namvibePhotoEdit', { value: info, enumerable: false });
        return result;
      }
      $('[data-editor-download]').addEventListener('click', async function () {
        if (!loaded || saving) return;
        saving = true; sync();
        try {
          var file = await exportPhoto(true), link = document.createElement('a');
          var downloadURL = URL.createObjectURL(file);
          link.href = downloadURL; link.download = file.name; root.appendChild(link);
          link.click(); link.remove();
          setTimeout(function () { URL.revokeObjectURL(downloadURL); }, 1500);
          showStatus('HD copy exported. You can continue editing.');
        } catch (_) { showStatus('Could not export this photo. Try again.', true); }
        finally { saving = false; sync(); }
      });
      saveButton.addEventListener('click', async function () {
        if (saving || !loaded || closed) return;
        saving = true; comparing = false; showStatus('Saving your photo…'); sync(); schedule();
        try {
          await new Promise(function (done) { requestAnimationFrame(function () { setTimeout(done, 0); }); });
          var result = await exportPhoto();
          if (typeof options.onSave === 'function') await options.onSave(result);
          finish(result);
        } catch (error) {
          saving = false; sync();
          var detail = error && typeof error.userMessage === 'string' ? error.userMessage.slice(0, 240) : '';
          showStatus(detail ? detail + ' Your edits are still here.' : "We couldn't save your photo. Your edits are still here. Please try again.", true);
          saveButton.focus({ preventScroll: true });
        }
      });

      if (window.ResizeObserver) { resizeObserver = new ResizeObserver(schedule); resizeObserver.observe(stage); }
      window.addEventListener('resize', schedule);
      sync(); cancelButton.focus({ preventScroll: true });
      window.addEventListener('pagehide', storeDraft);
      image.onload = async function () {
        if (closed) return;
        try {
          var scale = Math.min(1, 4096 / Math.max(image.naturalWidth, image.naturalHeight));
          source = canvas(image.naturalWidth * scale, image.naturalHeight * scale);
          context2d(source).drawImage(image, 0, 0, source.width, source.height);
          tables = enhancementFor(source);
          var restored = await restoreDraft();
          if (altered()) {
            try { await loadPortrait(); } catch (_) {
              state.backdrop = 'original'; state.hair = 'original'; state.smooth = 0;
              history = [clone(state)]; historyIndex = 0; restored = false;
              showStatus('Portrait tools could not reopen. Other edits are available.', true);
            }
          }
          if (closed) return;
          loaded = true;
          if (restored) showStatus('Restored your unfinished edits from this tab.');
          $('.media-editor__loading').hidden = true; viewport.classList.add('is-ready');
          if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
          sync(); schedule();
        } catch (error) { loadError(); }
      };
      function loadError() {
        if (closed) return;
        if (objectURL) { URL.revokeObjectURL(objectURL); objectURL = null; }
        $('.media-editor__loading').textContent = "This photo couldn't be opened.";
        showStatus('Try a JPG, PNG or WebP photo, then open the editor again.', true); sync();
      }
      image.onerror = loadError;
      try { objectURL = URL.createObjectURL(originalFile); image.src = objectURL; }
      catch (error) { loadError(); }
    });
  }

  window.NamVibePhotoEditor = Object.freeze({ open: open });
})();
