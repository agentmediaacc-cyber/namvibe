"""Private object storage for profile media.

Browser requests never select a bucket or object path. Objects stay in a private
bucket even when their profile audience is public; delivery is authorized by the
application before issuing a short-lived download capability.
"""
from collections import OrderedDict
from threading import Lock
import json
import logging
import os
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

logger = logging.getLogger("namvibe.profile_storage")
PROFILE_BUCKET = os.getenv("SUPABASE_PROFILE_MEDIA_BUCKET", "namvibe_profile_media")
SIGNED_URL_SECONDS = 300
_checked_private = {}


class StorageUnavailable(RuntimeError):
    """A safe message; never include request URLs, tokens or response bodies."""


def _request(method, endpoint, *, data=None, content_type="application/json", limit=1048576, timeout=45):
    origin = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    parsed = urlparse(origin)
    if parsed.scheme != "https" or not parsed.netloc or not key:
        raise StorageUnavailable("Media storage is not configured.")
    headers = {"Authorization": "Bearer " + key, "apikey": key,
               "Content-Type": content_type, "x-upsert": "false"}
    body = json.dumps(data).encode() if isinstance(data, (dict, list)) else data
    req = Request(origin + "/storage/v1/" + endpoint.lstrip("/"),
                  data=body, headers=headers, method=method)
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
        with urlopen(req, timeout=timeout, context=context) as response:
            payload = response.read(limit + 1)
            if len(payload) > limit:
                raise StorageUnavailable("Media response exceeded the allowed size.")
            return payload
    except HTTPError as exc:
        # A provider response may contain paths or tokens; only log its code.
        logger.warning("Profile storage request failed status=%s", exc.code)
        raise StorageUnavailable("Media storage is temporarily unavailable.") from None
    except (URLError, TimeoutError, OSError, ValueError):
        logger.warning("Profile storage request failed")
        raise StorageUnavailable("Media storage is temporarily unavailable.") from None


def ensure_private_bucket():
    """Fail closed if the dedicated bucket is missing or publicly readable."""
    key = (os.getenv("SUPABASE_URL", ""), PROFILE_BUCKET)
    if _checked_private.get(key, 0) > time.monotonic():
        return
    try:
        metadata = json.loads(_request("GET", "bucket/" + quote(PROFILE_BUCKET, safe="")))
    except (ValueError, TypeError):
        raise StorageUnavailable("Media storage could not be verified.") from None
    if not isinstance(metadata, dict) or metadata.get("public") is not False:
        raise StorageUnavailable("Media storage privacy could not be verified.")
    _checked_private[key] = time.monotonic() + 60


def owned_path(user_id, path):
    value = str(path or "")
    try:
        owner = int(user_id)
    except (TypeError, ValueError, OverflowError):
        return False
    return (owner > 0 and value.startswith(f"profiles/{owner}/") and
            "\\" not in value and not any(part in ("", ".", "..") for part in value.split("/")) and
            not any(ord(char) < 32 or ord(char) == 127 for char in value) and
            len(value) <= 1024)


def upload_private_object(user_id, path, data, mime_type):
    if not owned_path(user_id, path):
        raise StorageUnavailable("Invalid media path.")
    ensure_private_bucket()
    _request("POST", "object/" + quote(PROFILE_BUCKET, safe="") + "/" + quote(path, safe="/"),
             data=data, content_type=mime_type)
    logger.info("Profile media stored user=%s", user_id)


def delete_private_object(path):
    ensure_private_bucket()
    _request("DELETE", "object/" + quote(PROFILE_BUCKET, safe=""),
             data={"prefixes": [path]})
    return True


_recent_signatures = OrderedDict()
_signature_lock = Lock()


def sign_playback_object(path):
    """Reuse signing work only after the route rechecks access on every request."""
    ensure_private_bucket()
    key = (os.getenv("SUPABASE_URL", ""), PROFILE_BUCKET, path)
    now = time.monotonic()
    with _signature_lock:
        entry = _recent_signatures.get(key)
        if entry and entry[0] > now:
            _recent_signatures.move_to_end(key)
            return entry[1]
    value = sign_private_object(path)
    with _signature_lock:
        _recent_signatures[key] = (now + min(90, SIGNED_URL_SECONDS / 2), value)
        while len(_recent_signatures) > 256:
            _recent_signatures.popitem(last=False)
    return value


def sign_private_object(path):
    ensure_private_bucket()
    try:
        payload = json.loads(_request(
            "POST", "object/sign/" + quote(PROFILE_BUCKET, safe="") + "/" + quote(path, safe="/"),
            data={"expiresIn": SIGNED_URL_SECONDS}))
    except (ValueError, TypeError):
        raise StorageUnavailable("Media download could not be verified.") from None
    if not isinstance(payload, dict):
        raise StorageUnavailable("Media download could not be verified.")
    value = payload.get("signedURL") or payload.get("signedUrl")
    if not isinstance(value, str) or not value:
        raise StorageUnavailable("Media is temporarily unavailable.")
    origin = os.getenv("SUPABASE_URL", "").rstrip("/")
    if value.startswith("/object/"):
        value = origin + "/storage/v1" + value
    elif value.startswith("/storage/v1/"):
        value = origin + value
    try:
        parsed = urlparse(value)
        expected_path = "/storage/v1/object/sign/" + quote(PROFILE_BUCKET, safe="") + "/" + quote(path, safe="/")
        valid = (parsed.scheme == "https" and parsed.netloc == urlparse(origin).netloc and
                 parsed.path == expected_path and not parsed.fragment and
                 bool(parse_qs(parsed.query).get("token", [""])[0]))
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise StorageUnavailable("Media download could not be verified.")
    return value


def protect_legacy_object(conn, media):
    """Allow privacy changes only when bytes already have protected storage.

    Legacy public-bucket objects require a separate verified migration before
    offering privacy changes. Never delete a public object inside a database
    transaction: a failed commit would leave its record pointing at lost data.
    New uploads always use PROFILE_BUCKET; signup photos use the local private
    store. Production was audited before release and has no legacy cloud rows.
    """
    return media.get("storage_bucket") in ("namvibe_private", PROFILE_BUCKET)
