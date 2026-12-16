"""One token per player. Only a landing square triggers a jump."""
import secrets

# Serpentine track, with disjoint jump endpoints.
JUMPS = {3:22, 7:14, 11:29, 20:38, 27:46, 32:51, 42:63, 49:68,
         56:75, 61:82, 72:91, 80:97, 17:5, 24:9, 35:16, 40:21,
         48:30, 54:34, 59:41, 67:47, 78:58, 86:65, 94:73, 99:76}
TURN = 25


class RuleError(ValueError):
    pass


def new(solo, now):
    g = dict(solo=solo, phase="waiting", turn=0, revision=0, deadline=0,
             positions=[1], rolls=[0], last=None, out=[], winner=None)
    if solo:
        start(g, now)
    return g


def start(g, now):
    g.update(phase="playing", turn=secrets.randbelow(len(g["positions"])),
             deadline=0 if g["solo"] else now+TURN)


def advance(g, now):
    for _ in g["positions"]:
        g["turn"] = (g["turn"]+1) % len(g["positions"])
        if g["turn"] not in g["out"]:
            break
    if not g["solo"] and len(g["positions"])-len(g["out"])==1:
        g.update(phase="finished", winner=g["turn"], deadline=0)
    else:
        g["deadline"] = 0 if g["solo"] else now+TURN


def roll(g, seat, now):
    if g["phase"]!="playing" or seat!=g["turn"] or seat in g["out"]:
        raise RuleError("Wait for your turn.")
    die = secrets.randbelow(6)+1
    origin = g["positions"][seat]
    landing = origin+die
    end = origin if landing>100 else JUMPS.get(landing, landing)
    g["positions"][seat] = end
    g["rolls"][seat] += 1
    g["last"] = dict(seat=seat, die=die, origin=origin, landing=landing, end=end)
    if end==100:
        g.update(phase="finished", winner=seat, deadline=0)
    else:
        advance(g, now)


def act(g, seat, action, now):
    if seat in g["out"]:
        raise RuleError("You left this match.")
    if action=="start" and g["phase"]=="waiting" and seat==0 and len(g["positions"])>=2:
        start(g, now)
    elif action=="leave" and g["phase"]=="playing" and not g["solo"]:
        g["out"].append(seat)
        if seat==g["turn"] or len(g["out"])+1==len(g["positions"]):
            advance(g, now)
    elif action in ("roll","timeout") and g["phase"]=="playing":
        expired = not g["solo"] and now>=g["deadline"]
        if action=="timeout" and not expired:
            return False
        roll(g, g["turn"] if expired else seat, now)
    else:
        raise RuleError("That action is unavailable.")
    return True
