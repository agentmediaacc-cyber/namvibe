-- ---------------------------------------------------------------------------
-- NamVibe M6 — server-side registration draft (move legal PII out of the
-- client-readable Flask session cookie).
--
-- The browser cookie holds only a random opaque token; the draft fields
-- (legal first/surname, DOB, username, gender) live here keyed by a SHA-256
-- hash of that token. Rows expire after DRAFT_TTL in the application layer
-- and are purged opportunistically.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS registration_draft (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash    TEXT NOT NULL UNIQUE,
  data          JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reg_draft_updated
  ON registration_draft (updated_at);