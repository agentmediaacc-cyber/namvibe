import io
import subprocess
import tempfile
from pathlib import Path
from PIL import Image, ImageOps

def prepare(upload):
    raw = upload.stream.read(20*1024*1024+1)
    if not raw or len(raw)>20*1024*1024:
        raise ValueError("Choose a file under 20 MB")
    if upload.mimetype in ('image/jpeg','image/png','image/webp'):
        try:
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ('JPEG','PNG','WEBP') or im.width*im.height>24000000:
                    raise ValueError("Unsupported image")
                im=ImageOps.exif_transpose(im).convert('RGB')
                im.thumbnail((1600,1600))
                out=io.BytesIO();im.save(out,'JPEG',quality=85)
                return 'image/jpeg',out.getvalue()
        except Exception as exc:
            raise ValueError("Invalid photo") from exc
    if upload.mimetype in ('video/mp4','video/quicktime','video/webm'):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'input';dst=Path(d)/'output.mp4';src.write_bytes(raw)
            try:
                subprocess.run(['/usr/local/bin/ffmpeg','-nostdin','-v','error','-i',str(src),'-t','30','-map','0:v:0','-map','0:a?','-vf','scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2','-c:v','libx264','-threads','2','-preset','veryfast','-c:a','aac','-map_metadata','-1','-movflags','+faststart','-fs','20000000',str(dst)],check=True,timeout=45,capture_output=True)
                result=dst.read_bytes()
                if not result or len(result)>20*1024*1024:raise ValueError()
                return 'video/mp4',result
            except Exception as exc:
                raise ValueError("Could not process video") from exc
    raise ValueError("Choose a JPEG, PNG, WebP or video")
