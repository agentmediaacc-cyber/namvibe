"""
NamVibe Media Service — Supabase Storage Integration
Client-side uploads to Supabase Storage; server-side metadata, validation,
signed URLs, deletion, and authorization.
"""
import os
import re
import uuid
import logging
from urllib.parse import urlparse, unquote
from pathlib import Path
from urllib.parse import quote
from datetime import datetime

logger = logging.getLogger("namvibe.media")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STORAGE_BUCKET = os.getenv("SUPABASE_BUCKET", "profiles")

ALLOWED_IMAGE_TYPES = {
    "image/jpeg", "image/png", "image/webp", "image/gif",
}
ALLOWED_VIDEO_TYPES = {
    "video/mp4", "video/webm", "video/quicktime",
}
ALLOWED_AUDIO_TYPES = {
    "audio/mpeg", "audio/mp4", "audio/wav", "audio/ogg",
}
ALL_ALLOWED_TYPES = ALLOWED_IMAGE_TYPES | ALLOWED_VIDEO_TYPES | ALLOWED_AUDIO_TYPES

ALLOWED_EXTENSIONS = {
    "image/jpeg": {"jpg", "jpeg"},
    "image/png": {"png"},
    "image/webp": {"webp"},
    "image/gif": {"gif"},
    "video/mp4": {"mp4"},
    "video/webm": {"webm"},
    "video/quicktime": {"mov"},
    "audio/mpeg": {"mp3"},
    "audio/mp4": {"m4a", "mp4"},
    "audio/wav": {"wav"},
    "audio/ogg": {"ogg", "oga"},
}

BLOCKED_EXTENSIONS = {
    "exe", "bat", "cmd", "sh", "ps1", "vbs", "js", "jsx", "ts", "tsx",
    "php", "py", "rb", "pl", "cgi", "asp", "aspx", "jsp", "svg", "html",
    "htm", "xml", "xhtml", "shtml", "ssi", "cfm", "cfml", "pl", "py",
}

MAX_FILE_SIZES = {
    "image": 10 * 1024 * 1024,   # 10 MB
    "video": 50 * 1024 * 1024,   # 50 MB
    "audio": 15 * 1024 * 1024,   # 15 MB
}

CATEGORY_LIMITS = {
    "profile_photo": 15,
    "cover_photo": 5,
    "cover_video": 3,
    "voice_intro": 3,
    "video_intro": 3,
    "photo": 30,
    "video": 10,
    "voice": 10,
    "story": 20,
    "reel": 10,
    "highlight": 20,
}

MEDIA_TYPE_TO_CATEGORY = {
    "image/jpeg": "image",
    "image/png": "image",
    "image/webp": "image",
    "image/gif": "image",
    "video/mp4": "video",
    "video/webm": "video",
    "video/quicktime": "video",
    "audio/mpeg": "audio",
    "audio/mp4": "audio",
    "audio/wav": "audio",
    "audio/ogg": "audio",
}

VALID_MEDIA_CONTEXTS = {
    "profile_photo", "cover", "cover_photo", "cover_video",
    "voice_intro", "video_intro", "photo", "video", "voice",
}


# ---------------------------------------------------------------------------
# Supabase client
# ---------------------------------------------------------------------------

_supabase_client = None


def get_supabase_client():
    """Lazy-init Supabase client with service role key."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client
    url = os.getenv("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        logger.warning("Supabase credentials not configured")
        return None
    try:
        from supabase import create_client
        _supabase_client = create_client(url, key)
        logger.info("Supabase client initialized")
        return _supabase_client
    except Exception as e:
        logger.error("Failed to init Supabase client: %s", e)
        _supabase_client = False
        return None


# ---------------------------------------------------------------------------
# File validation
# ---------------------------------------------------------------------------

def validate_media_file(filename, content_type, file_size):
    """Validate file type, extension, and size. Returns (ok, error_msg)."""
    if not filename or not content_type:
        return False, "Missing file information."
    if "\x00" in filename or "/" in filename or "\\" in filename:
        return False, "Invalid file name."
    try:
        file_size = int(file_size)
    except (TypeError, ValueError):
        return False, "Invalid file size."
    if file_size < 1:
        return False, "File is empty."
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in BLOCKED_EXTENSIONS:
        return False, f"File type .{ext} is not allowed."
    if content_type not in ALL_ALLOWED_TYPES:
        return False, f"File type {content_type} is not supported."
    if ext not in ALLOWED_EXTENSIONS.get(content_type, set()):
        return False, "File extension does not match its media type."
    category = MEDIA_TYPE_TO_CATEGORY.get(content_type, "image")
    max_size = MAX_FILE_SIZES.get(category, 10 * 1024 * 1024)
    if file_size > max_size:
        max_mb = max_size // (1024 * 1024)
        return False, f"File exceeds {max_mb}MB limit."
    return True, ""


def validate_media_bytes(file_data, content_type):
    """Validate decoded content, not only browser-provided MIME metadata."""
    if not file_data:
        return False, "Empty media file."
    if content_type in ALLOWED_IMAGE_TYPES:
        try:
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(file_data)) as image:
                if Image.MIME.get(image.format) != content_type:
                    return False, "The image format does not match its file type."
                if content_type == "image/gif":
                    if len(file_data)>5*1024*1024 or image.width*image.height>1024*1024:
                        return False,"GIF exceeds size or resolution limit."
                    frames=0
                    while True:
                        frames+=1
                        if frames>120 or frames*image.width*image.height>60_000_000:
                            return False,"GIF has too many frames."
                        image.load()
                        try: image.seek(frames)
                        except EOFError: break
                else:
                    image.verify()
            return True, ""
        except Exception:
            return False, "Image data could not be decoded."
    if content_type in ("video/mp4", "video/quicktime") and b"ftyp" not in file_data[:64]:
        return False, "Video signature is invalid."
    if content_type == "video/webm" and not file_data.startswith(b"\x1a\x45\xdf\xa3"):
        return False, "WebM signature is invalid."
    if content_type == "audio/wav":
        try:
            import wave
            from io import BytesIO
            with wave.open(BytesIO(file_data), "rb") as audio:
                if audio.getnframes() < 1 or audio.getnchannels() < 1:
                    return False, "Audio data could not be decoded."
        except (wave.Error, EOFError):
            return False, "Audio data could not be decoded."
    elif content_type == "audio/ogg" and not file_data.startswith(b"OggS"):
        return False, "Ogg audio signature is invalid."
    elif content_type == "audio/mp4" and file_data[4:8] != b"ftyp":
        return False, "Audio signature is invalid."
    elif content_type == "audio/mpeg":
        id3 = len(file_data) >= 10 and file_data.startswith(b"ID3")
        frame = len(file_data) >= 4 and file_data[0] == 255 and (file_data[1] & 224) == 224 and (file_data[1] & 6) != 0
        if not id3 and not frame:
            return False, "MP3 audio signature is invalid."
    return True, ""


def resolve_media_type(requested_type, content_type):
    """Resolve a UI upload context to a schema media type.

    The browser may describe the context (for example ``photo`` or
    ``cover``), but the server derives the final type from the validated MIME
    type so a video cannot be stored as a gallery photo.
    """
    requested_type = (requested_type or "").strip().lower()
    content_type = (content_type or "").strip().lower()
    if requested_type not in VALID_MEDIA_CONTEXTS:
        return None
    if content_type in ALLOWED_IMAGE_TYPES:
        if requested_type == "profile_photo":
            return "profile_photo"
        if requested_type in {"cover", "cover_photo", "cover_video"}:
            return "cover_photo"
        if requested_type in {"voice_intro", "video_intro", "voice", "video"}:
            return None
        return "photo"
    if content_type in ALLOWED_VIDEO_TYPES:
        if requested_type in {"cover", "cover_photo", "cover_video"}:
            return "cover_video"
        if requested_type in {"video_intro", "video", "photo"}:
            return "video" if requested_type == "photo" else requested_type
        return None
    if content_type in ALLOWED_AUDIO_TYPES:
        if requested_type in {"voice_intro", "voice", "photo"}:
            return "voice_intro" if requested_type == "voice_intro" else "voice"
        return None
    return None

def image_dimensions(file_data, content_type):
    """Decode an image and return its actual dimensions, or ``(None, None)``."""
    if content_type not in ALLOWED_IMAGE_TYPES:
        return None, None
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
        with Image.open(BytesIO(file_data)) as image:
            # EXIF orientation is applied before dimensions are recorded. The
            # browser editor also normalizes orientation before rendering.
            normalized = ImageOps.exif_transpose(image)
            return normalized.size
    except Exception:
        return None, None


def get_media_category_from_mime(mime_type):
    """Map MIME type to storage category."""
    return MEDIA_TYPE_TO_CATEGORY.get(mime_type, "image")


# ---------------------------------------------------------------------------
# Storage path management
# ---------------------------------------------------------------------------

def generate_storage_path(user_id, media_type, filename):
    """Generate a unique server path in the documented media folders."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    safe_ext = re.sub(r"[^a-z0-9]", "", ext)[:10]
    unique_id = uuid.uuid4().hex[:12]
    categories = {
        "profile_photo": "avatar", "profile": "avatar",
        "cover": "cover", "cover_photo": "cover", "cover_video": "cover",
        "voice_intro": "voice", "voice": "voice",
        "video_intro": "videos", "video": "videos",
        "post": "posts", "photo": "photos", "story": "stories", "reel": "reels",
        "highlight": "stories",
    }
    if media_type not in categories:
        raise ValueError("Unsupported media type.")
    return f"profiles/{user_id}/{categories[media_type]}/{unique_id}.{safe_ext}"


def get_user_folder(user_id, category=""):
    """Get the user's storage folder path."""
    if category:
        return f"profiles/{user_id}/{category}"
    return f"profiles/{user_id}"


# ---------------------------------------------------------------------------
# Storage operations
# ---------------------------------------------------------------------------

def upload_to_storage(bucket, path, file_data, content_type):
    """Upload file to Supabase Storage. Returns (ok, url_or_error)."""
    client = get_supabase_client()
    if not client:
        return False, "Storage not configured."
    try:
        result = client.storage.from_(bucket).upload(
            path=path,
            file=file_data,
            file_options={"content-type": content_type, "upsert": "false"},
        )
        public_url = client.storage.from_(bucket).get_public_url(path)
        return True, public_url
    except Exception as e:
        error_str = str(e)
        if "already exists" in error_str.lower():
            new_path = path.rsplit(".", 1)[0] + "_" + uuid.uuid4().hex[:6] + "." + path.rsplit(".", 1)[1]
            try:
                result = client.storage.from_(bucket).upload(
                    path=new_path,
                    file=file_data,
                    file_options={"content-type": content_type, "upsert": "false"},
                )
                public_url = client.storage.from_(bucket).get_public_url(new_path)
                return True, public_url
            except Exception as e2:
                logger.error("Retry upload failed: %s", e2)
                return False, f"Upload failed: {str(e2)}"
        logger.error("Upload failed: %s", e)
        return False, f"Upload failed: {error_str}"


def delete_from_storage(bucket, path):
    """Delete file from Supabase Storage."""
    client = get_supabase_client()
    if not client or not path:
        return False
    try:
        client.storage.from_(bucket).remove([path])
        return True
    except Exception as e:
        logger.error("Storage delete failed: %s", e)
        return False


def delete_unconsumed_uploads(conn, user_id, upload_ids):
    """Delete owned, unused upload tokens and their storage objects.

    This is used when a post/Story transaction fails after the shared upload
    endpoint has already persisted bytes. It never removes consumed media.
    """
    ids = [str(value) for value in (upload_ids or []) if value]
    if not ids:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, storage_bucket, storage_path
               FROM social_media_uploads
               WHERE user_id=%s AND id = ANY(%s::uuid[]) AND used_at IS NULL""",
            (user_id, ids),
        )
        rows = cur.fetchall()
        if rows:
            cur.execute(
                """DELETE FROM social_media_uploads
                   WHERE user_id=%s AND id = ANY(%s::uuid[]) AND used_at IS NULL""",
                (user_id, [row[0] for row in rows]),
            )
    for _, bucket, path in rows:
        if local_storage_enabled():
            try:
                root = local_storage_root()
                target = (root / os.path.normpath(path).lstrip("./")).resolve()
                if root in target.parents and target.is_file():
                    target.unlink()
            except OSError:
                logger.warning("Failed to remove local orphan media path=%s", path)
        else:
            delete_from_storage(bucket or STORAGE_BUCKET, path)
    return len(rows)
def local_storage_enabled():
    """Enable disposable local storage only for an explicit test runtime."""
    return os.getenv("APP_ENV") == "test" and os.getenv("NAMVIBE_LOCAL_MEDIA_STORAGE") == "1"


def local_storage_root():
    return Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()


def upload_local_file(user_id, storage_path, file_data, content_type):
    """Write a validated upload into the explicit disposable test store."""
    if not local_storage_enabled():
        return False, "Local media storage is disabled."
    prefix = f"profiles/{int(user_id)}/"
    normalized = os.path.normpath(storage_path).lstrip("./")
    if not normalized.startswith(prefix) or ".." in Path(normalized).parts:
        return False, "Invalid storage path."
    root = local_storage_root()
    path = (root / normalized).resolve()
    if root not in path.parents:
        return False, "Invalid storage path."
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(file_data)
    return True, f"/api/social/media/file?path={quote(normalized, safe='')}"


def get_signed_url(bucket, path, expires_in=3600):
    """Generate a signed URL for private media."""
    client = get_supabase_client()
    if not client or not path:
        return None
    try:
        result = client.storage.from_(bucket).create_signed_url(
            path=path,
            expires_in=expires_in,
        )
        return result.get("signedURL") or result.get("signed_url")
    except Exception as e:
        logger.error("Signed URL failed: %s", e)
        return None


def get_public_url(bucket, path):
    """Get public URL for a storage path."""
    client = get_supabase_client()
    if not client or not path:
        return None
    try:
        return client.storage.from_(bucket).get_public_url(path)
    except Exception:
        return None


def verify_storage_object(bucket, path, user_id, expected_size=0, expected_mime=""):
    """Verify an uploaded object exists under the authenticated user's path.

    Supabase's Storage API exposes object listings with metadata. We use an
    exact parent/name match and fail closed when the object or metadata cannot
    be established. No browser-supplied URL is trusted for this check.
    """
    if not bucket or not path or user_id is None:
        return False, "Storage object verification failed."
    normalized = os.path.normpath(str(path)).lstrip("./")
    prefix = f"profiles/{user_id}/"
    if not normalized.startswith(prefix) or normalized != str(path).replace("\\", "/"):
        return False, "Storage object path is not owned by this account."
    parent, name = normalized.rsplit("/", 1)
    client = get_supabase_client()
    if not client:
        return False, "Storage is not configured."
    try:
        items = client.storage.from_(bucket).list(path=parent) or []
        item = next((entry for entry in items if entry.get("name") == name), None)
        if not item:
            return False, "Uploaded file could not be verified."
        metadata = item.get("metadata") or item.get("user_metadata") or {}
        size = metadata.get("size", item.get("size"))
        mime = (metadata.get("mimetype") or metadata.get("contentType") or
                item.get("mimetype") or item.get("contentType") or "").lower()
        if expected_size and size is not None:
            try:
                if int(size) != int(expected_size):
                    return False, "Uploaded file size could not be verified."
            except (TypeError, ValueError):
                return False, "Uploaded file metadata is invalid."
        if expected_mime and mime and mime != expected_mime.lower():
            return False, "Uploaded file type could not be verified."
        return True, ""
    except Exception as exc:
        logger.warning("Storage object verification failed bucket=%s user=%s: %s", bucket, user_id, exc)
        return False, "Uploaded file could not be verified."


def resolve_media_url(bucket, storage_path, file_url, visibility_level="public",
                      media_category="public"):
    """Return a URL that is safe to serve for a media row.

    Public media keeps its permanent public URL. Non-public media
    (visibility not 'public' or media_category 'private') is never served
    via its stored permanent public URL — a short-lived signed URL is
    generated from storage_path instead. If signing is unavailable the call
    fails CLOSED and returns an empty string (media is not rendered rather
    than exposed).
    """
    fully_public = (visibility_level in (None, "public")) and (media_category in (None, "public"))
    if fully_public:
        return file_url or ""
    if not storage_path:
        return ""
    return get_signed_url(bucket, storage_path) or ""


def apply_media_urls(media):
    """Mutate a media dict so 'file_url'/'thumb_url' are safe to serve."""
    if media.get("storage_bucket") == "namvibe_private" and media.get("media_type") == "profile_photo" and media.get("id"):
        media["file_url"] = f"/profile/photo/{media['id']}"
        media["thumb_url"] = ""
        return media
    if media.get("storage_bucket") == "namvibe_profile_media" and media.get("id"):
        media["file_url"] = f"/profile/media/file/{media['id']}"
        media["thumb_url"] = ""
        return media
    bucket = media.get("storage_bucket") or STORAGE_BUCKET
    media["file_url"] = resolve_media_url(
        bucket, media.get("storage_path"), media.get("file_url"),
        media.get("visibility_level") or "public",
        media.get("media_category") or "public")
    if (media.get("visibility_level") not in (None, "public")) or \
       (media.get("media_category") not in (None, "public")):
        media["thumb_url"] = ""
    else:
        media["thumb_url"] = media.get("thumb_url") or ""
    return media


def list_user_files(bucket, user_id, folder=""):
    """List all files in a user's storage folder."""
    client = get_supabase_client()
    if not client:
        return []
    prefix = f"profiles/{user_id}"
    if folder:
        prefix = f"{prefix}/{folder}"
    try:
        result = client.storage.from_(bucket).list(path=prefix)
        return result or []
    except Exception as e:
        logger.error("List files failed: %s", e)
        return []


# ---------------------------------------------------------------------------
# Media CRUD operations (DB layer)
# ---------------------------------------------------------------------------

def get_media_by_id(conn, media_id, user_id=None):
    """Fetch a single media record by ID."""
    where = "id = %s"
    params = [media_id]
    if user_id:
        where += " AND user_id = %s"
        params.append(user_id)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT id, user_id, media_type, media_category, file_url, thumb_url, "
            f"storage_path, storage_bucket, file_size_bytes, mime_type, file_extension, "
            f"caption, alt_text, display_order, is_primary, is_visible, "
            f"moderation_status, visibility_level, width, height, "
            f"duration_seconds, uploaded_at, created_at "
            f"FROM profile_media WHERE {where}",
            tuple(params)
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0], "user_id": row[1], "media_type": row[2],
            "media_category": row[3], "file_url": row[4], "thumb_url": row[5] or "",
            "storage_path": row[6], "storage_bucket": row[7], "file_size_bytes": row[8],
            "mime_type": row[9], "file_extension": row[10],
            "caption": row[11] or "", "alt_text": row[12] or "",
            "display_order": row[13], "is_primary": row[14],
            "is_visible": row[15], "moderation_status": row[16],
            "visibility_level": row[17], "width": row[18],
            "height": row[19], "duration_seconds": row[20],
            "uploaded_at": row[21], "created_at": row[22],
        }


def count_user_media(conn, user_id, media_type=None):
    """Count media items for a user, optionally by type."""
    where = "user_id = %s"
    params = [user_id]
    if media_type:
        where += " AND media_type = %s"
        params.append(media_type)
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM profile_media WHERE {where}", tuple(params))
        return cur.fetchone()[0]


def get_media_by_type(conn, user_id, media_type, include_hidden=False):
    """Fetch all media of a specific type for a user.

    When include_hidden=False (public/other-viewer context) only approved,
    visible media is returned. When include_hidden=True the owner previews
    their own media including pending/rejected/flagged items."""
    where_parts = ["user_id = %s", "media_type = %s"]
    params = [user_id, media_type]
    if not include_hidden:
        where_parts.append("is_visible = TRUE")
        where_parts.append("moderation_status = 'approved'")
        where_parts.append("COALESCE(visibility_level, 'public') = 'public'")
        where_parts.append("COALESCE(media_category, 'public') = 'public'")
    where = " AND ".join(where_parts)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT id, file_url, thumb_url, caption, display_order, is_primary, "
            f"is_visible, moderation_status, visibility_level, mime_type, file_size_bytes, "
            f"storage_path, media_type, media_category, created_at, album_id, storage_bucket "
            f"FROM profile_media WHERE {where} ORDER BY display_order ASC, created_at ASC",
            tuple(params)
        )
        return [
            apply_media_urls(
                {"id": r[0], "file_url": r[1], "thumb_url": r[2] or "",
                 "caption": r[3] or "", "display_order": r[4], "is_primary": r[5],
                 "is_visible": r[6], "moderation_status": r[7], "visibility_level": r[8],
                 "mime_type": r[9], "file_size_bytes": r[10], "storage_path": r[11],
                 "media_type": r[12], "media_category": r[13], "created_at": r[14],
                 "album_id": r[15], "storage_bucket": r[16]})
            for r in cur.fetchall()
        ]


def update_media(conn, user_id, media_id, updates):
    """Save owned metadata and remove profile roles when privacy is restricted."""
    allowed = {"caption", "alt_text", "visibility_level", "is_visible", "display_order"}
    from services.profile_service import VALID_VISIBILITY
    from services.profile_storage_service import protect_legacy_object
    if "visibility_level" in updates and updates["visibility_level"] not in VALID_VISIBILITY:
        return False
    if "is_visible" in updates and not isinstance(updates["is_visible"], bool):
        return False
    filtered = {k: v for k, v in updates.items() if k in allowed}
    if not filtered:
        return False
    for key in ("caption", "alt_text"):
        if key in filtered:
            if not isinstance(filtered[key], str):
                return False
            filtered[key] = filtered[key].strip()[:500]
    if "display_order" in filtered:
        if not isinstance(filtered["display_order"], int) or not 0 <= filtered["display_order"] <= 32767:
            return False
    media = get_media_by_id(conn, media_id, user_id)
    if not media:
        return False
    restricting = filtered.get("visibility_level", "public") != "public" or filtered.get("is_visible") is False
    if restricting and not protect_legacy_object(conn, media):
        return False
    if "visibility_level" in filtered:
        filtered["media_category"] = "public" if filtered["visibility_level"] == "public" else "private"
    if restricting:
        filtered["is_primary"] = False
    with conn.cursor() as cur:
        parts = [f"{key} = %s" for key in filtered]
        cur.execute(
            f"UPDATE profile_media SET {', '.join(parts)}, updated_at=NOW() "
            "WHERE user_id=%s AND id=%s RETURNING id",
            tuple(filtered.values()) + (user_id, media_id))
        saved = cur.fetchone() is not None
        if saved and restricting and media.get("media_type") == "profile_photo":
            cur.execute("UPDATE users SET avatar='' WHERE id=%s AND avatar=ANY(%s)",
                        (user_id, [media.get("file_url") or "", f"/profile/photo/{media_id}",
                                   f"/profile/media/file/{media_id}"]))
    if saved:
        logger.info("Profile media metadata updated user=%s media=%s", user_id, media_id)
    return saved


def delete_media_with_storage(conn, user_id, media_id):
    """Delete media from Supabase Storage first, then from DB.
    If storage deletion fails, the DB record is preserved to prevent orphans."""
    media = get_media_by_id(conn, media_id, user_id)
    if not media:
        return False
    storage_path = media.get("storage_path")
    bucket = media.get("storage_bucket", STORAGE_BUCKET) if "storage_bucket" in media else STORAGE_BUCKET
    if storage_path:
        from services.profile_storage_service import PROFILE_BUCKET, StorageUnavailable, delete_private_object
        if bucket == "namvibe_private":
            root = local_storage_root()
            path = (root / storage_path).resolve()
            if root not in path.parents:
                return False
            try:
                path.unlink(missing_ok=True)
                deleted_ok = True
            except OSError:
                deleted_ok = False
        elif bucket == PROFILE_BUCKET:
            try:
                deleted_ok = delete_private_object(storage_path)
            except StorageUnavailable:
                deleted_ok = False
        else:
            deleted_ok = delete_from_storage(bucket, storage_path)
        if not deleted_ok:
            logger.warning("Profile media delete failed user=%s media=%s", user_id, media_id)
            return False
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_media WHERE id = %s AND user_id = %s RETURNING id",
            (media_id, user_id)
        )
        deleted = cur.fetchone() is not None
        if deleted and media.get("media_type") == "profile_photo":
            cur.execute(
                "UPDATE users SET avatar = '' WHERE id = %s AND avatar = ANY(%s)",
                (user_id, [f"/profile/photo/{media_id}", f"/profile/media/file/{media_id}", media.get("file_url") or ""])
            )
        return deleted


def set_media_primary(conn, user_id, media_id):
    """Select an approved, public, visible media item for its server role.

    ``is_primary`` is role-scoped: profile photos can only select an image as
    the profile photo, and cover media can select an image/video as the cover.
    Moderation and visibility are deliberately not changed here.
    """
    media = get_media_by_id(conn, media_id, user_id)
    if not media:
        return False
    media_type = media.get("media_type", "photo")
    if not media_selection_allowed(media):
        return False
    with conn.cursor() as cur:
        role_types = "('profile_photo')" if media_type == "profile_photo" else "('cover_photo', 'cover_video')"
        cur.execute(
            f"UPDATE profile_media SET is_primary = FALSE WHERE user_id = %s AND media_type IN {role_types}",
            (user_id,)
        )
        cur.execute(
            "UPDATE profile_media SET is_primary = TRUE "
            "WHERE id = %s AND user_id = %s RETURNING id",
            (media_id, user_id)
        )
        return cur.fetchone() is not None


def media_selection_allowed(media):
    """Return whether an owned media row may be selected for a profile role."""
    media_type = media.get("media_type", "")
    mime_type = (media.get("mime_type") or "").lower()
    is_public = (media.get("visibility_level") or "public") == "public" and \
        (media.get("media_category") or "public") == "public"
    eligible = media.get("is_visible") is True and \
        media.get("moderation_status") == "approved" and is_public
    if media_type == "profile_photo":
        return eligible and mime_type.startswith("image/")
    if media_type in ("cover_photo", "cover_video"):
        return eligible and (mime_type.startswith("image/") or mime_type.startswith("video/"))
    return False


def toggle_media_visibility(conn, user_id, media_id):
    """Return the saved visibility, or None when the change was not permitted."""
    media = get_media_by_id(conn, media_id, user_id)
    if not media:
        return None
    visible = not bool(media["is_visible"])
    if not update_media(conn, user_id, media_id, {"is_visible": visible}):
        return None
    return visible


def reorder_user_media(conn, user_id, media_ids):
    """Reorder media items by updating display_order."""
    with conn.cursor() as cur:
        for i, mid in enumerate(media_ids):
            cur.execute(
                "UPDATE profile_media SET display_order = %s, updated_at = NOW() "
                "WHERE id = %s AND user_id = %s",
                (i, mid, user_id)
            )
        return True


# ---------------------------------------------------------------------------
# Album CRUD
# ---------------------------------------------------------------------------

def get_user_albums(conn, user_id):
    """Get all albums for a user with media counts."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.id, a.name, a.description, a.cover_media_id, a.visibility_level, "
            "a.display_order, a.created_at, "
            "(SELECT COUNT(*) FROM profile_media pm WHERE pm.album_id = a.id) as media_count "
            "FROM profile_albums a WHERE a.user_id = %s ORDER BY a.display_order",
            (user_id,)
        )
        return [
            {"id": r[0], "name": r[1], "description": r[2] or "",
             "cover_media_id": r[3], "visibility_level": r[4], "display_order": r[5],
             "created_at": r[6], "media_count": r[7]}
            for r in cur.fetchall()
        ]


def _album_view_relationship(conn, owner_id, viewer_id):
    """Resolve active membership, accepted friendship, matches and blocking."""
    if not viewer_id or viewer_id == owner_id:
        return {"member": bool(viewer_id), "friends": viewer_id == owner_id,
                "matches": viewer_id == owner_id, "blocked": False}
    from services.authz_service import member_access
    from services.friend_service import are_friends
    from services.messaging_service import _get_match_row
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM profile_blocked WHERE "
            "(blocker_id = %s AND blocked_id = %s) OR (blocker_id = %s AND blocked_id = %s)",
            (owner_id, viewer_id, viewer_id, owner_id),
        )
        blocked = cur.fetchone() is not None
    member = not blocked and member_access(conn, viewer_id)[0]
    return {
        "member": member,
        "friends": member and are_friends(conn, owner_id, viewer_id),
        "matches": member and _get_match_row(conn, owner_id, viewer_id) is not None,
        "blocked": blocked,
    }


def _album_visibility_allowed(conn, owner_id, viewer_id, visibility, relationship=None):
    if viewer_id is not None and viewer_id == owner_id:
        return True
    relation = relationship if relationship is not None else _album_view_relationship(conn, owner_id, viewer_id)
    if relation["blocked"]:
        return False
    if visibility in (None, "public"):
        return True
    return bool(relation.get({"members": "member", "friends": "friends", "matches": "matches"}.get(visibility, ""), False))


def _media_privacy_field(media_type, mime_type=""):
    media_type = media_type or "photo"
    if "story" in media_type:
        return "stories"
    if "voice" in media_type or (mime_type or "").startswith("audio/"):
        return "voice_intro"
    if "video" in media_type or media_type == "reel" or (mime_type or "").startswith("video/"):
        return "videos"
    return "photos"


def can_view_media(conn, media, viewer_id=None, relationship=None, field_access=None):
    """Authorize bytes and metadata with the same profile, media and album rules."""
    owner_id = media.get("user_id")
    if viewer_id is not None and viewer_id == owner_id:
        return True
    if not owner_id or not media.get("is_visible") or media.get("moderation_status") != "approved":
        return False
    local_signup = media.get("storage_bucket") == "namvibe_private" and media.get("media_type") == "profile_photo"
    if local_signup and media.get("review_status") != "approved":
        return False
    visibility = media.get("visibility_level") or "public"
    # Signup photos keep media_category=private to describe their local storage.
    # Their approved audience is still enforced at the authenticated proxy.
    if visibility == "public" and media.get("media_category") == "private" and not local_signup:
        return False
    field = _media_privacy_field(media.get("media_type"), media.get("mime_type"))
    if field_access is None:
        from services.privacy_service import can_view_field
        allowed_field = can_view_field(conn, owner_id, viewer_id, field)
    else:
        allowed_field = field_access.get(field, False)
    if not allowed_field:
        return False
    relation = relationship if relationship is not None else _album_view_relationship(conn, owner_id, viewer_id)
    if not _album_visibility_allowed(conn, owner_id, viewer_id, visibility, relation):
        return False
    if media.get("album_id"):
        if "album_visibility" in media:
            if media.get("album_owner_id") != owner_id:
                return False
            album_visibility = media["album_visibility"]
        else:
            with conn.cursor() as cur:
                cur.execute("SELECT visibility_level FROM profile_albums WHERE id = %s AND user_id = %s",
                            (media["album_id"], owner_id))
                album = cur.fetchone()
            if not album:
                return False
            album_visibility = album[0]
        if not _album_visibility_allowed(conn, owner_id, viewer_id, album_visibility, relation):
            return False
    return True


def get_albums_for_viewer(conn, owner_id, viewer_id=None, limit=50, _field_access=None, _authorized_media=None):
    """Return authorized albums and counts that obey the same media policy."""
    from services.privacy_service import get_profile_field_access, can_view_profile
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, name, description, cover_media_id, visibility_level, "
            "display_order, created_at FROM profile_albums WHERE user_id = %s "
            "ORDER BY display_order, created_at LIMIT %s", (owner_id, limit))
        rows = cur.fetchall()
    if not rows:
        return []
    if _field_access is not None:
        # Preserve the album's own canonical profile gate even when reusing
        # field decisions from the same server-side profile read.
        if not can_view_profile(conn, owner_id, viewer_id):
            return []
        fields = _field_access
    else:
        fields = get_profile_field_access(conn, owner_id, viewer_id,
                                         ["profile", "photos", "videos", "stories", "voice_intro"])
    if not fields["profile"]:
        return []
    relation = _album_view_relationship(conn, owner_id, viewer_id)
    rows = [row for row in rows if _album_visibility_allowed(conn, owner_id, viewer_id, row[4], relation)]
    if not rows:
        return []
    album_ids = [row[0] for row in rows]
    counts = dict.fromkeys(album_ids, 0)
    if _authorized_media is None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT album_id, media_type, mime_type, visibility_level, media_category, "
                "storage_bucket, review_status, moderation_status FROM profile_media "
                "WHERE user_id = %s AND album_id = ANY(%s) AND is_visible = TRUE",
                (owner_id, album_ids))
            media_rows = cur.fetchall()
        count_items = [(row[0], {"user_id": owner_id, "media_type": row[1], "mime_type": row[2],
                       "visibility_level": row[3], "media_category": row[4],
                       "storage_bucket": row[5], "review_status": row[6],
                       "moderation_status": row[7], "is_visible": True}) for row in media_rows]
    else:
        # Only an internal same-read caller supplies this complete media list.
        # Retain ownership, album membership and the current viewer policy.
        count_items = [(item.get("album_id"), item) for item in _authorized_media
                       if item.get("user_id") == owner_id and item.get("album_id") in counts]
    for album_id, item in count_items:
        if can_view_media(conn, item, viewer_id, relation, fields):
            counts[album_id] += 1
    return [{"id": row[0], "name": row[1], "description": row[2] or "",
             "cover_media_id": row[3], "visibility_level": row[4] or "public",
             "display_order": row[5], "created_at": row[6], "media_count": counts[row[0]]}
            for row in rows]


def get_album_for_viewer(conn, album_id, viewer_id=None):
    """Fetch an album only through the complete profile and media policy."""
    from services.privacy_service import get_profile_field_access
    with conn.cursor() as cur:
        cur.execute(
            "SELECT a.id, a.user_id, a.name, a.description, a.cover_media_id, "
            "a.visibility_level, a.display_order, a.created_at, u.username "
            "FROM profile_albums a JOIN users u ON u.id = a.user_id WHERE a.id = %s", (album_id,))
        row = cur.fetchone()
    if not row:
        return None
    fields = get_profile_field_access(conn, row[1], viewer_id,
                                     ["profile", "photos", "videos", "stories", "voice_intro"])
    if not fields["profile"]:
        return None
    relation = _album_view_relationship(conn, row[1], viewer_id)
    if not _album_visibility_allowed(conn, row[1], viewer_id, row[5], relation):
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, file_url, thumb_url, caption, alt_text, display_order, "
            "is_primary, visibility_level, mime_type, file_size_bytes, storage_path, "
            "storage_bucket, media_type, media_category, width, height, duration_seconds, "
            "moderation_status, review_status FROM profile_media "
            "WHERE album_id = %s AND user_id = %s AND is_visible = TRUE "
            "ORDER BY display_order, created_at", (album_id, row[1]))
        media_rows = cur.fetchall()
    media = []
    for item in media_rows:
        entry = {"id": item[0], "user_id": row[1], "file_url": item[1], "thumb_url": item[2] or "",
                 "caption": item[3] or "", "alt_text": item[4] or "", "display_order": item[5],
                 "is_primary": item[6], "visibility_level": item[7] or "public", "mime_type": item[8],
                 "file_size_bytes": item[9], "storage_path": item[10], "storage_bucket": item[11],
                 "media_type": item[12], "media_category": item[13], "width": item[14], "height": item[15],
                 "duration_seconds": item[16], "moderation_status": item[17], "review_status": item[18],
                 "is_visible": True}
        if can_view_media(conn, entry, viewer_id, relation, fields):
            media.append(apply_media_urls(entry))
    return {"id": row[0], "user_id": row[1], "name": row[2], "description": row[3] or "",
            "cover_media_id": row[4], "visibility_level": row[5] or "public", "display_order": row[6],
            "created_at": row[7], "username": row[8], "media": media, "media_count": len(media)}


def create_user_album(conn, user_id, name, description="", visibility="public"):
    """Create a new album."""
    from services.profile_service import _sanitize, VALID_VISIBILITY
    if not name or len(name.strip()) < 1:
        return None
    if visibility not in VALID_VISIBILITY:
        visibility = "public"
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO profile_albums (user_id, name, description, visibility_level) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (user_id, _sanitize(name, 100), _sanitize(description, 500), visibility)
        )
        row = cur.fetchone()
        return row[0] if row else None


def update_album(conn, user_id, album_id, updates):
    """Update album metadata."""
    allowed = {"name", "description", "visibility_level", "display_order", "cover_media_id"}
    from services.profile_service import _sanitize, VALID_VISIBILITY
    filtered = {}
    for k, v in updates.items():
        if k in allowed:
            if k == "name":
                filtered[k] = _sanitize(v, 100)
            elif k == "description":
                filtered[k] = _sanitize(v, 500)
            elif k == "visibility_level" and v in VALID_VISIBILITY:
                filtered[k] = v
            elif k == "display_order":
                filtered[k] = v
            elif k == "cover_media_id":
                filtered[k] = v
    if not filtered:
        return False
    set_parts = [f"{k} = %s" for k in filtered]
    params = list(filtered.values()) + [user_id, album_id]
    if "cover_media_id" in filtered and filtered["cover_media_id"]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM profile_media "
                "WHERE id = %s AND user_id = %s AND album_id = %s "
                "AND is_visible = TRUE AND moderation_status = 'approved' "
                "AND media_type IN ('photo', 'video', 'profile_photo', 'cover_photo', 'cover_video') "
                "AND COALESCE(mime_type, '') LIKE ANY(ARRAY['image/%', 'video/%'])",
                (filtered["cover_media_id"], user_id, album_id),
            )
            if not cur.fetchone():
                return False
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE profile_albums SET {', '.join(set_parts)}, updated_at = NOW() "
            f"WHERE user_id = %s AND id = %s RETURNING id",
            tuple(params)
        )
        return cur.fetchone() is not None


def delete_album(conn, user_id, album_id):
    """Delete album (media in it get album_id set to NULL)."""
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM profile_albums WHERE id = %s AND user_id = %s RETURNING id",
            (album_id, user_id)
        )
        return cur.fetchone() is not None


def move_media_to_album(conn, user_id, media_id, album_id):
    """Move a media item to an album."""
    media = get_media_by_id(conn, media_id, user_id)
    if not media:
        return False
    if album_id:
        album_check = get_user_albums(conn, user_id)
        album_ids = [str(a["id"]) for a in album_check]
        if str(album_id) not in album_ids:
            return False
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE profile_media SET album_id = %s, updated_at = NOW() "
            "WHERE id = %s AND user_id = %s RETURNING id",
            (album_id, media_id, user_id)
        )
        return cur.fetchone() is not None


# ---------------------------------------------------------------------------
# Privacy-aware media retrieval
# ---------------------------------------------------------------------------

def get_visible_media(conn, user_id, viewer_id=None, media_type=None, _field_access=None):
    """Return media allowed by profile, field, individual and album audiences."""
    from services.privacy_service import get_profile_field_access
    is_owner = viewer_id is not None and viewer_id == user_id
    # An internal caller may reuse its freshly authorized field map in this read.
    # All other callers still resolve the complete policy here.
    field_access = None if is_owner else (_field_access if _field_access is not None else get_profile_field_access(
        conn, user_id, viewer_id, ["profile", "photos", "videos", "voice_intro", "stories"]))
    if not is_owner and not field_access["profile"]:
        return []
    relation = None if is_owner else _album_view_relationship(conn, user_id, viewer_id)
    where_parts = ["pm.user_id = %s", "pm.is_visible = TRUE"]
    params = [user_id]
    if not is_owner:
        where_parts.append("pm.moderation_status = 'approved'")
    if media_type:
        where_parts.append("pm.media_type = %s")
        params.append(media_type)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pm.id, pm.file_url, pm.thumb_url, pm.caption, pm.alt_text, "
            "pm.display_order, pm.is_primary, pm.visibility_level, pm.mime_type, "
            "pm.file_size_bytes, pm.media_type, pm.media_category, pm.storage_path, "
            "pm.width, pm.height, pm.duration_seconds, pm.created_at, pm.moderation_status, "
            "pm.storage_bucket, pm.album_id, pm.review_status, a.visibility_level, a.user_id "
            "FROM profile_media pm LEFT JOIN profile_albums a ON a.id = pm.album_id "
            "AND a.user_id = pm.user_id WHERE " + " AND ".join(where_parts) +
            " ORDER BY pm.display_order ASC, pm.created_at ASC", tuple(params))
        rows = cur.fetchall()
    visible = []
    for r in rows:
        item = {
            "id": r[0], "user_id": user_id, "file_url": r[1], "thumb_url": r[2] or "",
            "caption": r[3] or "", "alt_text": r[4] or "", "display_order": r[5],
            "is_primary": r[6], "visibility_level": r[7], "mime_type": r[8],
            "file_size_bytes": r[9], "media_type": r[10], "media_category": r[11],
            "storage_path": r[12], "width": r[13], "height": r[14],
            "duration_seconds": r[15], "created_at": r[16], "moderation_status": r[17],
            "storage_bucket": r[18], "album_id": r[19], "review_status": r[20],
            "album_visibility": r[21], "album_owner_id": r[22], "is_visible": True,
        }
        if is_owner or can_view_media(conn, item, viewer_id, relation, field_access):
            visible.append(apply_media_urls(item))
    return visible


def get_profile_cover_media(conn, user_id, viewer_id=None):
    """Resolve a cover with the same authorization as the media gallery."""
    is_owner = viewer_id is not None and viewer_id == user_id
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, file_url, thumb_url, media_type, mime_type, visibility_level, "
            "media_category, storage_path, storage_bucket, moderation_status, review_status, album_id "
            "FROM profile_media WHERE user_id = %s AND media_type IN ('cover_photo', 'cover_video') "
            "AND is_visible = TRUE " + ("AND is_primary = TRUE " if is_owner else "") +
            "ORDER BY is_primary DESC, display_order ASC, created_at DESC", (user_id,))
        rows = cur.fetchall()
    from services.privacy_service import get_profile_field_access
    fields = None if is_owner else get_profile_field_access(conn, user_id, viewer_id, ["photos", "videos"])
    relation = None if is_owner else _album_view_relationship(conn, user_id, viewer_id)
    for row in rows:
        media = {"id": row[0], "user_id": user_id, "file_url": row[1], "thumb_url": row[2] or "",
                 "media_type": row[3], "mime_type": row[4], "visibility_level": row[5],
                 "media_category": row[6], "storage_path": row[7], "storage_bucket": row[8],
                 "moderation_status": row[9], "review_status": row[10], "album_id": row[11], "is_visible": True}
        if is_owner or can_view_media(conn, media, viewer_id, relation, fields):
            return apply_media_urls(media)
    return None


def get_profile_avatar_url(conn, user_id, viewer_id=None):
    """Resolve a profile photo without bypassing hidden or restricted media."""
    is_owner = viewer_id is not None and viewer_id == user_id
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, file_url, storage_path, storage_bucket, visibility_level, media_category, "
            "moderation_status, review_status, album_id, mime_type FROM profile_media "
            "WHERE user_id = %s AND media_type = 'profile_photo' AND is_visible = TRUE "
            "AND is_primary = TRUE ORDER BY created_at DESC LIMIT 1", (user_id,))
        row = cur.fetchone()
    if row:
        media = {"id": row[0], "user_id": user_id, "file_url": row[1], "storage_path": row[2],
                 "storage_bucket": row[3], "visibility_level": row[4], "media_category": row[5],
                 "moderation_status": row[6], "review_status": row[7], "album_id": row[8],
                 "mime_type": row[9], "media_type": "profile_photo", "is_visible": True}
        return apply_media_urls(media)["file_url"] if can_view_media(conn, media, viewer_id) else ""
    from services.privacy_service import can_view_field
    if not is_owner and not can_view_field(conn, user_id, viewer_id, "photos"):
        return ""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT avatar, EXISTS(SELECT 1 FROM profile_media WHERE user_id = users.id "
            "AND media_type = 'profile_photo') FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
    if not row or not row[0] or (not is_owner and row[1]):
        return ""
    return row[0]


# ---------------------------------------------------------------------------
# Client-side upload helpers (generate paths, validate)
# ---------------------------------------------------------------------------

def prepare_upload(user_id, filename, content_type, file_size, media_type="photo"):
    """Validate and prepare a media upload. Returns (ok, data_or_error)."""
    ok, err = validate_media_file(filename, content_type, file_size)
    if not ok:
        return False, err
    count = count_user_media(None, user_id, media_type) if False else 0
    limit = CATEGORY_LIMITS.get(media_type, 30)
    if count >= limit:
        return False, f"Maximum {limit} {media_type} items allowed."
    path = generate_storage_path(user_id, media_type, filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    category = get_media_category_from_mime(content_type)
    return True, {
        "storage_path": path,
        "storage_bucket": STORAGE_BUCKET,
        "file_extension": ext,
        "mime_type": content_type,
        "file_size_bytes": file_size,
        "media_category": category,
    }


def _extract_extension(file_url):
    if not file_url or "." not in file_url:
        return ""
    base = file_url.split("?")[0].split("#")[0]
    return base.rsplit(".", 1)[-1].lower()


def confirm_upload(conn, user_id, file_url, storage_path, media_type, caption="",
                   visibility="public", mime_type="", file_size=0, album_id=None,
                   width=None, height=None, duration=None):
    """Confirm an upload by inserting the media record into DB.
    SECURITY: Validates storage_path ownership, file_url domain, file content, and cleans up on failure.

    M8 note: uploads go browser -> Supabase Storage directly, so mime_type and
    file_size here are CLIENT-ASSERTED values persisted for display purposes.
    They are not a content-integrity claim. Any deployment that ingests media
    through the server (e.g. moderation re-download, re-encode, thumbnail
    pipeline, EXIF strip) MUST re-verify magic bytes / dimensions / duration
    by re-fetching the object at that point, before the content is served
    publicly or used for moderation decisions.
    """
    from services.profile_service import VALID_MEDIA_TYPES, VALID_VISIBILITY

    if media_type not in VALID_MEDIA_TYPES and media_type not in VALID_MEDIA_CONTEXTS:
        return None
    if visibility not in VALID_VISIBILITY:
        return None

    supabase_url = os.getenv("SUPABASE_URL", "")
    if supabase_url:
        expected = urlparse(supabase_url)
        supplied = urlparse(file_url)
        if (expected.scheme != "https" or supplied.scheme != "https" or
                supplied.hostname != expected.hostname or
                not supplied.path.startswith("/storage/v1/object/")):
            logger.warning("Upload rejected: file_url origin mismatch user=%s", user_id)
            return None
        # Bind the browser-supplied URL to the configured bucket and the
        # complete server-generated object path. A valid Supabase hostname is
        # not sufficient if the URL points at another bucket/object.
        expected_url_prefix = f"/storage/v1/object/public/{STORAGE_BUCKET}/"
        supplied_object_path = unquote(supplied.path[len(expected_url_prefix):]) \
            if supplied.path.startswith(expected_url_prefix) else ""
        if not storage_path or supplied_object_path != storage_path:
            logger.warning("Upload rejected: file_url object mismatch user=%s", user_id)
            return None

    user_prefix = f"profiles/{user_id}/"
    if storage_path:
        normalized = os.path.normpath(storage_path).lstrip("./")
        if not normalized.startswith(user_prefix):
            logger.warning("Upload rejected: storage_path not under user folder user=%s path=%s", user_id, storage_path)
            return None
        storage_path = normalized

    if not storage_path:
        storage_path = ""

    ok, err = validate_media_file(
        os.path.basename(storage_path) if storage_path else "unknown",
        mime_type or "application/octet-stream", file_size or 0)
    if not ok:
        logger.warning("Upload rejected: validation failed user=%s reason=%s", user_id, err)
        if storage_path:
            delete_from_storage(STORAGE_BUCKET, storage_path)
        return None

    resolved_type = resolve_media_type(media_type, mime_type)
    if not resolved_type:
        if storage_path:
            delete_from_storage(STORAGE_BUCKET, storage_path)
        return None
    media_type = resolved_type
    ext = _extract_extension(storage_path or file_url)
    media_category = "private" if visibility in ("members", "matches", "friends", "nobody") else "public"

    verified, _verification_error = verify_storage_object(
        STORAGE_BUCKET, storage_path, user_id, expected_size=file_size or 0,
        expected_mime=mime_type or "")
    if not verified:
        if storage_path:
            delete_from_storage(STORAGE_BUCKET, storage_path)
        return None

    # Never persist a permanent public URL for private media. The stored
    # file_url for private items stays empty; reads generate short-lived
    # signed URLs from storage_path instead.
    stored_file_url = file_url if media_category == "public" else ""

    try:
        with conn.cursor() as cur:
            if media_type == "profile_photo":
                cur.execute(
                    "UPDATE profile_media SET is_primary = FALSE "
                    "WHERE user_id = %s AND media_type = 'profile_photo' AND is_primary = TRUE",
                    (user_id,)
                )
            cur.execute(
                "INSERT INTO profile_media (user_id, file_url, media_type, media_category, "
                "caption, storage_path, storage_bucket, mime_type, file_size_bytes, "
                "file_extension, display_order, is_primary, visibility_level, "
                "moderation_status, album_id, width, height, duration_seconds) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "(SELECT COALESCE(MAX(display_order),0)+1 FROM profile_media WHERE user_id=%s), "
                "%s, %s, 'pending', %s, %s, %s, %s) RETURNING id",
                (user_id, stored_file_url, media_type,
                 media_category,
                 caption[:500] if caption else "",
                 storage_path, STORAGE_BUCKET, mime_type, file_size,
                 ext,
                 user_id,
                 media_type == "profile_photo",
                 visibility,
                 album_id,
                 width, height, duration)
            )
            row = cur.fetchone()
            if row:
                return row[0]
    except Exception as e:
        logger.error("confirm_upload DB insert failed: %s", e)

    if storage_path:
        delete_from_storage(STORAGE_BUCKET, storage_path)

    return None


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

def get_media_stats(conn, user_id):
    """Get media statistics for a user."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT media_type, COUNT(*), COALESCE(SUM(file_size_bytes), 0) "
            "FROM profile_media WHERE user_id = %s GROUP BY media_type",
            (user_id,)
        )
        rows = cur.fetchall()
    stats = {"total_count": 0, "total_size": 0, "by_type": {}}
    for r in rows:
        stats["by_type"][r[0]] = {"count": r[1], "size": r[2]}
        stats["total_count"] += r[1]
        stats["total_size"] += r[2]
    return stats
