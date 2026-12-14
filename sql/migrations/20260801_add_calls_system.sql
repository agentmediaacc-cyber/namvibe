-- NamVibe Real Audio & Video Calling system tables
-- Idempotent migration

CREATE TABLE IF NOT EXISTS calls (
  id                BIGSERIAL PRIMARY KEY,
  caller_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  room_name         TEXT NOT NULL,
  call_type         TEXT NOT NULL DEFAULT 'voice'
                    CHECK (call_type IN ('voice','video','group')),
  status            TEXT NOT NULL DEFAULT 'ringing'
                    CHECK (status IN ('ringing','ongoing','ended','missed','rejected','cancelled','declined')),
  started_at        TIMESTAMPTZ,
  ended_at          TIMESTAMPTZ,
  duration_ms       BIGINT DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_calls_room_name ON calls (room_name);
CREATE INDEX IF NOT EXISTS idx_calls_caller_created ON calls (caller_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_calls_status_created ON calls (status, created_at DESC);

CREATE TABLE IF NOT EXISTS call_members (
  id                BIGSERIAL PRIMARY KEY,
  call_id           BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role              TEXT NOT NULL DEFAULT 'participant'
                    CHECK (role IN ('caller','callee','participant')),
  join_status       TEXT NOT NULL DEFAULT 'pending'
                    CHECK (join_status IN ('pending','joined','left','declined')),
  joined_at         TIMESTAMPTZ,
  left_at           TIMESTAMPTZ,
  audio_muted       BOOLEAN DEFAULT FALSE,
  video_muted       BOOLEAN DEFAULT FALSE,
  screen_share      BOOLEAN DEFAULT FALSE,
  is_speaker        BOOLEAN DEFAULT FALSE,
  device_id         TEXT,
  camera_id         TEXT,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (call_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_call_members_user_joined ON call_members (user_id, joined_at DESC);
CREATE INDEX IF NOT EXISTS idx_call_members_call ON call_members (call_id);

CREATE TABLE IF NOT EXISTS call_history (
  id                BIGSERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  call_id           BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  other_user_id     INT REFERENCES users(id) ON DELETE CASCADE,
  call_type         TEXT,
  status            TEXT,
  direction         TEXT CHECK (direction IN ('outgoing','incoming')),
  started_at        TIMESTAMPTZ,
  ended_at          TIMESTAMPTZ,
  duration_ms       BIGINT DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_call_history_user_created ON call_history (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS call_events (
  id                BIGSERIAL PRIMARY KEY,
  call_id           BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  user_id           INT REFERENCES users(id) ON DELETE CASCADE,
  event_type        TEXT NOT NULL,
  payload           JSONB,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_call_events_call_created ON call_events (call_id, created_at DESC);

CREATE TABLE IF NOT EXISTS missed_calls (
  id                BIGSERIAL PRIMARY KEY,
  call_id           BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  caller_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  call_type         TEXT,
  attempted_at      TIMESTAMPTZ DEFAULT NOW(),
  is_read           BOOLEAN DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_missed_calls_user_unread ON missed_calls (user_id, is_read, attempted_at DESC);

CREATE TABLE IF NOT EXISTS call_recordings (
  id                BIGSERIAL PRIMARY KEY,
  call_id           BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  recording_url     TEXT,
  status            TEXT NOT NULL DEFAULT 'requested'
                    CHECK (status IN ('requested','recording','completed','failed')),
  started_at        TIMESTAMPTZ,
  stopped_at        TIMESTAMPTZ,
  duration_ms       BIGINT DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_call_recordings_call ON call_recordings (call_id);

CREATE TABLE IF NOT EXISTS call_devices (
  id                BIGSERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device_type       TEXT NOT NULL
                    CHECK (device_type IN ('audio_input','audio_output','video')),
  device_label      TEXT,
  device_id         TEXT,
  is_default        BOOLEAN DEFAULT FALSE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (user_id, device_type, device_id)
);
CREATE INDEX IF NOT EXISTS idx_call_devices_user ON call_devices (user_id);

-- Idempotent fix for deployments that created the table before updated_at existed.
ALTER TABLE call_devices ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT NOW();
