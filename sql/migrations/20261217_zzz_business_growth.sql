CREATE TABLE IF NOT EXISTS business_catalog_photos (
 id SERIAL PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES business_catalog(id) ON DELETE CASCADE,
 image_bytes BYTEA CHECK (octet_length(image_bytes)<=650000),
 alt VARCHAR(120) NOT NULL DEFAULT '',
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','rejected','withdrawn')),
 review_reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, reviewed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(state NOT IN ('pending','published') OR image_bytes IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_catalog_photos_item ON business_catalog_photos(item_id,state);
CREATE TABLE IF NOT EXISTS business_customer_reviews (
 id SERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES business_directory(id) ON DELETE CASCADE,
 author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 rating SMALLINT NOT NULL CHECK(rating BETWEEN 1 AND 5), body VARCHAR(600) NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','rejected','withdrawn')),
 review_reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, reviewed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 UNIQUE(business_id,author_id)
);
CREATE INDEX IF NOT EXISTS idx_business_reviews_visible ON business_customer_reviews(business_id,updated_at DESC) WHERE state='published';
CREATE TABLE IF NOT EXISTS business_daily_engagement (
 business_id INTEGER NOT NULL REFERENCES business_directory(id) ON DELETE CASCADE,
 metric_day DATE NOT NULL, metric TEXT NOT NULL CHECK(metric IN ('view','profile_click','photo_open')),
 visitor_digest BYTEA NOT NULL CHECK(octet_length(visitor_digest)=32),
 PRIMARY KEY(business_id,metric_day,metric,visitor_digest)
);
CREATE TABLE IF NOT EXISTS business_promotions (
 id SERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES business_directory(id) ON DELETE CASCADE,
 days SMALLINT NOT NULL CHECK(days IN (3,7,14)), message VARCHAR(240) NOT NULL DEFAULT '',
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','rejected','withdrawn')),
 starts_at TIMESTAMPTZ, ends_at TIMESTAMPTZ,
 review_reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, reviewed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_business_promotions_visible ON business_promotions(business_id,ends_at) WHERE state='published';
CREATE INDEX IF NOT EXISTS idx_business_promotions_pending ON business_promotions(business_id) WHERE state='pending';
