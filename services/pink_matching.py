"""Question order is persistent. Each answer is a 1–5 agreement rating."""
from datetime import date
from services.dating_compatibility import compatible

GOALS = ("Serious relationship", "Marriage", "Dating slowly", "Open to exploring")
TOPICS = ("Everyday life", "Communication", "Building trust", "Social life", "Plans & priorities", "Our future")
QUESTIONS = (
    "I like planning my week in advance.",
    "I prefer quiet evenings at home to going out.",
    "I enjoy starting the day early.",
    "I want regular time alone, even in a close relationship.",
    "I like cooking and eating together most days.",
    "I like checking in by message throughout the day.",
    "I prefer calls to texting for important conversations.",
    "I want to talk through disagreements the same day.",
    "I need time to think before sharing difficult feelings.",
    "Hearing affection in words matters a lot to me.",
    "I prefer to keep our relationship off social media.",
    "I want us to discuss boundaries early on.",
    "I feel closest when we do practical things for each other.",
    "I prefer to introduce a partner to family early.",
    "I like spontaneous romantic surprises.",
    "I enjoy meeting new people in big groups.",
    "I want to spend most weekends with my partner.",
    "I like taking trips with friends independently.",
    "I enjoy attending community events regularly.",
    "I want our families to be part of everyday life.",
    "I prefer saving for big goals to spending on experiences now.",
    "I like setting a shared budget for dates.",
    "I would consider relocating for a partner.",
    "I enjoy trying unfamiliar activities together.",
    "I like having a clear plan for the next five years.",
    "I want children in my future.",
    "I would like to live near extended family.",
    "I see marriage as an important goal for myself.",
    "I prefer a small town or rural home to city life.",
    "I want us to work on a shared project or business.",
)


def parse(form):
    lo, hi = (int(form.get(k, "")) for k in ("min_age", "max_age"))
    goal, area = form.get("goal"), form.get("area")
    values = [int(form.get(f"q{i}", "")) for i in range(30)]
    if not (18 <= lo <= hi <= 110 and goal in GOALS and area in ("local", "all")
            and all(1 <= v <= 5 for v in values)):
        raise ValueError
    return lo, hi, goal, area == "local", values


def age(person):
    today = date.today()
    birth = person["birth_date"]
    return today.year - birth.year - ((today.month,today.day)<(birth.month,birth.day))


def similarity(a, b):
    if not a or not b or not a["answers"] or not b["answers"] or not compatible(a,b):
        return None
    for x,y in ((a,b),(b,a)):
        if not x["min_age"] <= age(y) <= x["max_age"]:
            return None
        if x["local_only"] and x["region"] != y["region"]:
            return None
    if a["goal"] != b["goal"] and GOALS[-1] not in (a["goal"], b["goal"]):
        return None
    return round(100 * (120 - sum(abs(x-y) for x,y in zip(a["answers"],b["answers"]))) / 120)


def candidates(db, sid):
    # Fetch the whole episode in one query so ranking precedes pagination.
    result = db.execute("""SELECT e.*,u.username,d.display_name,d.birth_date,d.gender,d.interested_in,
        d.interests,d.location,d.relationship_goal,d.bio,d.photo_key,
        (d.active AND r.date_of_birth=d.birth_date AND u.account_status='verified') AS active
        FROM pink_entries e JOIN users u ON u.id=e.user_id
        LEFT JOIN dating_profiles d ON d.user_id=e.user_id
        LEFT JOIN registration_account r ON r.user_id=e.user_id
        WHERE e.show_id=%s ORDER BY e.submitted_at,e.user_id""",(sid,))
    keys = [c.name for c in result.description]
    return {row[keys.index("user_id")]:dict(zip(keys,row)) for row in result.fetchall()}


def rankings(db, sid):
    pool = candidates(db,sid)
    lead = next((x for x in pool.values() if x["role"]=="lead"),None)
    if not lead:
        return pool, {}
    uid = lead["user_id"]
    hidden = {row[0] for row in db.execute("""SELECT CASE WHEN blocker_id=%s THEN blocked_id ELSE blocker_id END
        FROM profile_blocked WHERE blocker_id=%s OR blocked_id=%s""",(uid,uid,uid))}
    return pool, {i:similarity(lead,p) for i,p in pool.items() if i!=uid and i not in hidden}
