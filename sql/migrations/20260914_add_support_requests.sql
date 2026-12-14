-- =========================================================
-- NamVibe Support Requests
-- Idempotent migration: member-facing contact with moderation.
-- =========================================================

CREATE TABLE IF NOT EXISTS support_requests (
  id          BIGSERIAL PRIMARY KEY,
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  subject     TEXT NOT NULL,
  category    TEXT NOT NULL DEFAULT 'other',
  message     TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'open',
  priority    TEXT NOT NULL DEFAULT 'normal',
  reference   TEXT NOT NULL UNIQUE,
  created_at  TIMESTAMPTZ DEFAULT NOW(),
  updated_at  TIMESTAMPTZ DEFAULT NOW(),
  resolved_at TIMESTAMPTZ,
  resolved_by INT REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_support_requests_open
  ON support_requests (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_support_requests_user
  ON support_requests (user_id, created_at DESC);