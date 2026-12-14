-- NamVibe legacy profile prerequisites.
--
-- The profile schema is intentionally an extension of the original profile
-- tables.  These tables are the stable base objects that production already
-- carries, and are provisioned before sql/profile_schema.sql in a fresh
-- disposable environment.  They contain no seed member data.

CREATE TABLE IF NOT EXISTS interests (
  id       SERIAL PRIMARY KEY,
  name     TEXT UNIQUE NOT NULL,
  icon     TEXT DEFAULT '',
  category TEXT DEFAULT 'general'
);

CREATE TABLE IF NOT EXISTS user_interests (
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  interest_id INT NOT NULL REFERENCES interests(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, interest_id)
);

CREATE TABLE IF NOT EXISTS profile_photos (
  id           SERIAL PRIMARY KEY,
  user_id      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  photo_url    TEXT NOT NULL,
  caption      TEXT DEFAULT '',
  is_primary   BOOLEAN NOT NULL DEFAULT FALSE,
  is_visible   BOOLEAN NOT NULL DEFAULT TRUE,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_prompts (
  id           SERIAL PRIMARY KEY,
  user_id      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  prompt_text  TEXT NOT NULL,
  answer       TEXT NOT NULL,
  sort_order   INT NOT NULL DEFAULT 0,
  is_visible   BOOLEAN NOT NULL DEFAULT TRUE,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_views (
  id            BIGSERIAL PRIMARY KEY,
  viewer_id     INT REFERENCES users(id) ON DELETE CASCADE,
  viewed_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  view_duration INT NOT NULL DEFAULT 0,
  source        TEXT NOT NULL DEFAULT 'browse',
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_privacy (
  id                   SERIAL PRIMARY KEY,
  user_id              INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  show_age             BOOLEAN NOT NULL DEFAULT TRUE,
  show_location        BOOLEAN NOT NULL DEFAULT TRUE,
  show_online_status   BOOLEAN NOT NULL DEFAULT TRUE,
  show_last_active     BOOLEAN NOT NULL DEFAULT TRUE,
  show_profile_views   BOOLEAN NOT NULL DEFAULT TRUE,
  show_premium_badge   BOOLEAN NOT NULL DEFAULT TRUE,
  show_verified_badge  BOOLEAN NOT NULL DEFAULT TRUE,
  searchable           BOOLEAN NOT NULL DEFAULT TRUE,
  discoverable         BOOLEAN NOT NULL DEFAULT TRUE,
  allow_messages       TEXT NOT NULL DEFAULT 'matches',
  updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_blocked (
  id          SERIAL PRIMARY KEY,
  blocker_id  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  blocked_id  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reason      TEXT DEFAULT '',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (blocker_id, blocked_id)
);

CREATE TABLE IF NOT EXISTS profile_reports (
  id           SERIAL PRIMARY KEY,
  reporter_id  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reported_id  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reason       TEXT NOT NULL,
  details      TEXT DEFAULT '',
  status       TEXT NOT NULL DEFAULT 'pending',
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  reviewed_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS profile_sessions (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  session_token   TEXT UNIQUE,
  ip_address      TEXT,
  user_agent      TEXT,
  location        TEXT,
  is_active       BOOLEAN NOT NULL DEFAULT TRUE,
  last_activity   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_qr_tokens (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token       TEXT UNIQUE NOT NULL,
  token_type  TEXT NOT NULL DEFAULT 'login',
  is_used     BOOLEAN NOT NULL DEFAULT FALSE,
  expires_at  TIMESTAMPTZ NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_onboarding (
  id                  SERIAL PRIMARY KEY,
  user_id             INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  step                INT NOT NULL DEFAULT 0,
  photo_uploaded      BOOLEAN NOT NULL DEFAULT FALSE,
  bio_added           BOOLEAN NOT NULL DEFAULT FALSE,
  interests_selected  BOOLEAN NOT NULL DEFAULT FALSE,
  prompts_completed   BOOLEAN NOT NULL DEFAULT FALSE,
  location_set        BOOLEAN NOT NULL DEFAULT FALSE,
  completed           BOOLEAN NOT NULL DEFAULT FALSE,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS profile_completion (
  id           SERIAL PRIMARY KEY,
  user_id      INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  percentage   SMALLINT NOT NULL DEFAULT 0,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_profile_views_viewed_id ON profile_views (viewed_id);
CREATE INDEX IF NOT EXISTS idx_profile_views_created ON profile_views (viewed_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_profile_prompts_user_id ON profile_prompts (user_id);
CREATE INDEX IF NOT EXISTS idx_profile_sessions_user_id ON profile_sessions (user_id);
