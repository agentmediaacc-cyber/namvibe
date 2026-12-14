-- =============================================================
-- NamVibe Secure Registration & Verification — Phase 1 Migration
-- PostgreSQL (Neon) · Idempotent · Safe to re-run
-- =============================================================
-- WHAT THIS ADDS
--   • users.account_status — the registration/verification state
--     machine (REGISTERED → PHONE_PENDING → EMAIL_PENDING →
--     HUMAN_VERIFICATION_PENDING → PENDING_ADMIN_REVIEW →
--     VERIFIED / REJECTED / SUSPENDED / BLOCKED).
--   • registration_account — legal identity (legal names, date of
--     birth, gender), contact verification state (phone/email),
--     and the human-verification provider slot. Kept SEPARATE from
--     the public profile tables so legal data is never serialized
--     to public profile output by default.
--   • registration_consent — explicit policy acceptances with
--     timestamp, version, user and IP.
--   • verification_attempt — phone OTP / email verification tokens.
--     Tokens are stored ONLY as SHA-256 digests, with attempt
--     limits, resend cooldown windows and expiry.
--   • verification_audit — immutable trail of registration and
--     verification milestones plus future admin decisions.
-- =============================================================

-- -------------------------------------------------------------
-- 1. ACCOUNT STATE MACHINE (users)
-- -------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = current_schema()
      AND table_name = 'users'
      AND column_name = 'account_status'
  ) THEN
    ALTER TABLE users ADD COLUMN account_status TEXT NOT NULL DEFAULT 'registered';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'ck_users_account_status'
  ) THEN
    ALTER TABLE users ADD CONSTRAINT ck_users_account_status
      CHECK (account_status IN (
        'registered',
        'phone_pending',
        'email_pending',
        'human_verification_pending',
        'pending_admin_review',
        'verified',
        'rejected',
        'suspended',
        'blocked'
      ));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_users_account_status
  ON users (account_status)
  WHERE account_status IN ('pending_admin_review', 'verified', 'suspended', 'blocked');

-- -------------------------------------------------------------
-- 2. LEGAL IDENTITY + CONTACT VERIFICATION (separate from public)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS registration_account (
  id                        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                   INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  -- Legal identity for verification (never serialized to public output)
  legal_first_name          TEXT NOT NULL,
  legal_last_name           TEXT NOT NULL,
  date_of_birth             DATE NOT NULL,
  age_at_registration       SMALLINT NOT NULL
                            CHECK (age_at_registration >= 1 AND age_at_registration <= 120),

  gender                    TEXT NOT NULL DEFAULT 'prefer_not'
                            CHECK (gender IN ('male','female','non_binary','other','prefer_not')),

  -- Contact verification state
  phone_e164                TEXT NOT NULL,
  phone_verified            BOOLEAN NOT NULL DEFAULT FALSE,
  phone_verified_at         TIMESTAMPTZ,
  email_verified            BOOLEAN NOT NULL DEFAULT FALSE,
  email_verified_at         TIMESTAMPTZ,

  -- Human / liveness verification architecture slot.
  -- 'not_configured' until a real provider is integrated.
  human_verification_state  TEXT NOT NULL DEFAULT 'not_configured'
                            CHECK (human_verification_state IN (
                              'not_configured','unattempted','attempted',
                              'pending','passed','failed','rejected'
                            )),
  human_provider            TEXT DEFAULT 'none',

  verification_submitted_at TIMESTAMPTZ,

  created_at                TIMESTAMPTZ DEFAULT NOW(),
  updated_at                TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_reg_account_user  ON registration_account (user_id);
CREATE INDEX IF NOT EXISTS idx_reg_account_phone ON registration_account (phone_e164) WHERE NOT phone_verified;

-- -------------------------------------------------------------
-- 3. CONSENT RECORDS (explicit acceptance, timestamped + versioned)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS registration_consent (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  policy_key          TEXT NOT NULL
                      CHECK (policy_key IN (
                        'terms','privacy','safety','verification_disclosure'
                      )),
  policy_version      TEXT NOT NULL,
  accepted_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  ip_address          TEXT,
  user_agent          TEXT,
  UNIQUE(user_id, policy_key)
);
CREATE INDEX IF NOT EXISTS idx_reg_consent_user ON registration_consent (user_id);

-- -------------------------------------------------------------
-- 4. VERIFICATION ATTEMPTS (OTP / email tokens — hashed only)
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS verification_attempt (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel             TEXT NOT NULL CHECK (channel IN ('phone','email')),
  purpose             TEXT NOT NULL DEFAULT 'onboarding',
  target              TEXT NOT NULL,
  token_hash          TEXT NOT NULL,
  status              TEXT NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending','verified','expired','failed')),
  attempts_made       SMALLINT NOT NULL DEFAULT 0,
  max_attempts        SMALLINT NOT NULL DEFAULT 5,
  expires_at          TIMESTAMPTZ NOT NULL,
  last_sent_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  verified_at         TIMESTAMPTZ,
  created_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_verif_attempt_user
  ON verification_attempt (user_id, channel, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_verif_attempt_pending
  ON verification_attempt (channel, status, expires_at) WHERE status = 'pending';

-- -------------------------------------------------------------
-- 5. VERIFICATION AUDIT TRAIL
-- -------------------------------------------------------------
CREATE TABLE IF NOT EXISTS verification_audit (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  actor_user_id   INT REFERENCES users(id),
  target_user_id  INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  action          TEXT NOT NULL
                  CHECK (action IN (
                    'account_created','phone_verified','email_verified',
                    'verification_submitted','verification_resubmitted',
                    'admin_approve','admin_reject','admin_request_more',
                    'admin_suspend','admin_block','admin_unblock'
                  )),
  reason          TEXT,
  details         JSONB,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_verif_audit_target
  ON verification_audit (target_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_verif_audit_actor
  ON verification_audit (actor_user_id, created_at DESC);

-- -------------------------------------------------------------
-- 6. updated_at trigger for registration_account
-- -------------------------------------------------------------
CREATE OR REPLACE FUNCTION fn_registration_account_updated()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_registration_account_updated ON registration_account;
CREATE TRIGGER trg_registration_account_updated
  BEFORE UPDATE ON registration_account
  FOR EACH ROW EXECUTE FUNCTION fn_registration_account_updated();

-- =============================================================
-- DONE — Phase 1 registration/verification schema applied
-- =============================================================