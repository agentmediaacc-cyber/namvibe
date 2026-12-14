"""Privacy-conscious campaign eligibility and analytics for NamVibe ads."""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlparse


PLACEMENTS = ("home_feed", "home_sidebar", "guest_home")
STATUSES = ("draft", "scheduled", "active", "paused", "ended", "archived")
MEDIA_TYPES = ("none", "image", "video")
VALID_TRANSITIONS = {
    "draft": {"draft", "scheduled", "active", "archived"},
    "scheduled": {"scheduled", "active", "paused", "ended", "archived"},
    "active": {"active", "paused", "ended", "archived"},
    "paused": {"paused", "scheduled", "active", "ended", "archived"},
    "ended": {"ended", "archived"},
    "archived": {"archived"},
}


def homepage_cache_ttl(campaigns, default=60, now=None):
    """Return a metadata-cache TTL that never outlives an active ad."""
    now = now or datetime.now(timezone.utc)
    ttl = int(default)
    for campaign in campaigns or []:
        ends_at = campaign.get("ends_at") if isinstance(campaign, dict) else None
        if not ends_at:
            continue
        if isinstance(ends_at, str):
            try:
                ends_at = datetime.fromisoformat(ends_at.replace("Z", "+00:00"))
            except ValueError:
                continue
        if ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=timezone.utc)
        ttl = min(ttl, max(1, int((ends_at - now).total_seconds())))
    return max(1, ttl)


def validate_destination(value: str) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "strict")
    value = (value or "").strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Destination must be a valid http or https URL.")
    return value


def parse_datetime(value: str | None):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Schedule dates must be valid ISO timestamps.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def validate_campaign_fields(form, allow_upload=False):
    internal_name = (form.get("internal_name") or "").strip()
    advertiser_name = (form.get("advertiser_name") or "").strip()
    title = (form.get("title") or "").strip()
    body = (form.get("body") or "").strip()
    placement = (form.get("placement") or "").strip()
    status = (form.get("status") or "draft").strip()
    media_type = (form.get("media_type") or "none").strip()
    if not internal_name or len(internal_name) > 160:
        raise ValueError("Internal campaign name is required and must be short.")
    if not advertiser_name or len(advertiser_name) > 120:
        raise ValueError("Advertiser name is required and must be short.")
    if not title or len(title) > 180:
        raise ValueError("Advert title is required and must be short.")
    if len(body) > 1000:
        raise ValueError("Advert copy is too long.")
    if placement not in PLACEMENTS:
        raise ValueError("Choose a supported placement.")
    if status not in STATUSES:
        raise ValueError("Choose a supported status.")
    if media_type not in MEDIA_TYPES:
        raise ValueError("Choose a supported media type.")
    starts_at = parse_datetime(form.get("starts_at"))
    ends_at = parse_datetime(form.get("ends_at"))
    if starts_at is None:
        raise ValueError("A start date is required.")
    if ends_at and ends_at <= starts_at:
        raise ValueError("End date must be after the start date.")
    destination_url = validate_destination(form.get("destination_url"))
    media_url = (form.get("media_url") or "").strip() or None
    if media_url:
        media_url = validate_destination(media_url)
    if media_type != "none" and not media_url and not allow_upload:
        raise ValueError("Media URL is required when media is selected.")
    return {
        "internal_name": internal_name,
        "advertiser_name": advertiser_name,
        "title": title,
        "body": body,
        "media_type": media_type,
        "media_url": media_url,
        "destination_url": destination_url,
        "placement": placement,
        "status": status,
        "priority": max(-100, min(100, int(form.get("priority") or 0))),
        "starts_at": starts_at,
        "ends_at": ends_at,
    }


def transition_allowed(current_status, next_status):
    return next_status in VALID_TRANSITIONS.get(current_status, set())


def eligible_ads_cursor(conn, placement, viewer_id=None, limit=1, now=None):
    if placement not in PLACEMENTS:
        return None
    now = now or datetime.now(timezone.utc)
    return conn.execute(
        """
        SELECT id, advertiser_name, title, body, media_type, media_url,
               destination_url, placement, priority, starts_at, ends_at
        FROM ad_campaigns
        WHERE placement = %s
          AND status IN ('active', 'scheduled')
          AND starts_at <= %s
          AND (ends_at IS NULL OR ends_at > %s)
        ORDER BY priority DESC, id DESC
        LIMIT %s
        """,
        (placement, now, now, max(0, min(limit, 5))),
    )


def read_eligible_ads(cursor):
    if cursor is None:
        return []
    rows = cursor.fetchall()
    columns = ["id", "advertiser_name", "title", "body", "media_type", "media_url",
               "destination_url", "placement", "priority", "starts_at", "ends_at"]
    return [dict(zip(columns, row)) for row in rows]


def get_eligible_ads(conn, placement, viewer_id=None, limit=1, now=None):
    return read_eligible_ads(eligible_ads_cursor(conn, placement, viewer_id, limit, now))


def record_impression(conn, campaign_id, placement, user_id=None):
    conn.execute(
        """
        INSERT INTO ad_impressions (campaign_id, user_id, placement)
        SELECT id, %s, %s FROM ad_campaigns
        WHERE id = %s AND placement = %s
          AND status IN ('active', 'scheduled')
          AND starts_at <= NOW() AND (ends_at IS NULL OR ends_at > NOW())
        """,
        (user_id, placement, campaign_id, placement),
    )


def record_click(conn, campaign_id, placement, user_id=None):
    row = conn.execute(
        """
        SELECT destination_url FROM ad_campaigns
        WHERE id = %s AND placement = %s
          AND status IN ('active', 'scheduled')
          AND starts_at <= NOW() AND (ends_at IS NULL OR ends_at > NOW())
        """,
        (campaign_id, placement),
    ).fetchone()
    if not row:
        return None
    try:
        destination = validate_destination(row[0])
    except (TypeError, ValueError):
        return None
    conn.execute(
        "INSERT INTO ad_clicks (campaign_id, user_id, placement) VALUES (%s, %s, %s)",
        (campaign_id, user_id, placement),
    )
    return destination


def list_campaigns(conn, limit=50, offset=0):
    rows = conn.execute(
        """
        SELECT c.id, c.internal_name, c.advertiser_name, c.title, c.placement,
               c.status, c.starts_at, c.ends_at, c.priority, c.media_type,
               COUNT(DISTINCT i.id) AS impressions,
               COUNT(DISTINCT k.id) AS clicks
        FROM ad_campaigns c
        LEFT JOIN ad_impressions i ON i.campaign_id = c.id
        LEFT JOIN ad_clicks k ON k.campaign_id = c.id
        GROUP BY c.id
        ORDER BY c.updated_at DESC, c.id DESC
        LIMIT %s OFFSET %s
        """,
        (max(1, min(int(limit), 100)), max(0, int(offset))),
    ).fetchall()
    columns = ["id", "internal_name", "advertiser_name", "title", "placement", "status",
               "starts_at", "ends_at", "priority", "media_type", "impressions", "clicks"]
    items = []
    for row in rows:
        item = dict(zip(columns, row))
        item["ctr"] = (item["clicks"] / item["impressions"] * 100) if item["impressions"] else 0
        items.append(item)
    return items
