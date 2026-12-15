-- A coin's permanent serial is its random issue code and its ordinal within that issue.
-- Each issue reserves a disjoint interval. Never delete paid or spent serials for reuse.
CREATE TABLE IF NOT EXISTS wallet_issues (
 id bigserial PRIMARY KEY,
 code text UNIQUE NOT NULL,
 origin integer NOT NULL UNIQUE REFERENCES wallet_transactions ON DELETE CASCADE,
 quantity integer NOT NULL CHECK(quantity BETWEEN 1 AND 99999999)
);
CREATE TABLE IF NOT EXISTS wallet_serials (
 id bigserial PRIMARY KEY,
 issue bigint NOT NULL REFERENCES wallet_issues ON DELETE CASCADE,
 first_no integer NOT NULL CHECK(first_no>0),
 last_no integer NOT NULL CHECK(last_no>=first_no AND last_no<=99999999),
 holder integer NOT NULL REFERENCES users ON DELETE CASCADE,
 earned boolean NOT NULL,
 reserved text NOT NULL DEFAULT '',
 signature text NOT NULL,
 EXCLUDE USING gist (int8range(issue*100000000+first_no,issue*100000000+last_no,'[]') WITH &&)
);
CREATE INDEX IF NOT EXISTS wallet_serial_holder ON wallet_serials(holder,reserved);
CREATE TABLE IF NOT EXISTS wallet_movements (
 ref text PRIMARY KEY,
 sender integer NOT NULL REFERENCES users ON DELETE CASCADE,
 recipient integer NOT NULL REFERENCES users ON DELETE CASCADE CHECK(recipient<>sender),
 quantity integer NOT NULL CHECK(quantity>0),
 category text NOT NULL CHECK(category IN ('transfer','gift','live')),
 request_id uuid NOT NULL,
 codes jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(sender,request_id)
);
CREATE TABLE IF NOT EXISTS wallet_incidents (
 ref text PRIMARY KEY,
 holder integer NOT NULL REFERENCES users ON DELETE CASCADE,
 reason text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 cleared_at timestamptz,
 cleared_by integer REFERENCES users
);
CREATE UNIQUE INDEX IF NOT EXISTS wallet_active_incident ON wallet_incidents(holder) WHERE cleared_at IS NULL;
