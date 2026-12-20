CREATE TABLE IF NOT EXISTS namibia_region_follows (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  region_slug TEXT NOT NULL CHECK(region_slug IN ('erongo','hardap','kavango-east','kavango-west','kharas','khomas','kunene','ohangwena','omaheke','omusati','oshana','oshikoto','otjozondjupa','zambezi')),
  followed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(user_id,region_slug)
);
ALTER TABLE events ADD COLUMN IF NOT EXISTS region_slug TEXT CHECK(region_slug IN ('erongo','hardap','kavango-east','kavango-west','kharas','khomas','kunene','ohangwena','omaheke','omusati','oshana','oshikoto','otjozondjupa','zambezi'));
ALTER TABLE events ADD COLUMN IF NOT EXISTS publication_state TEXT NOT NULL DEFAULT 'published' CHECK(publication_state IN ('pending','published','rejected','withdrawn'));
ALTER TABLE events ALTER COLUMN publication_state SET DEFAULT 'pending';
ALTER TABLE events ADD COLUMN IF NOT EXISTS submitted_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE events ADD COLUMN IF NOT EXISTS reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE events ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ;
ALTER TABLE events ADD COLUMN IF NOT EXISTS review_reason TEXT;
CREATE INDEX IF NOT EXISTS idx_events_region_public ON events(region_slug,date_time) WHERE publication_state='published';
CREATE INDEX IF NOT EXISTS idx_events_submitter ON events(submitted_by,created_at DESC);
