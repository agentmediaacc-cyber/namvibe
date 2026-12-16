"""Role and route contracts for the NamVibe staff overview."""
from api_routes.staff_admin_routes import _owner_navigation, _QUEUES
from services.staff_authz_service import CAPABILITIES


def paths(caps, owner=False, documents=False):
    context = dict(is_platform_owner=owner, capabilities=set(caps))
    groups = _owner_navigation(context, can_review_id=documents)
    assert all(g["items"] for g in groups)
    result = [i["href"] for g in groups for i in g["items"]]
    assert len(result) == len(set(result))
    return set(result)


def test_dispatcher_only_sees_support_and_public_tools():
    assert paths({"admin.access", "support.manage"}) == {"/admin", "/admin/support", "/admin/live"}


def test_delegated_staff_cannot_see_owner_actions():
    available = paths(CAPABILITIES)
    assert not any(p.startswith(("/admin/settings", "/admin/finance", "/admin/work-orders",
                                 "/admin/system-status")) for p in available)
    assert "/admin/review/documents" not in available
    assert "/admin/review/documents" in paths(CAPABILITIES, documents=True)
    assert "/admin/review/documents" not in paths({"admin.access"}, documents=True)


def test_owner_queue_destinations_exist():
    from app import app
    adapter = app.url_map.bind("localhost")
    available = paths(CAPABILITIES, owner=True, documents=True)
    for path in available:
        adapter.match(path, method="GET")
    destinations = [q[1] for q in _QUEUES]
    assert len(set(destinations)) == len(destinations)
    assert set(destinations) <= available
    assert "/admin/member-reports" in destinations
    assert "/admin/reports" not in destinations


def test_guest_redirected_from_private_dashboard():
    from app import app
    with app.test_client() as client:
        for path in ("/admin", "/admin/member-reports", "/admin/users"):
            response = client.get(path)
            assert response.status_code == 302
            assert "/auth/login" in response.location
