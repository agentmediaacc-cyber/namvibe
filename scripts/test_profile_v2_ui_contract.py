"""Static contracts for the Social Profile V2 command center and editors."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _read(path):
    return (ROOT / path).read_text()


def test_owner_command_center_is_grouped_and_signout_is_post_csrf():
    page = _read("templates/profile/public.html")
    assert "{% include 'profile/partials/member_drawer.html' %}" in page
    assert 'data-command-center-open' in page
    drawer = _read("templates/profile/partials/member_drawer.html")
    for heading in ("Profile", "Connections", "Messages", "Social", "Money", "Account"):
        assert f"><h3>{heading}</h3>" in drawer
    assert '<form method="POST" action="/auth/logout"' in drawer
    assert 'name="_csrf_token"' in drawer


def test_command_center_does_not_advertise_unimplemented_pages():
    html = _read("templates/profile/public.html") + _read("templates/profile/partials/member_drawer.html")
    for path in ("/premium", "/profile/friends", "/profile/auto-reply", "/profile/monetization"):
        assert path not in html
    for tab in ("friends", "requests", "followers", "following"):
        assert f"/profile/connections?tab={tab}" in html
    assert "dedicated lists are not yet available" not in html


def test_image_editor_preserves_secure_upload_endpoints():
    javascript = _read("static/js/profile-media.js")
    template = _read("templates/profile/media_manager.html")
    routes = _read("api_routes/media_routes.py")
    assert "editImageBeforeUpload" in javascript
    assert "handleFileUpload(editedFile" in javascript
    assert "media_bp.upload_media_multipart" in template
    assert 'enctype="multipart/form-data"' in template
    assert "upload_private_object" in routes
    assert "validate_media_bytes" in routes
    assert "uploadFileToSupabase" not in javascript
    assert "storagePublicUrl" not in javascript


def test_completion_uses_server_setup_progress():
    page = _read("templates/profile/public.html")
    drawer = _read("templates/profile/partials/member_drawer.html")
    source = _read("api_routes/profile_routes.py")
    assert "{% include 'profile/partials/member_drawer.html' %}" in page
    assert "setup_steps=setup_steps, setup_percent=setup_percent" in source
    assert 'data-testid="profile-completion"' in drawer
    assert "for label, done, path in setup_steps" in drawer
    assert "setup_percent" in drawer
    assert "{% if done %}" in drawer


def test_profile_uses_privacy_aware_posts_and_albums():
    source = _read("api_routes/profile_routes.py")
    assert "user_posts(db,target_id,viewer_id" in source
    assert "get_albums_for_viewer(db,target_id,viewer_id" in source
    assert "get_album_for_viewer(conn, album_id, viewer_id)" in source


def test_profile_posts_do_not_render_unresolved_storage_paths():
    partial = _read("templates/profile/partials/_post_card.html")
    assert "media.media_url or media.storage_path" not in partial
    assert "media.media_url" in partial


def test_album_mutations_remain_owner_and_csrf_protected():
    media_routes = _read("api_routes/media_routes.py")
    media_service = _read("services/media_service.py")
    assert 'methods=["PUT"]' in media_routes
    assert 'methods=["DELETE"]' in media_routes
    assert 'methods=["POST"]' in media_routes
    assert "update_album(conn, uid, album_id, data)" in media_routes
    assert "move_media_to_album(conn, uid, media_id, album_id)" in media_routes
    assert "WHERE user_id = %s AND id = %s RETURNING id" in media_service
    assert "user_id = %s AND album_id = %s" in media_service
    assert "moderation_status = 'approved'" in media_service


def test_connections_are_owner_scoped_and_message_links_are_permission_gated():
    source = _read("api_routes/profile_routes.py")
    template = _read("templates/profile/connections.html")
    assert 'def profile_connections()' in source
    assert 'uid, err = _require_auth()' in source
    assert 'request.args.get("tab", "friends")' in source
    route = source.split("def profile_connections():",1)[1].split("@profile_bp.route",1)[0]
    assert 'target=member["id"]' in route
    assert '_user_can_message(db, uid, target)[0]' in route
    assert 'member["message_allowed"] = allowed' in route
    assert "{% if item.message_allowed %}" in template


def test_album_visibility_gate_has_safe_guest_and_owner_defaults():
    from services.media_service import _album_visibility_allowed

    assert _album_visibility_allowed(None, 1, None, "public") is True
    assert _album_visibility_allowed(None, 1, None, "members") is False
    assert _album_visibility_allowed(None, 1, None, "friends") is False
    assert _album_visibility_allowed(None, 1, None, "nobody") is False
    assert _album_visibility_allowed(None, 1, 1, "nobody") is True


def test_social_profile_routes_are_registered_without_database_access():
    import os
    os.environ.setdefault("FLASK_ENV", "development")
    os.environ.setdefault("SECRET_KEY", "profile-v2-route-test")
    from app import app

    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert "/profile/connections" in rules
    assert "/profile/albums" in rules
    assert "/profile/albums/<uuid:album_id>" in rules
    assert "/profile/media/api/media/<media_id>/album" in rules
    assert "/api/posts/user/<int:target_id>" in rules
