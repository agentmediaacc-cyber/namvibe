CREATE TABLE IF NOT EXISTS story_shares (
    story_id integer NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
    user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    shared_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (story_id, user_id)
);
