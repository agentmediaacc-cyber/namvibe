from __future__ import annotations

import logging

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from app import _db, _query_one, _execute
from services.matching_service import (
    get_recommendations,
    get_matches,
    get_match_preferences,
    normalize_preferences_form,
    preference_summary,
    like_user,
    pass_user,
    super_like_user,
    undo_pass,
    unmatch,
)
from services.profile_service import get_full_profile, is_account_active, is_blocked, can_share_qr, get_profile_canonical_url
from services.profile_service import get_looking_for, upsert_looking_for, get_public_profile, is_profile_visible_to
from services.profile_service import _normalize_username
from api_routes.profile_routes import _require_auth, _json_or_redirect, _rate_check

logger = logging.getLogger("namvibe.matching.routes")

matching_bp = Blueprint("matching_bp", __name__, url_prefix="/matches")


@matching_bp.before_request
def retire_legacy_matching():
    # The independent dating module is the only matching entry point.
    if request.method != 'GET' and request.method != 'HEAD':
        abort(403)
    return redirect(url_for('dating_landing'), code=303)


def _current_user_id():
    return session.get("user_id")


@matching_bp.route("")
def match_feed():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        profile = get_full_profile(conn, uid)
        recs = get_recommendations(conn, uid, limit=24)
        matches = get_matches(conn, uid, limit=12)
        prefs = get_match_preferences(conn, uid)
    return render_template(
        "matches/index.html",
        user=profile,
        recommendations=recs,
        matches=matches,
        preference_labels=preference_summary(prefs),
        preferences=prefs,
    )


@matching_bp.route("/preferences", methods=["GET", "POST"])
def match_preferences():
    uid, err = _require_auth()
    if err:
        return err
    with _db() as conn:
        if request.method == "POST":
            if not _rate_check("match_prefs", 8, 60):
                flash("Too many preference updates. Please wait.", "error")
                return redirect(url_for("matching_bp.match_preferences"))
            try:
                prefs = normalize_preferences_form(request.form)
            except ValueError as exc:
                flash(str(exc), "error")
                return redirect(url_for("matching_bp.match_preferences"))

            if prefs["min_age"] and prefs["max_age"] and prefs["min_age"] > prefs["max_age"]:
                flash("Minimum age cannot exceed maximum age.", "error")
                return redirect(url_for("matching_bp.match_preferences"))
            if prefs["min_age"] and prefs["min_age"] < 18:
                flash("Minimum age must be at least 18.", "error")
                return redirect(url_for("matching_bp.match_preferences"))
            if prefs["max_age"] and prefs["max_age"] > 99:
                flash("Maximum age looks invalid.", "error")
                return redirect(url_for("matching_bp.match_preferences"))
            if prefs["max_distance_km"] and prefs["max_distance_km"] > 5000:
                flash("Maximum distance is too large.", "error")
                return redirect(url_for("matching_bp.match_preferences"))

            upsert_looking_for(conn, uid, prefs)
            flash("Matching preferences saved.", "success")
            return redirect(url_for("matching_bp.match_preferences"))

        profile = get_full_profile(conn, uid)
        prefs = get_match_preferences(conn, uid)
    return render_template(
        "matches/preferences.html",
        user=profile,
        preferences=prefs,
        preference_labels=preference_summary(prefs),
    )


@matching_bp.route("/action/like", methods=["POST"])
def action_like():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        result = like_user(conn, uid, target_id)
    return _json_or_redirect(
        data=result,
        redirect_url=url_for("matching_bp.match_feed"),
    )


@matching_bp.route("/action/super", methods=["POST"])
def action_super():
    uid, err = _require_auth()
    if err:
        return err
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        result = super_like_user(conn, uid, target_id)
    return _json_or_redirect(
        data=result,
        redirect_url=url_for("matching_bp.match_feed"),
    )


@matching_bp.route("/action/pass", methods=["POST"])
def action_pass():
    uid, err = _require_auth()
    if err:
        return err
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        result = pass_user(conn, uid, target_id)
    return _json_or_redirect(
        data=result,
        redirect_url=url_for("matching_bp.match_feed"),
    )


@matching_bp.route("/action/undo-pass", methods=["POST"])
def action_undo_pass():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        result = undo_pass(conn, uid, target_id)
    return _json_or_redirect(
        data=result,
        redirect_url=url_for("matching_bp.match_feed"),
    )


@matching_bp.route("/action/unmatch", methods=["POST"])
def action_unmatch():
    uid, err = _require_auth()
    if err:
        return _json_or_redirect(error="Authentication required")
    target_id = request.form.get("target_id", type=int)
    if not target_id:
        return _json_or_redirect(error="Missing target")
    with _db() as conn:
        result = unmatch(conn, uid, target_id)
    return _json_or_redirect(
        data={"unmatched": result},
        redirect_url=url_for("matching_bp.match_feed"),
    )
