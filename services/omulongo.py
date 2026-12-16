"""Omulongo. Seats clockwise from South. Home arrays run bottom to top."""
import secrets
from itertools import combinations

SEATS=("South","West","North","East")
TURN=60


class RuleError(ValueError):
    pass


def check(ok,msg):
    if not ok:
        raise RuleError(msg)


def rank(c):
    return c%13+1


def new(size,bots=0):
    check(size in (2,4) and bots in (0,size-1),"Choose two or four seats.")
    return dict(size=size,bots=bots,phase="waiting",revision=0,round=1,again=[],
                event="Waiting for players",out=[],turn=0,deadline=0)


def direction(g,i):
    return "North" if g["size"]==2 and i==1 else SEATS[i]


def opening(g):
    """Resolve votes in rotation order. Only the losers can open a rematch."""
    n=g["size"]
    choices=list(range(n))
    if g.get("result"):
        a,b=[r["total"] for r in g["result"]]
        first=(g.get("opener",0)+1)%n
        choices=[(first+i)%n for i in range(n)]
        if a!=b:
            choices=[i for i in choices if i%2==int(b<a)]
    votes=g.get("votes",{})
    opener=max(choices,key=lambda i:list(votes.values()).count(i))
    return dict(choices=choices,votes=votes,opener=opener,dealer=(opener-1)%n,
                asked=g.get("asked"))


def start(g,now):
    first=opening(g)["opener"]
    deck=list(range(52))
    secrets.SystemRandom().shuffle(deck)
    n=g["size"]
    g.update(phase="playing",match=secrets.token_hex(16),turn=first,deadline=now+TURN,
             opener=first,dealer=(first-1)%n,votes={},asked=None,history=[],
             hands=[deck[i*13:i*13+13] for i in range(n)],stock=deck[13*n:],deal=1,
             homes=[[],[]],table=[],temp=[[] for _ in range(n)],last=None,
             pending=None,again=[],event=direction(g,first)+" opens the game.",result=None)


def score(homes):
    result=[]
    for i,h in enumerate(homes):
        parts=dict(aces=sum(rank(c)==1 for c in h),diamond=2*int(22 in h),
                   two=int(1 in h),spades=int(sum(c<13 for c in h)>=7),
                   most=int(len(h)>len(homes[1-i])))
        result.append(dict(**parts,total=sum(parts.values()),count=len(h)))
    return result


def next_turn(g,now):
    g["pending"]=None
    g["phase"]="playing"
    for k in range(1,g["size"]+1):
        j=(g["turn"]+k)%g["size"]
        if g["hands"][j] or g["temp"][j]:
            g.update(turn=j,deadline=now+TURN)
            return
    if g["stock"]:
        deck=g["stock"]
        g.update(stock=[],hands=[deck[:13],deck[13:]],deal=2,turn=g.get("opener",0),deadline=now+TURN,
                 event="Second deal · Homes and table carry over.")
        return
    if g["last"] is not None:
        for pile in g["table"]:
            g["homes"][g["last"]].extend(pile["cards"])
        g["table"]=[]
    g.update(phase="finished",deadline=0,result=score(g["homes"]),
             event="Last capture takes the table." if g["last"] is not None else "No captures · draw.")


def pile(cards,value,owner=None):
    return dict(cards=cards,value=value,owner=owner,
                locked=owner is not None and any(rank(c)==value for c in cards))


def indices(arr,n):
    check(isinstance(arr,list) and len(arr)<=n and all(type(x)==int and 0<=x<n for x in arr)
          and len(set(arr))==len(arr),"Choose distinct cards.")
    return arr


def park(g,i,now,order=None):
    p=g["pending"]
    check(g["phase"]=="parking" and i==p["seat"],"Wait for the capturing player.")
    cards=p["cards"]
    if order is not None:
        indices(order,52)
        check(set(order)==set(cards) and rank(order[-1])==p["value"],"Keep the captured rank on top.")
        cards=order
    g["homes"][i%2].extend(cards)
    g["last"]=i%2
    g["event"]=direction(g,i)+" parked the capture."
    next_turn(g,now)


def capture(g,i,cards,now):
    value=rank(cards[-1])
    g.update(phase="parking",deadline=now+30,pending=dict(seat=i,cards=cards,value=value),
             event=direction(g,i)+" is arranging a capture.")


def possible(g,i,v,played):
    return any(c!=played and rank(c)==v for c in g["hands"][i])


def choose_bot(g):
    i=g["turn"]
    if g["temp"][i]:
        return {"action":"settle"}
    table=g["table"]
    for c in g["hands"][i]:
        for j,t in enumerate(table):
            if t.get("held",i)==i and t["value"]==rank(c):
                return dict(action="eat",card=c,tiles=[j])
        if rank(c)<=10:
            for a,b in combinations(range(len(table)),2):
                if all(table[k]["owner"] is None for k in (a,b)) and table[a]["value"]+table[b]["value"]==rank(c):
                    return dict(action="eat",card=c,tiles=[a,b])
    for c in g["hands"][i]:
        for j,t in enumerate(table):
            v=t["value"]+rank(c)
            if t.get("held",i)==i and v<=10 and not t["locked"] and possible(g,i,v,c):
                return dict(action="build",card=c,tiles=[j])
    return dict(action="drop",card=secrets.choice(g["hands"][i]))


def hold_allowed(g):
    p=g["pending"]
    if g["size"]!=4 or g["phase"]!="parking" or not p.get("holdable"):
        return False
    return any(rank(c)==p["value"] for c in g["hands"][(p["seat"]+2)%4])


def bonus(g,i,index,now):
    home=g["homes"][1-i%2]
    v=g["table"][index]["value"]
    if home and rank(home[-1])==v:
        g.update(phase="support",deadline=now+12,pending=dict(seat=i,index=index,value=v))
    else:
        next_turn(g,now)


def act(g,seat,d,now):
    """Log only played cards, exposed cards and public table selections."""
    i=g["turn"]
    phase=g["phase"]
    check(phase in ("playing","parking","support"),"No active turn.")
    deal=g.get("deal",1)
    move=dict(d)
    auto=bool((g["bots"] and i!=0) or now>=g["deadline"])
    if phase=="parking" and d.get("action")=="hold" and now<g["deadline"]:
        auto=False
    if phase=="parking" and now<g["pending"].get("until",0) and auto:
        return False
    if phase=="playing" and auto:
        move=choose_bot(g)
    table=list(g["table"])
    home=g["homes"][1-i%2]
    exposed=home[-1] if home else None
    previous=list(g["hands"][i])
    if not _apply(g,seat,move,now):
        return False
    kind=move.get("action")
    if phase=="parking" and (kind!="hold" or auto):
        kind="park"
    if phase=="support" and (kind!="take" or auto):
        kind="end"
    if kind=="end":
        return True
    event=dict(seat=seat if kind=="hold" else i,action=kind,deal=deal,auto=auto)
    if phase=="playing":
        event["played"]=[c for c in previous if c not in g["hands"][i]]
        event["table"]=[] if kind=="settle" else [x for j in move.get("tiles",[]) for x in table[j]["cards"]]
        if kind=="double" and len(event["played"])==1:
            kind=event["action"]="rebuild"
        if kind in ("build","rebuild","support","side","remove") and g["table"]:
            event["value"]=g["table"][-1]["value"]
        if kind!="settle" and move.get("steal") is True:
            event["home"]=exposed
    elif kind=="take":
        event["home"]=exposed
    if kind=="park" and g["homes"][i%2] and g["phase"]!="finished":
        event["top"]=g["homes"][i%2][-1]
    g.setdefault("history",[]).append(event)
    return True


def _apply(g,seat,d,now):
    i=g["turn"]
    team=i%2
    phase=g["phase"]
    check(phase in ("playing","parking","support"),"No active turn.")
    action=d.get("action")
    bot=g["bots"] and i!=0
    auto=bool(bot or now>=g["deadline"])
    if phase=="parking" and action=="hold" and now<g["deadline"]:
        auto=False
    if action=="tick" and not auto:
        return False
    if phase=="parking" and action=="hold" and not auto:
        check(seat==(i+2)%4 and hold_allowed(g),"A matching numeric card is needed.")
        p=g["pending"]
        t=pile(p["cards"],p["value"],team)
        t["held"]=seat
        g["table"].append(t)
        g["event"]=direction(g,seat)+" called Hold."
        next_turn(g,now)
        return True
    check(auto or seat==i,"Wait for your turn.")
    if phase=="parking":
        check(auto or action=="park","Arrange your capture first.")
        check(auto or now>=g["pending"].get("until",0),"Wait for the capture countdown to finish.")
        park(g,i,now,None if auto else d.get("order"))
        return True
    home=g["homes"][1-team]
    table=g["table"]
    if phase=="support":
        p=g["pending"]
        if auto or action=="end":
            next_turn(g,now)
        else:
            check(action=="take" and home and rank(home[-1])==p["value"],"Only the exposed matching card can move.")
            t=table[p["index"]]
            t["cards"].append(home.pop())
            t["locked"]=True
            g["event"]=direction(g,i)+" added the exposed card."
            bonus(g,i,p["index"],now)
        return True
    hand=g["hands"][i]
    temp=g["temp"][i]
    if action=="settle":
        check(temp,"Nothing is parked beside Home.")
        g["temp"][i]=[]
        capture(g,i,temp,now)
        return True
    c=d.get("card")
    check(type(c)==int and c in hand,"Choose one card from your hand.")
    v=rank(c)
    keys=indices(d.get("tiles",[]),len(table))
    ts=[table[k] for k in keys]
    check(all(t.get("held",i)==i for t in ts),"That build is held for a partner.")
    builds=[t for t in ts if t["owner"] is not None]
    loose=[t for t in ts if t["owner"] is None]
    parts=[x for t in ts for x in t["cards"]]
    value=sum(t["value"] for t in ts)
    steal=d.get("steal",False) is True
    if action=="remove" or (action=="double" and v<=10 and sum(rank(x)==v for x in hand)==3):
        check(steal and not ts and home and rank(home[-1])==v and v<=10
              and sum(rank(x)==v for x in hand)>=2,
              "Choose a matching number and the exposed Home card.")
        action="rebuild"
    if steal:
        check(home and action in ("build","support","rebuild","double"),"Select a usable exposed card.")
    exposed=rank(home[-1]) if steal else 0
    keep=[t for k,t in enumerate(table) if k not in keys]
    extra=None
    if action=="drop":
        check(not ts and not steal,"Clear the selection to drop separately.")
        keep.append(pile([c],v))
    elif action=="eat":
        check(ts and not steal and (len(ts)==1 and value==v or
              not builds and v<=10 and value==v or all(t["value"]==v for t in ts)),
              "Match a rank or a sum of loose numbers.")
    elif action=="double":
        pair=next((x for x in hand if x!=c and rank(x)==v),None)
        check(not temp and not ts and pair is not None and exposed==v,
              "Select one of a pair and the matching Home top.")
        hand.remove(pair)
        temp.extend([home.pop(),pair,c])
        while home and rank(home[-1])==v:
            temp.insert(0,home.pop())
    elif action in ("build","support","rebuild","side"):
        check(not temp or action in ("support","side"),"Settle your temporary pile before building.")
        if action=="build":
            total=value+v+exposed
            check((ts or steal) and total<=10 and len(builds)<=1 and not any(t["locked"] for t in builds),
                  "Build up to 10. A build containing its rank cannot be raised.")
            check(possible(g,i,total,c),"You must keep the physical target rank in your hand.")
            extra=pile(parts+([home.pop()] if steal else [])+[c],total,team)
        elif action=="rebuild":
            check(not builds and v<=10 and steal and
                  (value+v==exposed or not ts and v==exposed),"Match the exposed number with your hand and loose cards.")
            check(any(rank(x)==exposed and x!=c for x in hand) or
                  (g["size"]==4 and any(rank(x)==exposed for x in g["hands"][(i+2)%4])),
                  "Your team must still hold that number.")
            extra=pile(parts+[c,home.pop()],exposed,team)
        else:
            check(len(builds)==1 and builds[0]["owner"]==team,"Choose one of your team's builds.")
            b=builds[0]
            target=b["value"]
            total=sum(t["value"] for t in loose)+exposed+(0 if action=="side" else v)
            check(total==target,"The added cards must equal your team's number.")
            if action=="side":
                check(not steal and loose,"Choose loose table cards to support while dropping.")
                keep.append(pile([c],v))
            extra=pile(parts+([home.pop()] if steal else [])+([c] if action=="support" else []),target,team)
    else:
        raise RuleError("Unknown move.")
    hand.remove(c)
    g["table"]=keep
    for t in keep:
        if t.get("held")==i:
            t.pop("held")
    g["event"]=direction(g,i)+" · "+dict(drop="Dropped",eat="Captured",double="Double beside Home",
        build="Built",support="Supported",side="Dropped and supported",rebuild="Rebuilt")[action]
    if action=="eat":
        capture(g,i,parts+[c],now)
        g["pending"]["holdable"]=v<=10 and any(t.get("held") is None for t in ts)
        g["pending"]["until"]=now+(8 if g["size"]==4 and v<=10 and (not g["bots"] or i==2) else 5)
    elif extra:
        keep.append(extra)
        g["event"]+=" "+str(extra["value"])
        bonus(g,i,len(keep)-1,now)
    else:
        next_turn(g,now)
    return True


def view(g,seat,names,now):
    state={k:g[k] for k in ("size","bots","phase","turn","event","revision","deadline","again","round")}
    state.update(me=seat,names=names,now=now,history=g.get("history",[]),
                 opener=g.get("opener",0),dealer=g.get("dealer",g["size"]-1))
    if g["phase"] in ("waiting","finished"):
        state["opening"]=opening(g)
    if g["phase"]=="waiting":
        return state
    state.update(hand=g["hands"][seat],counts=list(map(len,g["hands"])),table=g["table"],
                 homes=[dict(count=len(h),top=h[-1] if h else None) for h in g["homes"]],
                 temp=[len(t) for t in g["temp"]],deal=g["deal"],result=g["result"])
    p=g["pending"]
    if g["phase"]=="parking":
        state.update(hold=seat==(g["turn"]+2)%4 and hold_allowed(g),until=p.get("until",now))
        if p["seat"]==seat:
            state.update(arrange=p["cards"],value=p["value"])
    if g.get("reaction"):
        state["reaction"]=g["reaction"]
    return state
