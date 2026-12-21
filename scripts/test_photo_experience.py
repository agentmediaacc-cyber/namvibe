import io, json, mimetypes
from pathlib import Path
from urllib.parse import urlparse
import pytest
from PIL import Image, ImageDraw, ImageChops
from services.photo_signature import signed_photo, permissions

ROOT=Path(__file__).resolve().parents[1]

def synthetic(mode='RGB'):
    image=Image.new(mode,(1200,800),'#9baed4' if mode=='RGB' else (155,174,212,120))
    d=ImageDraw.Draw(image)
    d.rectangle((0,0,300,800),fill='#36734e')
    d.rectangle((900,0,1199,800),fill='#be885a')
    d.ellipse((480,280,720,520),fill='#f3d2a1')
    raw=io.BytesIO()
    image.save(raw,'PNG')
    return raw.getvalue()

def test_signature_preserves_aspect_and_unique_code():
    raw=synthetic()
    output,mime,ext,code=signed_photo(raw,('post',7),'test-secret')
    again,_,_,second=signed_photo(raw,('post',7),'test-secret')
    _,_,_,third=signed_photo(raw,('post',8),'test-secret')
    assert code==second and code!=third and code.startswith('NV-')
    assert mime=='image/jpeg' and ext=='jpg'
    with Image.open(output) as result:
        assert result.size==(1200,800)
        assert result.getpixel((600,200))[:3]==pytest.approx((155,174,212),abs=4)
        assert result.getexif().get(34853) is None
        assert len(set(result.crop((800,720,1200,800)).getdata()))>10
    assert again.getvalue()==output.getvalue()

def test_transparent_signature_keeps_alpha_and_dimensions():
    output,mime,ext,_=signed_photo(synthetic('RGBA'),('profile','a'),'secret')
    with Image.open(output) as img:
        assert mime=='image/png' and ext=='png' and img.size==(1200,800) and img.mode=='RGBA'
        assert img.getpixel((500,200))[3]==120

def test_photo_permission_boundaries():
    assert permissions(2,1,True,True,True)==(True,True)
    assert permissions(None,1,True,True,True)==(False,True)
    assert permissions(2,1,False,True,True)==(False,False)
    assert permissions(2,1,True,False,True)==(False,False)
    assert permissions(1,1,False,False,True)==(True,False)
    assert permissions(1,1,True,True,False)==(False,True)

@pytest.mark.parametrize('width,height',[(360,760),(1366,900)])
def test_full_photo_viewer(pw,width,height):
    raw=synthetic()
    signed,_,_,_=signed_photo(raw,('post',7),'secret')
    html="""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="csrf-token" content="demo"><link rel="stylesheet" href="/static/css/posts.css"><link rel="stylesheet" href="/static/css/portrait-media.css"><link rel="stylesheet" href="/static/css/photo-experience.css"><main><article class="post-card" data-post-id="3"><div class="post-card__media"><img class="post-card__img" data-nv-photo-id="7" src="/photo.png"><img class="post-card__img" data-nv-photo-id="8" src="/photo.png"></div></article></main><script src="/static/js/photo-experience.js"></script>"""
    browser=pw.chromium.launch()
    context=browser.new_context(viewport={'width':width,'height':height},is_mobile=width<500,has_touch=width<500,accept_downloads=True)
    page=context.new_page();page.set_default_timeout(7000);liked=False;comments=[]
    def respond(route):
        nonlocal liked
        path=urlparse(route.request.url).path
        if path=='/':return route.fulfill(body=html,content_type='text/html; charset=utf-8')
        if path=='/photo.png':return route.fulfill(body=raw,content_type='image/png')
        if path=='/api/photos/post/7/download':return route.fulfill(body=signed.getvalue(),headers={'Content-Type':'image/jpeg','Content-Disposition':'attachment; filename="NamVibe-test.jpg"'})
        if path in ('/api/photos/post/7','/api/photos/post/8'):
            if route.request.method=='POST':liked=route.request.post_data_json['liked']
            return route.fulfill(json={'post_id':3,'owner':'test_creator','signed_in':True,'liked':liked,'like_count':int(liked),'comment_count':len(comments),'allow_comments':True,'preview_url':'/photo.png','download_url':'/api/photos/post/7/download','share_url':'/posts/3?photo=7'})
        if path=='/api/posts/3/comments':
            if route.request.method=='POST':comments.append({'username':'test','content':route.request.post_data_json['content']})
            return route.fulfill(json={'comments':comments})
        f=ROOT/path.lstrip('/')
        if path.startswith('/static/') and f.is_file():return route.fulfill(path=str(f),content_type=mimetypes.guess_type(str(f))[0])
        return route.fulfill(status=404)
    try:
        page.route('**/*',respond);page.goto('http://offline.test/')
        tile=page.locator('.nv-photo-tile').first;tile.wait_for()
        box=tile.bounding_box();assert abs(box['width']/box['height']-9/16)<.025
        assert page.locator('img[data-nv-photo-id="7"]').evaluate('e=>getComputedStyle(e).objectFit')=='contain'
        page.locator('img[data-nv-photo-id="7"]').click()
        viewer=page.locator('dialog.nv-photo-viewer');viewer.wait_for()
        viewer.get_by_role('button',name='Like · 0').wait_for(timeout=10000)
        assert viewer.locator('.nv-pv-stage img').evaluate('i=>i.naturalWidth')==1200
        assert viewer.locator('.nv-pv-stage img').evaluate('i=>i.naturalHeight')==800
        viewer.get_by_role('button',name='Like · 0').click()
        viewer.get_by_role('button',name='Liked · 1').wait_for()
        viewer.get_by_role('button',name='Comments · 0').click()
        viewer.get_by_role('textbox',name='Write a comment').fill('Great photo!')
        viewer.get_by_role('button',name='Send').click()
        viewer.locator('.nv-pv-comment-list p').filter(has_text='Great photo!').wait_for()
        assert viewer.get_by_role('link',name='Reuse').get_attribute('href')=='/posts/composer?reuse_photo=7'
        viewer.get_by_role('button',name='Comments · 1').click()
        page.screenshot(path=f'/tmp/nv-photo-viewer-{width}.png')
        with page.expect_download() as downloaded:viewer.get_by_role('link',name='Download').click()
        assert downloaded.value.suggested_filename=='NamVibe-test.jpg'
        viewer.get_by_role('button',name='Zoom photo').click()
        assert viewer.locator('.nv-pv-stage.zoomed').count()==1
        viewer.get_by_role('button',name='Zoom photo').click()
        viewer.get_by_role('button',name='Next photo').click()
        viewer.get_by_text('@test_creator · 2/2',exact=True).wait_for()
        if width < 500:
            stage = viewer.locator('.nv-pv-stage')
            stage.evaluate('''stage=>{
              const touch=x=>new Touch({identifier:1,target:stage,clientX:x,clientY:160});
              stage.dispatchEvent(new TouchEvent("touchstart",{touches:[touch(68)]}));
              stage.dispatchEvent(new TouchEvent("touchend",{changedTouches:[touch(240)],cancelable:true}));
            }''')
        else:
            page.keyboard.press('ArrowLeft')
        viewer.get_by_text('@test_creator · 1/2',exact=True).wait_for()
        viewer.get_by_role('button',name='Close photo').click()
        assert not viewer.is_visible()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
    finally:
        context.close();browser.close()

def test_real_download_route_enforces_access_and_attachment(monkeypatch):
    import app as server
    import services.photo_signature as signature
    import services.rate_limit_service as rate
    from contextlib import nullcontext
    from flask import session
    monkeypatch.setattr(server,'_db',lambda:nullcontext(object()))
    monkeypatch.setattr(signature,'post_photo',lambda conn,mid,viewer: {'download':viewer==12,'storage_path':'profiles/12/posts/test.png'} if mid==7 else None)
    monkeypatch.setattr(signature,'read_photo_bytes',lambda path:synthetic())
    monkeypatch.setattr(rate,'rate_check',lambda *a:True)
    with server.app.test_request_context('/api/photos/post/7/download'):
        assert server.api_signed_photo(7)[1]==401
        session['user_id']=13
        assert server.api_signed_photo(7)[1]==404
        session['user_id']=12
        result=server.api_signed_photo(7)
        assert result.status_code==200
        assert result.headers['Content-Disposition'].startswith('attachment;')
        assert result.headers['X-NamVibe-Photo-Code'].startswith('NV-')
        assert result.headers['Cache-Control']=='private, no-store'
        result.direct_passthrough=False
        with Image.open(io.BytesIO(result.get_data())) as img:
            assert img.size==(1200,800)

def test_reuse_caption_links_original_without_injecting_markup():
    from services.post_service import _render_content
    text=_render_content('Photo by @creator. https://www.namvibe.com/posts/12?photo=34 <script>alert(1)</script> #NamVibe')
    assert 'href="https://www.namvibe.com/posts/12?photo=34"' in text
    assert 'View original photo on NamVibe' in text
    assert 'href="/profile/@creator"' in text
    assert 'href="/posts/hashtag/NamVibe"' in text
    assert '<script>' not in text and '&lt;script&gt;' in text
