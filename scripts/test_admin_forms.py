"""Browser-facing admin and login regression checks."""
from flask import render_template


def test_retry_keeps_destination_and_email_without_password():
    from app import app
    with app.test_request_context('/auth/login', method='POST', data={
        'email':'member@example.test', 'next':'/admin/work-orders', 'password':'not-for-rendering'
    }):
        html = render_template('login.html')
        assert 'value="/admin/work-orders"' in html
        assert 'value="member@example.test"' in html
        assert 'not-for-rendering' not in html
        assert 'id="show-password"' in html


def test_staff_role_requires_explicit_selection():
    from app import app
    with app.test_request_context('/admin/staff/search'):
        html = render_template('admin/staff_search.html', query='test',
                               results=[dict(username='test', user_id=1, eligible=True)],
                               context=dict(is_platform_owner=True),
                               roles=[('super_admin', 'Super Admin')], role_descriptions={})
        assert 'name="role_code" required' in html
        assert 'value="" selected disabled' in html
        assert 'admin-forms.js' in html


def test_work_order_shows_description_and_unique_status():
    from app import app
    with app.test_request_context('/admin/work-orders'):
        html = render_template('admin/work_orders.html', staff=[], page=1, more=True,
                               rows=[(1,'Title','high','support','waiting',None,None,None,None,'Details here')])
        assert html.count('value="waiting"') == 1
        assert 'Details here' in html
        assert '?page=2' in html
        assert 'admin-forms.js' in html
