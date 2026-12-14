-- Reels schema fix: replace legacy `reels` table with the Phase 14 schema.
-- The legacy table was empty; the original migration's CREATE TABLE IF NOT EXISTS
-- was a no-op because the legacy table already existed.
-- Idempotent migration.

-- Recreate reels only if it still has the legacy shape (no caption_html).
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'reels' AND column_name = 'caption_html'
  ) THEN
    RETURN;
  END IF;

  DROP TABLE IF EXISTS reels CASCADE;

  CREATE TABLE reels (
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
END $$;

-- Re-add FK constraints dropped by DROP ... CASCADE (idempotent).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_media')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_media_reel_id_fkey') THEN
    ALTER TABLE reel_media ADD CONSTRAINT reel_media_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_likes')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_likes_reel_id_fkey') THEN
    ALTER TABLE reel_likes ADD CONSTRAINT reel_likes_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_comments')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_comments_reel_id_fkey') THEN
    ALTER TABLE reel_comments ADD CONSTRAINT reel_comments_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_reactions')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_reactions_reel_id_fkey') THEN
    ALTER TABLE reel_reactions ADD CONSTRAINT reel_reactions_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'saved_reels')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'saved_reels_reel_id_fkey') THEN
    ALTER TABLE saved_reels ADD CONSTRAINT saved_reels_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'shared_reels')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'shared_reels_reel_id_fkey') THEN
    ALTER TABLE shared_reels ADD CONSTRAINT shared_reels_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_views')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_views_reel_id_fkey') THEN
    ALTER TABLE reel_views ADD CONSTRAINT reel_views_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_reports')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_reports_reel_id_fkey') THEN
    ALTER TABLE reel_reports ADD CONSTRAINT reel_reports_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_hashtags')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_hashtags_reel_id_fkey') THEN
    ALTER TABLE reel_hashtags ADD CONSTRAINT reel_hashtags_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_mentions')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_mentions_reel_id_fkey') THEN
    ALTER TABLE reel_mentions ADD CONSTRAINT reel_mentions_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_watch_history')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_watch_history_reel_id_fkey') THEN
    ALTER TABLE reel_watch_history ADD CONSTRAINT reel_watch_history_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'reel_trending')
     AND NOT EXISTS (
       SELECT 1 FROM information_schema.table_constraints
       WHERE constraint_name = 'reel_trending_reel_id_fkey') THEN
    ALTER TABLE reel_trending ADD CONSTRAINT reel_trending_reel_id_fkey
      FOREIGN KEY (reel_id) REFERENCES reels(id) ON DELETE CASCADE;
  END IF;
END $$;
