-- ---------------------------------------------------------------------------
-- NamVibe Phase 12 — Registration verification redesign.
-- PostgreSQL (Neon) · Additive · Idempotent · Safe to re-run
--
-- WHAT THIS ADDS
--   • whatsapp_verification — the one-time WhatsApp verification attempt
--     table.  Each row carries a keyed HMAC-SHA256 digest of the one-time
--     code (plaintext is never persisted), the registration phone the code
--     is bound to, an attempt budget, an expiry, and the consumption ledger
--     (provider + provider_reference + consumed_at).  The unique partial
--     index on (provider, provider_reference) is the replay-protection
--     guard: a signed inbound event can be consumed exactly once.
--   • registration_account.whatsapp_* — normalized WhatsApp verification
--     state for the account (not_started / pending / passed / failed /
--     expired) plus the verified sender number binding and provider
--     reference.
--   • registration_account.email_verification_state — deferred by default.
--     Email verification is NOT required this phase; this column is the
--     single place to flip that later without redesigning registration.
--   • Extends verification_audit.action allow-list with the WhatsApp and
--     email-deferred lifecycle events.
--
-- HARD RULES
--   • No raw WhatsApp payloads, access tokens, signing secrets,
--     biometric templates, face embeddings or raw captures are stored.
--   • No destructive changes; existing rows untouched; old tables kept.
-- ---------------------------------------------------------------------------

-- -------------------------------------------------------------
-- 1. WHATSAPP VERIFICATION ATTEMPTS (single-use code + replay ledger)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS whatsapp_verification (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  code_hash         TEXT NOT NULL,
  phone_e164        TEXT NOT NULL,
  status            TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN (
                      'pending','verified','expired','failed','superseded'
                    )),
  attempts_made     SMALLINT NOT NULL DEFAULT 0,
  max_attempts      SMALLINT NOT NULL DEFAULT 5,
  expires_at        TIMESTAMPTZ NOT NULL,
  consumed_at       TIMESTAMPTZ,
  provider          TEXT DEFAULT 'none',
  provider_reference TEXT,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_wa_verif_user
  ON whatsapp_verification (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_wa_verif_pending
  ON whatsapp_verification (status, expires_at)
  WHERE status IN ('pending','superseded');

-- Replay protection: a provider event (provider, provider_reference) can be
-- consumed onto at most one attempt row, and that row records the verdict.
CREATE UNIQUE INDEX IF NOT EXISTS uq_wa_verification_provider_reference
  ON whatsapp_verification (provider, provider_reference)
  WHERE provider_reference IS NOT NULL;

-- -------------------------------------------------------------
-- 2. REGISTRATION_ACCOUNT — WhatsApp + email verification state
-- -------------------------------------------------------------

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'whatsapp_verification_state'
  ) THEN
    ALTER TABLE registration_account
      ADD COLUMN whatsapp_verification_state TEXT NOT NULL DEFAULT 'not_started';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'whatsapp_sender_number'
  ) THEN
    ALTER TABLE registration_account ADD COLUMN whatsapp_sender_number TEXT;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'whatsapp_verified_at'
  ) THEN
    ALTER TABLE registration_account ADD COLUMN whatsapp_verified_at TIMESTAMPTZ;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'whatsapp_provider'
  ) THEN
    ALTER TABLE registration_account ADD COLUMN whatsapp_provider TEXT DEFAULT 'none';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'whatsapp_provider_reference'
  ) THEN
    ALTER TABLE registration_account ADD COLUMN whatsapp_provider_reference TEXT;
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'registration_account'
      AND column_name = 'email_verification_state'
  ) THEN
    -- Deferred by default this phase.  Enabling later is a one-line flip.
    ALTER TABLE registration_account
      ADD COLUMN email_verification_state TEXT NOT NULL DEFAULT 'deferred';
  END IF;
END $$;

-- Whats App state CHECK (re-created idempotently).
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'ck_reg_account_whatsapp_state'
      AND conrelid = 'registration_account'::regclass
  ) THEN
    ALTER TABLE registration_account DROP CONSTRAINT ck_reg_account_whatsapp_state;
  END IF;
END $$;

ALTER TABLE registration_account ADD CONSTRAINT ck_reg_account_whatsapp_state
  CHECK (whatsapp_verification_state IN (
    'not_started','pending','passed','failed','expired'
  ));

-- Email verification state CHECK (deferred by default).
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'ck_reg_account_email_state'
      AND conrelid = 'registration_account'::regclass
  ) THEN
    ALTER TABLE registration_account DROP CONSTRAINT ck_reg_account_email_state;
  END IF;
END $$;

ALTER TABLE registration_account ADD CONSTRAINT ck_reg_account_email_state
  CHECK (email_verification_state IN ('deferred','not_required','passed'));

CREATE INDEX IF NOT EXISTS idx_reg_account_whatsapp_state
  ON registration_account (whatsapp_verification_state)
  WHERE whatsapp_verification_state IN ('pending','passed');

-- -------------------------------------------------------------
-- 3. EXTEND verification_audit.action allow-list
-- -------------------------------------------------------------
DO $$
BEGIN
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
    -- human verification lifecycle (Phase 11)
    'human_verification_started','human_verification_pending',
    'human_verification_approved','human_verification_rejected',
    'human_verification_passed','human_verification_failed',
    'human_verification_expired','human_verification_error',
    -- WhatsApp verification lifecycle (Phase 12)
    'whatsapp_verification_started','whatsapp_verification_passed',
    'whatsapp_verification_failed','whatsapp_verification_expired',
    'whatsapp_verification_superseded','whatsapp_verification_error',
    -- email state (Phase 12: deferred)
    'email_verification_deferred'
  ));

-- =============================================================
-- DONE — Phase 12 registration verification redesign
-- =============================================================