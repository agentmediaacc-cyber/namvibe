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
