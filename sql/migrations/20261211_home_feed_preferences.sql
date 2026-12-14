CREATE TABLE IF NOT EXISTS home_feed_preferences (
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
 reason TEXT NOT NULL CHECK(reason IN ('hide','not_interested')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY(user_id,post_id)
);
ALTER TABLE home_feed_preferences ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON home_feed_preferences FROM PUBLIC;
