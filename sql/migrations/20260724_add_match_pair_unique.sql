-- Canonical unique pair for matches
-- Safe to run multiple times.
CREATE UNIQUE INDEX IF NOT EXISTS idx_matches_pair_unique
ON matches (LEAST(user_id_1, user_id_2), GREATEST(user_id_1, user_id_2));
