"""Vibe Cards — server-owned deck. Only view() crosses the client boundary."""
import secrets

COLORS = ("Coral", "Sky", "Jade", "Gold")
FACES = tuple(map(str, range(10))) * 2 + ("Skip", "Reverse", "Draw 2") * 2 + ("Pulse",)
TURN = 15


class RuleError(ValueError):
    pass


def check(ok, text):
    if not ok:
        raise RuleError(text)


def deck():
    return [str(c)+face for c in range(4) for face in FACES]


def new(mode, bots, now):
    check(mode in ("ai","private","public","cup"), "Choose a table type.")
    bots = bots if mode=="ai" else 0
    check(mode!="ai" or bots in range(1,10), "Choose one to nine opponents.")
    g = dict(mode=mode,bots=bots,phase="waiting",revision=0,turn=0,deadline=0,
             out=[],again=[],round=1,event="Waiting for players",winner=None)
    if bots:
        start(g,bots+1,now)
    return g


def start(g,n,now):
    check(2<=n<=10, "Two to ten seats required.")
    cards=deck()
    secrets.SystemRandom().shuffle(cards)
    first=next(i for i,v in enumerate(cards) if v[1:].isdigit())
    top=cards.pop(first)
    g.update(phase="playing",match=secrets.token_hex(16),turn=secrets.randbelow(n),
             deadline=now+TURN,direction=1,hands=[[cards.pop() for _ in range(7)] for _ in range(n)],
             stock=cards,pile=[top],color=int(top[0]),points=[0]*n,turns=0,
             out=[],again=[],winner=None,event="Seven cards each. Match colour or symbol.")


def legal(g,i):
    if g["phase"]!="playing" or g["turn"]!=i:
        return []
    return [j for j,c in enumerate(g["hands"][i])
            if int(c[0])==g["color"] or c[1:] in ("Pulse",g["pile"][-1][1:])]


def draw(g,i,count):
    for _ in range(count):
        if not g["stock"]:
            if len(g["pile"])==1:
                break
            g["stock"],g["pile"]=g["pile"][:-1],g["pile"][-1:]
            secrets.SystemRandom().shuffle(g["stock"])
        g["hands"][i].append(g["stock"].pop())


def step(g):
    for _ in g["hands"]:
        g["turn"]=(g["turn"]+g["direction"])%len(g["hands"])
        if g["turn"] not in g["out"]:
            return


def finish(g,i):
    g.update(phase="finished",deadline=0,winner=i)
    g["points"][i]+=100


def act(g,seat,action,now,index=None,color=None):
    check(g["phase"]=="playing" and seat not in g["out"],"This round is closed.")
    if action=="leave":
        g["out"].append(seat)
        g["stock"].extend(g["hands"][seat])
        g["hands"][seat]=[]
        secrets.SystemRandom().shuffle(g["stock"])
        if g["turn"]==seat:
            step(g)
            g["deadline"]=now+TURN
        if len(g["hands"])-len(g["out"])==1:
            finish(g,g["turn"])
        g["event"]=f"Seat {seat+1} left."
        return True
    i=g["turn"]
    bot=g["bots"] and i!=0
    auto=bot or now>=g["deadline"]
    if action=="tick" and not auto:
        return False
    check(action in ("play","draw","tick"),"Unknown action.")
    check(auto or i==seat,"Wait for your turn.")
    options=legal(g,i)
    hand=g["hands"][i]
    if auto:
        action="play" if options else "draw"
        if options:
            index=secrets.choice(options)
            color=max(range(4),key=lambda c:sum(x[0]==str(c) for x in hand))
    label=f"Seat {i+1}"+(" · Auto" if auto else "")
    if action=="draw":
        check(not options,"Play a highlighted card.")
        old=len(hand)
        draw(g,i,1)
        g["event"]=label+(" drew a card" if len(hand)>old else " passed")
        step(g)
    else:
        check(type(index)==int and index in options,"Choose a playable card.")
        c=hand[index]
        face=c[1:]
        if face=="Pulse":
            check(type(color)==int and color in range(4),"Choose the next colour.")
        g["color"]=color if face=="Pulse" else int(c[0])
        g["pile"].append(hand.pop(index))
        g["points"][i]+=10 if face.isdigit() else 20
        g["event"]=f"{label} · {COLORS[int(c[0])]} {face}"
        if face=="Reverse":
            g["direction"]*=-1
        step(g)
        if face=="Draw 2":
            draw(g,g["turn"],2)
        if face in ("Draw 2","Skip") or (face=="Reverse" and len(g["hands"])-len(g["out"])==2):
            step(g)
        if not hand:
            finish(g,i)
    g["turns"]+=1
    if g["phase"]=="playing":
        g["deadline"]=now+TURN
    return True


def view(g,me,names,now):
    data={k:g[k] for k in ("phase","mode","turn","revision","deadline","out","round","event","winner","again")}
    data.update(names=names,me=me,now=now,bot=bool(g["bots"] and g["turn"]))
    if g["phase"]!="waiting":
        data.update(counts=list(map(len,g["hands"])),hand=g["hands"][me],top=g["pile"][-1],
                    legal=legal(g,me),color=g["color"],points=g["points"],direction=g["direction"])
    if g.get("reaction"):
        data["reaction"]=g["reaction"]
    return data
