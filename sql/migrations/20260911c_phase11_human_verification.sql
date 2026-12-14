-- ---------------------------------------------------------------------------
-- NamVibe Phase 11 — human/liveness verification architecture
-- PostgreSQL (Neon) · Idempotent · Safe to re-run
--
-- WHAT THIS ADDS
--   • Normalizes registration_account.human_verification_state to include
--     'required','expired','error' while preserving all existing values.
--   • Adds non-biometric metadata columns for provider session tracking.
--   • Extends verification_audit.action allow-list with explicit
--     human_verification_passed/failed/expired/error audit events.
--
-- HARD RULES
--   • No raw biometric images/video/embeddings are ever stored.
--   • No provider secrets are stored or logged.
--   • No fake liveness or development shortcuts.
-- ---------------------------------------------------------------------------

-- -------------------------------------------------------------
-- 1. Human verification state machine (extend CHECK constraint)
-- -------------------------------------------------------------
-- Drop the auto-named CHECK from the original 20260910 migration
-- and the explicit named one, then re-create with the full normalised
-- set.  All legacy values (not_configured, unattempted, attempted,
-- rejected) are retained so existing rows are never violated.

DO $$
BEGIN
  -- Drop auto-named constraint (from inline CHECK in 20260910 migration)
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'registration_account_human_verification_state_check'
      AND conrelid = 'registration_account'::regclass
  ) THEN
    ALTER TABLE registration_account
      DROP CONSTRAINT registration_account_human_verification_state_check;
  END IF;

  -- Drop any previously applied Phase 11 named constraint
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'ck_reg_account_human_state'
      AND conrelid = 'registration_account'::regclass
  ) THEN
    ALTER TABLE registration_account
      DROP CONSTRAINT ck_reg_account_human_state;
  END IF;
END $$;

ALTER TABLE registration_account ADD CONSTRAINT ck_reg_account_human_state
  CHECK (human_verification_state IN (
    -- original values (preserved for existing rows)
    'not_configured', 'unattempted', 'attempted', 'pending',
    'passed', 'failed', 'rejected',
    -- Phase 11 normalised values
    'required', 'expired', 'error'
  ));

-- -------------------------------------------------------------
-- 2. Non-biometric provider metadata columns
-- -------------------------------------------------------------
-- Every column here stores only opaque references and timestamps.
-- NO image bytes, NO embeddings, NO face templates, NO document scans.

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'human_provider_reference'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN human_provider_reference TEXT;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'human_captured_at'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN human_captured_at TIMESTAMPTZ;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'human_expires_at'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN human_expires_at TIMESTAMPTZ;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'human_failure_reason'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN human_failure_reason TEXT;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'human_metadata'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN human_metadata JSONB NOT NULL DEFAULT '{}'::jsonb;
  END IF;
END $$;

-- -------------------------------------------------------------
-- 3. Extend verification_audit.action allow-list
-- -------------------------------------------------------------
-- Drop the auto-named constraint (20260910) and the M9 named one
-- (20260911), then re-create a single authoritative constraint.

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'verification_audit_action_check'
      AND conrelid = 'verification_audit'::regclass
  ) THEN
    ALTER TABLE verification_audit
      DROP CONSTRAINT verification_audit_action_check;
  END IF;

  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'verification_audit_action_ck'
      AND conrelid = 'verification_audit'::regclass
  ) THEN
    ALTER TABLE verification_audit
      DROP CONSTRAINT verification_audit_action_ck;
  END IF;
END $$;

ALTER TABLE verification_audit ADD CONSTRAINT verification_audit_action_ck
  CHECK (action IN (
    -- original actions
    'account_created','phone_verified','email_verified',
    'verification_submitted','verification_resubmitted',
    'admin_approve','admin_reject','admin_request_more',
    'admin_suspend','admin_block','admin_unblock',
    -- M9 (20260911)
    'human_verification_started','human_verification_pending',
    'human_verification_approved','human_verification_rejected',
    -- Phase 11: explicit lifecycle events
    'human_verification_passed',
    'human_verification_failed',
    'human_verification_expired',
    'human_verification_error'
  ));

-- =============================================================
-- DONE — Phase 11 human/liveness verification architecture
-- =============================================================
