CREATE TABLE IF NOT EXISTS dating_photos (
 id UUID PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 image BYTEA NOT NULL CHECK(octet_length(image)<=2097152),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS dating_photos_owner_idx ON dating_photos(user_id);
