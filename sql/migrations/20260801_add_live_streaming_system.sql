-- NamVibe Live Streaming system tables
-- Idempotent migration. Extends the legacy live_streams table and adds the
-- full live ecosystem: participants, chat, reactions, gifts, moderators,
-- bans, reports, recordings and per-stream statistics.

-- ---------------------------------------------------------------------------
-- 1. live_streams (extended)
-- ---------------------------------------------------------------------------
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS description   TEXT;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS thumbnail_url TEXT;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS room_name     TEXT;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS status        TEXT NOT NULL DEFAULT 'live'
  CHECK (status IN ('scheduled', 'live', 'ended'));
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS peak_viewers  INT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS allow_requests BOOLEAN DEFAULT TRUE;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS chat_enabled  BOOLEAN DEFAULT TRUE;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS slow_mode_seconds INT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS language      TEXT DEFAULT 'en';
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS mature        BOOLEAN DEFAULT FALSE;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS started_at    TIMESTAMPTZ;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS ended_at      TIMESTAMPTZ;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS scheduled_at  TIMESTAMPTZ;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS earnings_coins BIGINT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS gift_count    INT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS like_count    INT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS share_count   INT DEFAULT 0;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS recording_url TEXT;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS replay_url    TEXT;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS replay_available BOOLEAN DEFAULT FALSE;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS tags          TEXT DEFAULT '';
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS deleted_at    TIMESTAMPTZ;
ALTER TABLE live_streams ADD COLUMN IF NOT EXISTS updated_at    TIMESTAMPTZ DEFAULT NOW();

CREATE INDEX IF NOT EXISTS idx_live_streams_status_created ON live_streams (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_streams_category ON live_streams (category);
CREATE INDEX IF NOT EXISTS idx_live_streams_user ON live_streams (user_id);

-- ---------------------------------------------------------------------------
-- 2. live_participants
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_participants (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role           TEXT NOT NULL DEFAULT 'viewer'
                 CHECK (role IN ('host', 'cohost', 'guest', 'viewer')),
  status         TEXT NOT NULL DEFAULT 'joined'
                 CHECK (status IN ('invited', 'requested', 'joined', 'approved', 'removed', 'left', 'banned')),
  audio_enabled  BOOLEAN DEFAULT TRUE,
  video_enabled  BOOLEAN DEFAULT TRUE,
  is_speaker     BOOLEAN DEFAULT FALSE,
  is_muted       BOOLEAN DEFAULT FALSE,
  is_pinned      BOOLEAN DEFAULT FALSE,
  joined_at      TIMESTAMPTZ,
  left_at        TIMESTAMPTZ,
  created_at     TIMESTAMPTZ DEFAULT NOW(),
  updated_at     TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (stream_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_live_participants_stream_role ON live_participants (stream_id, role);
CREATE INDEX IF NOT EXISTS idx_live_participants_user ON live_participants (user_id);

-- ---------------------------------------------------------------------------
-- 3. live_chat
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_chat (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  message        TEXT NOT NULL CHECK (length(message) > 0),
  parent_id      BIGINT REFERENCES live_chat(id) ON DELETE CASCADE,
  is_pinned      BOOLEAN DEFAULT FALSE,
  is_moderator   BOOLEAN DEFAULT FALSE,
  deleted_at     TIMESTAMPTZ,
  created_at     TIMESTAMPTZ DEFAULT NOW(),
  updated_at     TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_live_chat_stream_created ON live_chat (stream_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_chat_stream_pinned ON live_chat (stream_id, is_pinned, created_at DESC);

-- ---------------------------------------------------------------------------
-- 4. live_chat_reactions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_chat_reactions (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  chat_id        BIGINT NOT NULL REFERENCES live_chat(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reaction       TEXT NOT NULL CHECK (length(reaction) <= 32),
  created_at     TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (chat_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_live_chat_reactions_stream ON live_chat_reactions (stream_id);

-- ---------------------------------------------------------------------------
-- 5. live_gifts
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_gifts (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  sender_id      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  receiver_id    INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  gift_id        TEXT NOT NULL,
  gift_name      TEXT NOT NULL,
  gift_icon      TEXT,
  gift_price     INT NOT NULL CHECK (gift_price > 0),
  message        TEXT,
  created_at     TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_live_gifts_stream_created ON live_gifts (stream_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_gifts_sender ON live_gifts (sender_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_gifts_receiver ON live_gifts (receiver_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 6. live_moderators
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_moderators (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  granted_by     INT REFERENCES users(id) ON DELETE SET NULL,
  is_active      BOOLEAN DEFAULT TRUE,
  created_at     TIMESTAMPTZ DEFAULT NOW(),
  updated_at     TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (stream_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_live_moderators_stream ON live_moderators (stream_id);

-- ---------------------------------------------------------------------------
-- 7. live_bans
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_bans (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  banned_by      INT REFERENCES users(id) ON DELETE SET NULL,
  reason         TEXT,
  banned_until   TIMESTAMPTZ,
  is_permanent   BOOLEAN DEFAULT FALSE,
  is_active      BOOLEAN DEFAULT TRUE,
  created_at     TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (stream_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_live_bans_stream_active ON live_bans (stream_id, is_active);

-- ---------------------------------------------------------------------------
-- 8. live_reports
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_reports (
  id               BIGSERIAL PRIMARY KEY,
  stream_id        BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  reporter_id      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reported_user_id INT REFERENCES users(id) ON DELETE SET NULL,
  reason           TEXT NOT NULL,
  description      TEXT,
  status           TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'reviewed', 'dismissed', 'actioned')),
  resolved_by      INT REFERENCES users(id) ON DELETE SET NULL,
  created_at       TIMESTAMPTZ DEFAULT NOW(),
  resolved_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_live_reports_stream ON live_reports (stream_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_live_reports_status ON live_reports (status, created_at DESC);

-- ---------------------------------------------------------------------------
-- 9. live_recordings
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_recordings (
  id             BIGSERIAL PRIMARY KEY,
  stream_id      BIGINT NOT NULL REFERENCES live_streams(id) ON DELETE CASCADE,
  user_id        INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  storage_path   TEXT,
  recording_url  TEXT,
  status         TEXT NOT NULL DEFAULT 'requested'
                 CHECK (status IN ('requested', 'recording', 'completed', 'failed')),
  duration_ms    BIGINT DEFAULT 0,
  file_size      BIGINT DEFAULT 0,
  started_at     TIMESTAMPTZ,
  stopped_at     TIMESTAMPTZ,
  created_at     TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_live_recordings_stream ON live_recordings (stream_id);

-- ---------------------------------------------------------------------------
-- 10. live_stream_statistics
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS live_stream_statistics (
  id                BIGSERIAL PRIMARY KEY,
  stream_id         BIGINT NOT NULL UNIQUE REFERENCES live_streams(id) ON DELETE CASCADE,
  total_viewers     INT DEFAULT 0,
  peak_viewers      INT DEFAULT 0,
  unique_viewers    INT DEFAULT 0,
  total_watch_ms    BIGINT DEFAULT 0,
  avg_watch_seconds INT DEFAULT 0,
  chat_messages     INT DEFAULT 0,
  gifts_received    INT DEFAULT 0,
  earnings_coins    BIGINT DEFAULT 0,
  likes             INT DEFAULT 0,
  shares            INT DEFAULT 0,
  new_followers     INT DEFAULT 0,
  engagement_rate   REAL DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_live_stats_created ON live_stream_statistics (created_at DESC);
