CREATE TABLE IF NOT EXISTS dating_profiles (
 user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
 display_name TEXT NOT NULL CHECK (length(trim(display_name)) BETWEEN 1 AND 80),
 birth_date DATE NOT NULL,
 gender TEXT NOT NULL,
 interested_in TEXT[] NOT NULL CHECK (cardinality(interested_in)>0),
 body_type TEXT, ethnicity TEXT, smoking TEXT, drinking TEXT,
 interests TEXT[] NOT NULL CHECK (cardinality(interests)>0),
 children INTEGER CHECK (children >= 0), wants_children TEXT,
 religion TEXT, occupation TEXT, location TEXT NOT NULL,
 relationship_goal TEXT NOT NULL, bio TEXT NOT NULL,
 photo_visibility TEXT NOT NULL DEFAULT 'members' CHECK (photo_visibility IN ('everyone','members','coins','followers','matches','private')),
 photo_key TEXT,
 active BOOLEAN NOT NULL DEFAULT FALSE,
 consent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK (NOT active OR (photo_key IS NOT NULL AND length(trim(photo_key))>0))
);
CREATE TABLE IF NOT EXISTS dating_interests (
 sender_id INTEGER REFERENCES dating_profiles(user_id) ON DELETE CASCADE,
 recipient_id INTEGER REFERENCES dating_profiles(user_id) ON DELETE CASCADE,
 status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined','cancelled','unmatched')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 PRIMARY KEY(sender_id,recipient_id),
 CHECK(sender_id<>recipient_id)
);
CREATE INDEX IF NOT EXISTS dating_interests_inbox_idx ON dating_interests(recipient_id,status);
CREATE TABLE IF NOT EXISTS dating_messages (
 id BIGSERIAL PRIMARY KEY,
 sender_id INTEGER NOT NULL REFERENCES dating_profiles(user_id) ON DELETE CASCADE,
 recipient_id INTEGER NOT NULL REFERENCES dating_profiles(user_id) ON DELETE CASCADE,
 body TEXT NOT NULL CHECK(length(trim(body)) BETWEEN 1 AND 2000),
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 CHECK(sender_id<>recipient_id)
);
CREATE INDEX IF NOT EXISTS dating_messages_pair_idx ON dating_messages(sender_id,recipient_id,id DESC);
