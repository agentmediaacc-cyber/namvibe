"""Bounded shared screen copies. Call only after current authorization."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore, Thread, Lock, Event
import os
import sqlite3
import time

from services.story_display import screen_photo
from services.profile_storage_service import PROFILE_BUCKET

_slots = BoundedSemaphore(2)
_lock = Lock()
_pending = {}


def _cache(key, photo=None):
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT") or "instance/private")
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(root/"feed-previews.sqlite", timeout=.1)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS previews (key TEXT PRIMARY KEY, expires REAL, photo BLOB)")
            now = time.time()
            if photo is None:
                row = db.execute("SELECT photo FROM previews WHERE key=? AND expires>?", (key,now)).fetchone()
                return row[0] if row else None
            if len(photo) <= 384*1024:
                db.execute("DELETE FROM previews WHERE expires<=?", (now,))
                db.execute("INSERT OR REPLACE INTO previews VALUES (?,?,?)", (key,now+43200,photo))
                db.execute("DELETE FROM previews WHERE key IN (SELECT key FROM previews ORDER BY expires DESC LIMIT -1 OFFSET 96)")
    except (sqlite3.Error,OSError):
        return None


def public_preview(path):
    # Object names are immutable. Share between workers, never between buckets.
    source = ('clarity-v2',os.getenv('SUPABASE_URL',''),PROFILE_BUCKET,path)
    key = sha256(repr(source).encode()).hexdigest()
    hit = _cache(key)
    if hit:
        return hit
    with _lock:
        job = _pending.get(key)
        if job is None:
            if not _slots.acquire(False):
                return None
            job = _pending[key] = {'done':Event()}
            def prepare():
                try:
                    photo = screen_photo(path)
                    if photo:
                        job['photo'] = photo
                        _cache(key,photo)
                finally:
                    with _lock:
                        _pending.pop(key,None)
                        _slots.release()
                        job['done'].set()
            try:
                Thread(target=prepare,daemon=True).start()
            except RuntimeError:
                del _pending[key]
                _slots.release()
                return None
    # Avoid holding the request open while a slow object finishes downloading.
    job['done'].wait(2.0)
    return job.get('photo')

def compact_photo(path):
    """Use a smaller mobile rendition while retaining the original for detail pages."""
    from io import BytesIO
    from PIL import Image
    key = sha256(repr(('compact-v2',os.getenv('SUPABASE_URL',''),PROFILE_BUCKET,path)).encode()).hexdigest()
    hit = _cache(key)
    if hit:
        return hit
    image = public_preview(path)
    if not image or len(image) < 40000:
        return image
    try:
        with Image.open(BytesIO(image)) as original:
            original.thumbnail((800,1200),Image.Resampling.LANCZOS)
            buf = BytesIO()
            original.save(buf,'WEBP',quality=82,method=3)
            small = min((image,buf.getvalue()),key=len)
        _cache(key,small)
        return small
    except (OSError,ValueError):
        return image
