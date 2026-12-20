CREATE TABLE seller_verification (
 user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 business_name VARCHAR(80) NOT NULL,
 seller_kind TEXT NOT NULL CHECK(seller_kind IN ('registered','individual')),
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','approved','rejected','changes_requested','suspended')),
 private_details BYTEA NOT NULL,
 evidence BYTEA NOT NULL,
 public_phone VARCHAR(16),
 payment_preference TEXT NOT NULL CHECK(payment_preference IN ('cod','collection')),
 reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
 submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), reviewed_at TIMESTAMPTZ,
 CHECK(state='approved' OR public_phone IS NULL)
);
CREATE INDEX seller_verification_queue ON seller_verification(state,submitted_at);
ALTER TABLE business_purchase_orders ADD COLUMN commission_rate NUMERIC(5,4) NOT NULL DEFAULT 0 CHECK(commission_rate BETWEEN 0 AND 1);
ALTER TABLE business_purchase_orders ALTER COLUMN commission_rate SET DEFAULT 0.03;
CREATE TABLE business_commission_ledger (
 order_id BIGINT PRIMARY KEY REFERENCES business_purchase_orders(id) ON DELETE RESTRICT,
 seller_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
 sale_nad NUMERIC(12,2) NOT NULL CHECK(sale_nad>0),
 rate NUMERIC(5,4) NOT NULL CHECK(rate BETWEEN 0 AND 1),
 fee_nad NUMERIC(12,2) NOT NULL CHECK(fee_nad>=0 AND fee_nad<=sale_nad),
 paid_nad NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK(paid_nad>=0 AND paid_nad<=fee_nad),
 reversed_nad NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK(reversed_nad>=0 AND reversed_nad<=fee_nad),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX business_commission_seller ON business_commission_ledger(seller_id,created_at DESC);
