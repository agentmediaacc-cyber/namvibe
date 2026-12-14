-- Reels (TikTok / Instagram Reels) system tables
-- Idempotent migration

CREATE TABLE IF NOT EXISTS reels (
  id                    SERIAL PRIMARY KEY,
  user_id               INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  caption               TEXT,
  caption_html          TEXT,
  visibility            TEXT NOT NULL DEFAULT 'public'
                        CHECK (visibility IN ('public','followers','friends','private')),
  allow_comments        BOOLEAN DEFAULT TRUE,
  allow_sharing         BOOLEAN DEFAULT TRUE,
  is_archived           BOOLEAN DEFAULT FALSE,
  is_pinned             BOOLEAN DEFAULT FALSE,
  is_draft              BOOLEAN DEFAULT FALSE,
  location_name         TEXT,
  location_lat          DECIMAL(10,7),
  location_lng          DECIMAL(11,7),
  is_nsfw               BOOLEAN DEFAULT FALSE,
  moderation_status     TEXT NOT NULL DEFAULT 'approved'
                        CHECK (moderation_status IN ('pending','approved','rejected','flagged')),
  moderation_reason     TEXT,
  duration_ms           INTEGER DEFAULT 0,
  music_id              INT,
  view_count            INTEGER DEFAULT 0,
  unique_viewer_count   INTEGER DEFAULT 0,
  like_count            INTEGER DEFAULT 0,
  comment_count         INTEGER DEFAULT 0,
  share_count           INTEGER DEFAULT 0,
  save_count            INTEGER DEFAULT 0,
  completion_count      INTEGER DEFAULT 0,
  rewatch_count         INTEGER DEFAULT 0,
  total_watch_time_ms   BIGINT DEFAULT 0,
  avg_watch_time_ms     INTEGER DEFAULT 0,
  trending_score        FLOAT DEFAULT 0,
  created_at            TIMESTAMPTZ DEFAULT NOW(),
  updated_at            TIMESTAMPTZ DEFAULT NOW(),
  deleted_at            TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS reel_media (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  media_type        TEXT NOT NULL DEFAULT 'video'
                    CHECK (media_type IN ('video','image','gif')),
  storage_path      TEXT NOT NULL,
  thumbnail_path    TEXT,
  width             INTEGER,
  height            INTEGER,
  file_size         INTEGER,
  mime_type         TEXT,
  duration_ms       INTEGER DEFAULT 0,
  sort_order        INTEGER DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_likes (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (reel_id, user_id)
);

CREATE TABLE IF NOT EXISTS reel_comments (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  parent_id         INT REFERENCES reel_comments(id) ON DELETE CASCADE,
  content           TEXT NOT NULL,
  content_html      TEXT,
  is_pinned         BOOLEAN DEFAULT FALSE,
  like_count        INTEGER DEFAULT 0,
  reply_count       INTEGER DEFAULT 0,
  is_edited         BOOLEAN DEFAULT FALSE,
  moderation_status TEXT NOT NULL DEFAULT 'approved'
                    CHECK (moderation_status IN ('pending','approved','rejected','flagged')),
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  deleted_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS reel_comment_likes (
  id                SERIAL PRIMARY KEY,
  comment_id        INT NOT NULL REFERENCES reel_comments(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (comment_id, user_id)
);

CREATE TABLE IF NOT EXISTS reel_reactions (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reaction          TEXT NOT NULL
                    CHECK (reaction IN ('like','love','laugh','wow','sad','angry')),
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (reel_id, user_id)
);

CREATE TABLE IF NOT EXISTS saved_reels (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  collection_name   TEXT DEFAULT 'default',
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (user_id, reel_id)
);

CREATE TABLE IF NOT EXISTS shared_reels (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  shared_to         TEXT
                    CHECK (shared_to IN ('feed','story','message','external')),
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_views (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  viewer_id         INT REFERENCES users(id) ON DELETE SET NULL,
  watch_time_ms     INTEGER DEFAULT 0,
  is_completed      BOOLEAN DEFAULT FALSE,
  is_rewatch        BOOLEAN DEFAULT FALSE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (reel_id, viewer_id)
);

CREATE TABLE IF NOT EXISTS reel_reports (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  reporter_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reason            TEXT NOT NULL,
  description       TEXT,
  status            TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','reviewed','dismissed','action_taken')),
  resolved_by       INT REFERENCES users(id) ON DELETE SET NULL,
  resolved_at       TIMESTAMPTZ,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_hashtags (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  hashtag_id        INT NOT NULL REFERENCES hashtags(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (reel_id, hashtag_id)
);

CREATE TABLE IF NOT EXISTS reel_mentions (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mentioned_by      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  comment_id        INT REFERENCES reel_comments(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_music (
  id                SERIAL PRIMARY KEY,
  title             TEXT NOT NULL,
  artist            TEXT DEFAULT '',
  duration_ms       INTEGER DEFAULT 0,
  audio_path        TEXT,
  cover_path        TEXT,
  usage_count       INTEGER DEFAULT 0,
  is_verified       BOOLEAN DEFAULT FALSE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_watch_history (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reel_id           INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
  watch_time_ms     INTEGER DEFAULT 0,
  completion_pct    FLOAT DEFAULT 0,
  watched_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reel_trending (
  id                SERIAL PRIMARY KEY,
  reel_id           INT NOT NULL UNIQUE REFERENCES reels(id) ON DELETE CASCADE,
  score             FLOAT DEFAULT 0,
  category          TEXT DEFAULT 'general',
  featured          BOOLEAN DEFAULT FALSE,
  featured_at       TIMESTAMPTZ,
  last_updated      TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_reels_user_id ON reels (user_id);
CREATE INDEX IF NOT EXISTS idx_reels_visibility ON reels (visibility);
CREATE INDEX IF NOT EXISTS idx_reels_created_at ON reels (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reels_moderation_status ON reels (moderation_status);
CREATE INDEX IF NOT EXISTS idx_reels_is_draft ON reels (is_draft);
CREATE INDEX IF NOT EXISTS idx_reels_is_archived ON reels (is_archived);
CREATE INDEX IF NOT EXISTS idx_reels_trending_score ON reels (trending_score DESC);
CREATE INDEX IF NOT EXISTS idx_reels_music_id ON reels (music_id);
CREATE INDEX IF NOT EXISTS idx_rm_reel_id ON reel_media (reel_id);
CREATE INDEX IF NOT EXISTS idx_rm_user_id ON reel_media (user_id);
CREATE INDEX IF NOT EXISTS idx_rl_reel_id ON reel_likes (reel_id);
CREATE INDEX IF NOT EXISTS idx_rl_user_id ON reel_likes (user_id);
CREATE INDEX IF NOT EXISTS idx_rc_reel_id ON reel_comments (reel_id);
CREATE INDEX IF NOT EXISTS idx_rc_user_id ON reel_comments (user_id);
CREATE INDEX IF NOT EXISTS idx_rc_parent_id ON reel_comments (parent_id);
CREATE INDEX IF NOT EXISTS idx_rcl_comment_id ON reel_comment_likes (comment_id);
CREATE INDEX IF NOT EXISTS idx_rcl_user_id ON reel_comment_likes (user_id);
CREATE INDEX IF NOT EXISTS idx_rr_reel_id ON reel_reactions (reel_id);
CREATE INDEX IF NOT EXISTS idx_rr_user_id ON reel_reactions (user_id);
CREATE INDEX IF NOT EXISTS idx_svr_user_id ON saved_reels (user_id);
CREATE INDEX IF NOT EXISTS idx_svr_reel_id ON saved_reels (reel_id);
CREATE INDEX IF NOT EXISTS idx_shr_reel_id ON shared_reels (reel_id);
CREATE INDEX IF NOT EXISTS idx_shr_user_id ON shared_reels (user_id);
CREATE INDEX IF NOT EXISTS idx_rv_reel_id ON reel_views (reel_id);
CREATE INDEX IF NOT EXISTS idx_rv_viewer_id ON reel_views (viewer_id);
CREATE INDEX IF NOT EXISTS idx_rrep_reel_id ON reel_reports (reel_id);
CREATE INDEX IF NOT EXISTS idx_rrep_reporter_id ON reel_reports (reporter_id);
CREATE INDEX IF NOT EXISTS idx_rrep_status ON reel_reports (status);
CREATE INDEX IF NOT EXISTS idx_rh_reel_id ON reel_hashtags (reel_id);
CREATE INDEX IF NOT EXISTS idx_rh_hashtag_id ON reel_hashtags (hashtag_id);
CREATE INDEX IF NOT EXISTS idx_rment_reel_id ON reel_mentions (reel_id);
CREATE INDEX IF NOT EXISTS idx_rment_user_id ON reel_mentions (user_id);
CREATE INDEX IF NOT EXISTS idx_rmus_usage ON reel_music (usage_count DESC);
CREATE INDEX IF NOT EXISTS idx_rwh_user_id ON reel_watch_history (user_id);
CREATE INDEX IF NOT EXISTS idx_rwh_reel_id ON reel_watch_history (reel_id);
CREATE INDEX IF NOT EXISTS idx_rt_score ON reel_trending (score DESC);
CREATE INDEX IF NOT EXISTS idx_rt_featured ON reel_trending (featured);
