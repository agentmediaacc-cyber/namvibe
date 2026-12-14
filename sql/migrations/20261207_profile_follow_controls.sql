-- Follower consent is independent of friendship and media audiences.
ALTER TABLE profile_privacy_v2
    ADD COLUMN IF NOT EXISTS follow_policy TEXT NOT NULL DEFAULT 'everyone';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'profile_privacy_v2_follow_policy_check'
          AND conrelid = 'profile_privacy_v2'::regclass
    ) THEN
        ALTER TABLE profile_privacy_v2
            ADD CONSTRAINT profile_privacy_v2_follow_policy_check
            CHECK (follow_policy IN ('everyone', 'approval', 'nobody'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS profile_follow_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    following_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT profile_follow_requests_not_self CHECK (follower_id <> following_id),
    CONSTRAINT profile_follow_requests_unique_pair UNIQUE (follower_id, following_id)
);

CREATE INDEX IF NOT EXISTS profile_follow_requests_incoming_idx
    ON profile_follow_requests (following_id, created_at DESC);
CREATE INDEX IF NOT EXISTS profile_follow_requests_outgoing_idx
    ON profile_follow_requests (follower_id, created_at DESC);
