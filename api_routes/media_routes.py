"""
NamVibe Media Routes — API endpoints for media upload, management, and albums.
Uses Supabase Storage for file storage with server-side metadata management.
"""
import logging
from flask import (
    Blueprint, render_template, request, redirect, url_for,
    session, jsonify, abort, flash, make_response
)
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

logger = logging.getLogger("namvibe.media")

media_bp = Blueprint("media_bp", __name__, url_prefix="/profile/media")

_app = None


def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app


def _db():
    return _get_app()._db()


def _uid():
    return session.get("user_id")


def _require_auth():
    mod = _get_app()
    auth_redirect = mod.require_auth()
    if auth_redirect:
        return None, auth_redirect
    return _uid(), None


def _rate_check(key, limit=30, window=60):
    uid = _uid()
    if uid:
        key = f"media:{key}:{uid}"
    from services.rate_limit_service import rate_check
    return rate_check(key, limit, window)


def _valid_uuid(value):
    from uuid import UUID
    if isinstance(value, UUID):
        return True
    if not isinstance(value, str) or len(value) > 36:
        return False
    try:
        UUID(value)
        return True
    except (ValueError, AttributeError):
        return False


@media_bp.before_request
def validate_media_api_arguments():
    """Reject malformed JSON and identifiers before invoking database helpers."""
    if not request.path.startswith("/profile/media/api/"):
        return None
    for name in ("media_id", "album_id"):
        value = (request.view_args or {}).get(name)
        if value is not None and not _valid_uuid(value):
            return jsonify({"error": "Invalid media or album ID."}), 400
    json_endpoints = {
        "media_bp.api_upload_confirm", "media_bp.api_upload_config",
        "media_bp.api_update_media", "media_bp.api_reorder_media",
        "media_bp.api_create_album", "media_bp.api_update_album",
        "media_bp.api_move_to_album", "media_bp.api_set_media_album",
    }
    if request.endpoint not in json_endpoints:
        return None
    request.max_content_length = 64 * 1024
    if request.content_length and request.content_length > request.max_content_length:
        return jsonify({"error": "This request is too large."}), 413
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict):
        return jsonify({"error": "Send a JSON object."}), 400
    for field in ("media_id", "album_id", "cover_media_id"):
        if field in data and data[field] not in (None, "") and not _valid_uuid(data[field]):
            return jsonify({"error": "Invalid media or album ID."}), 400
    if "cover_media_id" in data and data["cover_media_id"] == "":
        data["cover_media_id"] = None
    for field, maximum in (("name",100), ("description",500), ("caption",500), ("alt_text",500)):
        if field in data and (not isinstance(data[field], str) or len(data[field]) > maximum):
            return jsonify({"error": "Invalid text field."}), 400
    if "display_order" in data and (type(data["display_order"]) is not int or not 0 <= data["display_order"] <= 32767):
        return jsonify({"error": "Invalid media order."}), 400
    if "is_visible" in data and not isinstance(data["is_visible"], bool):
        return jsonify({"error": "Choose a valid visibility setting."}), 400
    if "visibility_level" in data and not isinstance(data["visibility_level"], str):
        return jsonify({"error": "Choose a valid audience."}), 400
    if request.endpoint in ("media_bp.api_create_album", "media_bp.api_update_album"):
        from services.profile_service import VALID_VISIBILITY
        for field in ("visibility", "visibility_level"):
            if field in data and (not isinstance(data[field], str) or data[field] not in VALID_VISIBILITY):
                return jsonify({"error": "Choose who can see this album."}), 400
        if "name" in data and not data["name"].strip():
            return jsonify({"error": "Album name is required."}), 400
    return None


def _json_or_redirect(data=None, error=None, status=200, redirect_url=None):
    if request.headers.get("Accept") == "application/json" or request.path.startswith("/api/"):
        if error:
            return jsonify({"error": error}), status
        return jsonify(data or {}), status
    if error:
        flash(error, "error")
    elif data:
        flash(data.get("message", "Success"), "success")
    return redirect(redirect_url or url_for("profile_bp.profile_view"))


# ---------------------------------------------------------------------------
# Page route
# ---------------------------------------------------------------------------

@media_bp.route("")
def media_manager():
    uid, err = _require_auth()
    if err:
        return err
    from services.media_service import (
        get_media_by_type, get_user_albums, get_media_stats,
        get_profile_cover_media, get_profile_avatar_url
    )
    from services.profile_service import get_full_profile
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        photos = get_media_by_type(conn, uid, "profile_photo", include_hidden=True)
        cover_photos = get_media_by_type(conn, uid, "cover_photo", include_hidden=True)
        cover_videos = get_media_by_type(conn, uid, "cover_video", include_hidden=True)
        voice_intros = get_media_by_type(conn, uid, "voice_intro", include_hidden=True)
        video_intros = get_media_by_type(conn, uid, "video_intro", include_hidden=True)
        gallery_photos = get_media_by_type(conn, uid, "photo", include_hidden=True)
        gallery_videos = get_media_by_type(conn, uid, "video", include_hidden=True)
        gallery_voice = get_media_by_type(conn, uid, "voice", include_hidden=True)
        albums = get_user_albums(conn, uid)
        stats = get_media_stats(conn, uid)
    return render_template("profile/media_manager.html",
        profile=profile, user=profile,
        photos=photos, cover_photos=cover_photos, cover_videos=cover_videos,
        voice_intros=voice_intros, video_intros=video_intros,
        gallery_photos=gallery_photos, gallery_videos=gallery_videos,
        gallery_voice=gallery_voice, albums=albums, stats=stats)


# ---------------------------------------------------------------------------
# API: Upload confirmation
# ---------------------------------------------------------------------------

@media_bp.route("/api/upload-confirm", methods=["POST"])
def api_upload_confirm():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _rate_check("upload_confirm", 20, 60):
        return jsonify({"error": "Rate limit reached."}), 429
    data = request.get_json() if request.is_json else None
    if not data:
        return jsonify({"error": "Invalid request body."}), 400
    # Profile uploads are validated server-side and stored in a private bucket.
    # Retire the old client confirmation flow; it trusted a client-owned path.
    return jsonify({"error": "Upload the file using Your media.", "upload_url":
                    url_for("media_bp.upload_media_multipart")}), 410


# ---------------------------------------------------------------------------
# API: Get upload config (storage path, validation)
# ---------------------------------------------------------------------------

@media_bp.route("/api/upload-config", methods=["POST"])
def api_upload_config():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    if not data:
        return jsonify({"error": "Invalid request."}), 400
    return jsonify({"ok": True, "upload_url": url_for("media_bp.upload_media_multipart"),
                    "method": "POST", "field": "media_file"})


@media_bp.route("/upload", methods=["POST"])
def upload_media_multipart():
    """Authenticated non-JavaScript profile-media upload fallback."""
    uid, err = _require_auth()
    if err:
        return err

    from services.media_service import (
        CATEGORY_LIMITS, MAX_FILE_SIZES, generate_storage_path, resolve_media_type,
        validate_media_bytes, validate_media_file, count_user_media, image_dimensions,
    )
    from services.profile_storage_service import (
        PROFILE_BUCKET, StorageUnavailable, upload_private_object, delete_private_object,
    )
    from services.profile_service import VALID_VISIBILITY
    from uuid import uuid4

    request.max_content_length = MAX_FILE_SIZES["video"] + 1024 * 1024
    return_to_setup = request.form.get("next") == "/profile/onboarding"
    destination = url_for("media_bp.media_manager", next="/profile/onboarding") if return_to_setup else url_for("media_bp.media_manager")
    panel = {"profile_photo": "profile", "cover": "cover", "cover_photo": "cover", "cover_video": "cover", "voice_intro": "intro", "video_intro": "intro"}.get(request.form.get("media_type"), "gallery")
    destination += "#" + panel
    def failure(message, status=400):
        return _json_or_redirect(error=message, status=status, redirect_url=destination)

    if not _rate_check("upload", 20, 60):
        return failure("Too many uploads. Please wait a moment.", 429)
    request.max_content_length = MAX_FILE_SIZES["video"] + 1024 * 1024
    upload = request.files.get("media_file")
    requested_type = (request.form.get("media_type") or "photo").strip().lower()
    visibility = (request.form.get("visibility") or "public").strip().lower()
    if visibility not in VALID_VISIBILITY:
        return failure("Choose who can see this media.")
    if not upload or not upload.filename:
        return failure("Choose a file before uploading.")
    content_type = (upload.mimetype or "").lower()
    file_data = upload.stream.read(MAX_FILE_SIZES["video"] + 1)
    file_size = len(file_data)
    ok, validation_error = validate_media_file(upload.filename, content_type, file_size)
    resolved_type = resolve_media_type(requested_type, content_type)
    if not ok or not resolved_type:
        return failure(validation_error or "This file type is not supported for this upload.")
    valid, validation_error = validate_media_bytes(file_data, content_type)
    if not valid:
        return failure(validation_error)

    media_id = uuid4()
    storage_path = generate_storage_path(uid, resolved_type, upload.filename)
    stored = False
    width, height = image_dimensions(file_data, content_type)
    try:
        with _db() as conn:
            # A per-owner lock prevents concurrent requests from exceeding limits.
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (78231, int(uid)))
            if count_user_media(conn, uid, resolved_type) >= CATEGORY_LIMITS.get(resolved_type, 30):
                return failure("You have reached the upload limit for this media type.")
            stored = True  # A lost response may still have stored the fresh object.
            upload_private_object(uid, storage_path, file_data, content_type)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO profile_media (id,user_id,file_url,media_type,media_category,"
                    "storage_provider,storage_bucket,storage_path,mime_type,file_size_bytes,"
                    "file_extension,visibility_level,moderation_status,is_primary,is_visible,width,height) "
                    "VALUES (%s,%s,%s,%s,%s,'supabase',%s,%s,%s,%s,%s,%s,'pending',FALSE,TRUE,%s,%s)",
                    (media_id, uid, f"/profile/media/file/{media_id}", resolved_type,
                     "public" if visibility == "public" else "private", PROFILE_BUCKET,
                     storage_path, content_type, file_size, storage_path.rsplit(".", 1)[-1],
                     visibility, width, height))
        logger.info("Profile media upload confirmed user=%s media=%s", uid, media_id)
    except Exception as exc:
        if stored:
            try:
                delete_private_object(storage_path)
            except StorageUnavailable:
                logger.error("Profile upload cleanup requires retry user=%s media=%s", uid, media_id)
        logger.warning("Profile upload failed user=%s kind=%s", uid, type(exc).__name__)
        return failure("The upload could not be saved. Please try again.", 502)
    return _json_or_redirect(
        data={"ok": True, "id": str(media_id), "message": "Saved. You can preview it now; others can see it after review, according to your audience."},
        redirect_url=destination)


@media_bp.route("/file/<uuid:media_id>")
def protected_media_file(media_id):
    """Authorize every visit to a stable profile-media URL before signing."""
    from services.media_service import can_view_media
    from services.profile_storage_service import PROFILE_BUCKET, StorageUnavailable, sign_private_object, owned_path
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM profile_media WHERE id=%s", (media_id,))
            row = cur.fetchone()
            media = dict(zip([d[0] for d in cur.description], row)) if row else None
        if not media or media.get("storage_bucket") != PROFILE_BUCKET:
            abort(404)
        if not owned_path(media["user_id"], media.get("storage_path")) or not can_view_media(conn, media, _uid()):
            abort(404)
    try:
        response = redirect(sign_private_object(media["storage_path"]), code=302)
    except StorageUnavailable:
        return jsonify({"error": "Media is temporarily unavailable."}), 503
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


# ---------------------------------------------------------------------------
# API: Delete media
# ---------------------------------------------------------------------------

@media_bp.route("/api/<media_id>/delete", methods=["DELETE"])
def api_delete_media(media_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _rate_check("delete", 30, 60):
        return jsonify({"error": "Rate limit reached."}), 429
    from services.media_service import delete_media_with_storage
    with _db() as conn:
        ok = delete_media_with_storage(conn, uid, media_id)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found or not authorized."}), 404


# ---------------------------------------------------------------------------
# API: Set primary
# ---------------------------------------------------------------------------

@media_bp.route("/api/<media_id>/primary", methods=["POST"])
def api_set_primary(media_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import set_media_primary
    with _db() as conn:
        ok = set_media_primary(conn, uid, media_id)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found."}), 404


# ---------------------------------------------------------------------------
# API: Toggle visibility
# ---------------------------------------------------------------------------

@media_bp.route("/api/<media_id>/toggle-visibility", methods=["POST"])
def api_toggle_visibility(media_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import toggle_media_visibility
    with _db() as conn:
        result = toggle_media_visibility(conn, uid, media_id)
    if result is not None:
        return jsonify({"ok": True, "visible": result})
    return jsonify({"error": "Not found."}), 404


# ---------------------------------------------------------------------------
# API: Update caption/visibility
# ---------------------------------------------------------------------------

@media_bp.route("/api/<media_id>/update", methods=["POST"])
def api_update_media(media_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    if not data:
        return jsonify({"error": "Invalid request."}), 400
    from services.media_service import update_media
    with _db() as conn:
        ok = update_media(conn, uid, media_id, data)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found or invalid data."}), 404


# ---------------------------------------------------------------------------
# API: Reorder
# ---------------------------------------------------------------------------

@media_bp.route("/api/reorder", methods=["POST"])
def api_reorder_media():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    media_ids = data.get("media_ids", []) if data else []
    from services.media_service import CATEGORY_LIMITS, reorder_user_media
    if (not isinstance(media_ids, list) or not 1 <= len(media_ids) <= sum(CATEGORY_LIMITS.values())
            or any(not _valid_uuid(value) for value in media_ids)):
        return jsonify({"error": "Provide a bounded list of valid media IDs."}), 400
    from uuid import UUID
    media_ids = [UUID(value) for value in media_ids]
    if len(set(media_ids)) != len(media_ids):
        return jsonify({"error": "Each media item can appear only once."}), 400
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM profile_media WHERE user_id=%s AND id=ANY(%s)", (uid, media_ids))
            if cur.fetchone()[0] != len(media_ids):
                return jsonify({"error": "Media not found."}), 404
        reorder_user_media(conn, uid, media_ids)
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# API: Album CRUD
# ---------------------------------------------------------------------------

@media_bp.route("/api/albums", methods=["GET"])
def api_list_albums():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import get_user_albums
    with _db() as conn:
        albums = get_user_albums(conn, uid)
    return jsonify({"ok": True, "albums": albums})


@media_bp.route("/api/albums", methods=["POST"])
def api_create_album():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    if not data:
        return jsonify({"error": "Invalid request."}), 400
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"error": "Album name is required."}), 400
    description = data.get("description", "").strip()
    visibility = data.get("visibility", "public").strip()
    from services.media_service import create_user_album
    with _db() as conn:
        album_id = create_user_album(conn, uid, name, description, visibility)
    if album_id:
        return jsonify({"ok": True, "id": str(album_id)})
    return jsonify({"error": "Failed to create album."}), 500


@media_bp.route("/api/albums/<album_id>", methods=["PUT"])
def api_update_album(album_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    if not data:
        return jsonify({"error": "Invalid request."}), 400
    from services.media_service import update_album
    with _db() as conn:
        ok = update_album(conn, uid, album_id, data)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found."}), 404


@media_bp.route("/api/albums/<album_id>", methods=["DELETE"])
def api_delete_album(album_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import delete_album
    with _db() as conn:
        ok = delete_album(conn, uid, album_id)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found."}), 404


@media_bp.route("/api/albums/<album_id>/move", methods=["POST"])
def api_move_to_album(album_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json() if request.is_json else None
    media_id = data.get("media_id") if data else None
    if not media_id:
        return jsonify({"error": "media_id is required."}), 400
    from services.media_service import move_media_to_album
    with _db() as conn:
        ok = move_media_to_album(conn, uid, media_id, album_id)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Not found."}), 404


@media_bp.route("/api/media/<media_id>/album", methods=["POST"])
def api_set_media_album(media_id):
    """Owner-only album assignment/removal using the existing media row."""
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    data = request.get_json(silent=True) or {}
    if "album_id" not in data:
        return jsonify({"error": "Choose an album or send null to remove it."}), 400
    album_id = data.get("album_id") or None
    from services.media_service import move_media_to_album
    with _db() as conn:
        ok = move_media_to_album(conn, uid, media_id, album_id)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"error": "Media or album not found."}), 404


# ---------------------------------------------------------------------------
# API: Media stats
# ---------------------------------------------------------------------------

@media_bp.route("/api/stats", methods=["GET"])
def api_media_stats():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    from services.media_service import get_media_stats
    with _db() as conn:
        stats = get_media_stats(conn, uid)
    return jsonify({"ok": True, "stats": stats})
