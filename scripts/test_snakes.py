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
