"""Authorized photo delivery and attribution; never fetch arbitrary URLs."""
from hashlib import sha256
import hmac
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import quote
from PIL import Image, ImageDraw, ImageFont, ImageOps
from services.profile_storage_service import PROFILE_BUCKET, StorageUnavailable, owned_path, _request, ensure_private_bucket

MAX_BYTES = 20 * 1024 * 1024
MIMES = {'image/jpeg', 'image/png', 'image/webp'}
DOWNLOAD_SLOTS = BoundedSemaphore(2)


def permissions(viewer, owner, public, sharing, supported):
    authorized = viewer is not None and (viewer == owner or (public and sharing))
    return bool(authorized and supported), bool(public and sharing)


def post_photo(conn, media_id, viewer):
    from services.post_service import _collection_visibility_clause
    visible, params = _collection_visibility_clause(viewer)
    public, _ = _collection_visibility_clause(None)
    query = """SELECT m.id, p.id AS post_id, p.user_id AS owner_id,
        p.allow_sharing, p.allow_comments, u.username, m.media_type,
        su.storage_path, su.storage_bucket, su.mime_type,
        p.like_count, p.comment_count,
        EXISTS(SELECT 1 FROM post_likes pl WHERE pl.post_id=p.id AND pl.user_id=%s) AS liked,
        (""" + public + """) AS public
        FROM post_media m JOIN posts p ON p.id=m.post_id
        JOIN users u ON u.id=p.user_id
        LEFT JOIN social_media_uploads su ON su.storage_path=m.storage_path AND su.user_id=p.user_id
        WHERE m.id=%s AND m.media_type IN ('image','gif')
        AND p.deleted_at IS NULL AND p.moderation_status='approved'
        AND NOT p.is_archived AND NOT p.is_draft AND NOT p.is_scheduled
        AND (su.storage_path IS NULL OR su.moderation_status='approved')
        AND (""" + visible + ") LIMIT 1"
    with conn.cursor() as cur:
        cur.execute(query, [viewer or -1, media_id] + params)
        row = cur.fetchone()
        if not row:
            return None
        photo = dict(zip([d[0] for d in cur.description], row))
    supported = photo['storage_bucket'] == PROFILE_BUCKET and photo['mime_type'] in MIMES and owned_path(photo['owner_id'], photo['storage_path'])
    path = photo['storage_path'] or ''
    prefix = f"profiles/{photo['owner_id']}/posts/"
    supported = supported and path.startswith(prefix) and '/' not in path[len(prefix):]
    photo['download'], photo['share'] = permissions(viewer, photo['owner_id'], photo['public'], photo['allow_sharing'], supported)
    photo['preview_url'] = '/posts/attachment/' + str(photo['owner_id']) + '/' + quote(path[len(prefix):], safe='') if supported else None
    return photo


def profile_photo(conn, media_id, viewer):
    from services.media_service import can_view_media
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM profile_media WHERE id=%s", (media_id,))
        row = cur.fetchone()
        media = dict(zip([d[0] for d in cur.description], row)) if row else None
    if not media or not can_view_media(conn, media, viewer):
        return None
    # Exclude identity, verification, dating and profile/cover photos from social downloads.
    supported = (media.get('storage_bucket') == PROFILE_BUCKET
                 and media.get('mime_type') in MIMES
                 and media.get('media_type') in ('photo', 'gallery_photo', 'image', 'album_photo')
                 and owned_path(media['user_id'], media.get('storage_path')))
    owner = media['user_id']
    from services.privacy_service import can_view_profile
    public = supported and can_view_profile(conn, owner, None) and can_view_media(conn, media, None)
    download, _ = permissions(viewer, owner, public, public, supported)
    return dict(storage_path=media.get('storage_path'), download=download,
                preview_url=f'/profile/media/file/{media_id}' if supported else None, share=False)


def read_photo_bytes(path):
    from services.media_service import local_storage_enabled, local_storage_root
    if local_storage_enabled():
        root = Path(local_storage_root()).resolve()
        file = (root / path).resolve()
        if root not in file.parents or not file.is_file() or file.stat().st_size > MAX_BYTES:
            raise ValueError("Photo unavailable")
        with file.open('rb') as stream:
            return stream.read(MAX_BYTES + 1)
    ensure_private_bucket()
    return _request('GET', 'object/authenticated/' + quote(PROFILE_BUCKET, safe='') + '/' + quote(path, safe='/'), limit=MAX_BYTES, timeout=15)


def signed_photo(raw, identity, secret):
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('Photo is too large')
    code = 'NV-' + hmac.new(str(secret).encode(), (str(identity) + ':' + sha256(raw).hexdigest()).encode(), sha256).hexdigest()[:12].upper()
    with Image.open(BytesIO(raw)) as opened:
        if opened.format not in ('JPEG', 'PNG', 'WEBP') or getattr(opened, 'is_animated', False) or opened.width * opened.height > 32_000_000:
            raise ValueError('Unsupported photo')
        image = ImageOps.exif_transpose(opened)
        alpha = 'A' in image.getbands() or 'transparency' in image.info
        image = image.convert('RGBA' if alpha else 'RGB')
        image.thumbnail((6000, 6000), Image.Resampling.LANCZOS)
    w, h = image.size
    if min(w, h) < 32:
        raise ValueError('Photo is too small')
    label = 'NamVibe  •  ' + code
    size = max(9, min(46, int(min(w, h) * .022)))
    while True:
        try:
            font = ImageFont.truetype('DejaVuSans.ttf', size)
        except OSError:
            font = ImageFont.load_default(size=size)
        l,t,r,b = font.getbbox(label)
        if r-l <= w*.52 or size <= 7:
            break
        size -= 1
    pad = max(3, size//3)
    badge = Image.new('RGBA', (r-l+2*pad, b-t+2*pad))
    d = ImageDraw.Draw(badge)
    d.rounded_rectangle((0,0,badge.width-1,badge.height-1), radius=pad, fill=(13,19,29,160))
    d.text((pad-l,pad-t), label, font=font, fill=(255,255,255,235))
    margin = max(3, int(min(w,h)*.018))
    xy = (max(0,w-badge.width-margin), max(0,h-badge.height-margin))
    if alpha:
        image.alpha_composite(badge, xy)
    else:
        image.paste(badge, xy, badge)
    result = BytesIO()
    if alpha:
        image.save(result, 'PNG', optimize=True)
        mime, extension = 'image/png', 'png'
    else:
        image.save(result, 'JPEG', quality=95, subsampling=0, optimize=True)
        mime, extension = 'image/jpeg', 'jpg'
    result.seek(0)
    return result, mime, extension, code
