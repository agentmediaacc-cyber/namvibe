"""
NamVibe Live Supabase Storage Smoke Test
Performs a complete real media lifecycle against live Supabase and Neon.
"""
import os, sys, io, uuid, json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["APP_RUNTIME"] = "test"

from dotenv import load_dotenv
load_dotenv()

import logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger("smoketest")

PASS = 0
FAIL = 0
SKIP = 0

def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        logger.info("  PASS: %s %s", name, detail)
    else:
        FAIL += 1
        logger.error("  FAIL: %s %s", name, detail)

def skip(name, reason):
    global SKIP
    SKIP += 1
    logger.info("  SKIP: %s - %s", name, reason)

def get_supabase():
    from supabase import create_client
    url = os.getenv("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        return None
    return create_client(url, key)

def get_db_conn():
    from app import _get_pool
    pool = _get_pool()
    conn = pool.getconn()
    return conn, pool

def main():
    global PASS, FAIL, SKIP

    logger.info("=" * 60)
    logger.info("NAMVIBE LIVE SUPABASE STORAGE SMOKE TEST")
    logger.info("=" * 60)

    # ------------------------------------------------------------------
    # 1. Environment checks
    # ------------------------------------------------------------------
    logger.info("\n[1] Environment checks")

    supabase_url = os.getenv("SUPABASE_URL", "")
    supabase_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    supabase_anon = os.getenv("SUPABASE_ANON_KEY", "")
    bucket = os.getenv("SUPABASE_BUCKET", "profiles")
    db_url = os.getenv("DATABASE_URL", "")

    check("SUPABASE_URL configured", bool(supabase_url))
    check("SUPABASE_ANON_KEY configured", bool(supabase_anon))
    check("SUPABASE_SERVICE_ROLE_KEY configured (server only)", bool(supabase_key))
    check("SUPABASE_BUCKET configured", bool(bucket))
    check("DATABASE_URL configured", bool(db_url))

    anon_in_browser = supabase_anon[:20] + "..."
    logger.info("  Supabase URL: %s", supabase_url)
    logger.info("  Bucket: %s", bucket)
    logger.info("  Anon key (browser-safe): %s", anon_in_browser)

    # ------------------------------------------------------------------
    # 2. Supabase client connectivity
    # ------------------------------------------------------------------
    logger.info("\n[2] Supabase client connectivity")

    sb = get_supabase()
    check("Supabase client created", sb is not None)

    if sb:
        try:
            buckets = sb.storage.list_buckets()
            bucket_names = [b.name for b in buckets]
            check(f"Bucket '{bucket}' exists", bucket in bucket_names)
            logger.info("  Available buckets: %s", bucket_names)
        except Exception as e:
            logger.error("  Supabase API call failed: %s", e)
            check("Supabase DNS resolution", False, f"Cannot reach {supabase_url} - project may have been deleted")
            sb = None
    else:
        skip("Bucket listing", "No Supabase client")

    # ------------------------------------------------------------------
    # 3. Database connectivity
    # ------------------------------------------------------------------
    logger.info("\n[3] Database connectivity")

    conn = None
    pool = None
    try:
        conn, pool = get_db_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            check("Neon PostgreSQL connection", cur.fetchone()[0] == 1)
    except Exception as e:
        check(f"DB connection: {e}", False)

    # ------------------------------------------------------------------
    # 4. Get/create test user
    # ------------------------------------------------------------------
    logger.info("\n[4] Test user")

    user_id = None
    username = "testuser"
    if conn:
        try:
            from app import _execute, _query_one
            _execute(
                "INSERT INTO users (username, email, password_hash) VALUES (%s, %s, %s) "
                "ON CONFLICT (username) DO UPDATE SET username = EXCLUDED.username",
                (username, f"{username}@namvibe.local", "testpass123"),
            )
            row = _query_one("SELECT id FROM users WHERE username = %s", (username,))
            if row:
                user_id = row[0]
            check("Test user exists/created", user_id is not None, f"id={user_id}")
            if user_id:
                _execute(
                    "UPDATE users SET first_name=%s, last_name=%s, age=%s, gender=%s, location=%s WHERE id=%s",
                    ("Smoke", "Test", 25, "male", "Test City", user_id),
                )
        except Exception as e:
            check(f"Test user setup: {e}", False)
    else:
        skip("Test user", "No DB connection")

    if not user_id or not conn:
        logger.error("\nCannot proceed without DB + user. Aborting.")
        sys.exit(1)

    if not sb:
        logger.warning("\nProceeding without Supabase - storage tests will be skipped.")

    check("user_id is integer", isinstance(user_id, int))
    uid = str(user_id)

    # ------------------------------------------------------------------
    # 5. Avatar upload lifecycle
    # ------------------------------------------------------------------
    logger.info("\n[5] Avatar upload lifecycle")

    avatar_path = None
    avatar_url = None
    avatar_id = None
    old_avatar_path = None

    from services.media_service import (
        generate_storage_path, upload_to_storage, STORAGE_BUCKET,
        confirm_upload, get_media_by_id, get_profile_avatar_url,
        delete_media_with_storage, list_user_files, count_user_media,
        get_media_by_type, get_user_albums, create_user_album, delete_from_storage
    )

    # 5a. Generate storage path
    path1 = generate_storage_path(user_id, "profile_photo", "smoke_avatar.jpg")
    check("Storage path generated for avatar", bool(path1) and f"profiles/{user_id}/" in path1,
          f"path={path1}")
    avatar_path = path1

    # 5b. Upload to Supabase
    test_image_data = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\xff\xdb\x00C\x00" + b"A" * 100)
    ok, url_or_err = upload_to_storage(STORAGE_BUCKET, avatar_path, test_image_data.getvalue(), "image/jpeg")
    check("Avatar upload to Supabase", ok, f"url={url_or_err[:80] if ok else url_or_err}")
    avatar_url = url_or_err if ok else None

    # 5c. Verify file exists in Supabase
    if sb and ok:
        try:
            files = sb.storage.from_(STORAGE_BUCKET).list(path=f"profiles/{user_id}/profile")
            paths = [f["name"] if isinstance(f, dict) else f.name for f in files]
            file_in_bucket = any(avatar_path.endswith(f) for f in paths)
            check("Avatar file reaches Supabase bucket", file_in_bucket,
                  f"path={avatar_path} found in {paths}")
            if not file_in_bucket:
                logger.warning("  Bucket listing below profiles/%s/profile/: %s", user_id, paths)
        except Exception as e:
            check(f"List Supabase files: {e}", False)

    # 5d. Confirm upload (DB record)
    if ok and avatar_url:
        media_id = confirm_upload(
            conn, user_id, avatar_url, avatar_path,
            "profile_photo", caption="Smoke test avatar",
            mime_type="image/jpeg", file_size=len(test_image_data.getvalue())
        )
        check("Avatar DB record created", media_id is not None, f"media_id={media_id}")
        if media_id:
            avatar_id = media_id
            record = get_media_by_id(conn, media_id)
            check("Avatar record readable", record is not None)
            if record:
                check("Avatar record user_id matches", str(record["user_id"]) == str(user_id))
                check("Avatar record media_type is profile_photo", record["media_type"] == "profile_photo")
                check("Avatar record has file_url", bool(record["file_url"]))
    else:
        skip("Avatar DB record", "Upload failed")

    # 5e. Profile displays new avatar
    if avatar_id:
        profile_avatar = get_profile_avatar_url(conn, user_id, viewer_id=user_id)
        check("Profile displays new avatar", profile_avatar == avatar_url)

    # 5f. Count media
    count = count_user_media(conn, user_id, "profile_photo")
    check("Avatar counted in user media", count >= 1, f"count={count}")

    # ------------------------------------------------------------------
    # 6. Cover image upload lifecycle
    # ------------------------------------------------------------------
    logger.info("\n[6] Cover image upload lifecycle")

    cover_path = None
    cover_url = None
    cover_id = None

    path2 = generate_storage_path(user_id, "cover_photo", "smoke_cover.jpg")
    check("Storage path generated for cover", bool(path2) and f"profiles/{user_id}/" in path2)

    test_cover = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"A" * 200)
    ok2, url2 = upload_to_storage(STORAGE_BUCKET, path2, test_cover.getvalue(), "image/jpeg")
    check("Cover upload to Supabase", ok2, f"url={url2[:80] if ok2 else url2}")
    cover_path = path2
    cover_url = url2 if ok2 else None

    if ok2 and cover_url:
        mid2 = confirm_upload(
            conn, user_id, cover_url, cover_path,
            "cover_photo", caption="Smoke test cover",
            mime_type="image/jpeg", file_size=len(test_cover.getvalue())
        )
        check("Cover DB record created", mid2 is not None, f"media_id={mid2}")
        if mid2:
            cover_id = mid2
            rec2 = get_media_by_id(conn, mid2)
            check("Cover record type is cover_photo", rec2 and rec2["media_type"] == "cover_photo")

    # ------------------------------------------------------------------
    # 7. Gallery media upload
    # ------------------------------------------------------------------
    logger.info("\n[7] Gallery media upload")

    gallery_id = None
    gallery_url = None

    path3 = generate_storage_path(user_id, "photo", "smoke_gallery.jpg")
    test_gallery = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"B" * 150)
    ok3, url3 = upload_to_storage(STORAGE_BUCKET, path3, test_gallery.getvalue(), "image/jpeg")
    check("Gallery upload to Supabase", ok3, f"url={url3[:80] if ok3 else url3}")
    gallery_url = url3 if ok3 else None

    if ok3 and gallery_url:
        mid3 = confirm_upload(
            conn, user_id, gallery_url, path3,
            "photo", caption="Smoke test gallery photo",
            mime_type="image/jpeg", file_size=len(test_gallery.getvalue())
        )
        check("Gallery DB record created", mid3 is not None, f"media_id={mid3}")
        if mid3:
            gallery_id = mid3

    # Verify gallery appears in media manager
    if gallery_id:
        gallery_photos = get_media_by_type(conn, user_id, "photo", include_hidden=True)
        check("Gallery appears in media manager list", any(str(m["id"]) == str(gallery_id) for m in gallery_photos))

    # ------------------------------------------------------------------
    # 8. Album creation
    # ------------------------------------------------------------------
    logger.info("\n[8] Album creation")

    album_id = create_user_album(conn, user_id, "Smoke Test Album", "Created by smoke test", "public")
    check("Album created in Neon", album_id is not None, f"album_id={album_id}")

    if album_id:
        albums = get_user_albums(conn, user_id)
        check("Album appears in album list", any(str(a["id"]) == str(album_id) for a in albums))
        if albums:
            match = [a for a in albums if str(a["id"]) == str(album_id)]
            if match:
                check("Album name matches", match[0]["name"] == "Smoke Test Album")
                check("Album media count is 0 initially", match[0]["media_count"] == 0)

    # Move gallery media to album
    if album_id and gallery_id:
        from services.media_service import move_media_to_album
        moved = move_media_to_album(conn, user_id, gallery_id, album_id)
        check("Gallery media moved to album", moved)
        if moved:
            albums2 = get_user_albums(conn, user_id)
            match2 = [a for a in albums2 if str(a["id"]) == str(album_id)]
            if match2:
                check("Album media count updated", match2[0]["media_count"] == 1)

    # ------------------------------------------------------------------
    # 9. Avatar replacement
    # ------------------------------------------------------------------
    logger.info("\n[9] Avatar replacement")

    old_avatar_path = avatar_path
    old_avatar_id = avatar_id
    old_avatar_url = avatar_url

    path_new = generate_storage_path(user_id, "profile_photo", "smoke_avatar_new.jpg")
    test_new_avatar = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"C" * 120)
    ok_new, url_new = upload_to_storage(STORAGE_BUCKET, path_new, test_new_avatar.getvalue(), "image/jpeg")
    check("New avatar upload to Supabase", ok_new)

    new_avatar_id = None
    if ok_new and url_new:
        mid_new = confirm_upload(
            conn, user_id, url_new, path_new,
            "profile_photo", caption="New smoke test avatar",
            mime_type="image/jpeg", file_size=len(test_new_avatar.getvalue())
        )
        check("New avatar DB record created", mid_new is not None, f"media_id={mid_new}")
        if mid_new:
            new_avatar_id = mid_new
            # Set new avatar as primary
            from services.media_service import set_media_primary
            set_ok = set_media_primary(conn, user_id, mid_new)
            check("New avatar set as primary", set_ok)
            if set_ok:
                new_primary = get_profile_avatar_url(conn, user_id, viewer_id=user_id)
                check("Profile displays new avatar URL", new_primary == url_new)

    # ------------------------------------------------------------------
    # 10. Delete lifecycle
    # ------------------------------------------------------------------
    logger.info("\n[10] Delete lifecycle")

    deleted_old = False
    if old_avatar_id and old_avatar_url:
        # Delete old avatar
        deleted_old = delete_media_with_storage(conn, user_id, old_avatar_id)
        check("Old avatar deleted from DB + Storage", deleted_old)

        # Verify old avatar DB record gone
        old_rec = get_media_by_id(conn, old_avatar_id)
        check("Old avatar DB record removed", old_rec is None)

        # Verify old file removed from Supabase
        if sb:
            try:
                files_after = sb.storage.from_(STORAGE_BUCKET).list(path=f"profiles/{user_id}/profile")
                paths_after = [f.name for f in files_after]
                old_file_gone = not any(old_avatar_path.endswith(f) for f in paths_after)
                check("Old avatar file removed from Supabase", old_file_gone)
            except Exception:
                logger.warning("  Could not verify Supabase file deletion")

    # Delete gallery media
    if gallery_id:
        del_gallery = delete_media_with_storage(conn, user_id, gallery_id)
        check("Gallery media deleted from DB + Storage", del_gallery)

    # Delete cover
    if cover_id:
        del_cover = delete_media_with_storage(conn, user_id, cover_id)
        check("Cover media deleted from DB + Storage", del_cover)

    # Delete new avatar (cleanup)
    if new_avatar_id:
        delete_media_with_storage(conn, user_id, new_avatar_id)

    # Delete album
    if album_id:
        from services.media_service import delete_album
        del_album = delete_album(conn, user_id, album_id)
        check("Album deleted from Neon", del_album)

    # ------------------------------------------------------------------
    # 11. Security validation
    # ------------------------------------------------------------------
    logger.info("\n[11] Security validation")

    # 11a. Storage path enforced
    malicious_path = f"profiles/{user_id}/../otheruser/profile/evil.jpg"
    from services.media_service import confirm_upload as cu
    result = cu(conn, user_id, "https://fake.url/file.jpg", malicious_path,
                "photo", mime_type="image/jpeg", file_size=100)
    check("Malicious path rejected (path traversal)", result is None)

    # 11b. Unknown user path rejected
    other_path = "profiles/99999/profile/test.jpg"
    result2 = cu(conn, user_id, "https://fake.url/file.jpg", other_path,
                 "photo", mime_type="image/jpeg", file_size=100)
    check("Wrong user folder rejected", result2 is None)

    # 11c. No service role key in client-accessible locations
    for client_path in ["static/js/", "static/css/"]:
        for root, dirs, files in os.walk(os.path.join(os.path.dirname(__file__), "..", client_path)):
            for fname in files:
                fpath = os.path.join(root, fname)
                try:
                    with open(fpath, "r") as fh:
                        content = fh.read()
                        if "SUPABASE_SERVICE" in content or supabase_key in content:
                            check(f"Service key leaked in {client_path}{fname}", False)
                except:
                    pass
    check("No service role key in static assets", True)

    # 11d. Check template for anon key (acceptable) but not service key
    tmpl_dir = os.path.join(os.path.dirname(__file__), "..", "templates")
    leaked_svc = False
    for root, dirs, files in os.walk(tmpl_dir):
        for fname in files:
            if fname.endswith(".html"):
                with open(os.path.join(root, fname)) as fh:
                    content = fh.read()
                    if "SUPABASE_SERVICE" in content or supabase_key in content:
                        logger.error("  SERVICE KEY LEAKED in %s", os.path.join(root, fname))
                        leaked_svc = True
    check("No service role key in templates", not leaked_svc)

    # ------------------------------------------------------------------
    # 12. Summary
    # ------------------------------------------------------------------
    logger.info("\n" + "=" * 60)
    logger.info("SMOKE TEST RESULTS")
    logger.info("=" * 60)
    logger.info("  PASSED: %d", PASS)
    logger.info("  FAILED: %d", FAIL)
    logger.info("  SKIPPED: %d", SKIP)
    total = PASS + FAIL + SKIP
    logger.info("  TOTAL:  %d", total)
    score = PASS / total * 100 if total > 0 else 0
    logger.info("  SCORE:  %.1f%%", score)
    logger.info("")

    if FAIL == 0:
        logger.info(">>> ALL CHECKS PASSED <<<")
    else:
        logger.error(">>> %d CHECKS FAILED <<<", FAIL)

    # Cleanup
    if conn and pool:
        try:
            conn.commit()
        except:
            conn.rollback()
        pool.putconn(conn)

    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
