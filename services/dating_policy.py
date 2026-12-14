"""Independent dating eligibility and photo authorization policy."""
from datetime import date

def adult(birth_date, today=None):
    today = today or date.today()
    return bool(birth_date and (today.year-birth_date.year-((today.month,today.day)<(birth_date.month,birth_date.day))) >= 18)

def eligible(profile):
    return bool(profile and profile.get('active') and adult(profile.get('birth_date'))
                and all(profile.get(k) for k in ('display_name','gender','interested_in','interests','location','relationship_goal','bio','photo_key')))

def photo_allowed(visibility, *, owner=False, blocked=False, member=False, coins=0, follows=False, matched=False):
    if owner:
        return True
    if blocked:
        return False
    return {'everyone':True,'members':member,'coins':member and coins>0,
            'followers':member and follows,'matches':member and matched,'private':False}.get(visibility,False)

def chat_allowed(sender, recipient, accepted, blocked=False):
    return bool(eligible(sender) and eligible(recipient) and accepted and not blocked)
