-- Phase 4A: real admin-controlled advertising.
-- Additive and idempotent; no request-time DDL.

CREATE TABLE IF NOT EXISTS ad_campaigns (
  id BIGSERIAL PRIMARY KEY,
  internal_name TEXT NOT NULL,
  advertiser_name TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  media_type TEXT NOT NULL DEFAULT 'none'
    CHECK (media_type IN ('none', 'image', 'video')),
  media_url TEXT,
  destination_url TEXT NOT NULL,
  placement TEXT NOT NULL
    CHECK (placement IN ('home_feed', 'home_sidebar', 'guest_home')),
  status TEXT NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft', 'scheduled', 'active', 'paused', 'ended', 'archived')),
  priority INTEGER NOT NULL DEFAULT 0,
  starts_at TIMESTAMPTZ NOT NULL,
  ends_at TIMESTAMPTZ,
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (ends_at IS NULL OR ends_at > starts_at),
  CHECK (media_type = 'none' OR media_url IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_ad_campaigns_eligibility
  ON ad_campaigns (placement, status, starts_at, ends_at, priority DESC);

CREATE TABLE IF NOT EXISTS ad_impressions (
  id BIGSERIAL PRIMARY KEY,
  campaign_id BIGINT NOT NULL REFERENCES ad_campaigns(id) ON DELETE RESTRICT,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  placement TEXT NOT NULL CHECK (placement IN ('home_feed', 'home_sidebar', 'guest_home')),
  viewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ad_impressions_campaign_time
  ON ad_impressions (campaign_id, viewed_at DESC);
CREATE INDEX IF NOT EXISTS idx_ad_impressions_user_campaign_time
  ON ad_impressions (user_id, campaign_id, viewed_at DESC);

CREATE TABLE IF NOT EXISTS ad_clicks (
  id BIGSERIAL PRIMARY KEY,
  campaign_id BIGINT NOT NULL REFERENCES ad_campaigns(id) ON DELETE RESTRICT,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  placement TEXT NOT NULL CHECK (placement IN ('home_feed', 'home_sidebar', 'guest_home')),
  clicked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ad_clicks_campaign_time
  ON ad_clicks (campaign_id, clicked_at DESC);
