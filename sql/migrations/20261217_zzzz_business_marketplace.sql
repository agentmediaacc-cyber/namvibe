ALTER TABLE business_directory ADD COLUMN IF NOT EXISTS accept_requests BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS business_saved_items (
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 item_id INTEGER NOT NULL REFERENCES business_catalog(id) ON DELETE CASCADE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(user_id,item_id)
);
CREATE TABLE IF NOT EXISTS business_cart_items (
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 item_id INTEGER NOT NULL REFERENCES business_catalog(id) ON DELETE CASCADE,
 quantity SMALLINT NOT NULL CHECK(quantity BETWEEN 1 AND 20),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(user_id,item_id)
);
CREATE TABLE IF NOT EXISTS business_customer_requests (
 id BIGSERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES business_directory(id) ON DELETE CASCADE,
 customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 business_name VARCHAR(80) NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('enquiry','appointment','cart')),
 item_id INTEGER REFERENCES business_catalog(id) ON DELETE SET NULL,
 item_title VARCHAR(100), message VARCHAR(500) NOT NULL DEFAULT '',
 requested_at TIMESTAMPTZ, state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','accepted','declined','cancelled','completed')),
 response VARCHAR(400), owner_visible BOOLEAN NOT NULL DEFAULT TRUE,
 client_key UUID NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(customer_id,client_key), CHECK((kind='appointment')=(requested_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_business_market_customer ON business_customer_requests(customer_id,updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_business_market_owner ON business_customer_requests(business_id,updated_at DESC) WHERE owner_visible;
CREATE INDEX IF NOT EXISTS idx_business_market_booking ON business_customer_requests(business_id,requested_at) WHERE kind='appointment' AND state='accepted' AND owner_visible;
CREATE TABLE IF NOT EXISTS business_request_lines (
 id BIGSERIAL PRIMARY KEY, request_id BIGINT NOT NULL REFERENCES business_customer_requests(id) ON DELETE CASCADE,
 item_id INTEGER REFERENCES business_catalog(id) ON DELETE SET NULL,
 title VARCHAR(100) NOT NULL, quantity SMALLINT NOT NULL CHECK(quantity BETWEEN 1 AND 20),
 unit_price NUMERIC(12,2) NOT NULL CHECK(unit_price>=0), UNIQUE(request_id,item_id)
);

CREATE TABLE IF NOT EXISTS business_request_messages (
 id BIGSERIAL PRIMARY KEY, request_id BIGINT NOT NULL REFERENCES business_customer_requests(id) ON DELETE CASCADE,
 sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, body VARCHAR(500) NOT NULL,
 client_key UUID NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), UNIQUE(request_id,sender_id,client_key)
);
CREATE INDEX IF NOT EXISTS idx_business_request_message_sender ON business_request_messages(sender_id,created_at DESC);
