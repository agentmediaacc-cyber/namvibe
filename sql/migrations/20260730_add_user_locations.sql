-- =============================================================
-- NamVibe User Location System
-- Dedicated location table with one active record per user.
-- Idempotent — safe to run multiple times.
-- =============================================================

CREATE TABLE IF NOT EXISTS user_locations (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    latitude            DOUBLE PRECISION NOT NULL,
    longitude           DOUBLE PRECISION NOT NULL,
    accuracy_m          REAL,

    city                TEXT,
    region              TEXT,
    country             TEXT,
    country_code        TEXT,

    location_source     TEXT DEFAULT 'browser'
                        CHECK (location_source IN (
                            'browser', 'gps', 'wifi', 'network',
                            'ip', 'manual', 'mobile_app', 'unknown'
                        )),

    location_visibility TEXT DEFAULT 'city'
                        CHECK (location_visibility IN (
                            'exact', 'city', 'distance', 'hidden'
                        )),

    is_active           BOOLEAN DEFAULT TRUE,
    last_updated        TIMESTAMPTZ DEFAULT NOW(),
    created_at          TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE(user_id)  -- one active location per user
);

CREATE INDEX IF NOT EXISTS idx_uloc_user     ON user_locations (user_id) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_uloc_coords   ON user_locations (latitude, longitude) WHERE is_active = TRUE AND location_visibility != 'hidden';
CREATE INDEX IF NOT EXISTS idx_uloc_updated  ON user_locations (last_updated DESC);

-- Sync trigger: upsert into user_locations updates users.latitude/longitude/location
CREATE OR REPLACE FUNCTION fn_sync_user_location()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE users
    SET latitude = NEW.latitude,
        longitude = NEW.longitude,
        location = COALESCE(NEW.city, NEW.region, ''),
        last_active = NOW()
    WHERE id = NEW.user_id;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_sync_user_location ON user_locations;
CREATE TRIGGER trg_sync_user_location
    AFTER INSERT OR UPDATE ON user_locations
    FOR EACH ROW
    WHEN (NEW.is_active = TRUE)
    EXECUTE FUNCTION fn_sync_user_location();

-- Also update profile_core for backward compat with existing queries
CREATE OR REPLACE FUNCTION fn_sync_profile_core_location()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE profile_core
    SET latitude = NEW.latitude,
        longitude = NEW.longitude,
        city = COALESCE(NEW.city, city),
        region = COALESCE(NEW.region, region),
        country = COALESCE(NEW.country, country)
    WHERE user_id = NEW.user_id;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_sync_profile_core_location ON user_locations;
CREATE TRIGGER trg_sync_profile_core_location
    AFTER INSERT OR UPDATE ON user_locations
    FOR EACH ROW
    WHEN (NEW.is_active = TRUE)
    EXECUTE FUNCTION fn_sync_profile_core_location();
