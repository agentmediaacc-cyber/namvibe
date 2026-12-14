ALTER TABLE dating_interests ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'like' CHECK (kind IN ('like','rose','super'));
