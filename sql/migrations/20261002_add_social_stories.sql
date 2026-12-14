-- Social stories: additive, expiry/privacy safe, and idempotent.
-- Do not delete expired rows; moderation/audit retention may require them.

ALTER TABLE stories
  ADD COLUMN IF NOT EXISTS privacy TEXT NOT NULL DEFAULT 'public',
  ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS background TEXT DEFAULT '',
  ADD COLUMN IF NOT EXISTS media_id UUID;

UPDATE stories
SET expires_at = created_at + INTERVAL '24 hours'
WHERE expires_at IS NULL;

ALTER TABLE stories
  ALTER COLUMN expires_at SET DEFAULT (NOW() + INTERVAL '24 hours'),
  ALTER COLUMN expires_at SET NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'stories_privacy_check'
      AND conrelid = 'stories'::regclass
  ) THEN
    ALTER TABLE stories ADD CONSTRAINT stories_privacy_check
      CHECK (privacy IN ('public', 'followers', 'friends', 'close_friends', 'private'));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_stories_active_order
  ON stories (expires_at, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_stories_user_active_order
  ON stories (user_id, expires_at, created_at ASC);

CREATE TABLE IF NOT EXISTS story_views (
  story_id  INT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
  viewer_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  viewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (story_id, viewer_id)
);

CREATE INDEX IF NOT EXISTS idx_story_views_viewer ON story_views (viewer_id, viewed_at DESC);

-- Retry-safe social engagement. Existing rows remain untouched; the partial
-- indexes only constrain requests that opt into an idempotency key.
ALTER TABLE post_comments
  ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_post_comments_request
  ON post_comments (post_id, user_id, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

ALTER TABLE shared_posts
  ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_shared_posts_request
  ON shared_posts (post_id, user_id, shared_to, idempotency_key)
  WHERE idempotency_key IS NOT NULL;

ALTER TABLE notifications
  ADD COLUMN IF NOT EXISTS dedupe_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedupe
  ON notifications (user_id, dedupe_key)
  WHERE dedupe_key IS NOT NULL;
