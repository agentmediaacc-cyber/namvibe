-- Persistent social-media publish tokens. Additive and idempotent.
-- Files are validated and uploaded before a post/story consumes one token.
CREATE TABLE IF NOT EXISTS social_media_uploads (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  storage_path TEXT NOT NULL,
  storage_bucket TEXT NOT NULL DEFAULT 'profiles',
  file_url TEXT NOT NULL DEFAULT '',
  media_type TEXT NOT NULL CHECK (media_type IN ('image','video')),
  mime_type TEXT NOT NULL,
  file_size BIGINT NOT NULL CHECK (file_size > 0),
  width INT,
  height INT,
  original_filename TEXT NOT NULL DEFAULT '',
  aspect_ratio TEXT NOT NULL DEFAULT 'original',
  rotation_degrees SMALLINT NOT NULL DEFAULT 0 CHECK (rotation_degrees IN (0, 90, 180, 270)),
  zoom NUMERIC(4,2) NOT NULL DEFAULT 1 CHECK (zoom >= 1 AND zoom <= 2.5),
  moderation_status TEXT NOT NULL DEFAULT 'approved'
    CHECK (moderation_status IN ('pending','approved','rejected','flagged')),
  duration_seconds NUMERIC,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  used_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_social_media_upload_path
  ON social_media_uploads (storage_path);
CREATE INDEX IF NOT EXISTS idx_social_media_upload_owner
  ON social_media_uploads (user_id, created_at DESC);

ALTER TABLE posts ADD COLUMN IF NOT EXISTS publish_request_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_posts_publish_request
  ON posts (user_id, publish_request_key)
  WHERE publish_request_key IS NOT NULL;

ALTER TABLE stories ADD COLUMN IF NOT EXISTS publish_request_key TEXT;
ALTER TABLE stories ADD COLUMN IF NOT EXISTS media_id UUID;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'stories_media_upload_fk'
      AND conrelid = 'stories'::regclass
  ) THEN
    ALTER TABLE stories ADD CONSTRAINT stories_media_upload_fk
      FOREIGN KEY (media_id) REFERENCES social_media_uploads(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_social_media_upload_moderation
  ON social_media_uploads (user_id, moderation_status, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_stories_publish_request
  ON stories (user_id, publish_request_key)
  WHERE publish_request_key IS NOT NULL;
