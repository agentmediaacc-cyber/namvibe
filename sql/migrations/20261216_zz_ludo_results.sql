CREATE TABLE IF NOT EXISTS ludo_results (
 room_code text NOT NULL,
 finish_revision integer NOT NULL,
 user_id integer NOT NULL,
 won boolean NOT NULL,
 solo boolean NOT NULL,
 pieces integer NOT NULL,
 finished_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(room_code,finish_revision,user_id)
);
CREATE INDEX IF NOT EXISTS ludo_results_user ON ludo_results(user_id,finished_at DESC);
