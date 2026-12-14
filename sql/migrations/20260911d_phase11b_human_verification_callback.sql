-- Phase 11B — Human verification operational readiness: provider callback ledger.
--
-- Additive and idempotent.  Adds a one-time consumption ledger so a signed
-- provider callback for a given (provider, provider_reference) is applied
-- exactly once.  Replays of an identical verdict are harmless duplicates; a
-- conflicting verdict for an already-consumed reference is rejected without
-- changing the human-verification state.
--
-- No destructive changes.  No biometric columns.  Existing rows untouched.

CREATE TABLE IF NOT EXISTS human_verification_callback (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    provider_reference TEXT NOT NULL,
    action TEXT NOT NULL,
    session_id TEXT,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_hv_callback_action'
    ) THEN
        ALTER TABLE human_verification_callback
            ADD CONSTRAINT ck_hv_callback_action
            CHECK (action IN ('passed', 'failed', 'expired', 'error'));
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_hv_callback_provider_reference
    ON human_verification_callback (provider, provider_reference);

CREATE INDEX IF NOT EXISTS idx_hv_callback_user_received
    ON human_verification_callback (user_id, received_at DESC);