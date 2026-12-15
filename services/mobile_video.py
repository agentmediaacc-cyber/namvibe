"""Optional low-bandwidth playback. Caller must authorize the original each time."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import quote

from services.profile_storage_service import PROFILE_BUCKET, _request, ensure_private_bucket, StorageUnavailable

_slot = threading.BoundedSemaphore(1)
_MAX = 50 * 1024 * 1024
_TTL = 86400


def _target(path):
    root = Path(os.getenv('NAMVIBE_PRIVATE_STORAGE_ROOT') or 'instance/private') / 'mobile-video'
    identity = (os.getenv('SUPABASE_URL',''),PROFILE_BUCKET,path)
    return root / (hashlib.sha256(repr(identity).encode()).hexdigest()+'.mp4')


def _encode(data, target):
    if not data or len(data)>_MAX:
        return
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        src, out = Path(directory)/'source', Path(directory)/'output.mp4'
        src.write_bytes(data)
        opts = ['-v','error','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm']
        info = subprocess.check_output([shutil.which('ffprobe') or '/usr/local/bin/ffprobe',*opts,
            '-select_streams','v:0','-show_entries','stream=width,height:format=duration',
            '-of','json',str(src)],timeout=12,stderr=subprocess.DEVNULL)
        meta=json.loads(info)
        video=meta['streams'][0]
        seconds=float(meta['format']['duration'])
        if not 0 < seconds <= 600 or video['width']*video['height']>3840*2160:
            return
        # Keep the whole frame. Start playback without requesting the end of the file.
        scale="scale=w='min(640,iw)':h='min(640,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
        subprocess.run([shutil.which('ffmpeg') or '/usr/local/bin/ffmpeg','-nostdin',*opts,
            '-threads','1','-i',str(src),'-map','0:v:0','-map','0:a:0?','-map_metadata','-1',
            '-map_chapters','-1','-vf',scale,'-fpsmax','24','-pix_fmt','yuv420p','-c:v','libx264',
            '-threads','1','-preset','veryfast','-crf','27','-maxrate','360k','-bufsize','400k',
            '-g','48','-c:a','aac','-ac','2','-b:a','56k','-movflags','+faststart',str(out)],
            timeout=360,check=True,stderr=subprocess.DEVNULL)
        if 0 < out.stat().st_size < len(data):
            os.replace(out,target)


def _prepare(path,target,data):
    try:
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        for marker in target.parent.glob('*.pending'):
            if marker.stat().st_mtime < time.time()-600:
                marker.unlink(missing_ok=True)
        files=sorted(target.parent.glob('*.mp4'),key=lambda p:p.stat().st_mtime,reverse=True)
        size=0
        for file in files:
            stat=file.stat()
            size+=stat.st_size
            if stat.st_mtime < time.time()-_TTL or size > 200*1024*1024:
                file.unlink(missing_ok=True)
        if data is None:
            ensure_private_bucket()
            data=_request('GET','object/authenticated/'+quote(PROFILE_BUCKET,safe='')+'/'+quote(path,safe='/'),
                          limit=_MAX,timeout=15)
        _encode(data,target)
    except (StorageUnavailable, OSError, ValueError, KeyError, IndexError, TypeError, subprocess.SubprocessError):
        pass
    finally:
        _slot.release()


def prepare(path,data=None):
    # Avoid downloading the same object again on every range request.
    target = _target(path)
    try:
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        marker = target.with_suffix('.pending')
        if marker.exists() and marker.stat().st_mtime > time.time()-600:
            return
    except OSError:
        return
    if not _slot.acquire(False):
        return
    try:
        if marker.exists():
            marker.unlink(missing_ok=True)
        marker.touch(mode=0o600,exist_ok=False)
        threading.Thread(target=_prepare,args=(path,target,data),daemon=True).start()
    except (OSError,RuntimeError):
        _slot.release()


def playback(path):
    from flask import send_file
    target=_target(path)
    try:
        if target.stat().st_mtime > time.time()-_TTL:
            response=send_file(target.resolve(),mimetype='video/mp4',conditional=True,etag=False)
            response.headers['Cache-Control']='private, no-store'
            return response
    except OSError:
        pass
    prepare(path)
    return None
