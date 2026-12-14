from io import BytesIO
from PIL import Image, ImageOps, ImageEnhance
import warnings

def process_photo(raw, rotation=0, brightness=100, crop=False):
    if not raw or len(raw)>8*1024*1024: raise ValueError('Choose an image smaller than 8 MB.')
    if rotation not in (0,90,180,270) or not 50<=brightness<=150: raise ValueError('Invalid edit.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            im=Image.open(BytesIO(raw))
            if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>24000000: raise ValueError('Unsupported image.')
            im=ImageOps.exif_transpose(im).convert('RGB')
            im=im.rotate(-rotation,expand=True)
            if crop: im=ImageOps.fit(im,(768,768))
            im.thumbnail((1200,1200))
            im=ImageEnhance.Brightness(im).enhance(brightness/100)
            out=BytesIO(); im.save(out,'JPEG',quality=85)
            return out.getvalue()
    except Exception as exc: raise ValueError('Unable to process this image.') from exc
