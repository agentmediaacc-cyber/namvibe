-- Signed-in hosts only. Preserve an audit trail after a live room is closed.
CREATE TABLE live_host_progress (
    stream_id bigint PRIMARY KEY,
    host_id bigint NOT NULL REFERENCES users(id),
    checked_at timestamptz,
    audience integer NOT NULL DEFAULT 0 CHECK (audience >= 0),
    video boolean NOT NULL DEFAULT false,
    base_ms bigint NOT NULL DEFAULT 0 CHECK (base_ms >= 0),
    crowd_ms bigint NOT NULL DEFAULT 0 CHECK (crowd_ms >= 0),
    points integer NOT NULL DEFAULT 0 CHECK (points >= 0)
);
CREATE INDEX live_host_progress_host ON live_host_progress(host_id);
CREATE TABLE live_host_conversions (
    id bigserial PRIMARY KEY,
    host_id bigint NOT NULL REFERENCES users(id),
    points integer NOT NULL CHECK (points = 160),
    created_at timestamptz NOT NULL DEFAULT now(),
    wallet_tx bigint UNIQUE REFERENCES wallet_transactions(id)
);
CREATE INDEX live_host_conversions_host ON live_host_conversions(host_id);
