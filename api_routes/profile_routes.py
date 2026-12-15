"""
NamVibe Profile Routes — Complete Blueprint
All required page routes, action routes, and API endpoints.
CSRF via app.before_request, rate limiting via in-memory buckets.
"""
import logging
from pathlib import Path
from flask import (
    Blueprint, render_template, request, redirect, url_for,
    session, jsonify, abort, flash, make_response, send_file
)
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services.profile_service import (
    get_full_profile, get_public_profile, get_public_profile_extras,
    get_core_profile, upsert_core_profile,
    update_profile, get_profile_by_username, get_profile_by_member_id,
    check_username_available, _normalize_username, _validate_username, _check_rate,
    get_photos, get_all_interests, get_user_interests, set_user_interests,
    toggle_interest, get_prompts, upsert_prompt, delete_prompt,
    get_privacy, update_privacy, get_privacy_v2, update_privacy_v2,
    is_blocked, block_user, unblock_user, get_blocked_users,
    report_user,
    like_profile, is_liked, follow_user, unfollow_user, is_following,
    get_follow_counts, get_followers, get_following,
    wave_user,
    add_media, add_photo, delete_media, delete_photo, set_primary_media,
    set_primary_photo, reorder_media, reorder_photos,
    get_albums, create_album,
    get_profile_goals, set_profile_goals, get_all_goals,
    get_lifestyle, upsert_lifestyle,
    get_looking_for, upsert_looking_for,
    get_personality, upsert_personality,
    record_profile_view, get_profile_viewers, get_view_count, get_view_stats,
    get_analytics_summary,
    get_active_sessions, revoke_session, revoke_all_sessions,
    get_devices, get_login_history, get_security_events,
    get_onboarding, update_onboarding, create_onboarding,
    calculate_completion, get_wallet_summary,
    get_social_links, add_social_link, remove_social_link,
    get_timeline, add_timeline_event, get_travel, upsert_travel,
    get_user_badges, get_verification_records,
    get_moderation_status, is_account_active, is_profile_visible_to,
    generate_qr_token, verify_qr_token,
    generate_profile_qr_svg, generate_profile_qr_png_bytes,
    generate_profile_qr_svg_str,
    get_profile_canonical_url, can_share_qr,
    log_security_event, log_privacy_audit, log_moderation,
    VALID_REPORT_REASONS, VALID_MEDIA_TYPES, VALID_VISIBILITY,
)

from services.location_service import (
    upsert_location, get_current_location, remove_location,
    get_visible_location, get_distance_between, find_nearby_users,
    get_nearby_count, reverse_geocode, validate_coordinates,
    update_visibility, get_permission_status,
)
from services.friend_service import get_friends, get_friend_requests, get_sent_requests
from services.registration_service import MIN_AGE

logger = logging.getLogger("namvibe.profile")
profile_bp = Blueprint("profile_bp", __name__, url_prefix="/profile")

# Deferred imports to avoid circular import with app.py
_app = None

def _get_app():
    global _app
    if _app is None:
        import app as _mod
        _app = _mod
    return _app

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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
        key = f"profile:{key}:{uid}"
    if not _check_rate(key, limit, window):
        return False
    return True


def _json_or_redirect(data=None, error=None, status=200, redirect_url=None):
    if request.headers.get("Accept") == "application/json" or request.path.startswith("/api/"):
        if error:
            return jsonify({"error": error}), status
        return jsonify(data or {}), status
    if error:
        flash(error, "error")
    elif data:
        flash(data.get("message", "Success"), "success")
    return redirect(redirect_url or url_for("homepage"))


def _profile_redirect(target_id):
    if not target_id:
        return url_for("homepage")
    mod = _get_app()
    with mod._db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT username FROM users WHERE id = %s", (target_id,))
            row = cur.fetchone()
    if row:
        return url_for("profile_bp.profile_public", username=row[0])
    return url_for("homepage")


def _db():
    return _get_app()._db()


def _is_registration_profile(conn, user_id):
    """Return true for accounts that already completed the signup funnel."""
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM registration_account WHERE user_id=%s", (user_id,))
        return cur.fetchone() is not None


def _safe_profile_view(target_id, viewer_id=None):
    with _db() as conn:
        if not is_account_active(conn, target_id):
            return None, "Profile not found."
        if viewer_id and viewer_id != target_id:
            if is_blocked(conn, target_id, viewer_id):
                return None, "Profile not found."
            if is_blocked(conn, viewer_id, target_id):
                return None, "You have blocked this user."
            if not is_profile_visible_to(conn, target_id, viewer_id):
                return None, "Profile not found."
        profile = get_public_profile(conn, target_id, viewer_id)
    return profile, None


# ---------------------------------------------------------------------------
# 1. PAGE ROUTES
# ---------------------------------------------------------------------------

@profile_bp.route("/setup", methods=["GET", "POST"])
def setup_details():
    from services.registration_service import validate_legal_name, validate_phone, validate_gender
    uid, denied = _require_auth()
    if denied:
        return denied
    values = {}
    errors = {}
    with _db() as conn:
        row = conn.execute(
            "SELECT r.legal_first_name, u.account_status FROM registration_account r "
            "JOIN users u ON u.id=r.user_id WHERE r.user_id=%s FOR UPDATE OF r", (uid,)
        ).fetchone()
        if not row or row[1] != "registered":
            return redirect(url_for("profile_bp.profile_view"))
        if row[0]:
            return redirect(url_for("profile_bp.profile_view"))
        if request.method == "POST":
            values = {k: request.form.get(k, "").strip() for k in
                      ("legal_first_name", "legal_last_name", "phone", "gender")}
            for k, label in (("legal_first_name", "First name"), ("legal_last_name", "Surname")):
                ok, msg = validate_legal_name(values[k], label)
                if not ok:
                    errors[k] = msg
            ok, phone, msg = validate_phone(values["phone"])
            if not ok:
                errors["phone"] = msg
            elif conn.execute("SELECT 1 FROM registration_account WHERE phone_e164=%s "
                              "AND phone_verified AND user_id<>%s", (phone, uid)).fetchone():
                errors["phone"] = "That phone number is already verified on another account."
            ok, gender = validate_gender(values["gender"])
            if not ok:
                errors["gender"] = gender
            if not errors:
                conn.execute("UPDATE registration_account SET legal_first_name=%s, legal_last_name=%s, "
                             "phone_e164=%s, gender=%s, updated_at=now() WHERE user_id=%s",
                             (values["legal_first_name"], values["legal_last_name"], phone, gender, uid))
                conn.execute("UPDATE users SET gender=%s WHERE id=%s", (gender, uid))
                return redirect(url_for("profile_bp.profile_view"))
    return render_template("signup.html", profile_setup=True, values=values, errors=errors)


@profile_bp.route("")
def profile_view():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        from services.media_service import get_profile_avatar_url, get_profile_cover_media, get_albums_for_viewer
        from services.post_service import user_posts
        from services.read_group import together
        details = (get_full_profile, get_core_profile, get_prompts, get_user_interests,
                   get_profile_goals, get_privacy, get_privacy_v2, get_social_links,
                   get_lifestyle, get_personality, get_looking_for, get_onboarding, get_follow_counts)
        (profile, core, prompts, interests, goals, privacy, privacy_v2, social_links,
         lifestyle, personality, looking_for, onboarding, follow_counts, avatar_url, cover,
         photos, posts, albums, friend_preview, registration) = together(
            conn, *(lambda db, getter=getter: getter(db, uid) for getter in details),
            lambda db: get_profile_avatar_url(db, uid, viewer_id=uid),
            lambda db: get_profile_cover_media(db, uid, viewer_id=uid),
            lambda db: get_photos(db, uid, include_hidden=True),
            lambda db: user_posts(db, uid, uid, limit=6),
            lambda db: get_albums_for_viewer(db, uid, uid),
            lambda db: get_friends(db, uid, limit=6),
            lambda db: db.execute(
                "SELECT r.legal_first_name IS NOT NULL AND r.legal_last_name IS NOT NULL AND r.phone_e164 IS NOT NULL, "
                "u.account_status FROM registration_account r JOIN users u ON u.id=r.user_id WHERE r.user_id=%s", (uid,)
            ).fetchone(),
        )
        if not profile:
            flash("Profile not found.", "error")
            return redirect(url_for("homepage"))
        if avatar_url:
            profile["avatar"] = avatar_url
        if cover:
            if cover["media_type"] == "cover_video":
                profile["cover_video"] = cover["file_url"]
                profile["cover_image"] = cover.get("thumb_url") or "/static/img/default-cover.webp"
            else:
                profile["cover_image"] = cover["file_url"]
        core = core or {}
        profile["core"] = core
        first_photo_url = "/auth/register/photo" if registration and registration[1] == "registered" else "/profile/media"
        setup_steps = [("Create account", True, None)]
        if registration:
            setup_steps.append(("Private account details", registration[0], "/profile/setup"))
        setup_steps.extend([
            ("Profile photo", bool(profile.get("avatar")), first_photo_url),
            ("Bio", bool((profile.get("bio") or "").strip()), "/profile/edit#bio"),
        ])
        setup_finished = bool(onboarding and onboarding.get("completed"))
        setup_percent = 100 if setup_finished else round(100 * sum(bool(done) for _, done, _ in setup_steps) / len(setup_steps))
        if setup_finished:
            setup_steps = []
        display_name = (core.get("display_name") or profile.get("username") or "").strip()
        for post in posts:
            post["display_name"] = display_name
            post["avatar"] = profile.get("avatar") or ""
        avatars = together(conn, *(lambda db, mid=friend["id"]: get_profile_avatar_url(db, mid, viewer_id=uid)
                                  for friend in friend_preview))
        for friend, avatar in zip(friend_preview, avatars):
            friend["avatar"] = avatar or ""
        from api_routes.identity_routes import identity_status
        profile["identity_status"] = identity_status(conn, uid)
    return render_template("profile/view.html",
        profile=profile, core=core, photos=photos, prompts=prompts,
        interests=interests, goals=goals, privacy=privacy, privacy_v2=privacy_v2,
        setup_steps=setup_steps, setup_percent=setup_percent, first_photo_url=first_photo_url,
        setup_has_registration=bool(registration),
        social_links=social_links, lifestyle=lifestyle,
        personality=personality, looking_for=looking_for,
        follow_counts=follow_counts, posts=posts, albums=albums,
        friend_preview=friend_preview,
        user=profile, is_own=True,
        viewer_id=uid, is_liked=False, is_following=False)


@profile_bp.route("/photo/<uuid:media_id>", methods=["GET"])
def profile_photo(media_id):
    """Serve signup-photo bytes only through the current media audience policy."""
    from services.media_service import can_view_media
    viewer_id = _uid()
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pm.user_id, pm.storage_path, pm.mime_type, pm.review_status, "
                "u.account_status, pm.storage_bucket, pm.visibility_level, pm.media_category, "
                "pm.is_visible, pm.moderation_status, pm.album_id "
                "FROM profile_media pm JOIN users u ON u.id = pm.user_id "
                "WHERE pm.id = %s AND pm.media_type = 'profile_photo'", (media_id,))
            row = cur.fetchone()
        if not row:
            return jsonify({"error": "Photo not found."}), 404
        owner_id, storage_path, mime_type, review_status, account_status = row[:5]
        media = {"id": media_id, "user_id": owner_id, "media_type": "profile_photo",
                 "storage_path": storage_path, "mime_type": mime_type, "review_status": review_status,
                 "storage_bucket": row[5], "visibility_level": row[6], "media_category": row[7],
                 "is_visible": row[8], "moderation_status": row[9], "album_id": row[10]}
        if (row[5] != "namvibe_private" or not storage_path or
                account_status in {"suspended", "blocked", "rejected", "deactivated", "inactive", "deleted"} or
                not can_view_media(conn, media, viewer_id)):
            return jsonify({"error": "Photo not found."}), 404
    root = Path(os.getenv("NAMVIBE_PRIVATE_STORAGE_ROOT", "instance/private")).resolve()
    path = (root / storage_path).resolve()
    if root not in path.parents or not path.is_file():
        return jsonify({"error": "Photo unavailable."}), 404
    response = send_file(path, mimetype=mime_type, as_attachment=False,
                         download_name="profile-photo.jpg")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@profile_bp.route("/edit", methods=["GET", "POST"])
def profile_edit():
    from urllib.parse import urlsplit
    from services.profile_service import _normalize_enum, _ENUM_VALUES

    uid, err = _require_auth()
    if err:
        return err
    errors = {}
    status = 200
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        if not profile:
            return redirect(url_for("homepage"))
        core = get_core_profile(conn, uid) or {}
        photos = get_photos(conn, uid, include_hidden=True)
        prompts = get_prompts(conn, uid)
        interests = get_user_interests(conn, uid)
        all_interests = get_all_interests(conn)
        goals = get_profile_goals(conn, uid)
        all_goals = get_all_goals(conn)
        lifestyle = get_lifestyle(conn, uid) or {}
        looking_for = get_looking_for(conn, uid) or {}
        personality_data = get_personality(conn, uid) or {}
        social_links = get_social_links(conn, uid)
        if request.method == "POST":
            if not _rate_check("edit", 10, 60):
                errors["_form"] = "Too many edits. Try again in a minute."
                status = 429
            form = request.form
            full_form = form.get("_profile_form") == "full"

            def text_fields(spec):
                values = {}
                for field, maximum in spec.items():
                    if field not in form:
                        continue
                    value = form.get(field, "").strip()
                    if len(value) > maximum:
                        errors[field] = f"{field.replace('_', ' ').capitalize()} must be {maximum} characters or fewer."
                    values[field] = value
                return values

            def number_field(field, minimum, maximum, target):
                if field not in form:
                    return
                value = form.get(field, "").strip()
                target[field] = None
                if not value:
                    return
                try:
                    number = int(value)
                    if not minimum <= number <= maximum:
                        raise ValueError
                except (TypeError, ValueError):
                    errors[field] = f"{field.replace('_', ' ').capitalize()} must be a whole number between {minimum} and {maximum}."
                else:
                    target[field] = number

            data = text_fields({"first_name": 100, "last_name": 100, "bio": 1500,
                                "gender": 50, "location": 200})
            if "first_name" in data and not data["first_name"]:
                errors["first_name"] = "Enter your first name."
            number_field("age", MIN_AGE, 120, data)
            if data.get("gender", "").lower().replace("_", "-") not in {
                "", "male", "female", "non-binary", "other", "prefer-not"
            }:
                errors["gender"] = "Choose one of the gender options."

            new_username = form.get("username", "").strip()
            if "username" in form:
                valid, message = _validate_username(new_username)
                if not valid:
                    errors["username"] = message
                elif not check_username_available(conn, new_username, uid):
                    errors["username"] = "That username is already taken."

            core_data = text_fields({
                "display_name": 100, "pronouns": 100, "sexual_orientation": 100,
                "marital_status": 100, "body_type": 100, "ethnicity": 100,
                "nationality": 100, "country": 100, "region": 100, "city": 100,
                "religion": 100, "cultural_background": 200, "occupation": 150,
                "employer": 150, "education_level": 100, "school": 200,
                "personal_story": 5000, "life_motto": 200,
                "favourite_quote": 1500, "unique_qualities": 1500,
            })
            number_field("height_cm", 50, 300, core_data)
            number_field("weight_kg", 20, 500, core_data)

            def selected_ids(field, choices, maximum):
                if not full_form and field not in form:
                    return None
                values = form.getlist(field)
                allowed = {item["id"] for item in choices}
                try:
                    ids = list(dict.fromkeys(int(value) for value in values))
                except (TypeError, ValueError):
                    ids = []
                    errors[field] = f"Choose valid {field}."
                if len(ids) > maximum or not set(ids).issubset(allowed):
                    errors[field] = f"Choose up to {maximum} valid {field}."
                return ids

            goal_ids = selected_ids("goals", all_goals, 12)
            interest_ids = selected_ids("interests", all_interests, 50)
            l_data = text_fields({field: 200 for field in (
                "smoking", "drinking", "fitness_level", "diet", "pets",
                "wants_children", "political_views", "weekend_activities",
                "sleep_habits", "religious_involvement",
            )})
            if "has_children" in form:
                child_value = form.get("has_children", "").strip().lower()
                if child_value not in {"", "yes", "no", "true", "false"}:
                    errors["has_children"] = "Choose one of the children options."
                l_data["has_children"] = None if not child_value else child_value in {"yes", "true"}
            p_data = text_fields({field: 100 for field in (
                "mbti", "love_language", "attachment_style",
                "communication_style", "conflict_style",
            )})
            if p_data.get("mbti") and p_data["mbti"] not in {
                "INTJ", "INTP", "ENTJ", "ENTP", "INFJ", "INFP", "ENFJ", "ENFP",
                "ISTJ", "ISFJ", "ESTJ", "ESFJ", "ISTP", "ISFP", "ESTP", "ESFP",
            }:
                errors["mbti"] = "Choose a valid personality type."
            number_field("introvert_extrovert", 0, 100, p_data)
            for group in (l_data, p_data):
                for field in tuple(group):
                    if field in _ENUM_VALUES:
                        raw = group[field]
                        value = _normalize_enum(raw, field)
                        if raw and value is None:
                            errors[field] = f"Choose a valid {field.replace('_', ' ')} option."
                        group[field] = value

            lf_data = {}
            for field, minimum, maximum in (
                ("min_age", MIN_AGE, 120), ("max_age", MIN_AGE, 120),
                ("max_distance_km", 1, 10000),
            ):
                number_field(field, minimum, maximum, lf_data)
            min_age = lf_data.get("min_age", looking_for.get("min_age"))
            max_age = lf_data.get("max_age", looking_for.get("max_age"))
            if min_age is not None and max_age is not None and min_age > max_age:
                errors["max_age"] = "Maximum age must be at least the minimum age."
            for field, allowed in (
                ("preferred_genders", {"Male", "Female", "Non-binary", "Other"}),
                ("relationship_types", {"Casual", "Dating", "Friends", "Marriage", "Networking"}),
                ("children_preference", {"yes", "no", "open", "have_already", "prefer_not"}),
            ):
                if full_form or field in form:
                    values = list(dict.fromkeys(value.strip() for value in form.getlist(field) if value.strip()))
                    if not set(values).issubset(allowed):
                        errors[field] = f"Choose valid {field.replace('_', ' ')} options."
                    lf_data[field] = values

            social_values = {}
            for platform in ("instagram", "twitter", "tiktok", "linkedin",
                             "youtube", "spotify", "snapchat", "facebook"):
                field = f"social_{platform}"
                if field not in form:
                    continue
                value = form.get(field, "").strip()
                social_values[platform] = value
                if value:
                    try:
                        parsed = urlsplit(value)
                        valid_url = (len(value) <= 2048 and parsed.scheme in {"http", "https"}
                                     and bool(parsed.hostname) and not parsed.username
                                     and not parsed.password and not any(char.isspace() for char in value))
                    except ValueError:
                        valid_url = False
                    if not valid_url:
                        errors[field] = "Use a complete http:// or https:// link."

            if not errors:
                if new_username and _normalize_username(new_username) != profile["username"]:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE users SET username=%s WHERE id=%s",
                                    (_normalize_username(new_username), uid))
                    session["username"] = _normalize_username(new_username)
                update_profile(conn, uid, data)
                upsert_core_profile(conn, uid, core_data)
                if goal_ids is not None:
                    set_profile_goals(conn, uid, goal_ids)
                if interest_ids is not None:
                    set_user_interests(conn, uid, interest_ids)
                upsert_lifestyle(conn, uid, l_data)
                upsert_looking_for(conn, uid, lf_data)
                upsert_personality(conn, uid, p_data)
                for platform, value in social_values.items():
                    if value:
                        add_social_link(conn, uid, platform, value)
                    else:
                        for link in social_links:
                            if link["platform"] == platform:
                                remove_social_link(conn, uid, link["id"])
                calculate_completion(conn, uid)
                flash("Profile updated!", "success")
                return redirect(url_for("profile_bp.profile_view"))

            # Keep the member's entries on validation failure. No writes above.
            status = 429 if status == 429 else 422
            profile.update({field: form.get(field, "") for field in data})
            if "username" in form:
                profile["username"] = new_username
            core.update({field: form.get(field, "") for field in core_data})
            lifestyle.update(l_data)
            personality_data.update(p_data)
            looking_for.update(lf_data)
            for field in ("min_age", "max_age", "max_distance_km"):
                if field in form:
                    looking_for[field] = form.get(field, "")
            if goal_ids is not None:
                goals = [item for item in all_goals if item["id"] in goal_ids]
            if interest_ids is not None:
                interests = [item for item in all_interests if item["id"] in interest_ids]
            social_links = [link for link in social_links if link["platform"] not in social_values]
            social_links.extend({"platform": platform, "url": value} for platform, value in social_values.items())
        completion = calculate_completion(conn, uid)
    return render_template("profile/edit.html",
        profile=profile, core=core, photos=photos, prompts=prompts,
        interests=interests, all_interests=all_interests,
        goals=goals, all_goals=all_goals, completion=completion,
        lifestyle=lifestyle, looking_for=looking_for,
        personality_data=personality_data, social_links=social_links,
        errors=errors, user=profile), status


@profile_bp.route("/onboarding", methods=["GET", "POST"])
def profile_onboarding():
    uid, err = _require_auth()
    if err:
        return err
    errors = {}
    status = 200
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        if not profile:
            return redirect(url_for("homepage"))
        core = get_core_profile(conn, uid) or {}
        if request.method == "POST":
            action = request.form.get("action", "finish")
            name = request.form.get("display_name", "").strip()
            bio = request.form.get("bio", "").strip()
            if not _rate_check("onboarding", 30, 60):
                errors["_form"] = "Too many requests. Try again in a minute."
                status = 429
            elif action not in {"skip", "finish", "photo"}:
                errors["_form"] = "Choose Finish setup or Skip for now."
            elif action != "skip":
                if len(name) > 100:
                    errors["display_name"] = "Your display name must be 100 characters or fewer."
                if len(bio) > 1500:
                    errors["bio"] = "Your bio must be 1,500 characters or fewer."
            if not errors:
                if action != "skip":
                    if "display_name" in request.form:
                        upsert_core_profile(conn, uid, {"display_name": name})
                    if "bio" in request.form:
                        update_profile(conn, uid, {"bio": bio})
                if action == "photo":
                    return redirect("/profile/media?next=/profile/onboarding")
                update_onboarding(conn, uid, {"step": 11, "completed": True})
                calculate_completion(conn, uid)
                flash("You're all set. Welcome to your feed!", "success")
                return redirect(url_for("homepage"))
            status = 429 if status == 429 else 422
            core["display_name"] = name
            profile["bio"] = bio
    return render_template("profile/onboarding.html", profile=profile, core=core,
                           errors=errors), status


@profile_bp.route("/privacy", methods=["GET", "POST"])
def profile_privacy():
    from services.follow_service import get_follow_policy, set_follow_policy, FOLLOW_POLICIES
    uid, err = _require_auth()
    if err:
        return err
    errors = {}
    status = 200
    with _db() as conn:
        privacy = get_privacy(conn, uid)
        privacy_v2 = get_privacy_v2(conn, uid)
        follow_policy = get_follow_policy(conn, uid)
        profile = get_full_profile(conn, uid)
        if request.method == "POST":
            if not _rate_check("privacy", 10, 60):
                errors["_form"] = "Too many changes. Try again in a minute."
                status = 429
            data = {field: request.form.get(field) == "on" for field in (
                "show_age", "show_location", "show_online_status", "show_last_active",
                "show_profile_views", "show_premium_badge", "show_verified_badge",
                "searchable", "discoverable",
            )}
            data["allow_messages"] = request.form.get("allow_messages", privacy["allow_messages"])
            if data["allow_messages"] not in {"everyone", "matches", "nobody"}:
                errors["allow_messages"] = "Choose who can message you."
            v2_data = {}
            for field in (
                "profile_visibility", "online_status_vis", "last_seen_vis",
                "distance_vis", "age_vis", "dob_vis", "photos_vis", "videos_vis",
                "stories_vis", "voice_intro_vis", "phone_vis", "email_vis",
                "social_links_vis", "read_receipts_vis", "employer_vis",
                "school_vis", "religion_vis", "travel_details_vis", "relationship_tl_vis",
            ):
                if field in request.form:
                    value = request.form.get(field, "").strip()
                    if value not in VALID_VISIBILITY:
                        errors[field] = "Choose a valid audience."
                    v2_data[field] = value
            new_follow_policy = request.form.get("follow_policy", follow_policy)
            if new_follow_policy not in FOLLOW_POLICIES:
                errors["follow_policy"] = "Choose who can follow you."
            if not errors:
                update_privacy(conn, uid, data)
                update_privacy_v2(conn, uid, v2_data)
                set_follow_policy(conn, uid, new_follow_policy)
                for field, value in data.items():
                    if privacy.get(field) != value:
                        log_privacy_audit(conn, uid, field, privacy.get(field), value)
                for field, value in v2_data.items():
                    if privacy_v2.get(field) != value:
                        log_privacy_audit(conn, uid, field, privacy_v2.get(field), value)
                if follow_policy != new_follow_policy:
                    log_privacy_audit(conn, uid, "follow_policy", follow_policy, new_follow_policy)
                flash("Privacy settings updated!", "success")
                return redirect(url_for("profile_bp.profile_privacy"))
            privacy.update(data)
            privacy_v2.update(v2_data)
            follow_policy = new_follow_policy
            status = 429 if status == 429 else 422
    return render_template("profile/privacy.html", privacy=privacy, privacy_v2=privacy_v2,
                           follow_policy=follow_policy, errors=errors, user=profile, profile=profile), status


@profile_bp.route("/security", methods=["GET", "POST"])
def profile_security():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "revoke_session":
                sid = request.form.get("session_id", type=int)
                if sid:
                    revoke_session(conn, uid, sid)
                    log_security_event(conn, uid, "session_revoked",
                                       ip=request.remote_addr,
                                       ua=request.user_agent.string,
                                       details={"session_id": sid})
                    flash("Session revoked.", "success")
            elif action == "revoke_all":
                revoke_all_sessions(conn, uid)
                log_security_event(conn, uid, "session_revoked",
                                   ip=request.remote_addr,
                                   ua=request.user_agent.string,
                                   details={"all": True})
                flash("All other sessions revoked.", "success")
            return redirect(url_for("profile_bp.profile_security"))
        profile = get_full_profile(conn, uid)
        sessions = get_active_sessions(conn, uid)
        devices = get_devices(conn, uid)
        login_history = get_login_history(conn, uid, limit=10)
        security_events = get_security_events(conn, uid, limit=10)
        blocked = get_blocked_users(conn, uid)
    return render_template("profile/security.html",
        sessions=sessions, devices=devices,
        login_history=login_history, security_events=security_events,
        blocked=blocked, user=profile)


@profile_bp.route("/analytics")
def profile_analytics():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        privacy = get_privacy(conn, uid)
        viewers = get_profile_viewers(conn, uid, limit=20) if privacy.get("show_profile_views") else []
        view_count = get_view_count(conn, uid)
        view_stats = get_view_stats(conn, uid)
        analytics = get_analytics_summary(conn, uid)
    return render_template("profile/analytics.html",
        profile=profile, viewers=viewers, view_count=view_count,
        view_stats=view_stats, analytics=analytics, privacy=privacy, user=profile)


@profile_bp.route("/check-username")
def check_username():
    username = request.args.get("username", "").strip()
    if not username or len(username) < 3:
        return jsonify({"available": False, "error": "Username must be at least 3 characters."})
    with _db() as conn:
        available = check_username_available(conn, username)
    return jsonify({"available": available})


@profile_bp.route("/settings")
def profile_settings():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        privacy = get_privacy(conn, uid)
        privacy_v2 = get_privacy_v2(conn, uid)
        completion = calculate_completion(conn, uid)
        onboarding = get_onboarding(conn, uid)
        wallet = get_wallet_summary(conn, uid)
        badges = get_user_badges(conn, uid)
        verification = get_verification_records(conn, uid)
        sessions = get_active_sessions(conn, uid)
        location = get_current_location(conn, uid)
        nearby_count = get_nearby_count(conn, uid)
    return render_template(
        "profile/settings.html",
        profile=profile,
        privacy=privacy,
        privacy_v2=privacy_v2,
        completion=completion,
        onboarding=onboarding,
        wallet=wallet,
        badges=badges,
        verification=verification,
        sessions=sessions,
        location=location,
        nearby_count=nearby_count,
        user=profile,
    )


@profile_bp.route("/connections")
def profile_connections():
    """Owner-only connection hub with distinct friend and follow requests."""
    from services.follow_service import get_follow_requests, get_follow_state, get_follow_policy
    uid, err = _require_auth()
    if err:
        return err
    tab = request.args.get("tab", "friends").strip().lower()
    if tab not in {"friends", "requests", "followers", "following"}:
        tab = "friends"
    with _db() as conn:
        from services.read_group import together
        (profile, friends, incoming, outgoing, followers, following, follow_requests, sent_follow_requests) = together(conn,
            lambda db: get_full_profile(db, uid),
            lambda db: get_friends(db, uid) if tab == "friends" else [],
            lambda db: get_friend_requests(db, uid) if tab == "requests" else [],
            lambda db: get_sent_requests(db, uid) if tab == "requests" else [],
            lambda db: get_followers(db, uid) if tab == "followers" else [],
            lambda db: get_following(db, uid) if tab == "following" else [],
            lambda db: get_follow_requests(db, uid, incoming=True) if tab == "followers" else [],
            lambda db: get_follow_requests(db, uid, incoming=False) if tab == "following" else [],
        )
        # Resolve both directions of each block and moderation for the whole visible page.
        candidates = {item[key] for rows, key in ((friends,"id"),(incoming,"sender_id"),
                      (outgoing,"receiver_id"),(followers,"id"),(following,"id")) for item in rows}
        visible = set()
        if candidates:
            visible = {row[0] for row in conn.execute("""
                SELECT u.id FROM users u WHERE u.id=ANY(%s) AND u.id<>%s
                  AND NOT EXISTS (SELECT FROM profile_moderation pm WHERE pm.user_id=u.id
                      AND NOT coalesce(pm.account_status IN ('active','under_review'),false))
                  AND NOT EXISTS (SELECT FROM profile_blocked b
                      WHERE (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocker_id=u.id AND b.blocked_id=%s))
            """,(list(candidates),uid,uid,uid)).fetchall()}
        visible_member = visible.__contains__
        friends = [item for item in friends if visible_member(item["id"])]
        incoming = [item for item in incoming if visible_member(item["sender_id"])]
        outgoing = [item for item in outgoing if visible_member(item["receiver_id"])]
        followers = [item for item in followers if visible_member(item["id"])]
        following = [item for item in following if visible_member(item["id"])]
        from services.friend_service import get_friend_count
        counts, friend_count = together(conn, lambda db:get_follow_counts(db,uid),
                                        lambda db:get_friend_count(db,uid))
        counts["friends"] = friend_count
        if followers:
            states = together(conn, *(lambda db, mid=m["id"]: get_follow_state(db,uid,mid) for m in followers))
            policies = together(conn, *(lambda db, mid=m["id"]: get_follow_policy(db,mid) for m in followers))
            for member, state, policy in zip(followers,states,policies):
                member.update(follow_state=state, follow_policy=policy)
        if friends:
            # These rows are confirmed friends and already passed the visibility/block checks.
            from services.authz_service import communication_access as member_access
            sender_ok, active = together(conn, lambda db:member_access(db,uid),
                                        lambda db:is_account_active(db,uid))
            disabled = {row[0] for row in conn.execute(
                "SELECT user_id FROM profile_privacy WHERE user_id=ANY(%s) AND allow_messages='nobody'",
                ([m["id"] for m in friends],)).fetchall()}
            for member in friends:
                member["message_allowed"] = bool(sender_ok[0] and active and member["id"] not in disabled)
    return render_template(
        "profile/connections.html", profile=profile, user=profile,
        active_tab=tab, friends=friends, incoming=incoming, outgoing=outgoing,
        followers=followers, following=following, counts=counts,
        follow_requests=follow_requests, sent_follow_requests=sent_follow_requests,
    )


@profile_bp.route("/albums")
def profile_albums():
    uid, err = _require_auth()
    if err:
        return err
    from services.media_service import get_albums_for_viewer
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        albums = get_albums_for_viewer(conn, uid, uid)
    return render_template("profile/albums.html", profile=profile, user=profile,
                           albums=albums, is_owner=True)


@profile_bp.route("/albums/<uuid:album_id>")
def profile_album_detail(album_id):
    viewer_id = session.get("user_id")
    from services.media_service import get_album_for_viewer
    with _db() as conn:
        album = get_album_for_viewer(conn, album_id, viewer_id)
        if not album or not is_account_active(conn, album["user_id"]):
            abort(404)
        profile = get_public_profile(conn, album["user_id"], viewer_id)
        if not profile:
            abort(404)
    return render_template("profile/album_detail.html", album=album,
                           profile=profile, user=profile,
                           is_owner=viewer_id == album["user_id"],
                           viewer_id=viewer_id)


@profile_bp.route("/@<username>")
def profile_public(username):
    viewer_id = session.get("user_id")
    normalized = _normalize_username(username)
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE LOWER(username) = %s", (normalized,))
            row = cur.fetchone()
        if not row:
            abort(404)
        target_id = row[0]
        if not is_account_active(conn, target_id):
            abort(404)
        if viewer_id != target_id and not is_profile_visible_to(conn, target_id, viewer_id):
            abort(404)
        from services.read_group import together
        public_relationship = None
        if viewer_id and viewer_id != target_id:
            blocked_by_viewer, viewer_blocked, following, privacy = together(conn,
                lambda db: is_blocked(db, target_id, viewer_id),
                lambda db: is_blocked(db, viewer_id, target_id),
                lambda db: is_following(db, viewer_id, target_id),
                lambda db: get_privacy(db, target_id))
            if blocked_by_viewer:
                abort(404)
            if viewer_blocked:
                flash("You have blocked this user.", "info")
                return redirect(url_for("homepage"))
            public_relationship = {
                "is_following": following,
                "is_blocked_by_viewer": blocked_by_viewer,
                "viewer_blocked": viewer_blocked,
            }
        else:
            privacy = get_privacy(conn, target_id)
        # Discoverability controls search listings, not direct authorized profile links.
        profile = get_public_profile(
            conn, target_id, viewer_id, relationship=public_relationship, _legacy_privacy=privacy
        )
        if not profile:
            abort(404)
        authorized_field_access = profile.pop("_authorized_field_access", None)
        from services.media_service import get_profile_avatar_url, get_profile_cover_media
        photos = profile.get("photos") or []
        # For visitors, get_public_profile() already returned the same
        # authorized media set used by the page. Reuse it for avatar/cover;
        # owners retain the resolver because owner previews may include
        # moderation states excluded from the public gallery.
        reusable_media = bool(viewer_id != target_id)
        avatar_media = next(
            (item for item in photos
             if item.get("media_type") == "profile_photo" and item.get("is_primary")),
            None,
        ) if reusable_media else None
        if reusable_media:
            # The authorized gallery is the complete visitor media set.
            profile["avatar"] = avatar_media.get("file_url", "") if avatar_media else ""
        else:
            avatar_url = get_profile_avatar_url(conn, target_id, viewer_id=viewer_id)
            profile["avatar"] = avatar_url or ""
        cover = None
        if reusable_media:
            cover_candidates = [
                item for item in photos
                if item.get("media_type") in {"cover_photo", "cover_video"}
            ]
            if cover_candidates:
                cover = sorted(
                    cover_candidates,
                    key=lambda item: (
                        not bool(item.get("is_primary")),
                        item.get("display_order") or 0,
                        -(item.get("created_at").timestamp()
                          if getattr(item.get("created_at"), "timestamp", None)
                          else 0),
                    ),
                )[0]
        else:
            cover = get_profile_cover_media(conn, target_id, viewer_id=viewer_id)
        if cover:
            if cover["media_type"] == "cover_video":
                profile["cover_video"] = cover["file_url"]
                profile["cover_image"] = cover.get("thumb_url") or "/static/img/default-cover.webp"
            else:
                profile["cover_image"] = cover["file_url"]
        # get_public_profile() has already loaded these values through the
        # same public authorization path. Reusing them avoids six sequential
        # round trips without widening visibility or changing their shapes.
        core = profile.get("core") or {}
        prompts = profile.get("prompts") or []
        interests = profile.get("interests") or []
        goals = profile.get("goals") or []
        badges = profile.get("badges") or []
        from services.post_service import user_posts
        from services.media_service import get_albums_for_viewer
        from services.read_group import together
        from services.follow_service import get_follow_state, get_follow_policy
        follow_counts, extras, posts, albums, view_count, follow_policy = together(conn,
            lambda db: get_follow_counts(db,target_id),
            lambda db: get_public_profile_extras(db,target_id),
            lambda db: user_posts(db,target_id,viewer_id,limit=6),
            lambda db: get_albums_for_viewer(db,target_id,viewer_id,
                _field_access=authorized_field_access, _authorized_media=photos),
            lambda db: get_view_count(db,target_id),
            lambda db: get_follow_policy(db,target_id))
        from services.privacy_service import get_profile_field_access
        extra_access = authorized_field_access if authorized_field_access is not None else get_profile_field_access(conn, target_id, viewer_id, ["social_links", "timeline", "travel"])
        social_links = extras["social_links"] if extra_access["social_links"] else []
        lifestyle = extras["lifestyle"]
        personality = extras["personality"]
        looking_for = extras["looking_for"]
        timeline = extras["timeline"] if extra_access["timeline"] else []
        travel = extras["travel"] if extra_access["travel"] else None
        friend_preview = []
        if viewer_id == target_id:
            from services.friend_service import get_friends
            friend_preview = get_friends(conn, target_id, limit=6)
        location_allowed = viewer_id == target_id or (
            privacy.get("show_location", True)
            and bool((authorized_field_access or {}).get("distance", False)))
        target_location = get_current_location(conn, target_id) if location_allowed else None
        visible_location = get_visible_location(
            conn, target_id, viewer_id, location=target_location
        ) if target_location is not None else None
        viewer_distance = None
        if target_location is not None and viewer_id and viewer_id != target_id:
            viewer_distance = get_distance_between(
                conn, viewer_id, target_id, known_location_b=target_location
            )
        compatibility_score = None
        viewer_liked = False
        viewer_following = False
        follow_state = "none"
        friend_status = "none"
        pending_request_id = None
        message_allowed = False
        call_allowed = False
        if viewer_id and viewer_id != target_id:
            viewer_following = bool(profile.get("is_following", False))
            from services.friend_service import get_friend_status, get_friend_request_id
            viewer_liked, follow_state, friend_status = together(conn,
                lambda db:is_liked(db,viewer_id,target_id),
                lambda db:get_follow_state(db,viewer_id,target_id),
                lambda db:get_friend_status(db,viewer_id,target_id))
            from services.messaging_service import _user_can_message
            from services.call_service import _user_can_call
            message_allowed = _user_can_message(conn, viewer_id, target_id)[0]
            call_allowed = message_allowed and _user_can_call(conn, viewer_id, target_id)[0]
            if friend_status == "request_sent":
                pending_request_id = get_friend_request_id(conn, viewer_id, target_id)
            elif friend_status == "request_received":
                pending_request_id = get_friend_request_id(conn, target_id, viewer_id)
            record_profile_view(conn, viewer_id, target_id, source="profile")
            try:
                from services.compatibility_service import calculate_compatibility
                compat_result = calculate_compatibility(
                    conn, viewer_id, target_id,
                    preloaded={
                        "profile_b": profile,
                        "goals_b": goals,
                        "interests_b": interests,
                        "lifestyle_b": lifestyle,
                        "personality_b": personality,
                        "looking_b": looking_for,
                    },
                )
                if compat_result and compat_result.get("compatible"):
                    overall = compat_result.get("overall_pct")
                    components = compat_result.get("components", {})
                    comp_list = []
                    for key, weight_label in [
                        ("relationship_goals", "Goals"), ("shared_interests", "Interests"),
                        ("lifestyle", "Lifestyle"), ("love_language", "Love Language"),
                        ("communication_style", "Communication"), ("personality", "Personality"),
                        ("children_prefs", "Children"), ("age_pref_match", "Age Match"),
                        ("location_compat", "Location"),
                    ]:
                        comp = components.get(key, {})
                        if comp.get("data_available") and comp.get("score") is not None:
                            comp_list.append({"label": weight_label, "pct": comp["score"]})
                    compatibility_score = {"overall_pct": overall, "components": comp_list}
            except Exception as e:
                logger.warning("Compatibility calculation failed for viewer=%s target=%s: %s", viewer_id, target_id, e)
        display_name = (core.get("display_name") or profile.get("username") or "").strip()
        for post in posts:
            post["display_name"] = display_name
            post["avatar"] = profile.get("avatar") or ""
        from api_routes.identity_routes import identity_status
        profile["identity_status"] = identity_status(conn, target_id)
    live_stream = None
    replays = []
    live_stats = {}
    try:
        from services.live_stream_service import get_stream, get_replays, stream_statistics
        with _db() as live_conn:
            with live_conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM live_streams WHERE user_id = %s AND status = 'live' AND deleted_at IS NULL LIMIT 1",
                    (target_id,),
                )
                live_row = cur.fetchone()
            if live_row:
                live_stream = get_stream(live_conn, live_row[0], viewer_id)
                live_stats = stream_statistics(live_conn, live_row[0]) or {}
            replays = get_replays(live_conn, target_id, viewer_id=viewer_id, limit=6)
    except Exception as e:
        logger.warning("Live profile data failed for target=%s: %s", target_id, e)
    return render_template("profile/public.html",
        profile=profile, core=core, photos=photos, prompts=prompts,
        interests=interests, goals=goals, badges=badges,
        follow_counts=follow_counts, social_links=social_links,
        lifestyle=lifestyle, personality=personality, looking_for=looking_for,
        timeline=timeline, travel=travel,
        privacy=privacy,
        view_count=view_count, compatibility_score=compatibility_score,
        is_own=(viewer_id == target_id),
        viewer_id=viewer_id, is_liked=viewer_liked, is_following=viewer_following,
        follow_state=follow_state, follow_policy=follow_policy,
        friend_status=friend_status, pending_request_id=pending_request_id,
        message_allowed=message_allowed, call_allowed=call_allowed,
        visible_location=visible_location, viewer_distance=viewer_distance, location_allowed=location_allowed,
        user=profile,
        posts=posts, albums=albums, friend_preview=friend_preview,
        live_stream=live_stream, replays=replays, live_stats=live_stats)


@profile_bp.route("/id/<member_id>")
def profile_by_member_id(member_id):
    viewer_id = session.get("user_id")
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM profile_core WHERE member_id = %s", (member_id,))
            row = cur.fetchone()
            if not row:
                abort(404)
            target_id = row[0]
        if not is_account_active(conn, target_id):
            abort(404)
        if viewer_id and viewer_id != target_id:
            if is_blocked(conn, target_id, viewer_id):
                abort(404)
            if is_blocked(conn, viewer_id, target_id):
                flash("You have blocked this user.", "info")
                return redirect(url_for("homepage"))
            if not is_profile_visible_to(conn, target_id, viewer_id):
                abort(404)
        profile = get_public_profile(conn, target_id, viewer_id)
        if not profile:
            abort(404)
        username = profile.get("username", "")
    return redirect(url_for("profile_bp.profile_public", username=username))


@profile_bp.route("/qr", methods=["GET", "POST"])
def profile_qr():
    """Show QR code page for the authenticated user's public profile.

    GET  - Renders QR SVG encoding the canonical public profile URL,
           plus a token-scan input for in-person discovery.
    POST - Validates a scanned QR token and redirects to that profile.
    """
    uid, err = _require_auth()
    if err:
        return err

    # --- handle token scan POST ---
    if request.method == "POST":
        token = request.form.get("token", "").strip()
        if token:
            with _db() as conn:
                result = verify_qr_token(conn, token)
            if result:
                with _db() as conn2:
                    target = get_full_profile(conn2, result["user_id"])
                if target:
                    return redirect(url_for("profile_bp.profile_public",
                        username=target["username"]))
            flash("Invalid or expired QR code.", "error")
            return redirect(url_for("profile_bp.profile_qr"))

    # --- GET: render QR page ---
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        eligible, reason = can_share_qr(conn, uid)

    if not profile:
        abort(404)

    username = _normalize_username(profile.get("username", ""))
    canonical_url = get_profile_canonical_url(username)
    qr_svg = generate_profile_qr_svg(canonical_url) if eligible else None

    return render_template("profile/qr.html",
        qr_data=None,
        user=profile,
        qr_svg=qr_svg,
        canonical_url=canonical_url,
        qr_eligible=eligible,
        qr_reason=reason,
        is_share_api_supported=True,
    )


@profile_bp.route("/qr/download")
def profile_qr_download():
    """Download the QR code as a PNG image for the authenticated user."""
    uid, err = _require_auth()
    if err:
        return err

    with _db() as conn:
        profile = get_full_profile(conn, uid)
        eligible, reason = can_share_qr(conn, uid)

    if not profile or not eligible:
        abort(404)

    username = _normalize_username(profile.get("username", ""))
    canonical_url = get_profile_canonical_url(username)
    png_bytes = generate_profile_qr_png_bytes(canonical_url)

    safe_name = "".join(c if c.isalnum() or c in "-_" else "" for c in username)
    resp = make_response(png_bytes)
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Content-Disposition"] = (
        'attachment; filename="namvibe-qr-' + safe_name + '.png"'
    )
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@profile_bp.route("/qr/download.svg")
def profile_qr_download_svg():
    """Download the QR code as an SVG image for the authenticated user."""
    uid, err = _require_auth()
    if err:
        return err

    with _db() as conn:
        profile = get_full_profile(conn, uid)
        eligible, reason = can_share_qr(conn, uid)

    if not profile or not eligible:
        abort(404)

    username = _normalize_username(profile.get("username", ""))
    canonical_url = get_profile_canonical_url(username)
    svg_bytes = generate_profile_qr_svg_str(canonical_url)

    safe_name = "".join(c if c.isalnum() or c in "-_" else "" for c in username)
    resp = make_response(svg_bytes)
    resp.headers["Content-Type"] = "image/svg+xml"
    resp.headers["Content-Disposition"] = (
        'attachment; filename="namvibe-qr-' + safe_name + '.svg"'
    )
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ---------------------------------------------------------------------------
# 2. ACTION ROUTES (POST)
# ---------------------------------------------------------------------------

@profile_bp.route("/action/like", methods=["POST"])
def action_like():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    if not _rate_check("like", 60, 60):
        return _json_or_redirect(error="Too many likes. Slow down.")
    with _db() as conn:
        result, status = like_profile(conn, uid, target_id)
    return _json_or_redirect(
        data={"liked": result, "status": status},
        redirect_url=_profile_redirect(target_id)
    )


@profile_bp.route("/action/follow", methods=["POST"])
def action_follow():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required", status=401)
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Choose a profile to follow.", status=400)
    if not _rate_check("follow", 30, 60):
        return _json_or_redirect(error="Too many follow requests. Try again in a minute.", status=429)
    with _db() as conn:
        result, state = follow_user(conn, uid, target_id)
    next_tab = request.form.get("return_to")
    destination = (url_for("profile_bp.profile_connections", tab=next_tab)
                   if next_tab in {"followers", "following"} else (
                       _profile_redirect(target_id) if result or state == "already_following"
                       else url_for("profile_bp.profile_view")))
    if not result and state != "already_following":
        return _json_or_redirect(error="You cannot follow this profile right now.",
                                 status=403, redirect_url=destination)
    message = "Follow request sent." if state == "requested" else (
        "You already follow this profile." if state == "already_following" else "You are now following this profile."
    )
    return _json_or_redirect(data={"ok": True, "followed": state in {"followed", "already_following"},
                                  "status": state, "message": message},
                             redirect_url=destination)


@profile_bp.route("/action/unfollow", methods=["POST"])
def action_unfollow():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required", status=401)
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Choose a profile.", status=400)
    with _db() as conn:
        from services.follow_service import get_follow_state
        state = get_follow_state(conn, uid, target_id)
        changed = unfollow_user(conn, uid, target_id)
    next_tab = request.form.get("return_to")
    destination = (url_for("profile_bp.profile_connections", tab=next_tab)
                   if next_tab in {"followers", "following"} else _profile_redirect(target_id))
    message = "Follow request cancelled." if state == "requested" else "You are no longer following this profile."
    return _json_or_redirect(data={"ok": True, "unfollowed": changed, "message": message},
                             redirect_url=destination)


@profile_bp.route("/action/wave", methods=["POST"])
def action_wave():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    if not _rate_check("wave", 30, 60):
        return _json_or_redirect(error="Too many waves.")
    with _db() as conn:
        result, status = wave_user(conn, uid, target_id)
    return _json_or_redirect(
        data={"waved": result, "status": status},
        redirect_url=_profile_redirect(target_id)
    )


@profile_bp.route("/action/block", methods=["POST"])
def action_block():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    reason = request.form.get("reason", "").strip()[:500]
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        block_user(conn, uid, target_id, reason)
    return _json_or_redirect(
        data={"blocked": True},
        redirect_url=url_for("homepage")
    )


@profile_bp.route("/action/report", methods=["POST"])
def action_report():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    reason = request.form.get("reason", "").strip()
    details = request.form.get("details", "").strip()[:1000]
    if not target_id or not reason:
        return _json_or_redirect(error="Target and reason are required.")
    if target_id == uid:
        return _json_or_redirect(error="You cannot report yourself.")
    if reason not in VALID_REPORT_REASONS:
        return _json_or_redirect(error="Invalid reason.")
    if not _rate_check("report", 5, 3600):
        return _json_or_redirect(error="Report limit reached. Try again later.")
    with _db() as conn:
        report_user(conn, uid, target_id, reason, details)
    return _json_or_redirect(
        data={"reported": True, "message": "Thank you for helping keep NamVibe safe."},
        redirect_url=url_for("homepage")
    )


@profile_bp.route("/action/unblock", methods=["POST"])
def action_unblock():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        unblock_user(conn, uid, target_id)
    return _json_or_redirect(data={"unblocked": True}, redirect_url=url_for("profile_bp.profile_view"))


@profile_bp.route("/action/share", methods=["POST"])
def action_share():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT username FROM users WHERE id = %s", (target_id,))
            row = cur.fetchone()
    if not row:
        return _json_or_redirect(error="Profile not found.", status=404)
    share_url = url_for("profile_bp.profile_public", username=row[0], _external=True)
    return _json_or_redirect(data={"share_url": share_url})


# ---------------------------------------------------------------------------
# 3. PRIVACY / SECURITY API ROUTES
# ---------------------------------------------------------------------------

@profile_bp.route("/privacy/update", methods=["POST"])
def privacy_update():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    if not _rate_check("privacy_update", 10, 60):
        return _json_or_redirect(error="Too many requests.")
    with _db() as conn:
        old_privacy = get_privacy(conn, uid)
        data = {}
        for k in ["show_age", "show_location", "show_online_status", "show_last_active",
                   "show_profile_views", "show_premium_badge", "show_verified_badge",
                   "searchable", "discoverable", "allow_messages"]:
            if k in request.form:
                if k == "allow_messages":
                    data[k] = request.form[k].strip()
                else:
                    data[k] = request.form.get(k) == "on"
        if data:
            update_privacy(conn, uid, data)
        v2_data = {}
        for k in [
            "profile_visibility", "online_status_vis", "last_seen_vis",
            "distance_vis", "age_vis", "dob_vis", "photos_vis", "videos_vis",
            "stories_vis", "voice_intro_vis", "phone_vis", "email_vis",
            "social_links_vis", "read_receipts_vis", "employer_vis",
            "school_vis", "religion_vis", "travel_details_vis", "relationship_tl_vis",
        ]:
            val = request.form.get(k, "").strip()
            if val:
                v2_data[k] = val
        if v2_data:
            update_privacy_v2(conn, uid, v2_data)
        for k in data:
            if k in old_privacy and old_privacy[k] != data[k]:
                log_privacy_audit(conn, uid, k, old_privacy[k], data[k])
    return _json_or_redirect(data={"ok": True, "message": "Privacy updated."},
                             redirect_url=url_for("profile_bp.profile_privacy"))


@profile_bp.route("/security/session/revoke", methods=["POST"])
def security_session_revoke():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    session_id = request.form.get("session_id", type=int)
    if not session_id:
        return _json_or_redirect(error="Missing session ID.")
    with _db() as conn:
        ok = revoke_session(conn, uid, session_id)
    if ok:
        with _db() as log_conn:
            log_security_event(log_conn, uid, "session_revoked",
                               ip=request.remote_addr,
                               ua=request.user_agent.string)
        return _json_or_redirect(data={"ok": True},
                                 redirect_url=url_for("profile_bp.profile_security"))
    return _json_or_redirect(error="Session not found.", status=404)


# ---------------------------------------------------------------------------
# 5. OTHER JSON API ENDPOINTS
# ---------------------------------------------------------------------------

@profile_bp.route("/api/prompt/<int:prompt_id>", methods=["DELETE"])
def api_delete_prompt(prompt_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        ok = delete_prompt(conn, uid, prompt_id)
    return jsonify({"ok": True}) if ok else (jsonify({"error": "Not found"}), 404)


@profile_bp.route("/api/prompt", methods=["POST"])
def api_upsert_prompt():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _rate_check("prompts", 30, 60):
        return jsonify({"error": "Too many changes. Try again in a minute."}), 429
    prompt_id_raw = request.form.get("prompt_id", "").strip()
    prompt_id = request.form.get("prompt_id", type=int)
    if prompt_id_raw and (prompt_id is None or prompt_id < 1):
        return jsonify({"error": "Choose a valid prompt."}), 400
    prompt_text = request.form.get("prompt_text", "").strip()
    answer = request.form.get("answer", "").strip()
    if not prompt_text or not answer:
        return jsonify({"error": "Prompt text and answer are required."}), 400
    if len(prompt_text) > 200 or len(answer) > 500:
        return jsonify({"error": "Keep the question within 200 characters and the answer within 500."}), 400
    with _db() as conn:
        # Serialize creation so simultaneous requests cannot exceed the UI limit.
        conn.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (uid,))
        if prompt_id is None and conn.execute(
            "SELECT COUNT(*) FROM profile_prompts WHERE user_id=%s", (uid,)
        ).fetchone()[0] >= 8:
            return jsonify({"error": "You can add up to 8 prompts."}), 400
        saved_id = upsert_prompt(conn, uid, prompt_id, prompt_text, answer)
    if not saved_id:
        return jsonify({"error": "Prompt not found."}), 404
    return jsonify({"ok": True, "prompt_id": saved_id})


@profile_bp.route("/api/interest/<int:interest_id>/toggle", methods=["POST"])
def api_toggle_interest(interest_id):
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        added = toggle_interest(conn, uid, interest_id)
    return jsonify({"ok": True, "added": added})


# ---------------------------------------------------------------------------
# LOCATION API
# ---------------------------------------------------------------------------

@profile_bp.route("/api/location/update", methods=["POST"])
def api_location_update():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _check_rate("location_update", 10, 60):
        return jsonify({"error": "Too many location updates."}), 429
    data = request.get_json(silent=True) or request.form
    lat = data.get("latitude")
    lng = data.get("longitude")
    if not lat or not lng:
        return jsonify({"error": "Latitude and longitude required."}), 400
    if not validate_coordinates(lat, lng):
        return jsonify({"error": "Invalid coordinate values."}), 400
    accuracy = data.get("accuracy")
    if accuracy is not None:
        try:
            accuracy = float(accuracy)
        except (TypeError, ValueError):
            accuracy = None
    source = data.get("source", "browser")[:20]
    visibility = data.get("visibility", "city")[:20]
    with _db() as conn:
        loc_id = upsert_location(conn, uid, float(lat), float(lng),
                                  accuracy=accuracy, source=source, visibility=visibility)
    if not loc_id:
        return jsonify({"error": "Failed to save location."}), 500
    try:
        geo = reverse_geocode(float(lat), float(lng))
        if geo.get("city") or geo.get("country"):
            with _db() as conn2:
                upsert_location(conn2, uid, float(lat), float(lng),
                                accuracy=accuracy, source=source, visibility=visibility,
                                city=geo.get("city"), region=geo.get("region"),
                                country=geo.get("country"), country_code=geo.get("country_code"))
    except Exception as e:
        logger.warning("Reverse geocode failed for location update: %s", e)
    return jsonify({"ok": True, "location_id": str(loc_id)})


@profile_bp.route("/api/location/current", methods=["GET"])
def api_location_current():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    with _db() as conn:
        loc = get_current_location(conn, uid)
    if not loc:
        return jsonify({"has_location": False}), 200
    return jsonify({
        "has_location": True,
        "visibility": loc.get("location_visibility"),
        "city": loc.get("city"),
        "region": loc.get("region"),
        "country": loc.get("country"),
        "accuracy_m": loc.get("accuracy_m"),
        "source": loc.get("location_source"),
        "last_updated": loc.get("last_updated"),
    })


@profile_bp.route("/api/location/remove", methods=["POST"])
def api_location_remove():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _check_rate("location_remove", 5, 60):
        return jsonify({"error": "Too many requests."}), 429
    with _db() as conn:
        ok = remove_location(conn, uid)
    return jsonify({"ok": ok})


@profile_bp.route("/api/location/visibility", methods=["POST"])
def api_location_visibility():
    uid, err = _require_auth()
    if err:
        return jsonify({"error": "Not authenticated"}), 401
    if not _check_rate("location_visibility", 10, 60):
        return jsonify({"error": "Too many requests."}), 429
    visibility = (request.get_json(silent=True) or request.form).get("visibility", "").strip()
    if visibility not in ("exact", "city", "distance", "hidden"):
        return jsonify({"error": "Invalid visibility."}), 400
    with _db() as conn:
        ok = update_visibility(conn, uid, visibility)
    return jsonify({"ok": ok})


@profile_bp.route("/action/follow-request/<uuid:request_id>/<action>", methods=["POST"])
def action_follow_request(request_id, action):
    from services.follow_service import resolve_follow_request
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required", status=401)
    destination = url_for("profile_bp.profile_connections", tab="followers")
    if action not in {"accept", "decline"}:
        return _json_or_redirect(error="Choose Accept or Decline.", status=400, redirect_url=destination)
    if not _rate_check("follow-resolve", 60, 60):
        return _json_or_redirect(error="Too many changes. Try again in a minute.", status=429, redirect_url=destination)
    with _db() as conn:
        changed, state = resolve_follow_request(conn, uid, request_id, accept=action == "accept")
    if not changed:
        return _json_or_redirect(error="This follow request is no longer available.",
                                 status=404, redirect_url=destination)
    message = "Follow request accepted." if state == "accepted" else "Follow request declined."
    return _json_or_redirect(data={"ok": True, "status": state, "message": message}, redirect_url=destination)


@profile_bp.route("/action/remove-follower", methods=["POST"])
def action_remove_follower():
    from services.follow_service import remove_follower
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required", status=401)
    target_id = request.form.get("target_id", type=int)
    destination = url_for("profile_bp.profile_connections", tab="followers")
    if not target_id:
        return _json_or_redirect(error="Choose a follower.", status=400, redirect_url=destination)
    if not _rate_check("remove-follower", 60, 60):
        return _json_or_redirect(error="Too many changes. Try again in a minute.", status=429, redirect_url=destination)
    with _db() as conn:
        changed = remove_follower(conn, uid, target_id)
    return _json_or_redirect(data={"ok": True, "removed": changed, "message": "Follower removed."},
                             redirect_url=destination)
