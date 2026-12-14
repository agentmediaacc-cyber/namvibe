CREATE TABLE IF NOT EXISTS dating_gift_prices (
 gift_key TEXT PRIMARY KEY,
 coin_price INTEGER NOT NULL CHECK(coin_price BETWEEN 1 AND 1000000),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
INSERT INTO dating_gift_prices(gift_key,coin_price) VALUES ('tulips',50),('gold_rose',150),('teddy',300),('bouquet',500),('diamond',1000),('ring',2500),('crown',5000),('palace',10000) ON CONFLICT DO NOTHING;
ALTER TABLE dating_gift_prices ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON dating_gift_prices FROM PUBLIC;
