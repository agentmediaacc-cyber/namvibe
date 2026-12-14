-- Wallet ledger migration
-- Adds version-based optimistic locking to wallet
-- Creates wallet_transactions, gift_transactions, subscriptions tables

ALTER TABLE wallet ADD COLUMN IF NOT EXISTS version INT DEFAULT 1;

CREATE TABLE IF NOT EXISTS wallet_transactions (
  id              SERIAL PRIMARY KEY,
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  type            TEXT NOT NULL CHECK (type IN ('credit','debit','refund','adjustment')),
  amount          INT NOT NULL,
  balance_before  INT NOT NULL DEFAULT 0,
  balance_after   INT NOT NULL DEFAULT 0,
  currency        TEXT NOT NULL DEFAULT 'coins',
  reference_type  TEXT,
  reference_id    TEXT,
  description     TEXT,
  status          TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('pending','completed','failed','refunded')),
  created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS gift_transactions (
  id              SERIAL PRIMARY KEY,
  sender_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  receiver_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  gift_name       TEXT NOT NULL,
  gift_price      INT NOT NULL,
  message         TEXT,
  sender_balance_before  INT NOT NULL DEFAULT 0,
  sender_balance_after   INT NOT NULL DEFAULT 0,
  receiver_balance_before INT NOT NULL DEFAULT 0,
  receiver_balance_after  INT NOT NULL DEFAULT 0,
  status          TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed','refunded')),
  created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS subscriptions (
  id              SERIAL PRIMARY KEY,
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plan_type       TEXT NOT NULL CHECK (plan_type IN ('monthly','annual','creator_pro')),
  status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','cancelled','expired','past_due')),
  start_date      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  end_date        TIMESTAMPTZ,
  cancelled_at    TIMESTAMPTZ,
  auto_renew      BOOLEAN DEFAULT TRUE,
  provider        TEXT DEFAULT 'manual' CHECK (provider IN ('stripe','paypal','manual','admin')),
  provider_subscription_id TEXT,
  amount          INT NOT NULL DEFAULT 0,
  currency        TEXT NOT NULL DEFAULT 'usd',
  created_at      TIMESTAMPTZ DEFAULT NOW(),
  updated_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_wallet_transactions_user ON wallet_transactions (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wallet_transactions_type ON wallet_transactions (type);
CREATE INDEX IF NOT EXISTS idx_wallet_transactions_ref ON wallet_transactions (reference_type, reference_id);
CREATE INDEX IF NOT EXISTS idx_gift_transactions_sender ON gift_transactions (sender_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_gift_transactions_receiver ON gift_transactions (receiver_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_subscriptions_user ON subscriptions (user_id);
CREATE INDEX IF NOT EXISTS idx_subscriptions_status ON subscriptions (status);
CREATE INDEX IF NOT EXISTS idx_subscriptions_expiry ON subscriptions (end_date) WHERE status = 'active';
