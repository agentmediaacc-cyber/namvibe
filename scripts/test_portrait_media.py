"""Responsive and metadata-change regression tests, with synthetic media only."""
import base64
import io
import mimetypes
from pathlib import Path
from urllib.parse import urlparse
import pytest

ROOT=Path(__file__).resolve().parents[1]
SHEETS=['app','posts','guest-editions','member-app','home-stream','namvibe-player-live','home-keys','home-discovery','social-circle','pulse','profile-new','profile-premium','dating-setup','dating-social','reels','messages','live','portrait-media']

def landscape_image():
    from PIL import Image,ImageDraw
    im=Image.new('RGB',(640,360),'#e6c69b')
    d=ImageDraw.Draw(im)
    d.rectangle((0,0,150,360),fill='#176747')
    d.rectangle((490,0,640,360),fill='#785bb3')
    d.ellipse((255,110,385,240),fill='#e9913e')
    d.text((184,300),'LANDSCAPE SOURCE',fill='#16382d')
    out=io.BytesIO();im.save(out,format='PNG')
    return 'data:image/png;base64,'+base64.b64encode(out.getvalue()).decode()

@pytest.mark.parametrize('width,height',[(360,770),(768,1024),(1440,900),(770,360)])
def test_portrait_frames_for_existing_and_new_media(pw,width,height):
    src=landscape_image()
    css=''.join(f'<link rel="stylesheet" href="/static/css/{s}.css">' for s in SHEETS)
    html=f'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">{css}</head>
    <body class="social-home"><main style="max-width:680px;margin:auto;width:100%;min-width:0">
    <section class="home-feed"><article class="post-card homepage-post-card"><div class="post-card__media"><img id="feed-img" class="post-card__img" src="{src}"><video id="feed-video" data-feed-video class="post-card__video" muted controls playsinline></video></div></article></section>
    <div class="post-detail"><div class="post-detail__media"><img id="detail-img" class="post-detail__media-img" src="{src}"></div></div>
    <div class="reel-card" id="reel"><img class="reel-card__video" src="{src}"></div>
    <div class="reel-player__main" id="reel-player"><video class="reel-player__video" controls playsinline></video></div>
    <div class="post-stage"><img id="preview" src="{src}"></div> <div class="nd-portrait" id="dating"><img data-portrait src="{src}"></div> <details class="dp-photo-tile"><summary><img id="dating-library" src="{src}"></summary></details>
    <div class="profile-album-media-grid"><figure><img id="album" src="{src}"></figure></div>
    <div class="thread-shell"><div class="thread-messages"><article class="message-bubble"><img id="chat" class="chat-photo" src="{src}"></article></div></div>
    <div class="live-stage-wrap"><div class="live-stage" id="live"><div class="live-stage__video"><video></video></div></div></div>
    <dialog class="story-viewer" data-story-viewer><div class="story-viewer__chrome">Story</div><div class="story-viewer__content"><img id="story" src="{src}"><div class="story-viewer__controls"><button>Close</button></div></div></dialog>
    </main><script src="/static/js/namvibe-player.js"></script></body></html>'''
    browser=pw.chromium.launch()
    ctx=browser.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500)
    page=ctx.new_page()
    def respond(route):
        u=urlparse(route.request.url)
        if u.path=='/':return route.fulfill(body=html,content_type='text/html; charset=utf-8')
        f=ROOT/u.path.lstrip('/')
        if u.path.startswith('/static/') and f.is_file():return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream')
        return route.fulfill(status=404,body='')
    def ratio(selector):
        box=page.locator(selector).bounding_box()
        assert box and box['width']>0 and box['height']>0,selector
        return box['width']/box['height']
    try:
        page.route('**/*',respond)
        page.goto('http://offline.test/')
        page.locator('.nv-video-frame').wait_for()
        # Simulate incoming metadata from an existing wide clip; no resizing.
        page.locator('#feed-video').evaluate("""v=>{Object.defineProperty(v,'videoWidth',{value:1920,configurable:true});Object.defineProperty(v,'videoHeight',{value:1080,configurable:true});v.dispatchEvent(new Event('loadedmetadata'));}""")
        for selector in ['#feed-img','.nv-video-frame','#detail-img','#reel','#reel-player','#preview','#dating','#dating-library','#album','#chat','#live']:
            assert abs(ratio(selector)-9/16)<.025,(selector,ratio(selector),width)
        for selector in ['#feed-img','#feed-video','#detail-img','.reel-card__video','.reel-player__video','#preview','#album','#chat']:
            assert page.locator(selector).evaluate("e=>getComputedStyle(e).objectFit")=='contain',selector
        assert page.locator('.nv-video-frame').evaluate("e=>getComputedStyle(e).aspectRatio")=='9 / 16'
        # Later insertions (infinite feed) receive the same portrait frame.
        page.evaluate("""()=>{let v=document.createElement('video');v.className='post-card__video';v.dataset.feedVideo='';document.querySelector('.post-card__media').append(v);}""")
        page.locator('.nv-video-frame').last.wait_for()
        assert abs(ratio('.nv-video-frame:last-child')-9/16)<.025
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        page.locator('#feed-img').scroll_into_view_if_needed()
        page.screenshot(path=f'/tmp/nv-portrait-feed-{width}.png')
        page.locator('dialog[data-story-viewer]').evaluate('d=>d.showModal()')
        assert ratio('#story')<1.0
        assert page.locator('#story').evaluate("e=>getComputedStyle(e).objectFit")=='contain'
        page.screenshot(path=f'/tmp/nv-portrait-story-{width}.png')
        page.locator('dialog[data-story-viewer]').evaluate('d=>d.close()')
        # No native landscape fallback; simulate a browser without Fullscreen.
        page.locator('.nv-video-frame').first.evaluate("e=>Object.defineProperty(e,'requestFullscreen',{value:undefined})")
        page.locator('.nv-video-frame').first.get_by_role('button',name='Full screen').click()
        assert page.locator('.nv-portrait-expanded').count()==1
        assert ratio('.nv-portrait-expanded video')<1.0
        page.locator('.nv-portrait-expanded').get_by_role('button',name='Exit full screen').click()
        assert page.locator('.nv-portrait-expanded').count()==0
    finally:
        ctx.close();browser.close()

def test_portrait_styles_loaded_on_main_surfaces():
    for f in ['templates/home.html','templates/profile/base_profile.html','templates/profile/media_manager.html','api_routes/home_assets.py']:
        assert 'portrait-media.css' in (ROOT/f).read_text()
    player=(ROOT/'static/js/namvibe-player.js').read_text()
    assert "frame.className='nv-video-frame nv-portrait'" in player
    assert "frame.style.setProperty('--nv-ratio',v.videoWidth" not in player

def test_actual_landscape_video_plays_in_portrait(pw,tmp_path):
    import shutil,subprocess
    ffmpeg=shutil.which('ffmpeg')
    if not ffmpeg:pytest.skip('ffmpeg not installed')
    clip=tmp_path/'landscape.webm'
    subprocess.run([ffmpeg,'-hide_banner','-loglevel','error','-f','lavfi','-i','testsrc2=size=640x360:rate=12','-t','1','-c:v','libvpx','-b:v','180k','-an','-y',str(clip)],check=True,timeout=25)
    html='''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/static/css/posts.css"><link rel="stylesheet" href="/static/css/namvibe-player-live.css"><link rel="stylesheet" href="/static/css/portrait-media.css"><article class="post-card"><div class="post-card__media"><video src="/landscape.webm" data-feed-video class="post-card__video" muted playsinline preload="metadata"></video></div></article><script src="/static/js/namvibe-player.js"></script>'''
    b=pw.chromium.launch();ctx=b.new_context(viewport={'width':360,'height':770},is_mobile=True,has_touch=True);page=ctx.new_page()
    def respond(route):
        p=urlparse(route.request.url).path
        if p=='/':return route.fulfill(body=html,content_type='text/html; charset=utf-8')
        if p=='/landscape.webm':return route.fulfill(path=str(clip),content_type='video/webm')
        f=ROOT/p.lstrip('/')
        if p.startswith('/static/') and f.is_file():return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0] or 'application/octet-stream')
        return route.fulfill(status=404,body='')
    try:
        page.route('**/*',respond);page.goto('http://offline.test/')
        page.wait_for_function("document.querySelector('video').videoWidth===640")
        page.locator('.nv-video-center').click()
        page.wait_for_function("document.querySelector('video').currentTime>0")
        box=page.locator('.nv-video-frame').bounding_box()
        assert abs(box['width']/box['height']-9/16)<.025
        video_box=page.locator('video').bounding_box()
        assert abs(video_box['height']-box['height'])<2 and abs(video_box['width']-box['width'])<2
        assert page.locator('video').evaluate('v=>v.videoWidth===640 && v.videoHeight===360 && v.playsInline')
        page.screenshot(path='/tmp/nv-portrait-real-video.png')
    finally:
        ctx.close();b.close()


@pytest.mark.parametrize("width", [320, 1366])
def test_home_video_controls_and_seek(pw, tmp_path, width):
    import shutil
    import subprocess
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg not installed")
    path = tmp_path / "player.webm"
    subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
        "-i", "testsrc2=size=180x320:rate=8", "-t", "22", "-c:v", "libvpx",
        "-deadline", "realtime", "-cpu-used", "8", "-an", str(path)
    ], check=True, timeout=40)
    # Serve a seekable video without using the network or member uploads.
    media = base64.b64encode(path.read_bytes()).decode("ascii")
    browser = pw.chromium.launch()
    try:
        page = browser.new_page(viewport={"width": width, "height": 800},
                                is_mobile=width < 500, has_touch=width < 500)
        page.set_content(f'''<meta name="viewport" content="width=device-width,initial-scale=1">
          <body class="social-home"><article class="post-card homepage-post-card">
          <div class="post-card__media"><video data-feed-video playsinline muted
          class="post-card__video" src="data:video/webm;base64,{media}"></video></div></article>''')
        for name in ["posts", "namvibe-player-live", "portrait-media", "home-view"]:
            page.add_style_tag(path=str(ROOT / "static/css" / (name + ".css")))
        page.add_script_tag(path=str(ROOT / "static/js/namvibe-player.js"))
        frame = page.locator(".nv-wave-player")
        frame.locator(".nv-video-center").click()
        page.wait_for_function("document.querySelector('video').currentTime > 0")
        frame.get_by_label("Pause video").click()
        frame.get_by_label("Forward 10 seconds").click()
        assert frame.locator("video").evaluate("v=>v.currentTime") >= 10
        frame.press("ArrowLeft")
        assert frame.locator("video").evaluate("v=>v.currentTime") < 10
        frame.press("m")
        assert not frame.locator("video").evaluate("v=>v.muted")
        assert frame.locator(".nv-video-bar").evaluate("bar=>bar.scrollWidth<=bar.clientWidth")
    finally:
        browser.close()
