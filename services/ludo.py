"""NamVibe Ludo. Positions are relative to the player's own starting square."""
import secrets

START = (0, 26, 13, 39)
SAFE = frozenset((0, 8, 13, 21, 26, 34, 39, 47))
HOME = 56
TURN = 15


class RuleError(ValueError):
    pass


def new_game(pieces):
    if pieces not in (1, 4):
        raise RuleError("Choose a quick or classic game.")
    return dict(phase="waiting", pieces=pieces, revision=0, messages=[], turn=0,
                die=0, last=0, winner=None, deadline=0, event="Waiting for players",
                positions=[], out=[], again=[], misses=[], victor=None)


def start(g, count, now):
    if not 2 <= count <= 4:
        raise RuleError("You need two to four players.")
    g.update(phase="playing", positions=[[-1]*g["pieces"] for _ in range(count)],
             out=[], again=[], misses=[0]*count, winner=None, last=0, die=0,
             turn=secrets.randbelow(count), deadline=now+TURN, event="Game on!", victor=None)


def legal(g):
    if not g["die"] or g["phase"]!="playing":
        return []
    d=g["die"]
    return [i for i,p in enumerate(g["positions"][g["turn"]])
            if (p==-1 and d==6) or (0<=p<HOME and p+d<=HOME)]


def finish(g,seat):
    g.update(phase="finished", winner=seat, deadline=0, die=0)


def advance(g,now,extra=False):
    count=len(g["positions"])
    g.update(die=0,deadline=now+TURN)
    if not extra:
        for _ in range(count):
            g["turn"]=(g["turn"]+1)%count
            if g["turn"] not in g["out"]:
                break
    if len(g["out"])==count-1:
        finish(g,g["turn"])


def forfeit(g,seat,now):
    if seat in g["out"]:
        return
    g["out"].append(seat)
    if seat==g["turn"]:
        advance(g,now)
    elif len(g["out"])==len(g["positions"])-1:
        finish(g,g["turn"])


def timeout(g,now):
    if g["phase"]!="playing" or now<g["deadline"]:
        return False
    seat=g["turn"]
    if g.get("bots") and seat:
        return False
    if not g["die"]:
        play(g,seat,"roll",None,now)
    if g["die"]:
        piece=secrets.choice(legal(g))
        play(g,seat,"move",piece,now)
        g["event"]=f"Token {piece+1} · "+g["event"]
    g["event"]="Auto · "+(f"Rolled {g['last']} · " if not g["event"].startswith("Rolled") else "")+g["event"]
    return True


def human_play(g,seat,action,piece,now):
    play(g,seat,action,piece,now)
    if action!="roll" or not 1<=g["die"]<=5:
        return
    active=[j for j,pos in enumerate(g["positions"][seat]) if 0<=pos<HOME]
    if len(active)==1 and active[0] in legal(g):
        j=active[0]
        play(g,seat,"move",j,now)
        g["event"]=f"Rolled {g['last']} · Token {j+1} · "+g["event"]


def play(g,seat,action,piece,now):
    if g["phase"]!="playing" or seat!=g["turn"] or seat in g["out"]:
        raise RuleError("Wait for your turn.")
    if action=="roll" and not g["die"]:
        d=secrets.randbelow(6)+1
        g.update(die=d,last=d,event=f"Rolled {d}",deadline=now+TURN)
        if not legal(g):
            g["event"]+=" · no move"
            g["misses"][seat]=0
            advance(g,now)
        return
    if action!="move" or type(piece)!=int or piece not in legal(g):
        raise RuleError("Select a highlighted piece.")
    d=g["die"]
    pos=g["positions"][seat]
    pos[piece]=0 if pos[piece]==-1 else pos[piece]+d
    dest=pos[piece]
    g["event"]=f"Moved {d}" if dest else "Out of the yard!"
    g["misses"][seat]=0
    if dest==HOME:
        g["event"]="Home!"
        if all(p==HOME for p in pos):
            finish(g,seat)
            return
    square=(dest+START[seat])%52
    if dest<=50 and square not in SAFE:
        for other,tokens in enumerate(g["positions"]):
            if other==seat or other in g["out"]:
                continue
            for i,p in enumerate(tokens):
                if 0<=p<=50 and (p+START[other])%52==square:
                    tokens[i]=-1
                    g["event"]="Capture! Back to the yard"
    advance(g,now,extra=d==6)


# AI seats only exist inside a private game. They never become user accounts.
RIVALS = ("AI Kito", "AI Nala", "AI Zuri")


def solo(g, count, level, now):
    if count not in (1,2,3) or level not in ("easy","smart","expert"):
        raise RuleError("Choose one to three AI players and a difficulty.")
    g.update(bots=count,level=level)
    start(g,count+1,now)
    g["messages"]=[[RIVALS[0],"Let’s play! 🎲"]]


def danger(g, seat, pos):
    """Count opposing pieces within a single throw behind an exposed square."""
    tile=(START[seat]+pos)%52
    if not 0<=pos<=50 or tile in SAFE:
        return 0
    count=0
    for rival,row in enumerate(g["positions"]):
        if rival==seat or rival in g["out"]:
            continue
        target=(tile-START[rival])%52
        count+=sum(0<=p<target<=50 and target-p<=6 for p in row)
    return count


def value(g, seat, piece):
    old=g["positions"][seat][piece]
    new=0 if old==-1 else old+g["die"]
    if new==HOME:
        return 200
    tile=(new+START[seat])%52
    # Kito chases captures, Nala protects pieces and Zuri pushes for home.
    attack,defence,race=((1.5,.8,1),(.9,1.6,1),(1,1,1.6))[seat-1]
    points=race*(new/5+(25 if old<51<=new else 0))
    if old<0:
        points+=22
    if tile in SAFE and new<=50:
        points+=14*defence
    elif new<=50:
        for rival,row in enumerate(g["positions"]):
            if rival!=seat and rival not in g["out"]:
                points+=attack*sum(50+p for p in row if 0<=p<=50 and (START[rival]+p)%52==tile)
    risk=12 if g["level"]=="smart" else 25
    return points+defence*risk*(danger(g,seat,old)-danger(g,seat,new))


def choose(g):
    options=legal(g)
    if not options:
        raise RuleError("No move available.")
    if g["level"]=="easy" or (g["level"]=="smart" and secrets.randbelow(6)==0):
        return secrets.choice(options)
    scores={p:value(g,g["turn"],p) for p in options}
    best=max(scores.values())
    return secrets.choice([p for p,s in scores.items() if s==best])


def auto_play(g,now):
    seat=g["turn"]
    if not g.get("bots") or not seat or g["phase"]!="playing":
        raise RuleError("It isn’t an AI turn.")
    if g["die"]:
        play(g,seat,"move",choose(g),now)
    else:
        play(g,seat,"roll",None,now)
    g["event"]=RIVALS[seat-1]+" · "+g["event"]


def react(g):
    if not g.get("bots"):
        return
    event=g["event"]
    speaker=secrets.choice(RIVALS[:g["bots"]])
    if g["phase"]=="finished":
        text="Good game! 👏" if g["winner"]==0 else "That was fun! Rematch? 🎲"
    elif "Capture!" in event:
        text=secrets.choice(("Ouch! 😅","Back to the yard!","What a move 🔥"))
    elif "Home!" in event:
        text="One more home! 👏"
    elif "Rolled 6" in event and secrets.randbelow(3)==0:
        text="Six! 🔥"
    else:
        return
    g["messages"]=(g["messages"]+[[speaker,text]])[-40:]
