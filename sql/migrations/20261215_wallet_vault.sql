CREATE TABLE IF NOT EXISTS wallet_vault (
 user_id integer PRIMARY KEY REFERENCES users ON DELETE CASCADE,
 pin_hash text, failures integer NOT NULL DEFAULT 0, locked_until timestamptz,
 token_hash text, unlocked_until timestamptz
);
ALTER TABLE wallet_topups DROP CONSTRAINT IF EXISTS wallet_topups_method_check;
ALTER TABLE wallet_topups ADD CONSTRAINT wallet_topups_method_check CHECK(method IN ('ewallet','fnb','blue','maris','bank'));
CREATE TABLE IF NOT EXISTS wallet_requests (
 ref text PRIMARY KEY,
 user_id integer NOT NULL REFERENCES users,
 kind text NOT NULL CHECK(kind IN ('deposit','withdraw')),
 method text NOT NULL CHECK(method IN ('ewallet','fnb','blue','maris','bank')),
 coins integer NOT NULL CHECK(coins BETWEEN 1 AND 99999999),
 details bytea NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 sent_at timestamptz,
 topup_id integer UNIQUE REFERENCES wallet_topups,
 hold_id integer UNIQUE REFERENCES wallet_transactions,
 release_id integer UNIQUE REFERENCES wallet_transactions,
 state text NOT NULL CHECK(state IN ('issued','cancelled','sent','held','processing','paid','rejected')),
 reviewer integer REFERENCES users CHECK(reviewer<>user_id),
 reviewed_at timestamptz,
 payout_hash text UNIQUE,
 CHECK ((kind='deposit' AND state IN ('issued','sent','cancelled') AND hold_id IS NULL
         AND (state='sent')=(topup_id IS NOT NULL))
 OR (kind='withdraw' AND state IN ('held','processing','paid','rejected') AND hold_id IS NOT NULL
     AND topup_id IS NULL AND coins>=2 AND method=CASE WHEN coins<=10 THEN 'ewallet' ELSE 'bank' END
     AND (state='paid')=(payout_hash IS NOT NULL) AND (state='rejected')=(release_id IS NOT NULL)))
);
CREATE UNIQUE INDEX IF NOT EXISTS wallet_requests_open ON wallet_requests(user_id,kind)
 WHERE state IN ('issued','held','processing');
CREATE INDEX IF NOT EXISTS wallet_requests_history ON wallet_requests(user_id,created_at DESC);
CREATE TABLE IF NOT EXISTS wallet_destination (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 details bytea NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
);
