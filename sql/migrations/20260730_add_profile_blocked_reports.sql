-- =============================================================
-- Migration: Add missing database tables for profile ecosystem
-- Date: 2026-07-30
-- 
-- Creates profile_blocked, profile_reports, and profile_compatibility
-- tables if they do not already exist. Idempotent — safe to run
-- multiple times against any environment.
-- =============================================================

--------------------
-- profile_blocked --
--------------------

CREATE TABLE IF NOT EXISTS profile_blocked (
    id          BIGSERIAL PRIMARY KEY,
    blocker_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked_id  BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason      TEXT,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(blocker_id, blocked_id)
);

CREATE INDEX IF NOT EXISTS idx_pblock_blocker   ON profile_blocked (blocker_id);
CREATE INDEX IF NOT EXISTS idx_pblock_blocked   ON profile_blocked (blocked_id);
CREATE INDEX IF NOT EXISTS idx_pblock_created   ON profile_blocked (created_at DESC);

-- Composite lookup: find all blocks for a user (as blocker or blocked)
CREATE INDEX IF NOT EXISTS idx_pblock_composite ON profile_blocked (blocker_id, blocked_id);


CREATE TABLE IF NOT EXISTS profile_reports (
    id              BIGSERIAL PRIMARY KEY,
    reporter_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reported_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reason          VARCHAR(100) NOT NULL,
    details         TEXT,
    status          VARCHAR(30) DEFAULT 'pending',
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_preport_reporter  ON profile_reports (reporter_id);
CREATE INDEX IF NOT EXISTS idx_preport_reported  ON profile_reports (reported_id, status);
CREATE INDEX IF NOT EXISTS idx_preport_created   ON profile_reports (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_preport_status    ON profile_reports (status);


---------------------------
-- profile_compatibility --
---------------------------

CREATE TABLE IF NOT EXISTS profile_compatibility (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_a_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_b_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    overall_pct       SMALLINT CHECK (overall_pct BETWEEN 0 AND 100),
    component_scores  JSONB NOT NULL DEFAULT '{}'::JSONB,
    algorithm_version TEXT NOT NULL,
    calculated_at     TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_a_id, user_b_id),
    CHECK(user_a_id != user_b_id)
);

CREATE INDEX IF NOT EXISTS idx_pcomp_pair ON profile_compatibility (user_a_id, user_b_id);
CREATE INDEX IF NOT EXISTS idx_pcomp_user ON profile_compatibility (user_a_id, calculated_at DESC);
