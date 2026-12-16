ALTER TABLE snakes_rooms DROP CONSTRAINT IF EXISTS snakes_rooms_members_check;
ALTER TABLE snakes_rooms ADD CONSTRAINT snakes_rooms_members_check CHECK (cardinality(members) BETWEEN 1 AND 10);
CREATE TABLE IF NOT EXISTS snakes_scores (
 match_id text NOT NULL, user_id integer NOT NULL, points integer NOT NULL,
 won boolean NOT NULL, rolls integer NOT NULL, position integer NOT NULL,
 finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(match_id,user_id)
);
CREATE INDEX IF NOT EXISTS snakes_scores_recent ON snakes_scores(finished_at DESC);
CREATE INDEX IF NOT EXISTS snakes_scores_member ON snakes_scores(user_id,finished_at DESC);
