CREATE TABLE IF NOT EXISTS vibe_card_rooms (
 code text PRIMARY KEY, public boolean NOT NULL, members integer[] NOT NULL
 CHECK (cardinality(members) BETWEEN 1 AND 10), game jsonb NOT NULL,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS vibe_card_recent ON vibe_card_rooms(updated_at DESC);
CREATE TABLE IF NOT EXISTS vibe_card_results (
 match_id text NOT NULL,user_id integer NOT NULL,points integer NOT NULL,won boolean NOT NULL,
 cup boolean NOT NULL,finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(match_id,user_id)
);
CREATE INDEX IF NOT EXISTS vibe_card_scores ON vibe_card_results(user_id,finished_at DESC);
CREATE INDEX IF NOT EXISTS vibe_card_cup ON vibe_card_results(finished_at DESC) WHERE cup;
