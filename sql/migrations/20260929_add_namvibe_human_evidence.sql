-- Private first-party human-verification evidence. Raw camera frames are
-- never stored; the active flow creates one locked frontal (center) record.
-- left/right remain accepted by the historical constraint for compatibility,
-- but service code rejects new non-center evidence.
ALTER TABLE namvibe_human_challenge
    ADD COLUMN IF NOT EXISTS pending_evidence_type TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'namvibe_human_pending_evidence_type_ck'
    ) THEN
        ALTER TABLE namvibe_human_challenge
            ADD CONSTRAINT namvibe_human_pending_evidence_type_ck
            CHECK (pending_evidence_type IS NULL OR pending_evidence_type IN ('center','left','right'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS namvibe_human_evidence (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    challenge_id UUID NOT NULL REFERENCES namvibe_human_challenge(id) ON DELETE CASCADE,
    user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    evidence_type TEXT NOT NULL CHECK (evidence_type IN ('center','left','right')),
    storage_key TEXT NOT NULL UNIQUE,
    mime_type TEXT NOT NULL CHECK (mime_type IN ('image/jpeg','image/webp')),
    byte_size INT NOT NULL CHECK (byte_size > 0 AND byte_size <= 1048576),
    sha256 TEXT NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    locked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','expired','deleted')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (challenge_id, evidence_type)
);

CREATE INDEX IF NOT EXISTS idx_namvibe_human_evidence_user
    ON namvibe_human_evidence (user_id, created_at DESC);
