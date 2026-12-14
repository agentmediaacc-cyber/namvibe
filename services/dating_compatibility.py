"""Compatibility based exclusively on voluntarily supplied dating preferences."""
from services.dating_policy import eligible

def compatible(a,b):
    if not eligible(a) or not eligible(b):
        return False
    return a['gender'] in b['interested_in'] and b['gender'] in a['interested_in']

def score(a,b):
    if not compatible(a,b):
        return None
    def same(key):
        x,y=a.get(key),b.get(key)
        return bool(x and y and str(x).casefold()==str(y).casefold())
    x={i.strip().casefold() for i in a['interests'] if i.strip()}
    y={i.strip().casefold() for i in b['interests'] if i.strip()}
    return round(25*same('relationship_goal')+20*len(x&y)/max(1,len(x|y))+10*same('smoking')+10*same('drinking')+20*same('wants_children')+15*same('location'))
