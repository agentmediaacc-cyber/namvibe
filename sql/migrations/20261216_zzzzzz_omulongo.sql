CREATE TABLE IF NOT EXISTS omulongo_rooms (
 code text PRIMARY KEY, public boolean NOT NULL,
 members integer[] NOT NULL CHECK (cardinality(members) BETWEEN 1 AND 4),
 game jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS omulongo_recent ON omulongo_rooms(updated_at DESC);
CREATE TABLE IF NOT EXISTS omulongo_results (
 match_id text NOT NULL,user_id integer NOT NULL, points integer NOT NULL, result text NOT NULL,
 finished_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(match_id,user_id)
);
CREATE INDEX IF NOT EXISTS omulongo_history ON omulongo_results(user_id,finished_at DESC);
