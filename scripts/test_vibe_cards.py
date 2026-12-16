from collections import Counter
import pytest
from services import vibe_cards as c


def game(n=3):
    g=c.new("public",0,0)
    c.start(g,n,0)
    g["turn"]=0
    return g


@pytest.mark.parametrize("n",range(2,11))
def test_round(n):
    g=game(n)
    assert len(c.deck())==108
    for j in range(n):
        data=c.view(g,j,["Test"]*n,0)
        assert not {"hands","stock","pile","match"} & data.keys()
        assert data["hand"]==g["hands"][j] and len(data["hand"])==7
    for _ in range(4000):
        assert Counter(g["stock"]+g["pile"]+sum(g["hands"],[]))==Counter(c.deck())
        c.act(g,0,"tick",g["deadline"])
        if g["phase"]=="finished":
            break
    assert not g["hands"][g["winner"]]


@pytest.mark.parametrize("face,turn", [("Skip",2),("Reverse",2),("Draw 2",2),("Pulse",1),("4",1)])
def test_specials(face,turn):
    g=game()
    g["color"]=0
    g["hands"][0]=["0"+face,"11"]
    c.act(g,0,"play",1,0,2)
    assert g["turn"]==turn
    assert g["color"]==(2 if face=="Pulse" else 0)
    assert len(g["hands"][1])==(9 if face=="Draw 2" else 7)


def test_illegal():
    g=game()
    g["color"]=0
    g["pile"]=["01"]
    g["hands"][0]=["12","3Pulse"]
    for args in [(1,"draw",1),(0,"play",1,-1),(0,"play",1,0),(0,"draw",1),(0,"play",1,1,4)]:
        with pytest.raises(c.RuleError):
            c.act(g,*args)
    assert not c.act(g,0,"tick",14)
    assert c.act(g,2,"tick",15)


def test_recycle():
    g=game()
    g.update(stock=[],pile=["13","22","08"],color=0)
    g["hands"][0]=["39"]
    c.act(g,0,"draw",1)
    assert len(g["hands"][0])==2 and g["pile"]==["08"]


def test_quit():
    g=game(2)
    c.act(g,0,"leave",1)
    assert g["winner"]==1
