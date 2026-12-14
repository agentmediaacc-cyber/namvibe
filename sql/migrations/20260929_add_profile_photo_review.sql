-- Additive moderation state for the first profile photo submitted at signup.
-- Existing profile_media moderation_state remains the public-visibility gate.
ALTER TABLE profile_media
    ADD COLUMN IF NOT EXISTS review_status TEXT NOT NULL DEFAULT 'pending';

ALTER TABLE profile_media
    ADD COLUMN IF NOT EXISTS review_reason TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'profile_media_review_status_check'
    ) THEN
        ALTER TABLE profile_media
            ADD CONSTRAINT profile_media_review_status_check
            CHECK (review_status IN ('pending','approved','retake_required','flagged','rejected'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_profile_media_review_status
    ON profile_media (review_status, created_at DESC)
    WHERE media_type = 'profile_photo';

-- The notification service already supports audit references; older fresh
-- homepage schemas did not yet carry these optional columns.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS actor_id INT;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS reference_type TEXT;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS reference_id UUID;
