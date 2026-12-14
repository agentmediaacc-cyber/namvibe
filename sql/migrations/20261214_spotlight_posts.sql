CREATE TABLE IF NOT EXISTS nv_spotlight_posts (
 id bigserial PRIMARY KEY,
 profile_id smallint NOT NULL REFERENCES nv_promos(id),
 author_id integer REFERENCES users(id) ON DELETE SET NULL,
 demo_uid integer REFERENCES users(id) ON DELETE CASCADE,
 nonce text NOT NULL UNIQUE,
 headline text NOT NULL CHECK (length(headline) BETWEEN 1 AND 130),
 caption text NOT NULL CHECK (length(caption) BETWEEN 1 AND 500),
 photo smallint NOT NULL CHECK (photo BETWEEN 0 AND 4),
 placement text NOT NULL CHECK (placement IN ('home','story','both')),
 posted_at timestamptz NOT NULL DEFAULT now(),
 ends_at timestamptz NOT NULL,
 stopped_at timestamptz,
 CHECK (ends_at > posted_at)
);
CREATE INDEX IF NOT EXISTS nv_spotlight_current ON nv_spotlight_posts(ends_at) WHERE stopped_at IS NULL;
