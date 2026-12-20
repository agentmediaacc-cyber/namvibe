"""Account presentation is independent of staff privileges and ID checks."""
from io import BytesIO
from pathlib import Path
import os
import secrets

from PIL import Image, ImageOps


def validate_type(form):
    kind = form.get("account_type", "personal")
    if kind not in ("personal", "business"):
        raise ValueError("Choose Personal or Business.")
    name = (form.get("business_name") or "").strip() if kind == "business" else None
    if kind == "business" and (not 2 <= len(name) <= 80 or not name.isprintable()):
        raise ValueError("Enter a business name with 2 to 80 characters.")
    return kind, name


def set_type(conn, uid, kind, name):
    old = conn.execute("SELECT account_type,business_name FROM users WHERE id=%s FOR UPDATE", (uid,)).fetchone()
    if old == (kind, name):
        return
    if old[0] == "business":
        from services.business_orders import identity_changed
        identity_changed(conn,uid)
        conn.execute("UPDATE business_customer_requests SET owner_visible=false,state=CASE WHEN state IN ('pending','accepted') THEN 'cancelled' ELSE state END,updated_at=NOW() WHERE business_id IN (SELECT id FROM business_directory WHERE user_id=%s)",(uid,))
        conn.execute("DELETE FROM business_saved_items WHERE item_id IN (SELECT c.id FROM business_catalog c JOIN business_directory d ON d.id=c.business_id WHERE d.user_id=%s)",(uid,))
        conn.execute("DELETE FROM business_cart_items WHERE item_id IN (SELECT c.id FROM business_catalog c JOIN business_directory d ON d.id=c.business_id WHERE d.user_id=%s)",(uid,))
        conn.execute("UPDATE business_directory SET accept_requests=false WHERE user_id=%s",(uid,))
        conn.execute("UPDATE business_catalog_photos SET state='withdrawn',image_bytes=NULL,updated_at=NOW() WHERE item_id IN (SELECT c.id FROM business_catalog c JOIN business_directory d ON d.id=c.business_id WHERE d.user_id=%s) AND state IN ('pending','published')",(uid,))
        conn.execute("UPDATE business_customer_reviews SET state='withdrawn',updated_at=NOW() WHERE business_id IN (SELECT id FROM business_directory WHERE user_id=%s)",(uid,))
        conn.execute("UPDATE business_promotions SET state='withdrawn',updated_at=NOW() WHERE business_id IN (SELECT id FROM business_directory WHERE user_id=%s) AND state IN ('pending','published')",(uid,))
        conn.execute("DELETE FROM business_daily_engagement WHERE business_id IN (SELECT id FROM business_directory WHERE user_id=%s)",(uid,))
        conn.execute("UPDATE business_catalog SET state='withdrawn',updated_at=NOW() WHERE business_id IN (SELECT id FROM business_directory WHERE user_id=%s) AND state IN ('pending','published')",(uid,))
        conn.execute("UPDATE business_directory SET state='withdrawn',updated_at=NOW() WHERE user_id=%s AND state IN ('pending','published')",(uid,))
        # A reviewed logo belongs to the name it was submitted under.
        conn.execute("""UPDATE users SET avatar=NULL WHERE id=%s AND avatar IN (
            SELECT '/profile/photo/' || id::text FROM profile_media WHERE user_id=%s AND business_logo)""",(uid,uid))
        conn.execute("""UPDATE profile_media SET is_primary=false,is_visible=false,
            review_status='rejected',moderation_status='rejected',updated_at=now(),
            review_reason='Withdrawn after business profile change'
            WHERE user_id=%s AND business_logo AND review_status IN ('pending','approved','flagged')""",(uid,))
    conn.execute("UPDATE users SET account_type=%s,business_name=%s WHERE id=%s", (kind,name,uid))


def logo_bytes(upload):
    if not upload or not upload.filename:
        raise ValueError("Choose a logo to upload.")
    raw = upload.stream.read(10*1024*1024+1)
    if len(raw)>10*1024*1024:
        raise ValueError("Choose an image under 10 MB.")
    try:
        with Image.open(BytesIO(raw)) as image:
            if (image.format not in ('PNG','WEBP','JPEG') or min(image.size)<64
                    or max(image.size)>5000 or getattr(image,'is_animated',False)):
                raise ValueError
            logo = ImageOps.exif_transpose(image).convert("RGBA")
            logo.thumbnail((960,960),Image.Resampling.LANCZOS)
            if not logo.getbbox():
                raise ValueError
            tile = Image.new('RGB',(1024,1024),'white')
            tile.paste(logo,((1024-logo.width)//2,(1024-logo.height)//2),logo)
            output = BytesIO()
            tile.save(output,'JPEG',quality=92,optimize=True)
            return output.getvalue()
    except (OSError,ValueError,Image.DecompressionBombError,SyntaxError):
        raise ValueError("Choose a still PNG, WebP or JPEG between 64 and 5000 pixels per side.") from None


def submit_logo(conn,uid,data,audience):
    if audience not in ('public','members'):
        raise ValueError("Choose who can see the logo.")
    kind = conn.execute("SELECT account_type FROM users WHERE id=%s FOR UPDATE",(uid,)).fetchone()
    if not kind or kind[0]!='business':
        raise ValueError("Save a Business account before uploading a logo.")
    if conn.execute("""SELECT 1 FROM profile_media WHERE user_id=%s AND business_logo
                       AND review_status IN ('pending','flagged')""",(uid,)).fetchone():
        raise ValueError("Your logo is already under review.")
    if conn.execute("SELECT count(*) FROM profile_media WHERE user_id=%s AND media_type='profile_photo'",(uid,)).fetchone()[0]>=15:
        raise ValueError("Remove an old profile photo before adding another.")
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT","instance/private")).resolve()
    relative = f"profile_photos/{uid}/{secrets.token_urlsafe(20)}.jpg"
    path = (root / relative).resolve()
    if root not in path.parents:
        raise ValueError("Logo storage is unavailable.")
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    try:
        with path.open("xb") as f:
            f.write(data)
        conn.execute("""INSERT INTO profile_media
          (user_id,file_url,media_type,media_category,storage_provider,storage_bucket,storage_path,
           mime_type,file_size_bytes,file_extension,is_primary,is_visible,moderation_status,
           visibility_level,verification_status,review_status,width,height,business_logo)
          VALUES (%s,'','profile_photo','private','local','namvibe_private',%s,
                  'image/jpeg',%s,'jpg',false,true,'pending',%s,'unverified','pending',1024,1024,true)""",
          (uid,relative,len(data),audience))
    except Exception:
        path.unlink(missing_ok=True)
        raise


def activate_logo(conn,uid,media_id):
    current = conn.execute("SELECT account_type FROM users WHERE id=%s FOR UPDATE",(uid,)).fetchone()
    logo = conn.execute("""SELECT business_logo,review_status,is_visible FROM profile_media
                           WHERE id=%s AND user_id=%s FOR UPDATE""",(media_id,uid)).fetchone()
    if not logo:
        return False
    if not logo[0]:
        return True
    if current[0]!='business' or logo[1] not in ('pending','flagged') or not logo[2]:
        return False
    conn.execute("UPDATE profile_media SET is_primary=false WHERE user_id=%s AND media_type='profile_photo' AND is_primary",(uid,))
    conn.execute("UPDATE profile_media SET is_primary=true WHERE id=%s",(media_id,))
    conn.execute("UPDATE users SET avatar=%s WHERE id=%s",(f"/profile/photo/{media_id}",uid))
    return True
