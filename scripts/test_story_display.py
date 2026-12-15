from io import BytesIO
from PIL import Image
from services import story_display as display


def test_mobile_story_dimensions_and_reuse(monkeypatch):
    stream = BytesIO()
    Image.new("RGB", (1600, 1200), "orange").save(stream, "JPEG")
    reads = []
    monkeypatch.setattr(display, "ensure_private_bucket", lambda: None)
    def read(method, path, **kwargs):
        reads.append(path)
        return stream.getvalue()
    monkeypatch.setattr(display, "_request", read)
    display._cache.clear()
    data = display.screen_photo("example/story.jpg")
    with Image.open(BytesIO(data)) as preview:
        assert preview.size == (900, 675)
        assert preview.format == "WEBP"
    assert data == display.screen_photo("example/story.jpg")
    assert len(reads) == 1
    display._cache.clear()


def test_mobile_story_fallback(monkeypatch):
    monkeypatch.setattr(display, "ensure_private_bucket", lambda: None)
    monkeypatch.setattr(display, "_request", lambda *a, **kw: b"invalid")
    assert display.screen_photo("example/invalid") is None


def test_feed_preview_shared_and_authorized(tmp_path,monkeypatch):
    import app as mod
    import services.public_previews as pv
    import services.media_service as media
    monkeypatch.setenv('NAMVIBE_PRIVATE_STORAGE_ROOT',str(tmp_path))
    monkeypatch.setattr(media,'local_storage_enabled',lambda:False)
    reads=[]
    def photo(path):
        reads.append(path)
        return b'preview'
    monkeypatch.setattr(pv,'screen_photo',photo)
    access = [('image/jpeg',)]
    monkeypatch.setattr(mod,'_feed_read',lambda fn:access[0])
    with mod.app.test_request_context('/posts/attachment/123/demo.jpg?display=feed'):
        for _ in range(2):
            r=mod.post_attachment(123,'demo.jpg')
            assert r.data == b'preview'
            assert r.cache_control.no_store
        access[0]=None
        assert mod.post_attachment(123,'demo.jpg')[1]==404
    assert len(reads)==1
