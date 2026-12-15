"""Owner-only lists. Derive membership from accepted relationships, never posts."""
from services.discovery_policy import feed_avatar_sql, PUBLIC_ACCOUNT_STATUS_SQL

RELATIONS = """
    WITH links AS (
        SELECT 'friends' AS kind, CASE WHEN user_one=%s THEN user_two ELSE user_one END AS member_id,
               created_at AS since FROM friends WHERE user_one=%s OR user_two=%s
        UNION ALL
        SELECT 'following', following_id, created_at FROM profile_follows WHERE follower_id=%s
        UNION ALL
        SELECT 'followers', follower_id, created_at FROM profile_follows WHERE following_id=%s
    ), eligible AS (
        SELECT l.kind,l.member_id,max(l.since) AS since
        FROM links l JOIN users u ON u.id=l.member_id
        WHERE u.id<>%s AND """ + PUBLIC_ACCOUNT_STATUS_SQL.format(alias='u') + """
          AND NOT EXISTS (SELECT FROM profile_moderation pm WHERE pm.user_id=u.id
              AND NOT coalesce(pm.account_status IN ('active','under_review'),false))
          AND NOT EXISTS (SELECT FROM profile_blocked b
              WHERE (b.blocker_id=%s AND b.blocked_id=u.id) OR (b.blocker_id=u.id AND b.blocked_id=%s))
        GROUP BY l.kind,l.member_id
    )
"""


def counts(db, owner):
    result = dict(friends=0, followers=0, following=0)
    result.update(db.execute(RELATIONS+"SELECT kind,count(*) FROM eligible GROUP BY kind",
                             (owner,)*8).fetchall())
    return result


def people(db, owner, tab, *, search='', limit=12, offset=0):
    if tab not in ('friends','following','followers'):
        return []
    sql = RELATIONS + """
        SELECT u.id,u.username,u.first_name,u.last_name,""" + feed_avatar_sql() + """,e.since
        FROM eligible e JOIN users u ON u.id=e.member_id
        WHERE e.kind=%s AND strpos(lower(concat_ws(' ',u.username,u.first_name,u.last_name)),lower(%s))>0
        ORDER BY e.since DESC,u.id DESC LIMIT %s OFFSET %s
    """
    rows = db.execute(sql,(owner,)*8+(tab,search.lstrip('@'),limit,offset)).fetchall()
    return [dict(id=r[0],username=r[1],first_name=r[2] or '',last_name=r[3] or '',
                 avatar=r[4] or '',since=r[5]) for r in rows]
