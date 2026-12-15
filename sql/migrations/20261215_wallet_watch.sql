-- Keyed destination fingerprints let finance see matching requests without exposing account numbers.
ALTER TABLE wallet_requests ADD COLUMN IF NOT EXISTS payout_key text;
CREATE INDEX IF NOT EXISTS wallet_payout_destination ON wallet_requests(payout_key,user_id)
 WHERE kind='withdraw' AND state<>'rejected';
CREATE TABLE IF NOT EXISTS wallet_risk_reviews (
 ref text PRIMARY KEY REFERENCES wallet_requests(ref) ON DELETE CASCADE,
 reviewer integer NOT NULL REFERENCES users,
 checked_at timestamptz NOT NULL DEFAULT now(),
 matched_refs text[] NOT NULL
);
