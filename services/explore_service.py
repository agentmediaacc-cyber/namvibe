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


def member_cards(conn, rows):
    """Use the same ID approval, expiry and privacy rules as public profiles."""
    if not rows:
        return []
    flags = conn.execute("""
        SELECT u.id,
          ((NULLIF(u.avatar,'') IS NOT NULL AND NOT EXISTS (
              SELECT FROM profile_media prev WHERE prev.user_id=u.id AND prev.media_type='profile_photo'
          )) OR EXISTS (
              SELECT FROM profile_media m WHERE m.user_id=u.id
              AND m.media_type='profile_photo' AND m.is_primary AND m.is_visible
              AND m.moderation_status='approved' AND COALESCE(m.visibility_level,'public') NOT IN ('nobody','private')
              AND (m.storage_bucket IS DISTINCT FROM 'namvibe_private' OR m.review_status='approved'))),
          EXISTS (SELECT FROM staff_accounts s WHERE s.user_id=u.id
                  AND s.status='active' AND s.role_code='support'),
          COALESCE(pp.show_verified_badge,true) AND EXISTS (
              SELECT FROM profile_verification v WHERE v.user_id=u.id
              AND v.verification_type='government_id' AND v.provider='namvibe_admin'
              AND v.status='approved' AND v.reviewed_by<>v.user_id
              AND v.reviewed_at IS NOT NULL AND (v.expires_at IS NULL OR v.expires_at>now())), u.account_type, u.business_name
        FROM users u LEFT JOIN profile_privacy pp ON pp.user_id=u.id
        WHERE u.id=ANY(%s)""", ([r[0] for r in rows],)).fetchall()
    labels = {uid:(photo,support,verified,kind,business) for uid,photo,support,verified,kind,business in flags}
    cards = []
    for uid,username,name,_ in rows:
        if uid not in labels:
            continue
        photo,support,verified,kind,business = labels[uid]
        label = 'Support' if support else ('Business' if kind=='business' else 'Public')
        cards.append(dict(id=uid,username=username,name=business if kind=='business' else name,
                          member_type=label,account_type=kind,verified=verified and kind=='personal',
                          avatar=f'/api/explore/avatar/{uid}' if photo else None))
    return cards
