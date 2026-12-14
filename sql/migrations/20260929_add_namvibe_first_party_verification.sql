-- NamVibe first-party human challenge support.
-- Additive and idempotent. No camera frames, landmarks, embeddings, or OTP
-- plaintext are stored.

CREATE TABLE IF NOT EXISTS namvibe_human_challenge (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider_reference TEXT NOT NULL UNIQUE,
    challenge_nonce TEXT NOT NULL UNIQUE,
    challenge_sequence JSONB NOT NULL,
    object_target TEXT NOT NULL,
    current_step SMALLINT NOT NULL DEFAULT 0,
    step_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'passed', 'failed', 'expired')),
    attempt_count SMALLINT NOT NULL DEFAULT 0,
    max_attempts SMALLINT NOT NULL DEFAULT 12,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    passed_at TIMESTAMPTZ,
    failure_reason TEXT,
    result_metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_namvibe_human_challenge_user
    ON namvibe_human_challenge (user_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_namvibe_human_challenge_active
    ON namvibe_human_challenge (status, expires_at)
    WHERE status = 'pending';
