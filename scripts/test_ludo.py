from unittest.mock import patch

import pytest

from services import ludo


def table(count=2,pieces=1):
    g=ludo.new_game(pieces)
    with patch.object(ludo.secrets,"randbelow",return_value=0):
        ludo.start(g,count,10)
    return g


def roll(g,n):
    with patch.object(ludo.secrets,"randbelow",return_value=n-1):
        ludo.play(g,g["turn"],"roll",None,11)


def test_six_opens_and_rewards_another_turn():
    g=table()
    roll(g,5)
    assert g["turn"]==1 and not ludo.legal(g)
    roll(g,6)
    with pytest.raises(ludo.RuleError):
        roll(g,6)
    assert ludo.legal(g)==[0]
    ludo.play(g,1,"move",0,12)
    assert g["positions"]==[[-1],[0]] and g["turn"]==1


@pytest.mark.parametrize("target,caught",[(8,False),(13,False),(26,False),(34,False),(45,True),(50,True)])
def test_capture_across_relative_tracks(target,caught):
    g=table(4)
    g["positions"][0]=[target-1]
    g["positions"][1]=[(target-26)%52]
    roll(g,1)
    ludo.play(g,0,"move",0,12)
    assert (g["positions"][1][0]==-1) is caught


def test_home_lane_is_private_and_exact():
    g=table()
    g["positions"]=[[50],[26]]
    roll(g,2)
    ludo.play(g,0,"move",0,13)
    assert g["positions"]==[[52],[26]]
    g["turn"]=0
    roll(g,5)
    assert g["turn"]==1
    g["turn"]=0
    roll(g,4)
    ludo.play(g,0,"move",0,15)
    assert g["phase"]=="finished" and g["winner"]==0


def test_classic_requires_four_finishes():
    g=table(3,4)
    g["positions"][0]=[56,55,54,-1]
    roll(g,1)
    assert ludo.legal(g)==[1,2]
    for bad in [-1,0,3,4,None]:
        with pytest.raises(ludo.RuleError):
            ludo.play(g,0,"move",bad,12)
    ludo.play(g,0,"move",1,12)
    assert g["phase"]=="playing"


def test_timeout_plays_without_removing_seat():
    g=table(3,4)
    assert not ludo.timeout(g,24)
    with patch.object(ludo.secrets,"randbelow",return_value=5):
        assert ludo.timeout(g,25)
    assert g["turn"]==0 and g["positions"][0].count(0)==1
    assert not ludo.timeout(g,25)
    with patch.object(ludo.secrets,"randbelow",return_value=2):
        assert ludo.timeout(g,40)
    assert 3 in g["positions"][0] and g["turn"]==1 and not g["out"]
    ludo.forfeit(g,2,41)
    assert g["out"]==[2]


def test_timeout_keeps_roll():
    g=table(2,4)
    roll(g,6)
    with patch.object(ludo.secrets,"randbelow",side_effect=AssertionError):
        assert ludo.timeout(g,g["deadline"])
    assert g["positions"][0].count(0)==1 and not g["die"]


@pytest.mark.parametrize("d",range(1,7))
@pytest.mark.parametrize("count",range(1,5))
def test_human_single_token(d,count):
    g=table(2,4)
    g["positions"][0]=[0]*count+[-1]*(4-count)
    with patch.object(ludo.secrets,"randbelow",return_value=d-1):
        ludo.human_play(g,0,"roll",None,12)
    if count==1 and d<6:
        assert g["positions"][0][0]==d and g["turn"]==1 and not g["die"]
    else:
        assert g["die"]==d and g["turn"]==0


def test_auto_exact_finish_and_overshoot():
    g=table(2,4)
    g["positions"][0]=[56,55,56,56]
    with patch.object(ludo.secrets,"randbelow",side_effect=[1,0]):
        ludo.human_play(g,0,"roll",None,11)
        assert g["turn"]==1 and g["positions"][0][1]==55
        g["turn"]=0
        ludo.human_play(g,0,"roll",None,12)
    assert g["winner"]==0


def test_wrong_player_cannot_roll():
    with pytest.raises(ludo.RuleError):
        ludo.play(table(),1,"roll",None,10)


@pytest.mark.parametrize("count",[2,3,4])
def test_random_games_terminate(count):
    import random
    rng=random.Random(count)
    g=table(count,4)
    with patch.object(ludo.secrets,"randbelow",side_effect=rng.randrange):
        for now in range(3000):
            if g["phase"]=="finished":
                break
            ludo.play(g,g["turn"],"roll",None,now)
            if g["die"]:
                ludo.play(g,g["turn"],"move",rng.choice(ludo.legal(g)),now)
    assert g["winner"] is not None and g["positions"][g["winner"]]==[56]*4

@pytest.mark.parametrize("count",[1,2,3])
@pytest.mark.parametrize("level",["easy","smart","expert"])
def test_solo_completion(count,level):
    import random
    rng=random.Random(count)
    g=ludo.new_game(4)
    with patch.object(ludo.secrets,"randbelow",side_effect=rng.randrange):
        ludo.solo(g,count,level,0)
        for now in range(5000):
            if g["phase"]=="finished":
                break
            if g["turn"]:
                ludo.auto_play(g,now)
            elif g["die"]:
                ludo.play(g,0,"move",rng.choice(ludo.legal(g)),now)
            else:
                ludo.play(g,0,"roll",None,now)
    assert g["phase"]=="finished" and g["positions"][g["winner"]]==[56]*4


def test_expert_capture_and_home():
    g=ludo.new_game(4)
    ludo.solo(g,1,"expert",0)
    g.update(turn=1,die=3,positions=[[35,-1,-1,-1],[6,1,2,3]])
    assert ludo.choose(g)==0
    ludo.auto_play(g,10)
    assert g["positions"][0][0]==-1
    g.update(turn=1,die=3,positions=[[35,-1,-1,-1],[6,53,2,3]])
    assert ludo.choose(g)==1


def test_solo_seat_enforcement():
    g=ludo.new_game(1)
    for count in (0,4):
        with pytest.raises(ludo.RuleError):
            ludo.solo(g,count,"expert",0)
    with pytest.raises(ludo.RuleError):
        ludo.solo(g,1,"bad",0)
    ludo.solo(g,2,"easy",0)
    g["turn"]=0
    with pytest.raises(ludo.RuleError):
        ludo.auto_play(g,1)
    with pytest.raises(ludo.RuleError):
        ludo.auto_play(table(),1)


@pytest.mark.parametrize("seat", range(4))
@pytest.mark.parametrize("chosen", range(4))
def test_classic_player_picks_own_token(seat, chosen):
    g = table(count=4, pieces=4)
    g["turn"] = seat
    roll(g, 6)
    assert g["positions"] == [[-1]*4]*4
    assert ludo.legal(g) == [0, 1, 2, 3]
    ludo.play(g, seat, "move", chosen, 12)
    assert g["turn"] == seat
    assert g["positions"][seat] == [0 if i == chosen else -1 for i in range(4)]
    roll(g, 6)
    assert ludo.legal(g) == [0, 1, 2, 3]
    ludo.play(g, seat, "move", chosen, 14)
    assert g["positions"][seat][chosen] == 6
    roll(g, 3)
    assert ludo.legal(g) == [chosen]
    with pytest.raises(ludo.RuleError):
        ludo.play(g, seat, "move", (chosen+1)%4, 15)
