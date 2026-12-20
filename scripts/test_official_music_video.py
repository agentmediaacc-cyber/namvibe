"""Public campaign routes and accessible templates, without production data."""
import pytest
from flask import render_template

@pytest.fixture
def campaign(monkeypatch, tmp_path):
    from app import app
    monkeypatch.setattr(app, '_schema_readiness_state', 'READY', raising=False)
    monkeypatch.setitem(app.config, 'NAMVIBE_MARKETING_MEDIA_DIR', str(tmp_path))
    root = tmp_path / 'one-namibia'
    root.mkdir()
    (root / 'full-hd.mp4').write_bytes(b'full-quality-video')
    (root / 'mobile.mp4').write_bytes(b'mobile-quality-video')
    (root / 'cover.jpg').write_bytes(b'cover')
    (root / 'credits.txt').write_text('Credit <script>safe</script>')
    return app, root

def test_public_campaign(campaign):
    app, root = campaign
    with app.test_client() as c:
        page = c.get('/campaign/one-namibia')
        assert page.status_code == 200
        assert b'One Namibia' in page.data and b'playsinline' in page.data
        assert b'&lt;script&gt;safe&lt;/script&gt;' in page.data
        assert b'/campaign/one-namibia/download.mp4' in page.data
        stream = c.get('/campaign/one-namibia/watch.mp4', headers={'Range':'bytes=0-5'})
        assert stream.status_code == 206 and stream.data == b'mobile'
        assert stream.headers['Content-Range'] == 'bytes 0-5/20'
        full = c.get('/campaign/one-namibia/download.mp4')
        assert full.status_code == 200 and full.data == b'full-quality-video'
        assert full.mimetype == 'video/mp4'
        assert 'attachment' in full.headers['Content-Disposition']
        assert 'NamVibe_One_Namibia_Official_Music_Video.mp4' in full.headers['Content-Disposition']
        assert c.head('/campaign/one-namibia/download.mp4').headers['Content-Length'] == '18'
        mobile = c.get('/campaign/one-namibia/download-mobile.mp4')
        assert mobile.data == b'mobile-quality-video'
        assert 'NamVibe_One_Namibia_Mobile.mp4' in mobile.headers['Content-Disposition']
        assert c.get('/campaign/one-namibia/cover.jpg').mimetype == 'image/jpeg'
        assert c.get('/campaign/one-namibia/credits.txt').data.startswith(b'Credit')
        (root / 'mobile.mp4').unlink()
        assert c.get('/campaign/one-namibia/watch.mp4').data == full.data
        assert c.get('/campaign/one-namibia/download-mobile.mp4').data == full.data
        (root / 'full-hd.mp4').unlink()
        assert c.get('/campaign/one-namibia/download.mp4').status_code == 503

def test_campaign_template(campaign):
    app, _ = campaign
    with app.test_request_context('/'):
        html = render_template('ads/_official_video_card.html', campaign={'id':1,'placement':'guest_home'})
        assert 'data-ad-impression="1"' in html and 'data-nv-story-open' in html
        assert 'data-story-video="/campaign/one-namibia/watch.mp4"' in html
        assert 'data-story-download="/campaign/one-namibia/download-mobile.mp4"' in html
        assert '<video' not in html  # Only the poster loads until a tap.
        assert 'data-nv-story-share' in html and 'data-nv-story-watch' in html
        for template in ('home.html','guest_editions.html','ads/promos.html','ads/dashboard.html'):
            app.jinja_env.get_template(template)

def test_pink_friday_campaign(campaign):
    app, original = campaign
    pink = original.parent / 'pink-friday'
    pink.mkdir()
    for name, content in {
        'full-hd.mp4': b'pink-full-hd-video',
        'mobile.mp4': b'pink-mobile-video',
        'cover.jpg': b'cover',
        'thumbnail.jpg': b'thumb',
        'lyrics.srt': b'Pink Friday',
        'credits.txt': b'Credit <script>safe</script>',
    }.items():
        (pink / name).write_bytes(content)
    with app.test_client() as c:
        p = c.get('/campaign/pink-friday')
        assert p.status_code == 200 and b'Keep it or pop it!' in p.data
        assert b'playsinline' in p.data and b'preload="none"' in p.data
        assert b'/campaign/pink-friday/download-mobile.mp4' in p.data
        assert b'/campaign/pink-friday/download.mp4' in p.data
        assert b'&lt;script&gt;safe&lt;/script&gt;' in p.data
        stream = c.get('/campaign/pink-friday/watch.mp4', headers={'Range':'bytes=0-3'})
        assert stream.status_code == 206 and stream.data == b'pink'
        assert stream.headers['Content-Range'] == 'bytes 0-3/17'
        full = c.get('/campaign/pink-friday/download.mp4')
        assert full.status_code == 200 and full.data == b'pink-full-hd-video'
        assert 'attachment' in full.headers['Content-Disposition']
        assert 'NamVibe_Pink_Friday_Official_Lyric_Video.mp4' in full.headers['Content-Disposition']
        mobile = c.get('/campaign/pink-friday/download-mobile.mp4')
        assert mobile.status_code == 200 and mobile.data == b'pink-mobile-video'
        assert 'NamVibe_Pink_Friday_Mobile.mp4' in mobile.headers['Content-Disposition']
        assert c.head('/campaign/pink-friday/download-mobile.mp4').headers['Content-Length'] == '17'
        assert c.get('/campaign/pink-friday/thumbnail.jpg').data == b'thumb'
        assert c.get('/campaign/pink-friday/lyrics.srt').data == b'Pink Friday'
        assert c.get('/campaign/pink-friday/credits.txt').mimetype == 'text/plain'
        assert c.get('/campaign/pink-friday/unknown').status_code == 404
        assert c.get('/campaign/one-namibia/watch.mp4').data == b'mobile-quality-video'
        (pink / 'full-hd.mp4').unlink()
        p = c.get('/campaign/pink-friday')
        assert p.status_code == 200 and b'/campaign/pink-friday/download.mp4' not in p.data
        (pink / 'mobile.mp4').unlink()
        assert c.get('/campaign/pink-friday/watch.mp4').status_code == 503

def test_two_official_campaign_cards_and_pink_page(campaign):
    app, _ = campaign
    guest_ads = [
        {'id': 31,'placement':'guest_home','destination_url':'https://www.namvibe.com/campaign/pink-friday'},
        {'id': 32,'placement':'guest_home','destination_url':'https://www.namvibe.com/campaign/one-namibia'},
        {'id': 33,'placement':'guest_home','destination_url':'https://example.org','media_type':'none','title':'Third campaign','advertiser_name':'Fixture','body':''},
    ]
    with app.test_request_context('/'):
        html = render_template('guest_editions.html', editions=[], posts=[], data={'advertisements':guest_ads}, guest_campaign_first=True)
        assert html.count('data-testid="namvibe-pink-video"') == 1
        assert html.count('data-testid="namvibe-official-video"') == 1
        assert html.count('data-ad-impression="33"') == 1
        assert 'data-open="ad-31"' not in html and 'data-open="ad-32"' not in html
        next_page = render_template('guest_editions.html', editions=[], posts=[], data={'advertisements':guest_ads}, guest_campaign_first=False)
        assert 'data-testid="namvibe-pink-video"' not in next_page
        assert 'data-testid="namvibe-official-video"' not in next_page
        pink = render_template('pink/_music_video.html')
        assert 'data-testid="pink-friday-music-video"' in pink and 'playsinline' in pink
        assert 'preload="none"' in pink and '/campaign/pink-friday/download-mobile.mp4' in pink
        assert 'data-story-lyrics="true"' in pink and 'data-nv-campaign-viewer' in pink
        assert 'data-story-video="/campaign/pink-friday/watch.mp4"' in pink
        assert html.count('class="nv-camp-story-grid"') == 1
        assert 'data-nv-campaign-viewer' not in html  # Viewer mounted by the parent homepage only.
        assert 'data-story-track=' in html and 'data-nv-story-share' in html
        assert 'nv-camp-story-grid' not in next_page
        for t in ('pink/show.html','pink/base.html','ads/pink_friday_music_video.html','home.html','ads/dashboard.html','ads/promos.html'):
            app.jinja_env.get_template(t)
