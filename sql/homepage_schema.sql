-- NamVibe Homepage Schema
-- PostgreSQL (Neon)
-- NO SEED DATA — empty DB = clean empty states

-- =========================================================
-- USERS
-- =========================================================

CREATE TABLE IF NOT EXISTS users (
  id                SERIAL PRIMARY KEY,
  username          TEXT UNIQUE NOT NULL,
  email             TEXT UNIQUE NOT NULL,
  password_hash     TEXT NOT NULL,
  first_name        TEXT DEFAULT '',
  last_name         TEXT DEFAULT '',
  avatar            TEXT DEFAULT '',
  bio               TEXT DEFAULT '',
  age               INT,
  gender            TEXT,
  location          TEXT,
  latitude          DOUBLE PRECISION,
  longitude         DOUBLE PRECISION,
  membership_level  TEXT DEFAULT 'free',
  profile_completion INT DEFAULT 0,
  is_online         BOOLEAN DEFAULT FALSE,
  last_active       TIMESTAMPTZ DEFAULT NOW(),
  verified          BOOLEAN DEFAULT FALSE,
  premium           BOOLEAN DEFAULT FALSE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

-- =========================================================
-- CONTENT TABLES
-- =========================================================

CREATE TABLE IF NOT EXISTS stories (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  username      TEXT NOT NULL,
  avatar_url    TEXT DEFAULT '',
  caption       TEXT,
  media_url     TEXT,
  media_type    TEXT DEFAULT 'photo',
  story_type    TEXT DEFAULT 'normal',
  seen          BOOLEAN DEFAULT FALSE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS reels (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  user_name     TEXT NOT NULL,
  user_handle   TEXT NOT NULL,
  caption       TEXT NOT NULL,
  category      TEXT DEFAULT 'lifestyle',
  likes         INT DEFAULT 0,
  comments      INT DEFAULT 0,
  shares        INT DEFAULT 0,
  video_url     TEXT,
  user_avatar   TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS live_streams (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  user_name     TEXT NOT NULL,
  user_handle   TEXT NOT NULL,
  title         TEXT NOT NULL,
  category      TEXT DEFAULT 'social',
  viewer_count  INT DEFAULT 0,
  is_live       BOOLEAN DEFAULT TRUE,
  stream_url    TEXT,
  user_avatar   TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS events (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  description   TEXT,
  date_time     TIMESTAMPTZ NOT NULL,
  location      TEXT,
  latitude      DOUBLE PRECISION,
  longitude     DOUBLE PRECISION,
  attendee_count INT DEFAULT 0,
  event_type    TEXT DEFAULT 'social',
  cover_image   TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ice_breakers (
  id            SERIAL PRIMARY KEY,
  category      TEXT NOT NULL,
  prompt        TEXT NOT NULL,
  difficulty    TEXT DEFAULT 'easy',
  usage_count   INT DEFAULT 0,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS articles (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  excerpt       TEXT,
  content       TEXT,
  read_time     INT DEFAULT 5,
  author_name   TEXT,
  author_avatar TEXT,
  cover_image   TEXT,
  category      TEXT DEFAULT 'dating',
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS success_stories (
  id            SERIAL PRIMARY KEY,
  couple_names  TEXT NOT NULL,
  story_text    TEXT NOT NULL,
  date_together TEXT,
  photo_url     TEXT,
  video_url     TEXT,
  matched_via   TEXT DEFAULT 'NamVibe',
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS communities (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  member_count  INT DEFAULT 0,
  category      TEXT,
  is_new        BOOLEAN DEFAULT TRUE,
  is_trending   BOOLEAN DEFAULT FALSE,
  cover_image   TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS voice_rooms (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  host_name     TEXT,
  participant_count INT DEFAULT 0,
  is_active     BOOLEAN DEFAULT TRUE,
  room_type     TEXT DEFAULT 'social',
  scheduled_at  TIMESTAMPTZ,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS gifts (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  price_coins   INT DEFAULT 10,
  category      TEXT DEFAULT 'romantic',
  animation_url TEXT,
  image_url     TEXT,
  popularity    INT DEFAULT 0,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS games (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  category      TEXT DEFAULT 'trivia',
  player_count  INT DEFAULT 0,
  rating        NUMERIC(3,2) DEFAULT 0,
  cover_image   TEXT,
  is_new        BOOLEAN DEFAULT FALSE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS polls (
  id            SERIAL PRIMARY KEY,
  question      TEXT NOT NULL,
  option_a      TEXT NOT NULL,
  option_b      TEXT NOT NULL,
  option_a_votes INT DEFAULT 0,
  option_b_votes INT DEFAULT 0,
  category      TEXT DEFAULT 'fun',
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS challenges (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  description   TEXT,
  category      TEXT DEFAULT 'general',
  participant_count INT DEFAULT 0,
  prize         TEXT,
  badge_url     TEXT,
  difficulty    TEXT DEFAULT 'medium',
  is_active     BOOLEAN DEFAULT TRUE,
  end_date      TIMESTAMPTZ,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trending_topics (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  post_count    INT DEFAULT 0,
  trend_score   NUMERIC(5,2) DEFAULT 0,
  category      TEXT DEFAULT 'general',
  is_emerging   BOOLEAN DEFAULT FALSE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS notifications (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  type          TEXT NOT NULL,
  title         TEXT NOT NULL,
  message       TEXT,
  is_read       BOOLEAN DEFAULT FALSE,
  link_url      TEXT,
  -- Reference columns are part of the notification contract. Keeping the
  -- nullable base shape here lets later compatibility migrations run in
  -- lexical order on a fresh database as well as on existing deployments.
  actor_id      INT,
  reference_type TEXT,
  reference_id  UUID,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS safety_items (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  description   TEXT,
  icon          TEXT,
  priority      INT DEFAULT 0,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS recommendation_tabs (
  id            SERIAL PRIMARY KEY,
  label         TEXT NOT NULL,
  sort_order    INT DEFAULT 0,
  is_default    BOOLEAN DEFAULT FALSE,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS footer_links (
  id            SERIAL PRIMARY KEY,
  section       TEXT NOT NULL,
  label         TEXT NOT NULL,
  url           TEXT NOT NULL,
  icon          TEXT DEFAULT '',
  sort_order    INT DEFAULT 0,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS premium_benefits (
  id            SERIAL PRIMARY KEY,
  icon          TEXT NOT NULL,
  title         TEXT NOT NULL,
  description   TEXT NOT NULL,
  sort_order    INT DEFAULT 0,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS nav_links (
  id            SERIAL PRIMARY KEY,
  label         TEXT NOT NULL,
  url           TEXT NOT NULL,
  icon          TEXT DEFAULT '',
  sort_order    INT DEFAULT 0,
  is_auth_only  BOOLEAN DEFAULT FALSE,
  is_public     BOOLEAN DEFAULT TRUE,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS coming_soon_features (
  slug          TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  description   TEXT NOT NULL,
  emoji         TEXT,
  expected_date TEXT,
  notify_url    TEXT,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

-- =========================================================
-- NEW TABLES: Matches, Swipes, Messages, Wallet, etc.
-- =========================================================

CREATE TABLE IF NOT EXISTS matches (
  id              SERIAL PRIMARY KEY,
  user_id_1       INT REFERENCES users(id) ON DELETE CASCADE,
  user_id_2       INT REFERENCES users(id) ON DELETE CASCADE,
  compatibility   INT DEFAULT 0,
  status          TEXT DEFAULT 'pending',
  matched_via     TEXT DEFAULT 'ai',
  created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS swipes (
  id            SERIAL PRIMARY KEY,
  swiper_id     INT REFERENCES users(id) ON DELETE CASCADE,
  swiped_id     INT REFERENCES users(id) ON DELETE CASCADE,
  direction     TEXT NOT NULL,
  created_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(swiper_id, swiped_id)
);

CREATE TABLE IF NOT EXISTS messages (
  id            SERIAL PRIMARY KEY,
  match_id      INT REFERENCES matches(id) ON DELETE CASCADE,
  sender_id     INT REFERENCES users(id) ON DELETE CASCADE,
  content       TEXT NOT NULL,
  is_read       BOOLEAN DEFAULT FALSE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS wallet (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE UNIQUE,
  coins         INT DEFAULT 0,
  diamonds      INT DEFAULT 0,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS products (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  price_coins   INT DEFAULT 10,
  category      TEXT DEFAULT 'gifts',
  image_url     TEXT,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS music_tracks (
  id            SERIAL PRIMARY KEY,
  title         TEXT NOT NULL,
  artist        TEXT NOT NULL,
  album_art     TEXT,
  duration      INT DEFAULT 0,
  mood          TEXT DEFAULT 'love',
  is_playing    BOOLEAN DEFAULT FALSE,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS achievements (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  icon          TEXT,
  badge_url     TEXT,
  category      TEXT DEFAULT 'general',
  points        INT DEFAULT 10,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_achievements (
  id              SERIAL PRIMARY KEY,
  user_id         INT REFERENCES users(id) ON DELETE CASCADE,
  achievement_id  INT REFERENCES achievements(id) ON DELETE CASCADE,
  earned_at       TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, achievement_id)
);

CREATE TABLE IF NOT EXISTS daily_rewards (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  reward_type   TEXT NOT NULL,
  amount        INT DEFAULT 0,
  claimed       BOOLEAN DEFAULT FALSE,
  reward_date   DATE DEFAULT CURRENT_DATE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_verification (
  id              SERIAL PRIMARY KEY,
  user_id         INT REFERENCES users(id) ON DELETE CASCADE UNIQUE,
  photo_verified  BOOLEAN DEFAULT FALSE,
  id_verified     BOOLEAN DEFAULT FALSE,
  background_verified BOOLEAN DEFAULT FALSE,
  verified_at     TIMESTAMPTZ,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_recommendations (
  id            SERIAL PRIMARY KEY,
  user_id       INT REFERENCES users(id) ON DELETE CASCADE,
  rec_type      TEXT NOT NULL,
  target_id     INT,
  target_type   TEXT,
  score         NUMERIC(5,2) DEFAULT 0,
  reason        TEXT,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS connecting_you_program (
  id            SERIAL PRIMARY KEY,
  program_type  TEXT NOT NULL,
  title         TEXT NOT NULL,
  description   TEXT,
  icon          TEXT,
  is_active     BOOLEAN DEFAULT TRUE,
  sort_order    INT DEFAULT 0,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS marketplace_items (
  id            SERIAL PRIMARY KEY,
  name          TEXT NOT NULL,
  description   TEXT,
  price_coins   INT DEFAULT 10,
  category      TEXT DEFAULT 'gifts',
  image_url     TEXT,
  seller_name   TEXT,
  rating        NUMERIC(3,2) DEFAULT 0,
  is_active     BOOLEAN DEFAULT TRUE,
  created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS friend_suggestions (
  id              SERIAL PRIMARY KEY,
  user_id         INT REFERENCES users(id) ON DELETE CASCADE,
  suggested_id    INT REFERENCES users(id) ON DELETE CASCADE,
  reason          TEXT,
  mutual_friends  INT DEFAULT 0,
  created_at      TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, suggested_id)
);

-- =========================================================
-- INDEXES
-- =========================================================

CREATE INDEX IF NOT EXISTS idx_stories_user          ON stories         (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_stories_created       ON stories         (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reels_created          ON reels           (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reels_likes            ON reels           (likes DESC);
CREATE INDEX IF NOT EXISTS idx_reels_category         ON reels           (category);
CREATE INDEX IF NOT EXISTS idx_live_active            ON live_streams    (is_live, viewer_count DESC);
CREATE INDEX IF NOT EXISTS idx_live_category          ON live_streams    (category);
CREATE INDEX IF NOT EXISTS idx_events_date            ON events          (date_time ASC);
CREATE INDEX IF NOT EXISTS idx_events_type            ON events          (event_type);
CREATE INDEX IF NOT EXISTS idx_ice_breakers_cat       ON ice_breakers    (category);
CREATE INDEX IF NOT EXISTS idx_articles_cat           ON articles        (category);
CREATE INDEX IF NOT EXISTS idx_communities_member     ON communities     (member_count DESC);
CREATE INDEX IF NOT EXISTS idx_communities_cat        ON communities     (category);
CREATE INDEX IF NOT EXISTS idx_gifts_popularity       ON gifts           (popularity DESC);
CREATE INDEX IF NOT EXISTS idx_games_players          ON games           (player_count DESC);
CREATE INDEX IF NOT EXISTS idx_polls_active           ON polls           (is_active, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_challenges_active      ON challenges      (is_active, end_date);
CREATE INDEX IF NOT EXISTS idx_challenges_cat         ON challenges      (category);
CREATE INDEX IF NOT EXISTS idx_trending_score         ON trending_topics (trend_score DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_user     ON notifications   (user_id, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_safety_priority        ON safety_items    (priority ASC);
CREATE INDEX IF NOT EXISTS idx_footer_section         ON footer_links    (section, sort_order);
CREATE INDEX IF NOT EXISTS idx_nav_sort               ON nav_links       (sort_order);
CREATE INDEX IF NOT EXISTS idx_coming_soon_slug       ON coming_soon_features (slug);
CREATE INDEX IF NOT EXISTS idx_matches_users          ON matches         (user_id_1, user_id_2);
CREATE INDEX IF NOT EXISTS idx_matches_compat         ON matches         (compatibility DESC);
CREATE INDEX IF NOT EXISTS idx_swipes_swiper          ON swipes          (swiper_id);
CREATE INDEX IF NOT EXISTS idx_messages_match         ON messages        (match_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wallet_user            ON wallet          (user_id);
CREATE INDEX IF NOT EXISTS idx_products_category      ON products        (category);
CREATE INDEX IF NOT EXISTS idx_music_mood             ON music_tracks    (mood);
CREATE INDEX IF NOT EXISTS idx_achievements_cat       ON achievements    (category);
CREATE INDEX IF NOT EXISTS idx_user_achievements_user ON user_achievements (user_id);
CREATE INDEX IF NOT EXISTS idx_daily_rewards_user     ON daily_rewards   (user_id, reward_date);
CREATE INDEX IF NOT EXISTS idx_verification_user      ON user_verification (user_id);
CREATE INDEX IF NOT EXISTS idx_ai_recs_user           ON ai_recommendations (user_id, rec_type);
CREATE INDEX IF NOT EXISTS idx_friend_suggest_user    ON friend_suggestions (user_id);
CREATE INDEX IF NOT EXISTS idx_marketplace_cat        ON marketplace_items (category);
CREATE INDEX IF NOT EXISTS idx_users_online           ON users           (is_online);
CREATE INDEX IF NOT EXISTS idx_users_location         ON users           (latitude, longitude);
CREATE INDEX IF NOT EXISTS idx_users_membership       ON users           (membership_level);
CREATE INDEX IF NOT EXISTS idx_users_verified         ON users           (verified);
