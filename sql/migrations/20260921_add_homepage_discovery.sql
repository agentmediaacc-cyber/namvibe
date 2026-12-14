-- =========================================================
-- NamVibe Homepage Discovery
-- Curated spotlight profiles, homepage section config and
-- a created-at index for the featured-member query.
--
-- Idempotent migration: additive only, safe on live data.
-- =========================================================

-- Curated "profile of the day / week" placements driven by
-- admin selection. Homepage renders only active rows that fall
-- inside [starts_at, ends_at] for real, visible members.
CREATE TABLE IF NOT EXISTS spotlight_profiles (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title       TEXT NOT NULL,
  reason      TEXT DEFAULT '',
  starts_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  ends_at     TIMESTAMPTZ NOT NULL,
  is_active   BOOLEAN NOT NULL DEFAULT TRUE,
  created_by  INT REFERENCES users(id) ON DELETE SET NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Active-window lookup used by the homepage mega query.
CREATE INDEX IF NOT EXISTS idx_spotlight_active_lookup
  ON spotlight_profiles (is_active, starts_at, ends_at);
CREATE INDEX IF NOT EXISTS idx_spotlight_user
  ON spotlight_profiles (user_id);

-- Configurable homepage discovery sections. A row whose
-- is_active is FALSE hides the corresponding homepage section.
CREATE TABLE IF NOT EXISTS homepage_sections (
  slug        TEXT PRIMARY KEY,
  title       TEXT NOT NULL,
  subtitle    TEXT DEFAULT '',
  icon        TEXT DEFAULT '',
  sort_order  INT NOT NULL DEFAULT 0,
  is_active   BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO homepage_sections (slug, title, subtitle, icon, sort_order) VALUES
  ('spotlight', 'Spotlight', 'Members worth meeting this week', 'star', 10),
  ('active_now', 'Active now', 'Members online right now', 'zap', 20)
ON CONFLICT (slug) DO NOTHING;

-- Featured members are ordered by creation time; make that fast.
CREATE INDEX IF NOT EXISTS idx_users_created_at
  ON users (created_at DESC);