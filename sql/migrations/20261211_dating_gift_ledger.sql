CREATE TABLE IF NOT EXISTS dating_gift_ledger (
 id UUID PRIMARY KEY,
 sender_id INTEGER NOT NULL REFERENCES dating_profiles(user_id) ON DELETE RESTRICT,
 recipient_id INTEGER NOT NULL REFERENCES dating_profiles(user_id) ON DELETE RESTRICT,
 gift_key TEXT NOT NULL,
 message TEXT NOT NULL DEFAULT '' CHECK(length(message)<=240),
 coin_price INTEGER NOT NULL DEFAULT 0 CHECK(coin_price>=0),
 redeemable_minor INTEGER NOT NULL DEFAULT 0 CHECK(redeemable_minor>=0),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(sender_id<>recipient_id)
);
CREATE INDEX IF NOT EXISTS dating_gift_received_idx ON dating_gift_ledger(recipient_id,created_at DESC);
CREATE INDEX IF NOT EXISTS dating_gift_sent_idx ON dating_gift_ledger(sender_id,created_at DESC);
ALTER TABLE dating_gift_ledger ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON dating_gift_ledger FROM PUBLIC;
