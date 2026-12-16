"""NamVibe Ludo. Positions are relative to the player's own starting square."""
import secrets

START = (0, 26, 13, 39)
SAFE = frozenset((0, 8, 13, 21, 26, 34, 39, 47))
HOME = 56
TURN = 60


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
    g["misses"][seat]+=1
    if g["misses"][seat]>=2:
        forfeit(g,seat,now)
        g["event"]="Player timed out and left the race"
    else:
        advance(g,now)
        g["event"]="Time’s up · turn skipped"
    return True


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
