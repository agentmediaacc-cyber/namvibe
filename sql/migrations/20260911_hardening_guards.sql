-- ---------------------------------------------------------------------------
-- NamVibe Hardening Pass — Phase 1/H2/M4/M5/M9
-- Idempotent, safe guards applied to an existing production dataset.
--
--   H2 : (application layer) users.account_status is the authoritative guard
--   M4 : uniqueness of a VERIFIED phone number (partial unique index)
--   M5 : case-insensitive unique usernames (no silent deletes/merges)
--   M9 : extend verification_audit.action so future human-verification steps
--        can write to the trail
-- ---------------------------------------------------------------------------

-- -------------------------------------------------------------
-- M9: extend the verification_audit action allow-list (idempotent)
-- -------------------------------------------------------------
ALTER TABLE verification_audit DROP CONSTRAINT IF EXISTS verification_audit_action_check;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'verification_audit_action_ck'
      AND conrelid = 'verification_audit'::regclass
  ) THEN
    ALTER TABLE verification_audit
      ADD CONSTRAINT verification_audit_action_ck
      CHECK (action IN (
        'account_created','phone_verified','email_verified',
        'verification_submitted','verification_resubmitted',
        'admin_approve','admin_reject','admin_request_more',
        'admin_suspend','admin_block','admin_unblock',
        'human_verification_started','human_verification_pending',
        'human_verification_approved','human_verification_rejected'
      ));
  END IF;
END $$;

-- -------------------------------------------------------------
-- M4: a phone may only be linked to ONE verified registration account.
-- Data is checked first: if a legacy collision existed we would NOT drop
-- data silently, we would only log the blocker. The live dataset has none.
-- -------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE tablename = 'registration_account'
      AND indexname = 'uq_reg_account_phone_verified'
  ) THEN
    IF EXISTS (
      SELECT phone_e164
      FROM registration_account
      WHERE phone_verified AND phone_e164 IS NOT NULL AND phone_e164 <> ''
      GROUP BY phone_e164
      HAVING COUNT(*) > 1
    ) THEN
      RAISE NOTICE 'M4 skipped: duplicate verified phone rows exist. Resolve before creating the index.';
    ELSE
      CREATE UNIQUE INDEX uq_reg_account_phone_verified
        ON registration_account (phone_e164)
        WHERE phone_verified;
    END IF;
  END IF;
END $$;

-- -------------------------------------------------------------
-- M5: usernames are case-insensitively unique for canonical @mention URLs.
-- Collisions are reported, never silently deleted/merged. Live data is clean.
-- -------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_indexes
    WHERE tablename = 'users'
      AND indexname = 'uq_users_username_lower'
  ) THEN
    IF EXISTS (
      SELECT LOWER(username)
      FROM users
      WHERE username IS NOT NULL AND username <> ''
      GROUP BY LOWER(username)
      HAVING COUNT(*) > 1
    ) THEN
      RAISE NOTICE 'M5 skipped: case-colliding usernames exist. Report and resolve first.';
    ELSE
      CREATE UNIQUE INDEX uq_users_username_lower ON users (LOWER(username));
    END IF;
  END IF;
END $$;