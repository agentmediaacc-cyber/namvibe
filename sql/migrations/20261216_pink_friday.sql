CREATE TABLE IF NOT EXISTS pink_friday (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    season integer NOT NULL CHECK(season>0),
    episode integer NOT NULL CHECK(episode>0),
    phase text NOT NULL DEFAULT 'casting' CHECK(phase IN ('casting','live','closed')),
    starts_at timestamptz,
    stream_id bigint REFERENCES live_streams(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(season,episode)
);
CREATE UNIQUE INDEX IF NOT EXISTS pink_one_active ON pink_friday ((true)) WHERE phase <> 'closed';
CREATE TABLE IF NOT EXISTS pink_entries (
    show_id integer NOT NULL REFERENCES pink_friday(id) ON DELETE CASCADE,
    user_id integer NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    region text NOT NULL,
    introduction text NOT NULL CHECK(char_length(introduction) BETWEEN 1 AND 180),
    role text NOT NULL DEFAULT 'applicant' CHECK(role IN ('applicant','lead','player','declined')),
    confirmed boolean NOT NULL DEFAULT false,
    decision text CHECK(decision IN ('keep','pop')),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(show_id,user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS pink_one_lead ON pink_entries(show_id) WHERE role='lead';
INSERT INTO pink_friday(season,episode) VALUES(1,1) ON CONFLICT DO NOTHING;
