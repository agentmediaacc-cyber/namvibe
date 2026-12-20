CREATE TABLE IF NOT EXISTS business_directory (
 id SERIAL PRIMARY KEY,
 user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
 business_name VARCHAR(80) NOT NULL,
 region_slug TEXT NOT NULL CHECK(region_slug IN ('erongo','hardap','kavango-east','kavango-west','kharas','khomas','kunene','ohangwena','omaheke','omusati','oshana','oshikoto','otjozondjupa','zambezi')),
 category TEXT NOT NULL CHECK(category IN ('food','retail','beauty','transport','tourism','services','creative','technology','agriculture','other')),
 town VARCHAR(80) NOT NULL,
 description VARCHAR(1000) NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','rejected','withdrawn')),
 review_reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, reviewed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_business_directory_region ON business_directory(region_slug,category,updated_at DESC) WHERE state='published';
CREATE TABLE IF NOT EXISTS business_catalog (
 id SERIAL PRIMARY KEY,
 business_id INTEGER NOT NULL REFERENCES business_directory(id) ON DELETE CASCADE,
 kind TEXT NOT NULL CHECK(kind IN ('product','service','offer')),
 title VARCHAR(100) NOT NULL, description VARCHAR(1000) NOT NULL,
 price NUMERIC(12,2) CHECK(price>=0),
 expires_on DATE,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','rejected','withdrawn')),
 review_reason VARCHAR(500), reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL, reviewed_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(kind<>'offer' OR expires_on IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_business_catalog_visible ON business_catalog(business_id,updated_at DESC) WHERE state='published';
CREATE INDEX IF NOT EXISTS idx_business_catalog_business ON business_catalog(business_id,created_at DESC);
