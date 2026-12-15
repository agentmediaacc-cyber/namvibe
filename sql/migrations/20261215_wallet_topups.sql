CREATE TABLE IF NOT EXISTS wallet_topups (
    id serial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES users(id),
    method text NOT NULL CHECK (method IN ('ewallet','fnb','blue','maris')),
    amount_nad integer NOT NULL CHECK (amount_nad > 0 AND amount_nad % 10 = 0),
    coins integer GENERATED ALWAYS AS (amount_nad / 10) STORED,
    sender_suffix text NOT NULL CHECK (sender_suffix ~ '^[0-9]{4}$'),
    paid_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'pending',
    reviewed_by integer REFERENCES users(id) CHECK (reviewed_by <> user_id),
    reviewed_at timestamptz,
    receipt_hash text UNIQUE,
    transaction_id integer UNIQUE REFERENCES wallet_transactions(id),
    reason text,
    CHECK (
      (status='pending' AND reviewed_by IS NULL AND reviewed_at IS NULL AND receipt_hash IS NULL AND transaction_id IS NULL AND reason IS NULL)
      OR (status='approved' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND receipt_hash IS NOT NULL AND transaction_id IS NOT NULL AND reason IS NULL)
      OR (status='rejected' AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL AND receipt_hash IS NULL AND transaction_id IS NULL AND reason IS NOT NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS wallet_topups_pending ON wallet_topups(user_id) WHERE status='pending';
CREATE INDEX IF NOT EXISTS wallet_topups_history ON wallet_topups(user_id,id DESC);
CREATE INDEX IF NOT EXISTS wallet_topups_queue ON wallet_topups(status,id);
