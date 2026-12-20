"""The public landing page and APK are first-party, bounded and testable without production data."""
from pathlib import Path
from urllib.parse import urlparse
import hashlib
import mimetypes
import pytest
ROOT=Path(__file__).resolve().parents[1]
EXPECTED='804fab03ddefec71b5f46f8756ea8c2b418976375c316e625cc0e4c61c416cd6'

def test_public_download(monkeypatch):
    from app import app
    monkeypatch.setattr(app,'_schema_readiness_state','READY',raising=False)
    with app.test_client() as c:
        page=c.get('/download/android')
        assert page.status_code==200
        assert b'Download NamVibe APK' in page.data
        assert b'https://www.namvibe.com/download/android' in page.data
        assert not page.headers.get('Location')
        apk=c.get('/download/namvibe.apk')
        assert apk.status_code==200
        assert apk.mimetype=='application/vnd.android.package-archive'
        assert 'attachment' in apk.headers['Content-Disposition']
        assert 'NamVibe-1.0.3.apk' in apk.headers['Content-Disposition']
        assert hashlib.sha256(apk.data).hexdigest()==EXPECTED
        partial=c.get('/download/namvibe.apk',headers={'Range':'bytes=0-3'})
        assert partial.status_code==206 and partial.data==b'PK\x03\x04'
        assert c.head('/download/namvibe.apk').status_code==200

@pytest.mark.parametrize('width,height',[(360,770),(1440,900)])
def test_android_page_responsive_and_copy(pw,width,height):
    from app import app
    from flask import render_template
    with app.test_request_context('/download/android'):
        html=render_template('android_download.html',apk_version='1.0.3',apk_size_kb=61)
    browser=pw.chromium.launch()
    ctx=browser.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500)
    page=ctx.new_page()
    downloads=[]
    def respond(route):
        u=urlparse(route.request.url)
        if u.path=='/download/android': return route.fulfill(body=html,content_type='text/html; charset=utf-8')
        if u.path=='/download/namvibe.apk':
            downloads.append(True)
            return route.fulfill(path=str(ROOT/'downloads/android/NamVibe-1.0.3.apk'),content_type='application/vnd.android.package-archive',headers={'Content-Disposition':'attachment; filename=NamVibe-1.0.3.apk'})
        f=ROOT/u.path.lstrip('/')
        if u.path.startswith('/static/') and f.is_file(): return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream')
        return route.fulfill(status=404,body='')
    try:
        page.route('**/*',respond);page.goto('https://offline.test/download/android')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        assert page.locator('.download-primary').is_visible()
        assert page.locator('.download-qr').is_visible()==(width>660)
        page.screenshot(path=f'/tmp/nv-android-download-{width}.png',full_page=True)
        page.get_by_role('button',name='Copy link').click()
        assert page.locator('#share-result').inner_text() in ('Download link copied.','Select and copy the download link above.')
        with page.expect_download() as d:
            page.locator('.download-primary').click()
        assert d.value.suggested_filename=='NamVibe-1.0.3.apk'
        assert hashlib.sha256(Path(d.value.path()).read_bytes()).hexdigest()==EXPECTED
        assert downloads==[True]
    finally:
        ctx.close();browser.close()
