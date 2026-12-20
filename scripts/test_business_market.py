from datetime import datetime,timedelta
from decimal import Decimal
from uuid import uuid4
import pytest
from services import business_market as market

def test_appointment_time():
    now=datetime(2026,12,17,14,0,tzinfo=market.TZ)
    assert market.appointment_value("2026-12-17T15:00",now).utcoffset()==timedelta(hours=2)
    for value in ("2026-12-17T14:00","2026-12-17T15:15","2026-12-17T15:30+02:00","2028-12-17T15:00","bad"):
        with pytest.raises(ValueError):market.appointment_value(value,now)

@pytest.mark.parametrize("value",["0","21","abc",None,"1.5"])
def test_bad_quantity(value):
    with pytest.raises(ValueError):market.quantity_value(value)

def test_quantity_cart_and_exact_decimal():
    assert market.quantity_value("20")==20
    rows=[{"bid":1,"business":"Local","quantity":3,"price":Decimal("19.95"),"kind":"product","accept_requests":True},
          {"bid":1,"business":"Local","quantity":2,"price":Decimal("0.25"),"kind":"offer","accept_requests":True},
          {"bid":2,"business":"Inactive","quantity":1,"price":Decimal("9.00"),"kind":"product","accept_requests":False},
          {"bid":None,"business":None,"quantity":1,"price":None,"kind":None,"accept_requests":False}]
    groups,unavailable=market.cart_groups(rows)
    assert groups[1]["total"]==Decimal("60.35") and len(unavailable)==2

def test_key_and_note():
    key=uuid4()
    assert market.request_key(str(key))==key
    with pytest.raises(ValueError):market.request_key("wrong")
    with pytest.raises(ValueError):market.request_note("a"*501)
    with pytest.raises(ValueError):market.request_note(" ",required=True)

def test_public_guards_and_templates(monkeypatch):
    import app as mod
    monkeypatch.setattr(mod.app,"_schema_readiness_state","READY",raising=False)
    client=mod.app.test_client()
    for url in ("/businesses/saved","/businesses/cart","/businesses/requests","/businesses/manage/requests","/businesses/requests/1","/businesses/1/request/enquiry","/businesses/1/request/appointment"):
        assert client.get(url).status_code==302
    for url in ("/businesses/collection/cart","/businesses/manage/request-settings","/businesses/1/request/cart","/businesses/requests/1"):
        assert client.post(url).status_code==403
    for template in ("saved","cart","requests","new_request","request_detail","detail","manage","market_nav","item_actions"):
        assert mod.app.jinja_env.get_template("business_hub/"+template+".html")

def test_private_render(monkeypatch):
    import app as mod
    from flask import render_template
    from services.namibia_regions import REGIONS
    from services.business_hub import CATEGORIES,KINDS
    monkeypatch.setattr(mod.app,"_schema_readiness_state","READY",raising=False)
    with mod.app.test_request_context("/businesses/cart"):
        context=dict(regions=REGIONS,categories=CATEGORIES,kinds=KINDS)
        row=dict(id=2,bid=1,business="Template only",title="Catalog item",quantity=2,price=Decimal("19.95"),kind="product",accept_requests=True)
        groups,unavailable=market.cart_groups([row])
        html=render_template("business_hub/cart.html",groups=groups,unavailable=unavailable,keys={1:str(uuid4())},**context)
        assert "39.90" in html and "Send cart request" in html
