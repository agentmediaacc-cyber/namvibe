CREATE TABLE IF NOT EXISTS ludo_rooms (
 code text PRIMARY KEY,
 public boolean NOT NULL,
 members integer[] NOT NULL,
 game jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (cardinality(members) BETWEEN 1 AND 4)
);
CREATE INDEX IF NOT EXISTS ludo_recent ON ludo_rooms(updated_at DESC);
CREATE INDEX IF NOT EXISTS ludo_members ON ludo_rooms USING gin(members);
