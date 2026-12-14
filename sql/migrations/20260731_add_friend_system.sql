-- Friend request and friendship tables
-- Idempotent migration

CREATE TABLE IF NOT EXISTS friend_requests (
  id            SERIAL PRIMARY KEY,
  sender_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  receiver_id   INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  status        TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','accepted','rejected','cancelled','expired')),
  message       TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW(),
  responded_at  TIMESTAMPTZ,
  CHECK (sender_id != receiver_id)
);

CREATE TABLE IF NOT EXISTS friends (
  id            SERIAL PRIMARY KEY,
  user_one      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  user_two      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at    TIMESTAMPTZ DEFAULT NOW(),
  CHECK (user_one < user_two),
  UNIQUE (user_one, user_two)
);

-- Indexes for friend_requests
CREATE INDEX IF NOT EXISTS idx_fr_sender ON friend_requests (sender_id, status);
CREATE INDEX IF NOT EXISTS idx_fr_receiver ON friend_requests (receiver_id, status);
CREATE INDEX IF NOT EXISTS idx_fr_status ON friend_requests (status);

-- Indexes for friends
CREATE INDEX IF NOT EXISTS idx_friends_one ON friends (user_one);
CREATE INDEX IF NOT EXISTS idx_friends_two ON friends (user_two);
CREATE INDEX IF NOT EXISTS idx_friends_pair ON friends (user_one, user_two);

-- Add friend-related privacy setting if not present
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_name = 'profile_privacy_v2' AND column_name = 'friend_list_visibility'
  ) THEN
    ALTER TABLE profile_privacy_v2 ADD COLUMN friend_list_visibility TEXT DEFAULT 'public'
      CHECK (friend_list_visibility IN ('public','members','friends','nobody'));
  END IF;
END $$;
