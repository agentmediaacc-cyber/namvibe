CREATE TABLE IF NOT EXISTS snakes_rooms (
 code text PRIMARY KEY,
 public boolean NOT NULL,
 members integer[] NOT NULL CHECK (cardinality(members) BETWEEN 1 AND 4),
 game jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS snakes_recent ON snakes_rooms(updated_at DESC);
CREATE INDEX IF NOT EXISTS snakes_members ON snakes_rooms USING gin(members);
