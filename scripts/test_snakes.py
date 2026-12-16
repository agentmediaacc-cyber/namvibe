from unittest.mock import patch
import pytest
from services import snakes


@pytest.mark.parametrize("landing,end",snakes.JUMPS.items())
def test_jumps(landing,end):
    g=snakes.new(True,0)
    g["positions"][0]=landing-1
    with patch.object(snakes.secrets,"randbelow",return_value=0):
        snakes.act(g,0,"roll",1)
    assert g["positions"]==[end] and g["rolls"]==[1]
    assert end not in snakes.JUMPS


def test_finish():
    g=snakes.new(True,0)
    g["positions"][0]=98
    with patch.object(snakes.secrets,"randbelow",side_effect=[4,1]):
        snakes.act(g,0,"roll",1)
        assert g["positions"]==[98]
        snakes.act(g,0,"roll",2)
    assert g["winner"]==0 and g["positions"]==[100]
    with pytest.raises(snakes.RuleError):
        snakes.act(g,0,"roll",3)


def test_table():
    g=snakes.new(False,0)
    with pytest.raises(snakes.RuleError):
        snakes.act(g,0,"start",1)
    g.update(positions=[1]*3,rolls=[0]*3)
    with pytest.raises(snakes.RuleError):
        snakes.act(g,1,"start",1)
    with patch.object(snakes.secrets,"randbelow",return_value=0):
        snakes.act(g,0,"start",2)
        assert not snakes.act(g,1,"timeout",26)
        with pytest.raises(snakes.RuleError):
            snakes.act(g,2,"roll",5)
        snakes.act(g,2,"timeout",27)
        assert g["positions"]==[2,1,1] and g["turn"]==1
        snakes.act(g,1,"leave",28)
        assert g["turn"]==2
        snakes.act(g,0,"leave",29)
        assert g["winner"]==2


def battle(n=10):
    g=snakes.new(False,0,True)
    g.update(positions=[1]*n,rolls=[0]*n)
    with patch.object(snakes.secrets,"randbelow",return_value=0):
        snakes.act(g,0,"start",0)
    return g


def throw(g,d):
    with patch.object(snakes.secrets,"randbelow",return_value=d-1):
        snakes.act(g,g["turn"],"roll",1)


def test_ten_player_rotation_and_final_rounds():
    g=battle()
    for i in range(10):
        assert g["turn"]==i
        throw(g,2)
    assert g["points"]==[35]*10
    g["positions"][0]=98
    g["points"][8]=999
    throw(g,2)
    assert g["points"][0]==345 and g["remaining"]==[0]+[3]*9
    for _ in range(3):
        for i in range(1,10):
            assert g["turn"]==i
            throw(g,1)
    assert g["phase"]=="finished" and g["winner"]==8


def test_points_and_bonus():
    g=battle(5)
    g["positions"]=[94,98,98,98,16]
    for d in (6,2,2,2,1):
        throw(g,d)
    assert g["points"]==[340,260,210,110,-15]
    assert g["turn"]==4 and g["remaining"][4]==2
    assert not snakes.act(g,0,"timeout",15)
    assert snakes.act(g,0,"timeout",16)


def test_ranking_ties_and_departure():
    g=battle(4)
    g.update(positions=[17,18,18,17],rolls=[2,4,3,2])
    assert snakes.ranking(g)==[2,1,0,3]
    snakes.act(g,2,"leave",2)
    assert snakes.ranking(g)==[1,0,3]
