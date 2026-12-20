"""Bounded, privacy-aware homepage recommendations and daily questions."""
from datetime import datetime
from zoneinfo import ZoneInfo

from services.discovery_policy import HOME_MEMBER_SQL, public_account_sql, feed_avatar_sql
from services.post_service import _collection_visibility_clause

QUESTIONS = (
    ("What's your perfect weekend vibe?", ("Road trip", "Braai with friends", "Music & dancing", "Relax at home")),
    ("What would you like to see more of on NamVibe?", ("Local music", "Travel & places", "Games & challenges", "Community stories")),
    ("Which talent would you most enjoy sharing?", ("Music", "Photography", "Cooking", "Comedy")),
    ("What's your favourite way to connect?", ("Chat with friends", "Meet new people", "Play games", "Share stories")),
    ("What's your Namibia travel vibe?", ("Coast", "Desert", "Rivers & wildlife", "City adventures")),
    ("What makes your Friday special?", ("Good music", "Friends & family", "Dressing up", "Quiet time")),
    ("What would you join on NamVibe?", ("Photo challenge", "Music challenge", "Game night", "Local discussion")),
)

def local_day():
    return datetime.now(ZoneInfo("Africa/Windhoek")).date()

def question_for(day):
    return QUESTIONS[day.toordinal() % len(QUESTIONS)]

def rank_home_posts(posts, mode):
    """Rank only the already-authorized cursor window; never change its membership."""
    if mode in ("following", "friends"):
        return posts
    def score(item):
        index, p = item
        affinity = int(p.get("home_affinity") or 0)
        engagement = min(12, int(p.get("like_count") or 0) + 2 * int(p.get("comment_count") or 0))
        return affinity + engagement * .15 - index * .3
    return [p for _, p in sorted(enumerate(posts), key=score, reverse=True)]

def poll_data(conn, uid=None, day=None):
    day = day or local_day()
    question, options = question_for(day)
    rows = conn.execute("""SELECT option_index, COUNT(*) FROM home_daily_vibe_votes
        WHERE vote_day=%s GROUP BY option_index""", (day,)).fetchall()
    counts = [0] * len(options)
    for idx, count in rows:
        counts[idx] = count
    selected = None
    if uid is not None:
        row = conn.execute("""SELECT option_index FROM home_daily_vibe_votes
            WHERE vote_day=%s AND user_id=%s""", (day, uid)).fetchone()
        if row:
            selected = row[0]
    return dict(day=day.isoformat(), question=question, options=list(options),
                counts=counts, total=sum(counts), selected=selected, can_vote=uid is not None)

def vote(conn, uid, payload):
    day = local_day()
    if not isinstance(payload, dict) or type(payload.get("choice")) is not int:
        raise ValueError("Choose an option")
    if payload.get("day") != day.isoformat():
        raise ValueError("Today's question has changed. Refresh to vote.")
    choice = payload["choice"]
    if not 0 <= choice < len(question_for(day)[1]):
        raise ValueError("Choose an option")
    conn.execute("""INSERT INTO home_daily_vibe_votes(vote_day,user_id,option_index)
        VALUES(%s,%s,%s) ON CONFLICT(vote_day,user_id)
        DO UPDATE SET option_index=EXCLUDED.option_index,updated_at=NOW()""", (day, uid, choice))
    return poll_data(conn, uid, day)

def trending(conn, viewer=None):
    visibility, params = _collection_visibility_clause(None, searchable=True)
    if viewer is not None:
        visibility += """ AND NOT EXISTS (SELECT 1 FROM profile_blocked pb
            WHERE (pb.blocker_id=%s AND pb.blocked_id=p.user_id)
               OR (pb.blocker_id=p.user_id AND pb.blocked_id=%s))
            AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h
                WHERE h.user_id=%s AND h.post_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM home_feed_preferences h JOIN posts hp ON hp.id=h.post_id
                WHERE h.user_id=%s AND h.reason='not_interested' AND hp.user_id=p.user_id
                  AND h.created_at>NOW()-interval '7 days')"""
        params += [viewer] * 4
    rows = conn.execute(f"""WITH candidates AS (
        SELECT p.id,p.created_at,LEFT(COALESCE(p.content,''),110) AS excerpt,u.username
        FROM posts p JOIN users u ON u.id=p.user_id
        WHERE p.created_at>NOW()-interval '7 days' AND p.deleted_at IS NULL
          AND NOT p.is_draft AND NOT p.is_archived AND NOT p.is_scheduled
          AND p.moderation_status='approved' AND ({visibility}) AND {HOME_MEMBER_SQL}
        ORDER BY p.created_at DESC,p.id DESC LIMIT 100
    ), scored AS (
        SELECT c.*, (SELECT COUNT(*) FROM (
              SELECT pl.user_id FROM post_likes pl WHERE pl.post_id=c.id AND pl.created_at>NOW()-interval '7 days'
              UNION SELECT pr.user_id FROM post_reactions pr WHERE pr.post_id=c.id AND pr.created_at>NOW()-interval '7 days'
            ) reactions) AS reactions,
            (SELECT COUNT(*) FROM post_comments pc WHERE pc.post_id=c.id
                AND pc.created_at>NOW()-interval '7 days' AND pc.deleted_at IS NULL
                AND pc.moderation_status='approved') AS comments
        FROM candidates c
    ) SELECT id,excerpt,username,reactions,comments FROM scored
      WHERE reactions+comments>0 ORDER BY reactions+2*comments DESC,created_at DESC,id DESC LIMIT 3""", params).fetchall()
    return [dict(id=r[0], excerpt=r[1].strip() or "Photo, video or community post", username=r[2],
                 reactions=r[3], comments=r[4]) for r in rows]

def suggestions(conn, uid):
    rows = conn.execute(f"""WITH mine AS (
        SELECT CASE WHEN user_one=%s THEN user_two ELSE user_one END AS friend
        FROM friends WHERE user_one=%s OR user_two=%s
    ), mutual AS (
        SELECT CASE WHEN f.user_one=m.friend THEN f.user_two ELSE f.user_one END AS candidate,
               COUNT(DISTINCT m.friend) AS score
        FROM mine m JOIN friends f ON f.user_one=m.friend OR f.user_two=m.friend
        GROUP BY 1
    )
    SELECT u.username,COALESCE(NULLIF(TRIM(u.first_name),''),u.username),
           {feed_avatar_sql(guest=True)} AS avatar
    FROM users u LEFT JOIN mutual m ON m.candidate=u.id
    LEFT JOIN profile_core pc ON pc.user_id=u.id
    WHERE u.id<>%s AND u.username<>'' AND {public_account_sql('u')} AND {HOME_MEMBER_SQL}
      AND COALESCE(pc.profile_status,'active')='active'
      AND COALESCE((SELECT p.profile_visibility FROM profile_privacy_v2 p WHERE p.user_id=u.id),'public') IN ('public','members')
      AND NOT EXISTS (SELECT 1 FROM profile_privacy p WHERE p.user_id=u.id AND (NOT p.discoverable OR NOT p.searchable))
      AND NOT EXISTS (SELECT 1 FROM profile_moderation p WHERE p.user_id=u.id AND p.account_status NOT IN ('active','under_review'))
      AND NOT EXISTS (SELECT 1 FROM profile_blocked b WHERE (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocked_id=%s AND b.blocker_id=u.id))
      AND NOT EXISTS (SELECT 1 FROM mine WHERE friend=u.id)
      AND NOT EXISTS (SELECT 1 FROM profile_follows f WHERE f.follower_id=%s AND f.following_id=u.id)
      AND NOT EXISTS (SELECT 1 FROM friend_requests f WHERE f.status='pending'
          AND ((f.sender_id=%s AND f.receiver_id=u.id) OR (f.receiver_id=%s AND f.sender_id=u.id)))
    ORDER BY COALESCE(m.score,0) DESC,u.verified DESC NULLS LAST,u.created_at DESC,u.id DESC LIMIT 6""", [uid]*9).fetchall()
    return [dict(username=r[0], name=r[1], avatar=r[2]) for r in rows]
