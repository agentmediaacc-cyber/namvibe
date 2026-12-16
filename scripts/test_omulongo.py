import pytest
from services import omulongo as o


def game(n=4):
    g=o.new(n)
    o.start(g,0)
    return g


def play(g,action,card=None,tiles=None,**kwargs):
    return o.act(g,g["turn"],dict(action=action,card=card,tiles=tiles or [],**kwargs),10)


def test_support_and_lock():
    g=game()
    g["hands"]=[[2,4],[15,5],[3,6],[1,7]]
    play(g,"drop",2)
    play(g,"build",15,[0])
    assert g["table"][0]["value"]==6 and not g["table"][0]["locked"]
    play(g,"drop",3)
    play(g,"support",1,[0,1])
    assert len(g["table"][0]["cards"])==4
    play(g,"drop",4)
    play(g,"support",5,[0])
    assert g["table"][-1]["locked"]
    with pytest.raises(o.RuleError):
        play(g,"build",6,[1])


def test_hold_and_privacy():
    g=game()
    g["hands"]=[[2,5],[3],[18],[4]]
    g["table"]=[o.pile([15,28],6,1)]
    play(g,"eat",5,[0])
    assert o.view(g,2,[],10)["hold"]
    assert "arrange" not in o.view(g,2,[],10)
    o.act(g,2,{"action":"hold"},11)
    assert g["turn"]==1 and g["table"][0]["held"]==2
    play(g,"drop",3)
    play(g,"eat",18,[0])
    o.act(g,2,dict(action="park",order=[28,5,15,18]),20)
    assert g["homes"][0][-1]==18 and g["last"]==0
    assert o.view(g,3,[],21)["homes"][0]==dict(count=4,top=18)


def test_home_and_double():
    g=game()
    g["homes"][1]=[0,10,23]
    g["hands"][0]=[36,49,1,4]
    play(g,"double",36,steal=True)
    assert g["homes"][1]==[0] and len(g["temp"][0])==4
    g["turn"]=0
    g["table"]=[o.pile([2],3)]
    with pytest.raises(o.RuleError):
        play(g,"build",1,[0])
    play(g,"settle")
    with pytest.raises(o.RuleError):
        play(g,"park",order=[10,23])
    play(g,"park")
    assert g["turn"]==1 and len(g["homes"][0])==4


def test_recover_and_steal():
    g=game()
    g["hands"][0]=[1,5]
    g["homes"][1]=[22,31,18]
    g["table"]=[o.pile([3],4)]
    play(g,"rebuild",1,[0],steal=True)
    assert g["phase"]=="support"
    play(g,"take")
    assert g["homes"][1]==[22] and g["turn"]==1


def test_raise_and_reserve():
    g=game()
    g["table"]=[o.pile([2,15],6,1)]
    g["hands"][0]=[3]
    with pytest.raises(o.RuleError):
        play(g,"build",3,[0])
    g["hands"][0].append(9)
    play(g,"build",3,[0])
    assert g["table"][0]["value"]==10


def test_score():
    assert o.score([list(range(52)),[]])[0]["total"]==9
    assert o.score([list(range(26)),list(range(26,52))])[0]["most"]==0


@pytest.mark.parametrize("size",[2,4])
def test_games(size):
    for _ in range(25):
        g=game(size)
        for t in range(200):
            cards=g["stock"]+sum(g["hands"],[])+sum(g["homes"],[])+sum(g["temp"],[])+sum((x["cards"] for x in g["table"]),[])
            if g["phase"]=="parking":
                cards+=g["pending"]["cards"]
            assert sorted(cards)==list(range(52))
            if g["phase"]=="finished":
                break
            o.act(g,0,dict(action="tick"),g["deadline"])
        assert g["phase"]=="finished" and g["deal"]==(2 if size==2 else 1)


def test_exposed_four_plus_two_and_side_drop():
    g=game()
    g["hands"][0]=[1,12,5]
    g["homes"][1]=[22,3]
    g["table"]=[o.pile([2,15],6,0)]
    play(g,"support",1,[0],steal=True)
    assert g["homes"][1]==[22] and g["table"][0]["cards"]==[2,15,3,1]
    g["turn"]=0
    g["table"]+=[o.pile([0],1),o.pile([4],5)]
    play(g,"side",12,[0,1,2])
    assert g["table"][0]["value"]==13 and g["table"][1]["value"]==6
    assert len(g["table"][1]["cards"])==6


def test_face_pairs_and_final_capture():
    g=game(2)
    g.update(hands=[[10],[]],stock=[],table=[o.pile([23],11),o.pile([22],10)])
    play(g,"eat",10,[0])
    with pytest.raises(o.RuleError):
        play(g,"park")
    o.act(g,0,dict(action="park"),15)
    assert g["result"][0]["diamond"]==2 and g["result"][0]["count"]==3


def test_cannot_take_buried_number_or_steal_wrong_rank():
    g=game()
    g["hands"][0]=[1,5]
    g["homes"][1]=[3,22]
    g["table"]=[o.pile([2,15],6,0)]
    with pytest.raises(o.RuleError):
        play(g,"support",1,[0],steal=True)
    assert g["homes"][1]==[3,22]


def test_numeric_pair_restores_while_preserving_second_eight():
    g=game()
    g["hands"][0]=[7,20]
    g["homes"][1]=[33,46]
    play(g,"rebuild",7,steal=True)
    assert g["hands"][0]==[20] and g["table"][0]["locked"]
    play(g,"take")
    assert g["homes"][1]==[] and g["turn"]==1


@pytest.mark.parametrize("held",[[9,35],[9,35,48]])
def test_remove_one_selected_ten_to_middle(held):
    g=game()
    g["hands"][0]=held.copy()
    g["homes"][1]=[0,22]
    play(g,"remove",35,steal=True)
    assert g["hands"][0]==[c for c in held if c!=35]
    assert g["homes"][1]==[0] and not g["temp"][0]
    for viewer in range(4):
        data=o.view(g,viewer,[],11)
        assert data["table"]==[dict(value=10,owner=0,locked=True,cards=[35,22])]
        assert data["homes"][1]==dict(count=1,top=0)
    assert g["turn"]==1


def test_three_tens_cannot_accidentally_park_two():
    g=game()
    g["hands"][0]=[9,35,48]
    g["homes"][1]=[22]
    play(g,"double",9,steal=True)
    assert g["hands"][0]==[35,48] and not g["temp"][0]
    assert g["table"][0]["cards"]==[9,22]


@pytest.mark.parametrize("size", [2,4])
@pytest.mark.parametrize("loser", [0,1])
def test_loser_opens_and_dealer_last(size,loser):
    g=game(size)
    scores=[6,6]
    scores[loser]=3
    g.update(phase="finished",result=[dict(total=x) for x in scores])
    eligible=o.opening(g)["choices"]
    assert all(i%2==loser for i in eligible)
    first=eligible[-1]
    g["votes"]={"0":first}
    o.start(g,0)
    assert g["turn"]==first and g["dealer"]==(first-1)%size
    for k in range(size):
        assert g["turn"]==(first+k)%size
        play(g,"drop",g["hands"][g["turn"]][0])
    assert g["history"][-1]["seat"]==g["dealer"]


def test_two_deals_same_starter():
    g=o.new(2)
    g["votes"]={"0":1}
    o.start(g,0)
    for _ in range(26):
        play(g,"drop",g["hands"][g["turn"]][0])
    assert g["deal"]==2 and g["turn"]==1 and g["dealer"]==0
    assert len(g["history"])==26 and all(h["deal"]==1 for h in g["history"])


def test_capture_pause_and_record_privacy():
    g=game()
    g["table"]=[o.pile([2,15],6,1)]
    g["hands"][0]=[5,22]
    play(g,"eat",5,[0])
    assert g["pending"]["until"]==18
    with pytest.raises(o.RuleError):
        o.act(g,0,{"action":"park"},17)
    o.act(g,0,{"action":"park","order":[15,2,5]},18)
    for seat in range(4):
        h=o.view(g,seat,[],18)["history"]
        assert h[0]["played"]==[5] and h[0]["table"]==[2,15]
        assert h[1]["top"]==5 and "order" not in h[1]


def test_auto_move_records_actual_card():
    g=game()
    g["hands"][0]=[3]
    o.act(g,2,dict(action="tick"),60)
    assert g["history"][-1]==dict(action="drop",deal=1,auto=True,seat=0,played=[3],table=[])
