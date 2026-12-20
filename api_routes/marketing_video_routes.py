"""First-party, public official campaign assets. Never serve arbitrary paths."""
from pathlib import Path
import os
from flask import Blueprint, abort, current_app, render_template, send_file

bp = Blueprint("marketing_video_bp", __name__, url_prefix="/campaign/one-namibia")
CANONICAL_URL = "https://www.namvibe.com/campaign/one-namibia"
DOWNLOAD_NAME = "NamVibe_One_Namibia_Official_Music_Video.mp4"

def _directory(slug="one-namibia"):
    configured = current_app.config.get("NAMVIBE_MARKETING_MEDIA_DIR") or os.getenv("NAMVIBE_MARKETING_MEDIA_DIR")
    directory = Path(configured) if configured else Path(current_app.instance_path) / "private" / "marketing"
    return directory / slug

def _asset(name, slug="one-namibia"):
    path = _directory(slug) / name
    if not path.is_file():
        abort(503, description="Official campaign media is temporarily unavailable.")
    return path

def _serve(name, mimetype, attachment=False, download_name=None, max_age=3600, slug="one-namibia"):
    response = send_file(_asset(name, slug), mimetype=mimetype, as_attachment=attachment,
                         download_name=download_name, conditional=True, max_age=max_age)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = f"public, max-age={max_age}"
    return response

@bp.get("")
def page():
    full = _asset("full-hd.mp4")
    _asset("cover.jpg")
    credit_text = _asset("credits.txt").read_text(encoding="utf-8")
    return render_template("ads/official_music_video.html",
                           canonical_url=CANONICAL_URL,
                           size_mb=round(full.stat().st_size / (1024 * 1024)),
                           credit_text=credit_text), 200, {"Cache-Control": "no-cache, must-revalidate"}

@bp.get("/watch.mp4")
def watch():
    # A lightweight 720p version by default; retain the full-quality original for downloads.
    name = "mobile.mp4" if (_directory() / "mobile.mp4").is_file() else "full-hd.mp4"
    return _serve(name, "video/mp4", max_age=86400)

@bp.get("/download.mp4")
def download():
    return _serve("full-hd.mp4", "video/mp4", True, DOWNLOAD_NAME, max_age=86400)

@bp.get("/download-mobile.mp4")
def download_mobile():
    name = "mobile.mp4" if (_directory() / "mobile.mp4").is_file() else "full-hd.mp4"
    filename = "NamVibe_One_Namibia_Mobile.mp4" if name == "mobile.mp4" else DOWNLOAD_NAME
    return _serve(name, "video/mp4", True, filename, max_age=86400)

@bp.get("/cover.jpg")
def cover():
    return _serve("cover.jpg", "image/jpeg", max_age=86400)

@bp.get("/credits.txt")
def credits():
    return _serve("credits.txt", "text/plain", True,
                  "NamVibe_Music_Video_Photo_Credits.txt")

# The Pink Friday release is separate from the original anthem, with fixed asset paths.
pink_video_bp = Blueprint("pink_friday_video_bp", __name__, url_prefix="/campaign/pink-friday")
PINK_SLUG = "pink-friday"
PINK_CANONICAL = "https://www.namvibe.com/campaign/pink-friday"

@pink_video_bp.get("")
def pink_page():
    full = _directory(PINK_SLUG) / "full-hd.mp4"
    mobile = _asset("mobile.mp4", PINK_SLUG)
    _asset("cover.jpg", PINK_SLUG)
    credits = _asset("credits.txt", PINK_SLUG).read_text(encoding="utf-8")
    return render_template("ads/pink_friday_music_video.html",
                           canonical_url=PINK_CANONICAL,
                           full_mb=round(full.stat().st_size/1024/1024) if full.is_file() else None,
                           mobile_mb=round(mobile.stat().st_size/1024/1024),
                           credit_text=credits), 200, {"Cache-Control": "no-cache, must-revalidate"}

@pink_video_bp.get("/watch.mp4")
def pink_watch():
    return _serve("mobile.mp4", "video/mp4", max_age=86400, slug=PINK_SLUG)

@pink_video_bp.get("/download.mp4")
def pink_download():
    return _serve("full-hd.mp4", "video/mp4", True,
                  "NamVibe_Pink_Friday_Official_Lyric_Video.mp4", 86400, PINK_SLUG)

@pink_video_bp.get("/download-mobile.mp4")
def pink_download_mobile():
    return _serve("mobile.mp4", "video/mp4", True,
                  "NamVibe_Pink_Friday_Mobile.mp4", 86400, PINK_SLUG)

@pink_video_bp.get("/cover.jpg")
def pink_cover():
    return _serve("cover.jpg", "image/jpeg", max_age=86400, slug=PINK_SLUG)

@pink_video_bp.get("/thumbnail.jpg")
def pink_thumbnail():
    return _serve("thumbnail.jpg", "image/jpeg", max_age=86400, slug=PINK_SLUG)

@pink_video_bp.get("/lyrics.srt")
def pink_lyrics():
    return _serve("lyrics.srt", "text/plain", True, "Pink_Friday_Lyrics.srt", slug=PINK_SLUG)

@pink_video_bp.get("/credits.txt")
def pink_credits():
    return _serve("credits.txt", "text/plain", True, "Pink_Friday_Media_Credits.txt", slug=PINK_SLUG)
