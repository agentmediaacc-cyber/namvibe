ALTER TABLE users ADD COLUMN IF NOT EXISTS account_type text NOT NULL DEFAULT 'personal'
    CHECK (account_type IN ('personal','business')),
    ADD COLUMN IF NOT EXISTS business_name varchar(80);
ALTER TABLE profile_media ADD COLUMN IF NOT EXISTS business_logo boolean NOT NULL DEFAULT false;

