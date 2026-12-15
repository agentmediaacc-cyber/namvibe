"""NamVibe host incentives. Only the room provider and DB clock supply evidence."""
import asyncio
import logging
from services import livekit_service
from services.wallet_service import credit_wallet

BASE = 1_800_000
CROWD = 600_000
MAX_GAP = 25_000
BLOCK = 160
log = logging.getLogger(__name__)


def advance(base, crowd, points, elapsed, audience):
    """Keep completed awards, discard interrupted partial intervals."""
    if not 0 < elapsed <= MAX_GAP:
        elapsed, audience = 0, 0
    if base < BASE:
        base = base + elapsed if audience >= 3 else 0
        if base >= BASE:
            base = BASE
            points += 2
    bonus, crowd = divmod(crowd + elapsed if audience >= 100 else 0, CROWD)
    return base, crowd, points + bonus


def evidence(room, host):
    from livekit import api

    async def fetch():
        lk = livekit_service._async_api()
        try:
            response = await asyncio.wait_for(lk.room.list_participants(
                api.ListParticipantsRequest(room=room)), 4)
            return response.participants
        finally:
            await lk.aclose()

    people = {p.identity:p for p in asyncio.run(fetch())
              if p.state == api.ParticipantInfo.ACTIVE}
    owner = people.pop(host, None)
    video = owner is not None and any(
        t.type == api.TrackType.VIDEO and not t.muted for t in owner.tracks)
    return video, list(people)


def snapshot(base, crowd, points, viewers, video):
    return dict(base=base//1000, crowd=crowd//1000, points=points,
                audience=viewers, video=video)


def sample(db, host, sid, final=False):
    row = db.execute("""SELECT s.room_name,u.username FROM live_streams s
        JOIN users u ON u.id=s.user_id WHERE s.id=%s AND s.user_id=%s
        AND s.status='live' AND s.deleted_at IS NULL""",(sid,host)).fetchone()
    if not row:
        return None
    db.execute("""INSERT INTO live_host_progress(stream_id,host_id) VALUES(%s,%s)
        ON CONFLICT DO NOTHING""",(sid,host))
    then, previous, was_live, base, crowd, points = db.execute("""
        SELECT checked_at,audience,video,base_ms,crowd_ms,points
        FROM live_host_progress WHERE stream_id=%s AND host_id=%s FOR UPDATE""",
        (sid,host)).fetchone()
    if then and not final and (db.execute("SELECT clock_timestamp()").fetchone()[0]-then).total_seconds()<6:
        return snapshot(base,crowd,points,previous,was_live)
    try:
        video, names = evidence(*row)
    except Exception as exc:
        log.warning("Live audience not verified for %s (%s)",sid,type(exc).__name__)
        base = BASE if base == BASE else 0
        db.execute("""UPDATE live_host_progress SET checked_at=clock_timestamp(),audience=0,
            video=false,base_ms=%s,crowd_ms=0 WHERE stream_id=%s""",(base,sid))
        return dict(snapshot(base,0,points,0,False), unavailable=True)
    audience = 0
    if names and video:
        audience = db.execute("""SELECT count(DISTINCT p.user_id)
            FROM live_participants p JOIN users u ON u.id=p.user_id
            WHERE p.stream_id=%s AND p.user_id<>%s AND u.username=ANY(%s)
            AND p.status IN ('joined','approved') AND p.left_at IS NULL
            AND NOT EXISTS (SELECT 1 FROM live_bans b WHERE b.stream_id=p.stream_id
                AND b.user_id=p.user_id AND b.is_active
                AND (b.is_permanent OR b.banned_until IS NULL OR b.banned_until>now()))""",
            (sid,host,names)).fetchone()[0]
    now = db.execute("""SELECT clock_timestamp() FROM live_streams
        WHERE id=%s AND status='live' AND user_id=%s FOR SHARE""",(sid,host)).fetchone()
    if not now:
        return None
    now = now[0]
    elapsed = int(now.timestamp()*1000)-int(then.timestamp()*1000) if then else 0
    base,crowd,points = advance(base,crowd,points,elapsed,
                                min(previous,audience) if video and was_live else 0)
    db.execute("""UPDATE live_host_progress SET checked_at=%s,audience=%s,
        video=%s,base_ms=%s,crowd_ms=%s,points=%s WHERE stream_id=%s""",
        (now,audience,video,base,crowd,points,sid))
    return snapshot(base,crowd,points,audience,video)


def summary(db, uid):
    rows = db.execute("SELECT stream_id,points FROM live_host_progress WHERE host_id=%s",
                      (uid,)).fetchall()
    total = sum(p for _,p in rows)
    used = db.execute("""SELECT coalesce(sum(points),0) FROM live_host_conversions
        WHERE host_id=%s AND wallet_tx IS NOT NULL""",(uid,)).fetchone()[0]
    return dict(total=total,available=total-used,used=used,shows=dict(rows))


def convert(db, uid, expected):
    db.execute("SELECT id FROM users WHERE id=%s FOR UPDATE",(uid,))
    state = summary(db,uid)
    if state["available"] < BLOCK or state["used"] != expected:
        raise ValueError("Refresh your earnings before converting 160 points.")
    ref = db.execute("""INSERT INTO live_host_conversions(host_id,points)
        VALUES(%s,%s) RETURNING id""",(uid,BLOCK)).fetchone()[0]
    credit_wallet(db,uid,BLOCK//4,"NamVibe Live · 160 host points","live_reward",ref)
    return BLOCK//4
