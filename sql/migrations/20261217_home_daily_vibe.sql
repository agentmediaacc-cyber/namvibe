CREATE TABLE IF NOT EXISTS home_daily_vibe_votes (
    vote_day DATE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    option_index SMALLINT NOT NULL CHECK (option_index BETWEEN 0 AND 3),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (vote_day,user_id)
);
CREATE INDEX IF NOT EXISTS idx_home_daily_vibe_user ON home_daily_vibe_votes(user_id);
