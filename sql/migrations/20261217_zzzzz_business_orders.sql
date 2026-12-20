CREATE TABLE IF NOT EXISTS business_purchase_orders (
 id BIGSERIAL PRIMARY KEY, request_id BIGINT NOT NULL UNIQUE REFERENCES business_customer_requests(id) ON DELETE CASCADE,
 amount_nad NUMERIC(12,2) NOT NULL CHECK(amount_nad>0 AND amount_nad<=99999999.99),
 proposed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
 version INTEGER NOT NULL DEFAULT 1 CHECK(version>0),
 state TEXT NOT NULL DEFAULT 'negotiating' CHECK(state IN ('negotiating','agreed','confirmed','dispatched','received','completed','cancelled','disputed','resolved')),
 payment_method TEXT CHECK(payment_method='cod'),
 agreed_at TIMESTAMPTZ, dispatched_at TIMESTAMPTZ, received_at TIMESTAMPTZ, cash_confirmed_at TIMESTAMPTZ,
 dispute_reason VARCHAR(500), resolution VARCHAR(500),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(state NOT IN ('confirmed','dispatched','received','completed') OR payment_method='cod'),
 CHECK(state<>'completed' OR (received_at IS NOT NULL AND cash_confirmed_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_business_order_disputes ON business_purchase_orders(updated_at DESC) WHERE state='disputed';
CREATE TABLE IF NOT EXISTS business_order_events (
 id BIGSERIAL PRIMARY KEY, order_id BIGINT NOT NULL REFERENCES business_purchase_orders(id) ON DELETE CASCADE,
 actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
 action TEXT NOT NULL, old_state TEXT, new_state TEXT NOT NULL, amount_nad NUMERIC(12,2) NOT NULL,
 note VARCHAR(500), created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_business_order_event ON business_order_events(order_id,id);
