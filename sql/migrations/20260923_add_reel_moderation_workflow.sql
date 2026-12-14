CREATE TABLE IF NOT EXISTS reel_moderation_audit (
    id BIGSERIAL PRIMARY KEY,
    reel_id INT NOT NULL REFERENCES reels(id) ON DELETE CASCADE,
    reviewer_id INT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK (action IN ('approve', 'reject')),
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reel_moderation_audit_reel
    ON reel_moderation_audit (reel_id, created_at DESC);

CREATE TABLE IF NOT EXISTS legacy_reels_conversion_audit (
    legacy_reel_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('converted', 'review_required', 'blocked', 'conflict')),
    reason TEXT,
    canonical_reel_id INTEGER,
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
