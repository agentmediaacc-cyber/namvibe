-- Registration repair: enforce the same case-insensitive email identity the
-- application already validates.  This migration is intentionally additive
-- and is not executed by this repair task.
--
-- Precondition: the read-only duplicate audit must report zero duplicate
-- groups.  If it does not, remediate those records before applying this.
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower
    ON users (LOWER(email));
