"""Short-lived screen copies of already authorized public story photos."""
from collections import OrderedDict
from io import BytesIO
from threading import Lock
from time import monotonic
from urllib.parse import quote

from PIL import Image, ImageOps

from services.profile_storage_service import PROFILE_BUCKET, StorageUnavailable, _request, ensure_private_bucket

_cache = OrderedDict()
_lock = Lock()


def screen_photo(object_path):
    """Only called after story visibility, moderation, and expiry checks."""
    now = monotonic()
    with _lock:
        while _cache and next(iter(_cache.values()))[0] <= now:
            _cache.popitem(last=False)
        cached = _cache.get(object_path)
        if cached and cached[0] > now:
            return cached[1]
    try:
        ensure_private_bucket()
        source = _request("GET", "object/authenticated/" + quote(PROFILE_BUCKET, safe="") +
                          "/" + quote(object_path, safe="/"), limit=10 * 1024 * 1024, timeout=12)
        with Image.open(BytesIO(source)) as picture:
            if picture.format not in ("JPEG", "WEBP", "PNG") or getattr(picture, "is_animated", False):
                return None
            if picture.width * picture.height > 20000000:
                return None
            picture.draft("RGB", (1080, 1600))
            picture.thumbnail((900, 1280), Image.Resampling.LANCZOS)
            photo = ImageOps.exif_transpose(picture)
            output = BytesIO()
            photo.save(output, "WEBP", quality=84, method=3, exif=b"")
            encoded = output.getvalue()
    except (StorageUnavailable, OSError, ValueError, Image.DecompressionBombError, KeyError):
        return None
    if len(encoded) <= 256 * 1024:
        with _lock:
            _cache[object_path] = (monotonic() + 90, encoded)
            _cache.move_to_end(object_path)
            while len(_cache) > 64:
                _cache.popitem(last=False)
    return encoded
