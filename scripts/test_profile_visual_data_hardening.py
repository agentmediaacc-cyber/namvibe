"""Static contracts for the focused profile visual/data-resolution pass."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_text()


def test_profile_has_one_identity_source_and_safe_name_fallback():
    base = read("templates/profile/base_profile.html")
    public = read("templates/profile/public.html")
    view = read("templates/profile/view.html")
    assert "profile_shell_header" in base
    assert "block profile_shell_header" in public
    assert "My Profile" not in view
    assert "profile.first_name if is_own" not in public
    assert "<h1 class=\"profile-hero__name\">{{ display_name }}{% if not business and profile.identity_status == 'approved'" in public


def test_profile_identity_and_empty_states_do_not_use_placeholder_fallbacks():
    public = read("templates/profile/public.html")
    post = read("templates/profile/partials/_post_card.html")
    assert "else '?'" not in public
    assert "else '?'" not in post
    assert "No posts yet." in public
    assert "No public media yet." in public
    assert "No friends to show yet." in public
    assert "profile-empty-state" in public


def test_profile_posts_use_route_resolved_identity_and_authorized_avatar():
    routes = read("api_routes/profile_routes.py")
    post = read("templates/profile/partials/_post_card.html")
    assert 'post["display_name"] = display_name' in routes
    assert 'post["avatar"] = profile.get("avatar") or ""' in routes
    assert "post.display_name or post.username" in post
    assert "media.media_url" in post
    assert "media.storage_path" not in post


def test_profile_controls_are_owner_scoped_and_media_states_are_explained():
    public = read("templates/profile/public.html")
    manager = read("templates/profile/media_manager.html")
    assert 'if is_own %}<a href="/profile/media#cover"' in public
    assert "if is_own %}<a href=\"{{ '/profile/account-type#logo' if business else first_photo_url|default('/profile/media#profile')" in public
    assert "data-copy-url=\"{{ url_for('profile_bp.profile_public', username=profile.username" in public
    assert "Profile photo · Pending review · Only you can see this" in manager
    assert "item.visibility_level != 'public'" in manager
    assert "audience_labels.get(item.visibility_level, 'Only me')" in manager
    assert "Cover photo · Pending review · Only you can see this" in manager


def test_profile_layout_has_responsive_touch_safe_contracts():
    css = read("static/css/profile-premium.css")
    assert ".profile-hero__identity" in css
    assert ".profile-hero__cover-edit" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in css
    assert "scroll-margin-top" in css
    assert ".profile-nav__tab:focus-visible" in css
    assert "profile-command-backdrop" in css
