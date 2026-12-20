from decimal import Decimal
import pytest
from services import business_shop as shop,business_orders as orders

@pytest.mark.parametrize("value",["0","-2","1e3","NaN","1.000","999999999","",None,"1,000.00"])
def test_invalid_money(value):
    with pytest.raises(ValueError):orders.money(value)

def test_money():
    assert orders.money("125.5")==Decimal("125.50")
    assert orders.money("99999999.99")==Decimal("99999999.99")

def test_filters():
    assert shop.filters({"region":"khomas","category":"food","kind":"product","offset":"24"})["offset"]==24
    assert shop.filters({"offers":"1"})["kind"]=="offer"
    for invalid in ({"region":"unknown"},{"category":"bad"},{"kind":"bad"},{"offset":"-1"},{"offset":"bad"},{"view":"bad"}):
        with pytest.raises(ValueError):shop.filters(invalid)

class Empty:
    def execute(self,sql,params):
        assert "d.state='published'" in sql and "c.state='published'" in sql and "p.state='published'" in sql
        assert "profile_blocked" in sql and sql.count("%s")==len(params)
        return self
    def fetchone(self):return None
    def fetchall(self):return []
def test_feed_policy():
    assert shop.product_feed(Empty(),1,region="khomas",kind="product",q="hat")==[]
    assert shop.product_detail(Empty(),2,1) is None

def test_wallet_stays_disabled():
    with pytest.raises(ValueError,match="No funds were moved"):orders.perform(None,1,2,{"action":"wallet"})

def test_guards(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,"_schema_readiness_state","READY",raising=False)
    client=mod.app.test_client()
    for url in ("/businesses/requests/1/order","/admin/business-hub/order-disputes/1"):
        assert client.post(url).status_code==403
    monkeypatch.setattr(mod,"_feed_read",lambda op:None if mod.request.path.startswith("/businesses/product/") else [])
    assert client.get("/businesses/product/999999").status_code==404
    assert client.get("/businesses?kind=invalid").status_code==400
    assert client.get("/businesses/shop-feed?region=khomas").status_code==200
    r=client.get("/businesses?region=khomas")
    assert r.status_code==200 and b"NamVibe" in r.data and b"Local Business Hub" in r.data and b"List your business" in r.data
    for template in ("shop","shop_feed","product","product_content","product_card","order_panel","order_disputes"):
        assert mod.app.jinja_env.get_template("business_hub/"+template+".html")

def test_market_header_is_compact_and_scroll_shortcuts_hidden(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,"_schema_readiness_state","READY",raising=False)
    monkeypatch.setattr(mod,"_feed_read",lambda op:[])
    r=mod.app.test_client().get("/businesses")
    assert r.status_code==200
    assert b'nv-shop-compact-header' in r.data
    assert b'data-shop-header-menu' in r.data
    assert b'data-shop-return-nav aria-label="Quick marketplace navigation" hidden' in r.data
    assert b'Discover something local. Buy directly from the business.' not in r.data
    assert b'Explore Namibia' in r.data and b'List your business' in r.data
