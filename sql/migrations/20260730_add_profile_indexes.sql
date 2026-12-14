-- =========================================================
-- NamVibe Profile Performance Indexes
-- Idempotent migration for critical missing indexes.
-- Safe to run multiple times. Uses CONCURRENTLY where
-- possible to avoid blocking production reads/writes.
-- =========================================================

-- profile_views: every "who viewed me" query filters by viewed_id
-- and orders by created_at. No index = sequential scan on unbounded table.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_views_viewed_id
  ON profile_views (viewed_id);
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_views_created
  ON profile_views (viewed_id, created_at DESC);

-- profile_prompts: loaded on every profile page, filtered by user_id.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_prompts_user_id
  ON profile_prompts (user_id);
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_prompts_visible
  ON profile_prompts (user_id, is_visible);

-- profile_sessions: security/session pages filter by user_id.
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_sessions_user_id
  ON profile_sessions (user_id);
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_profile_sessions_active
  ON profile_sessions (user_id, last_activity DESC);
