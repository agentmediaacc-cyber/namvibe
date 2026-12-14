// Loaded only when someone selects a portrait tool. All model inputs stay in this tab.
import {FilesetResolver, ImageSegmenter} from '../vendor/mediapipe/vision_bundle.mjs';

function canvas(w, h) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h; return c;
}

export async function portraitMasks(photo) {
  const files = await FilesetResolver.forVisionTasks('/static/vendor/mediapipe/wasm');
  const model = await ImageSegmenter.createFromOptions(files, {
    baseOptions: {modelAssetPath: '/static/models/photo_selfie_multiclass_v1.tflite'},
    runningMode: 'IMAGE', outputCategoryMask: false, outputConfidenceMasks: true
  });
  try {
    const scale = Math.min(1, 512 / Math.max(photo.width, photo.height));
    const sample = canvas(Math.max(1, Math.round(photo.width * scale)), Math.max(1, Math.round(photo.height * scale)));
    sample.getContext('2d').drawImage(photo, 0, 0, sample.width, sample.height);
    let masks;
    model.segment(sample, result => {
      function matte(index, inverse) {
        const mask = result.confidenceMasks[index], values = mask.getAsFloat32Array();
        const layer = canvas(mask.width, mask.height), ctx = layer.getContext('2d');
        const pixels = ctx.createImageData(mask.width, mask.height);
        for (let i = 0; i < values.length; i++) {
          pixels.data[i * 4 + 3] = 255 * (inverse ? 1 - values[i] : values[i]);
        }
        ctx.putImageData(pixels, 0, 0); return layer;
      }
      masks = {person: matte(0, true), hair: matte(1, false), skin: matte(3, false)};
    });
    return masks;
  } finally { model.close(); }
}

export function applyPortrait(photo, masks, settings, custom) {
  const w = photo.width, h = photo.height;
  const result = canvas(w, h), ctx = result.getContext('2d');
  ctx.drawImage(photo, 0, 0);
  function applyMasked(mask, paint, blend) {
    const layer = canvas(w, h), brush = layer.getContext('2d');
    paint(brush); brush.globalCompositeOperation = 'destination-in';
    brush.drawImage(mask, 0, 0, w, h); ctx.save(); ctx.globalCompositeOperation = blend;
    ctx.drawImage(layer, 0, 0); ctx.restore();
  }
  if (settings.smooth) {
    applyMasked(masks.skin, brush => {
      brush.globalAlpha = settings.smooth / 115;
      brush.filter = 'blur(' + Math.max(1, Math.min(w, h) * .003) + 'px)';
      brush.drawImage(photo, 0, 0);
    }, 'source-over');
  }
  if (settings.hair !== 'original') {
    applyMasked(masks.hair, brush => {
      brush.fillStyle = settings.hair; brush.globalAlpha = .65; brush.fillRect(0, 0, w, h);
    }, 'color');
  }
  if (settings.backdrop !== 'original') {
    ctx.globalCompositeOperation = 'destination-in'; ctx.drawImage(masks.person, 0, 0, w, h);
    ctx.globalCompositeOperation = 'destination-over';
    if (custom && settings.backdrop === 'custom') {
      const scale = Math.max(w / custom.width, h / custom.height);
      ctx.drawImage(custom, (w-custom.width*scale)/2, (h-custom.height*scale)/2, custom.width*scale, custom.height*scale);
    } else if (settings.backdrop !== 'clear') {
      const gradient = ctx.createLinearGradient(0, 0, w, h);
      const colors = settings.backdrop === 'sand' ? ['#f1dca7','#b96d49'] : ['#9faebd','#243247'];
      gradient.addColorStop(0, colors[0]); gradient.addColorStop(1, colors[1]); ctx.fillStyle = gradient; ctx.fillRect(0,0,w,h);
    }
  }
  return result;
}
