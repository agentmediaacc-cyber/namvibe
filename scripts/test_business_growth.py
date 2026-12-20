from datetime import date
from io import BytesIO
from PIL import Image
from werkzeug.datastructures import FileStorage
import pytest
from services import business_growth as growth

def test_photo_sanitization():
    source=BytesIO()
    Image.new("RGB",(2000,2200),"#e8bd98").save(source,"JPEG",exif=b"Exif\x00\x00")
    source.seek(0)
    data=growth.normalize_photo(FileStorage(source,filename="image.jpg"))
    with Image.open(BytesIO(data)) as image:
        assert image.format=="JPEG" and max(image.size)==1400 and not image.getexif()
    assert len(data)<=650000

@pytest.mark.parametrize("raw",[b"<svg onload=alert(1)>",b"broken",b"x"*(8*1024*1024+1)])
def test_bad_photo(raw):
    with pytest.raises(ValueError):growth.normalize_photo(FileStorage(BytesIO(raw),filename="bad.jpg"))

@pytest.mark.parametrize("form",[{},{"rating":"6","body":"valid review here","consent":"yes"},{"rating":"5","body":"short","consent":"yes"},{"rating":"5","body":"valid review here"}])
def test_invalid_review(form):
    with pytest.raises(ValueError):growth.review_fields(form)

def test_valid_review():
    assert growth.review_fields({"rating":"4","body":"Real customer experience.","consent":"yes"})==(4,"Real customer experience.")

def test_metrics_not_raw_identifiers():
    d=date(2026,12,17)
    key=growth.metric_digest("secret",d,"guest:12345")
    assert len(key)==32 and key==growth.metric_digest("secret",d,"guest:12345")
    assert key!=growth.metric_digest("secret",date(2026,12,18),"guest:12345")

class Empty:
    def execute(self,sql,params):
        assert "d.state='published'" in sql and "p.state='published'" in sql and "c.state='published'" in sql
        assert "profile_blocked" in sql and sql.count("%s")==len(params)
        return self
    def fetchone(self):return None

def test_photo_privacy_sql():
    assert growth.photo_bytes(Empty(),99,42) is None

def test_guards_and_templates(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,"_schema_readiness_state","READY",raising=False)
    client=mod.app.test_client()
    for url in ("/businesses/1/reviews","/businesses/1/engagement","/businesses/manage/catalog/1/photos","/admin/business-hub/promotion/1"):
        assert client.post(url).status_code==403
    for url in ("/businesses/manage/analytics","/businesses/manage/promotions","/businesses/manage/catalog/1/photos"):
        assert client.get(url).status_code==302
    for template in ("photos","reviews","analytics","promotions","promotion_admin","admin","detail"):
        assert mod.app.jinja_env.get_template("business_hub/"+template+".html")
