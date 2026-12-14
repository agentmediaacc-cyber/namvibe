"""Small JPEG covers for editorial photos and videos."""
from io import BytesIO
import shutil
import subprocess
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps, UnidentifiedImageError


def make_thumbnail(data, mime):
    if mime == "video/mp4":
        ffmpeg = shutil.which("ffmpeg") or "/usr/local/bin/ffmpeg"
        try:
            with NamedTemporaryFile(suffix=".mp4") as source:
                source.write(data)
                source.flush()
                result = subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                     "-f", "mov", "-threads", "1", "-i", source.name, "-an", "-frames:v", "1",
                     "-vf", "scale=420:420:force_original_aspect_ratio=decrease",
                     "-q:v", "5", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                    capture_output=True, timeout=12, check=True,
                )
                return result.stdout or None
        except (OSError, subprocess.SubprocessError):
            return None
    try:
        with Image.open(BytesIO(data)) as image:
            if image.width * image.height > 40_000_000:
                return None
            image.draft("RGB", (420, 420))
            image.thumbnail((420, 420))
            out = BytesIO()
            ImageOps.exif_transpose(image).convert("RGB").save(out, "JPEG", quality=72, optimize=True)
            return out.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError):
        return None
