"""Owner settings and staff address boundaries."""
import pytest
from services.owner_credentials import check_password, credential_tag
from services.registration_service import validate_email


def test_reserved_domain():
    assert not validate_email(' Test@NAMVIBE.COM ')[0]
    assert validate_email('member@example.com')[0]
    assert validate_email('member@othernamvibe.com')[0]


def test_password_limits_do_not_truncate():
    with pytest.raises(ValueError):
        check_password("short", "short")
    with pytest.raises(ValueError):
        check_password("é"*37, "é"*37)
    with pytest.raises(ValueError):
        check_password("a"*24, "a"*23)
    check_password("é"*36, "é"*36)
    assert credential_tag("key", "first") != credential_tag("key", "second")


def test_sign_in_settings_owner_only():
    from api_routes.staff_admin_routes import _owner_navigation
    from services.staff_authz_service import CAPABILITIES
    for owner in (False, True):
        groups = _owner_navigation(dict(capabilities=CAPABILITIES, is_platform_owner=owner))
        assert any(i['href']=='/admin/settings/owner' for g in groups for i in g['items']) == owner
