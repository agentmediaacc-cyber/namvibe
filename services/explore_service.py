"""Small search summaries. Media stays behind its original detail route."""
from services.post_service import _collection_visibility_clause


def explore_posts(conn, uid, term, kind, mode, offset):
    visibility, params = _collection_visibility_clause(uid, searchable=True)
    base = f"""FROM posts p JOIN users u ON u.id=p.user_id
        WHERE p.deleted_at IS NULL AND NOT p.is_draft AND NOT p.is_archived
        AND NOT p.is_scheduled AND p.moderation_status='approved' AND ({visibility})"""
    if kind == "hashtags" and not term:
        rows = conn.execute(f"""WITH visible AS (SELECT p.id,p.created_at {base})
            SELECT h.tag,count(DISTINCT v.id) FROM visible v
            JOIN post_hashtags ph ON ph.post_id=v.id JOIN hashtags h ON h.id=ph.hashtag_id
            GROUP BY h.tag ORDER BY count(DISTINCT v.id) DESC,max(v.created_at) DESC,h.tag
            LIMIT 21 OFFSET %s""", [*params, offset]).fetchall()
        return [dict(tag=r[0], posts=r[1]) for r in rows]

    if term:
        tag = term.lstrip("#").strip()
        if kind == "hashtags":
            base += """ AND EXISTS (SELECT FROM post_hashtags ph JOIN hashtags h
                ON h.id=ph.hashtag_id WHERE ph.post_id=p.id AND lower(h.tag)=lower(%s))"""
            params = [*params, tag]
        else:
            base += """ AND (strpos(lower(p.content),lower(%s))>0 OR EXISTS
                (SELECT FROM post_hashtags ph JOIN hashtags h ON h.id=ph.hashtag_id
                 WHERE ph.post_id=p.id AND strpos(lower(h.tag),lower(%s))>0))"""
            params = [*params, term, tag or term]
    if mode in ("photo","video"):
        base += " AND EXISTS (SELECT FROM post_media pm WHERE pm.post_id=p.id AND pm.media_type=ANY(%s))"
        params = [*params, ["photo","image"] if mode=="photo" else ["video"]]
    order = "score DESC," if mode == "popular" else ""
    rows = conn.execute(f"""SELECT p.id,u.username,left(p.content,500),
        (SELECT count(*) FROM post_likes l WHERE l.post_id=p.id) +
        (SELECT count(*) FROM post_comments c WHERE c.post_id=p.id AND c.deleted_at IS NULL) AS score,
        ARRAY(SELECT DISTINCT pm.media_type FROM post_media pm WHERE pm.post_id=p.id)
        {base} ORDER BY {order} p.created_at DESC,p.id DESC LIMIT 21 OFFSET %s""",
        [*params, offset]).fetchall()
    return [dict(id=r[0], username=r[1], content=r[2], score=r[3], media=r[4]) for r in rows]


def explore_reels(conn, uid, term, offset):
    import re
    visibility, params = _collection_visibility_clause(uid, searchable=True)
    visibility = re.sub(r"\bp\.", "r.", visibility)
    query = term.lstrip("#").strip() or term
    rows = conn.execute(f"""SELECT r.id,u.username,left(r.caption,500)
        FROM reels r JOIN users u ON u.id=r.user_id
        WHERE r.deleted_at IS NULL AND NOT r.is_draft AND NOT r.is_archived
          AND r.moderation_status='approved' AND ({visibility})
          AND (strpos(lower(coalesce(r.caption,'')),lower(%s))>0 OR EXISTS
            (SELECT FROM reel_hashtags rh JOIN hashtags h ON h.id=rh.hashtag_id
             WHERE rh.reel_id=r.id AND strpos(lower(h.tag),lower(%s))>0))
        ORDER BY r.created_at DESC,r.id DESC LIMIT 21 OFFSET %s""",
        [*params,query,query,offset]).fetchall()
    return [dict(id=r[0],username=r[1],caption=r[2]) for r in rows]
