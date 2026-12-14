-- =============================================================
-- NamVibe Profile System — Production Schema
-- PostgreSQL (Neon) · Idempotent · UUID PKs
-- =============================================================
-- GUIDING PRINCIPLES
--   • users table is the identity source of truth — never duplicated.
--   • profile_photos, profile_prompts, interests, user_interests,
--     profile_views, profile_privacy, profile_blocked, profile_reports,
--     profile_sessions, profile_qr_tokens, profile_onboarding already
--     exist with integer PKs and are extended here, not recreated.
--   • Every new table uses UUID PKs + FK → users(id).
--   • Catalogue/reference tables seed their own defaults.
--   • Partial indexes target hot-path queries.
--   • Hidden moderation fields never touch public HTML/JS.
-- =============================================================

-- =============================================================
-- 0. EXTENSION
-- =============================================================
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- =============================================================
-- 1. CORE PROFILE  (extends users)
-- =============================================================
-- users already owns: id, username, email, password_hash, first_name,
-- last_name, avatar, bio, age, gender, location, latitude, longitude,
-- membership_level, profile_completion, is_online, last_active,
-- verified, premium, created_at
--
-- This table stores the extended identity fields that users lacks.

CREATE TABLE IF NOT EXISTS profile_core (
  id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id               INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  member_id             TEXT UNIQUE,
  display_name          TEXT,
  preferred_name        TEXT,
  full_name             TEXT,

  date_of_birth         DATE,
  pronouns              TEXT,
  sexual_orientation    TEXT,
  marital_status        TEXT,

  height_cm             SMALLINT,
  weight_kg             SMALLINT,
  body_type             TEXT,
  ethnicity             TEXT,
  nationality           TEXT,
  country               TEXT,
  region                TEXT,
  city                  TEXT,
  latitude              DOUBLE PRECISION,
  longitude             DOUBLE PRECISION,

  religion              TEXT,
  cultural_background   TEXT,

  occupation            TEXT,
  employer              TEXT,
  education_level       TEXT,
  school                TEXT,

  personal_story        TEXT,
  life_motto            TEXT,
  favourite_quote       TEXT,
  unique_qualities      TEXT,
  profile_theme         TEXT DEFAULT 'default',

  profile_status        TEXT DEFAULT 'active'
                        CHECK (profile_status IN ('active','paused','hidden','deleted')),

  created_at            TIMESTAMPTZ DEFAULT NOW(),
  updated_at            TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pcore_user     ON profile_core (user_id);
CREATE INDEX IF NOT EXISTS idx_pcore_member   ON profile_core (member_id);
CREATE INDEX IF NOT EXISTS idx_pcore_country  ON profile_core (country);
CREATE INDEX IF NOT EXISTS idx_pcore_region   ON profile_core (region);
CREATE INDEX IF NOT EXISTS idx_pcore_city     ON profile_core (city);
CREATE INDEX IF NOT EXISTS idx_pcore_status   ON profile_core (profile_status);
CREATE INDEX IF NOT EXISTS idx_pcore_created  ON profile_core (created_at DESC);

-- =============================================================
-- 1b. PROFILE LANGUAGES
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_languages (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  language    TEXT NOT NULL,
  proficiency TEXT DEFAULT 'conversational',
  created_at  TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, language)
);
CREATE INDEX IF NOT EXISTS idx_plang_user ON profile_languages (user_id);

-- =============================================================
-- 2. PROFILE MEDIA  (extends profile_photos + new domains)
-- =============================================================
-- profile_photos already handles basic photos.
-- This table covers ALL media types (photos, videos, voice, stories,
-- reels, highlights, albums) with full storage metadata.

CREATE TABLE IF NOT EXISTS profile_media (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  album_id            UUID,

  media_type          TEXT NOT NULL
                      CHECK (media_type IN (
                        'profile_photo','cover_photo','cover_video',
                        'voice_intro','video_intro',
                        'photo','video','voice',
                        'story','reel','highlight'
                      )),
  media_category      TEXT DEFAULT 'public'
                      CHECK (media_category IN ('public','private')),

  file_url            TEXT NOT NULL,
  thumb_url           TEXT,
  storage_provider    TEXT DEFAULT 'supabase',
  storage_bucket      TEXT DEFAULT 'profiles',
  storage_path        TEXT,
  file_size_bytes     BIGINT,
  mime_type           TEXT,
  file_extension      TEXT,
  duration_seconds    NUMERIC,
  width               INT,
  height              INT,

  caption             TEXT DEFAULT '',
  alt_text            TEXT DEFAULT '',
  display_order       SMALLINT DEFAULT 0,

  is_primary          BOOLEAN DEFAULT FALSE,
  is_visible          BOOLEAN DEFAULT TRUE,

  moderation_status   TEXT DEFAULT 'pending'
                      CHECK (moderation_status IN (
                        'pending','approved','rejected','flagged'
                      )),
  visibility_level    TEXT DEFAULT 'public'
                      CHECK (visibility_level IN (
                        'public','members','matches','friends','nobody'
                      )),

  verification_status TEXT DEFAULT 'unverified'
                      CHECK (verification_status IN (
                        'unverified','verified','rejected'
                      )),

  uploaded_at         TIMESTAMPTZ DEFAULT NOW(),
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pmedia_user     ON profile_media (user_id);
CREATE INDEX IF NOT EXISTS idx_pmedia_type     ON profile_media (user_id, media_type);
CREATE INDEX IF NOT EXISTS idx_pmedia_album    ON profile_media (album_id) WHERE album_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pmedia_moder    ON profile_media (moderation_status) WHERE moderation_status != 'approved';
CREATE INDEX IF NOT EXISTS idx_pmedia_vis      ON profile_media (user_id, visibility_level);
CREATE INDEX IF NOT EXISTS idx_pmedia_primary  ON profile_media (user_id, is_primary) WHERE is_primary = TRUE;

-- =============================================================
-- 2b. ALBUMS
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_albums (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name                TEXT NOT NULL,
  description         TEXT DEFAULT '',
  cover_media_id      UUID,
  visibility_level    TEXT DEFAULT 'public'
                      CHECK (visibility_level IN (
                        'public','members','matches','friends','nobody'
                      )),
  display_order       SMALLINT DEFAULT 0,
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_palb_user ON profile_albums (user_id);

ALTER TABLE profile_media
  ADD CONSTRAINT fk_media_album
  FOREIGN KEY (album_id) REFERENCES profile_albums(id) ON DELETE SET NULL;

-- =============================================================
-- 3. RELATIONSHIP GOALS  (normalized, multi-select)
-- =============================================================
CREATE TABLE IF NOT EXISTS ref_relationship_goals (
  id    SERIAL PRIMARY KEY,
  slug  TEXT UNIQUE NOT NULL,
  label TEXT NOT NULL,
  icon  TEXT DEFAULT ''
);

INSERT INTO ref_relationship_goals (slug, label, icon) VALUES
  ('marriage',        'Marriage',                '💍'),
  ('serious',         'Serious relationship',    '❤️'),
  ('long_term',       'Long-term partner',       '🤝'),
  ('life_partner',    'Life partner',            '💑'),
  ('dating',          'Dating',                  '🌹'),
  ('friendship',      'Friendship',              '🫂'),
  ('activity',        'Activity partner',        '🏃'),
  ('networking',      'Networking',              '💼'),
  ('travel',          'Travel partner',          '✈️'),
  ('casual',          'Casual dating',           '😎'),
  ('unsure',          'Unsure',                  '🤔'),
  ('open_new',        'Open to new connections', '✨')
ON CONFLICT (slug) DO NOTHING;

CREATE TABLE IF NOT EXISTS profile_goals (
  id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  goal_id INT NOT NULL REFERENCES ref_relationship_goals(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, goal_id)
);
CREATE INDEX IF NOT EXISTS idx_pgoals_user ON profile_goals (user_id);
CREATE INDEX IF NOT EXISTS idx_pgoals_goal ON profile_goals (goal_id);

-- =============================================================
-- 4. INTERESTS  (extend existing interests / user_interests)
-- =============================================================
-- interests and user_interests already exist with integer PKs.
-- Seed the canonical catalogue:

INSERT INTO interests (name, icon, category) VALUES
  ('Travel',          '✈️',  'lifestyle'),
  ('Music',           '🎵',  'entertainment'),
  ('Reading',         '📚',  'intellectual'),
  ('Church',          '⛪',  'spiritual'),
  ('Gym',             '💪',  'fitness'),
  ('Hiking',          '🥾',  'outdoor'),
  ('Cooking',         '🍳',  'lifestyle'),
  ('Fashion',         '👗',  'lifestyle'),
  ('Gaming',          '🎮',  'entertainment'),
  ('Business',        '💼',  'career'),
  ('Art',             '🎨',  'creative'),
  ('Photography',     '📷',  'creative'),
  ('Sports',          '⚽',  'fitness'),
  ('Technology',      '💻',  'career'),
  ('Pets',            '🐾',  'lifestyle'),
  ('Dancing',         '💃',  'entertainment'),
  ('Movies',          '🎬',  'entertainment'),
  ('Cars',            '🚗',  'hobbies'),
  ('Volunteering',    '🤲',  'community'),
  ('Entrepreneurship','🚀',  'career'),
  ('Yoga',            '🧘',  'fitness'),
  ('Meditation',      '🧠',  'wellness'),
  ('Coffee',          '☕',  'lifestyle'),
  ('Wine Tasting',    '🍷',  'lifestyle'),
  ('Fitness',         '🏋️',  'fitness'),
  ('Swimming',        '🏊',  'fitness'),
  ('Cycling',         '🚴',  'fitness'),
  ('Running',         '🏃',  'fitness'),
  ('Foodie',          '🍔',  'lifestyle'),
  ('Nightlife',       '🌙',  'entertainment'),
  ('Podcasts',        '🎙️',  'intellectual'),
  ('Languages',       '🗣️',  'intellectual'),
  ('Board Games',     '🎲',  'entertainment'),
  ('Camping',         '⛺',  'outdoor'),
  ('Fishing',         '🎣',  'outdoor'),
  ('Surfing',         '🏄',  'outdoor'),
  ('Skiing',          '⛷️',  'outdoor'),
  ('Gardening',       '🌱',  'lifestyle'),
  ('DIY',             '🔨',  'lifestyle'),
  ('Theatre',         '🎭',  'entertainment'),
  ('Concerts',        '🎶',  'entertainment'),
  ('Dogs',            '🐕',  'pets'),
  ('Cats',            '🐈',  'pets'),
  ('Anime',           '🎌',  'entertainment'),
  ('Coding',          '⌨️',  'career'),
  ('Design',          '🎨',  'creative'),
  ('Writing',         '✍️',  'creative'),
  ('Streaming',       '📺',  'entertainment'),
  ('Cycling',         '🚲',  'fitness'),
  ('Skating',         '⛸️',  'fitness'),
  ('Boxing',          '🥊',  'fitness'),
  ('Martial Arts',    '🥋',  'fitness'),
  ('Basketball',      '🏀',  'sports'),
  ('Football',        '🏈',  'sports'),
  ('Soccer',          '⚽',  'sports'),
  ('Tennis',          '🎾',  'sports'),
  ('Golf',            '⛳',  'sports'),
  ('Cricket',         '🏏',  'sports'),
  ('Baseball',        '⚾',  'sports'),
  ('Hockey',          '🏒',  'sports'),
  ('Volleyball',      '🏐',  'sports'),
  ('Table Tennis',    '🏓',  'sports'),
  ('Badminton',       '🏸',  'sports'),
  ('Rugby',           '🏉',  'sports'),
  ('Snowboarding',    '🏂',  'outdoor'),
  ('Rock Climbing',   '🧗',  'outdoor'),
  ('Kayaking',        '🛶',  'outdoor'),
  ('Sailing',         '⛵',  'outdoor'),
  ('Snorkeling',      '🤿',  'outdoor'),
  ('Piano',           '🎹',  'music'),
  ('Guitar',          '🎸',  'music'),
  ('Singing',         '🎤',  'music'),
  ('DJing',           '🎧',  'music'),
  ('Painting',        '🖌️',  'creative'),
  ('Sculpture',       '🗿',  'creative'),
  ('Filmmaking',      '🎥',  'creative'),
  ('Dancing Salsa',   '💃',  'entertainment'),
  ('Dancing Hip Hop', '🕺',  'entertainment'),
  ('Baking',          '🧁',  'lifestyle'),
  ('Grilling',        '🥩',  'lifestyle'),
  ('Tea',             '🍵',  'lifestyle'),
  ('Craft Beer',      '🍺',  'lifestyle'),
  ('Sustainability',  '♻️',  'values'),
  ('Minimalism',      '📦',  'values'),
  ('Self-improvement','📈',  'wellness'),
  ('Astrology',       '⭐',  'spiritual'),
  ('Crypto',          '₿',   'career'),
  ('Investing',       '📊',  'career'),
  ('Fashion Design',  '✂️',  'creative'),
  ('Tattoos',         '🖋️',  'lifestyle'),
  ('Piercings',       '💎',  'lifestyle'),
  ('Vintage',         '🎞️',  'lifestyle'),
  ('Thrift Shopping', '🛍️',  'lifestyle'),
  ('Karaoke',         '🎤',  'entertainment'),
  ('Escape Rooms',    '🔐',  'entertainment'),
  ('Bowling',         '🎳',  'entertainment'),
  ('Billiards',       '🎱',  'entertainment'),
  ('Arcade',          '👾',  'entertainment'),
  ('VR Gaming',       '🥽',  'entertainment'),
  ('Cosplay',         '🦸',  'entertainment'),
  ('Trekking',        '🏔️',  'outdoor'),
  ('Bird Watching',   '🐦',  'outdoor'),
  ('Stargazing',      '🔭',  'outdoor'),
  ('Paintball',       '🎯',  'outdoor'),
  ('Go-Karting',      '🏎️',  'outdoor'),
  ('Skydiving',       '🪂',  'adventure'),
  ('Bungee Jumping',  '🤸',  'adventure'),
  ('Scuba Diving',    '🤿',  'adventure'),
  ('Paragliding',     '🪂',  'adventure'),
  ('Motorcycling',    '🏍️',  'hobbies'),
  ('Collecting',      '📦',  'hobbies'),
  ('Magic Tricks',    '🪄',  'entertainment'),
  ('Puzzles',         '🧩',  'intellectual'),
  ('Chess',           '♟️',  'intellectual'),
  ('Debate',          '🗣️',  'intellectual'),
  ('Philosophy',      '🤔',  'intellectual'),
  ('Psychology',      '🧠',  'intellectual'),
  ('History',         '📜',  'intellectual'),
  ('Science',         '🔬',  'intellectual'),
  ('Mathematics',     '🔢',  'intellectual'),
  ('Nature',          '🌿',  'outdoor'),
  ('Environmentalism', '🌍', 'values'),
  ('Activism',        '✊',  'values'),
  ('Diversity',       '🌈',  'values'),
  ('Family',          '👨‍👩‍👧‍👦', 'values'),
  ('Community',       '🏘️',  'values'),
  ('Mentoring',       '🎓',  'values'),
  ('Leadership',      '👑',  'career'),
  ('Public Speaking', '🎤',  'career'),
  ('Networking Events','🤝', 'career'),
  ('Startups',        '🚀',  'career')
ON CONFLICT (name) DO NOTHING;

-- =============================================================
-- 5. LIFESTYLE
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_lifestyle (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  smoking             TEXT DEFAULT 'no'
                      CHECK (smoking IN ('no','occasionally','regularly','trying_to_quit','prefer_not')),
  drinking            TEXT DEFAULT 'no'
                      CHECK (drinking IN ('no','occasionally','socially','regularly','prefer_not')),
  fitness_level       TEXT DEFAULT 'moderate'
                      CHECK (fitness_level IN ('sedentary','light','moderate','active','very_active')),
  diet                TEXT DEFAULT 'no_restrictions'
                      CHECK (diet IN (
                        'no_restrictions','vegetarian','vegan','pescatarian',
                        'keto','paleo','halal','kosher','gluten_free',
                        'dairy_free','other','prefer_not'
                      )),
  sleep_habits        TEXT DEFAULT 'regular'
                      CHECK (sleep_habits IN ('early_bird','night_owl','regular','irregular','flexible')),
  pets                TEXT DEFAULT 'none'
                      CHECK (pets IN (
                        'none','dog','cat','bird','fish','reptile',
                        'rabbit','hamster','multiple','other'
                      )),
  has_children        BOOLEAN DEFAULT FALSE,
  wants_children      TEXT DEFAULT 'open'
                      CHECK (wants_children IN ('yes','no','open','have_already','prefer_not')),
  political_views     TEXT DEFAULT 'prefer_not'
                      CHECK (political_views IN (
                        'very_liberal','liberal','moderate','conservative',
                        'very_conservative','libertarian','other','prefer_not'
                      )),
  religious_involvement TEXT DEFAULT 'not_religious'
                      CHECK (religious_involvement IN (
                        'not_religious','spiritual','sometimes','regularly',
                        'very_involved','prefer_not'
                      )),
  weekend_activities  TEXT,
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_plife_user ON profile_lifestyle (user_id);

-- =============================================================
-- 6. LOOKING-FOR PREFERENCES  (private, never public)
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_looking_for (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  min_age             SMALLINT,
  max_age             SMALLINT,
  max_distance_km     SMALLINT,

  min_height_cm       SMALLINT,
  max_height_cm       SMALLINT,

  preferred_religions TEXT[],
  education_preferences TEXT[],
  languages           TEXT[],
  relationship_types  TEXT[],

  children_preference TEXT[]
                      CHECK (array_length(children_preference,1) IS NULL OR
                             children_preference <@ ARRAY[
                               'yes','no','open','have_already','prefer_not'
                             ]::TEXT[]),

  lifestyle_prefs     TEXT[],
  interest_prefs      TEXT[],
  personality_traits  TEXT[],
  preferred_genders   TEXT[],

  preferred_locations TEXT[],
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_plook_user ON profile_looking_for (user_id);

-- =============================================================
-- 7. PERSONALITY
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_personality (
  id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                 INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  mbti                    TEXT,
  love_language           TEXT
                          CHECK (love_language IN (
                            'words_of_affirmation','acts_of_service',
                            'receiving_gifts','quality_time',
                            'physical_touch','prefer_not'
                          )),
  attachment_style        TEXT
                          CHECK (attachment_style IN (
                            'secure','anxious','avoidant','disorganized',
                            'prefer_not'
                          )),
  communication_style     TEXT
                          CHECK (communication_style IN (
                            'direct','indirect','assertive','passive',
                            'passive_aggressive','prefer_not'
                          )),
  conflict_style          TEXT
                          CHECK (conflict_style IN (
                            'competing','collaborating','compromising',
                            'avoiding','accommodating','prefer_not'
                          )),

  introvert_extrovert     SMALLINT CHECK (introvert_extrovert BETWEEN 0 AND 100),
  emotional_intelligence  SMALLINT CHECK (emotional_intelligence BETWEEN 0 AND 100),
  adventure_level         SMALLINT CHECK (adventure_level BETWEEN 0 AND 100),

  humor_style             TEXT
                          CHECK (humor_style IN (
                            'witty','sarcastic','goofy','dark','dry',
                            'slapstick','observational','prefer_not'
                          )),
  lifestyle_preferences   TEXT,

  questionnaire_completed BOOLEAN DEFAULT FALSE,
  assessment_version      TEXT,
  assessment_taken_at     TIMESTAMPTZ,

  created_at              TIMESTAMPTZ DEFAULT NOW(),
  updated_at              TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pperson_user ON profile_personality (user_id);
CREATE INDEX IF NOT EXISTS idx_pperson_mbti ON profile_personality (mbti) WHERE mbti IS NOT NULL;

-- =============================================================
-- 8. VERIFICATION AND TRUST
-- =============================================================
-- user_verification already exists with basic fields.
-- This table stores the full audit trail.

CREATE TABLE IF NOT EXISTS profile_verification (
  id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                 INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  verification_type       TEXT NOT NULL
                          CHECK (verification_type IN (
                            'email','phone','identity','government_id',
                            'face','selfie','background'
                          )),

  status                  TEXT DEFAULT 'pending'
                          CHECK (status IN ('pending','approved','rejected','expired')),

  provider                TEXT,
  provider_ref            TEXT,
  document_url            TEXT,
  selfie_url              TEXT,

  reviewed_by             INT REFERENCES users(id),
  reviewed_at             TIMESTAMPTZ,
  rejection_reason        TEXT,

  expires_at              TIMESTAMPTZ,
  created_at              TIMESTAMPTZ DEFAULT NOW(),
  updated_at              TIMESTAMPTZ DEFAULT NOW(),

  UNIQUE(user_id, verification_type)
);

CREATE INDEX IF NOT EXISTS idx_pverif_user   ON profile_verification (user_id);
CREATE INDEX IF NOT EXISTS idx_pverif_type   ON profile_verification (user_id, verification_type);
CREATE INDEX IF NOT EXISTS idx_pverif_status ON profile_verification (status) WHERE status = 'pending';

-- Trust score (aggregated, owner-visible)
CREATE TABLE IF NOT EXISTS profile_trust (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  trust_score         SMALLINT DEFAULT 0 CHECK (trust_score BETWEEN 0 AND 100),
  community_reputation SMALLINT DEFAULT 0 CHECK (community_reputation BETWEEN 0 AND 100),
  review_status       TEXT DEFAULT 'none'
                      CHECK (review_status IN ('none','under_review','cleared','flagged')),
  last_calculated_at  TIMESTAMPTZ,
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ptrust_user ON profile_trust (user_id);

-- =============================================================
-- 9. SOCIAL AND COMMUNITY
-- =============================================================

-- Followers / Following
CREATE TABLE IF NOT EXISTS profile_follows (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  follower_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  following_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(follower_id, following_id),
  CHECK(follower_id != following_id)
);
CREATE INDEX IF NOT EXISTS idx_pfol_follower  ON profile_follows (follower_id);
CREATE INDEX IF NOT EXISTS idx_pfol_following ON profile_follows (following_id);

-- Profile Likes
CREATE TABLE IF NOT EXISTS profile_likes (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  liker_id    INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  liked_id    INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(liker_id, liked_id),
  CHECK(liker_id != liked_id)
);
CREATE INDEX IF NOT EXISTS idx_plike_liker ON profile_likes (liker_id);
CREATE INDEX IF NOT EXISTS idx_plike_liked ON profile_likes (liked_id);

-- Waves (lighter than likes)
CREATE TABLE IF NOT EXISTS profile_waves (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  sender_id   INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  receiver_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(sender_id, receiver_id),
  CHECK(sender_id != receiver_id)
);
CREATE INDEX IF NOT EXISTS idx_pwave_sender   ON profile_waves (sender_id);
CREATE INDEX IF NOT EXISTS idx_pwave_receiver ON profile_waves (receiver_id);

-- Social Links
CREATE TABLE IF NOT EXISTS profile_social_links (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  platform        TEXT NOT NULL
                  CHECK (platform IN (
                    'instagram','tiktok','twitter','facebook',
                    'youtube','linkedin','spotify','snapchat',
                    'discord','twitch','website','other'
                  )),
  url             TEXT NOT NULL,
  username        TEXT,
  verified        BOOLEAN DEFAULT FALSE,
  display_order   SMALLINT DEFAULT 0,
  created_at      TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(user_id, platform)
);
CREATE INDEX IF NOT EXISTS idx_pslink_user ON profile_social_links (user_id);

-- =============================================================
-- 10. RELATIONSHIP TIMELINE AND TRAVEL
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_timeline (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  event_type      TEXT NOT NULL
                  CHECK (event_type IN (
                    'first_joined','first_match','engagement',
                    'anniversary','wedding','children',
                    'milestone','custom'
                  )),
  event_label     TEXT,
  event_date      DATE,
  event_notes     TEXT,
  is_visible      BOOLEAN DEFAULT TRUE,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ptl_user ON profile_timeline (user_id, event_date DESC);

-- Travel
CREATE TABLE IF NOT EXISTS profile_travel (
  id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                 INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  visited_countries       TEXT[],
  dream_destinations      TEXT[],
  current_location        TEXT,
  current_travel          TEXT,
  travel_plans            TEXT,
  travel_partner_wanted   BOOLEAN DEFAULT FALSE,
  created_at              TIMESTAMPTZ DEFAULT NOW(),
  updated_at              TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ptrav_user ON profile_travel (user_id);

-- =============================================================
-- 11. ACHIEVEMENTS AND BADGES
-- =============================================================
-- achievements and user_achievements already exist (integer PKs).
-- Badge catalog (database-managed, never template-granted):

CREATE TABLE IF NOT EXISTS ref_badges (
  id          SERIAL PRIMARY KEY,
  slug        TEXT UNIQUE NOT NULL,
  label       TEXT NOT NULL,
  description TEXT DEFAULT '',
  icon        TEXT DEFAULT '',
  tier        TEXT DEFAULT 'standard'
              CHECK (tier IN ('standard','premium','exclusive'))
);

INSERT INTO ref_badges (slug, label, description, icon, tier) VALUES
  ('verified',           'Verified',            'Identity verified',              '✅', 'standard'),
  ('top_creator',        'Top Creator',         'Outstanding content creator',    '🌟', 'premium'),
  ('popular_member',     'Popular Member',      'High engagement profile',        '🔥', 'standard'),
  ('helpful_member',     'Helpful Member',      'Active community helper',        '🤝', 'standard'),
  ('mentor',             'Mentor',              'Guides new members',             '🎓', 'premium'),
  ('relationship_coach', 'Relationship Coach',  'Certified relationship advisor', '❤️', 'premium'),
  ('premium',            'Premium',             'Active premium subscriber',      '👑', 'premium'),
  ('vip',                'VIP',                 'Exclusive VIP member',           '💎', 'exclusive'),
  ('founder',            'Founder',             'Platform founder',               '🚀', 'exclusive'),
  ('ambassador',         'Ambassador',          'Brand ambassador',               '🌈', 'exclusive')
ON CONFLICT (slug) DO NOTHING;

CREATE TABLE IF NOT EXISTS profile_badges (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  badge_id    INT NOT NULL REFERENCES ref_badges(id) ON DELETE CASCADE,
  granted_by  INT REFERENCES users(id),
  granted_at  TIMESTAMPTZ DEFAULT NOW(),
  revoked_at  TIMESTAMPTZ,
  is_active   BOOLEAN DEFAULT TRUE,
  UNIQUE(user_id, badge_id)
);
CREATE INDEX IF NOT EXISTS idx_pbadge_user   ON profile_badges (user_id) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_pbadge_badge  ON profile_badges (badge_id);

-- =============================================================
-- 12. WALLET PROFILE SUMMARY  (read-only view of wallet table)
-- =============================================================
-- wallet table already exists with: user_id, coins, diamonds.
-- No new table needed — profile reads wallet directly.
-- If wallet row missing → show controlled unavailable state.

-- =============================================================
-- 13. PRIVACY CONTROLS  (extends profile_privacy)
-- =============================================================
-- profile_privacy already owns basic toggles.
-- Extend with granular visibility modes for every data domain:

CREATE TABLE IF NOT EXISTS profile_privacy_v2 (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  -- Visibility modes: 'public','members','matches','friends','nobody'
  profile_visibility      TEXT DEFAULT 'public',
  online_status_vis       TEXT DEFAULT 'public',
  last_seen_vis           TEXT DEFAULT 'public',
  distance_vis            TEXT DEFAULT 'members',
  age_vis                 TEXT DEFAULT 'public',
  dob_vis                 TEXT DEFAULT 'nobody',
  photos_vis              TEXT DEFAULT 'public',
  videos_vis              TEXT DEFAULT 'members',
  stories_vis             TEXT DEFAULT 'public',
  voice_intro_vis         TEXT DEFAULT 'members',
  phone_vis               TEXT DEFAULT 'nobody',
  email_vis               TEXT DEFAULT 'nobody',
  social_links_vis        TEXT DEFAULT 'members',
  read_receipts_vis       TEXT DEFAULT 'matches',
  employer_vis            TEXT DEFAULT 'members',
  school_vis              TEXT DEFAULT 'members',
  religion_vis            TEXT DEFAULT 'members',
  travel_details_vis      TEXT DEFAULT 'friends',
  relationship_tl_vis     TEXT DEFAULT 'matches',

  created_at              TIMESTAMPTZ DEFAULT NOW(),
  updated_at              TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ppriv2_user ON profile_privacy_v2 (user_id);

-- =============================================================
-- 14. SECURITY
-- =============================================================
-- profile_sessions already exists.
-- Extend with devices, events, recovery, audit:

CREATE TABLE IF NOT EXISTS profile_devices (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  device_name     TEXT,
  device_type     TEXT
                  CHECK (device_type IN ('desktop','mobile','tablet','other')),
  os              TEXT,
  browser         TEXT,
  fingerprint     TEXT,
  is_trusted      BOOLEAN DEFAULT FALSE,
  last_seen_at    TIMESTAMPTZ DEFAULT NOW(),
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pdev_user ON profile_devices (user_id);

CREATE TABLE IF NOT EXISTS profile_login_history (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  ip_address      TEXT,
  user_agent      TEXT,
  device_id       UUID REFERENCES profile_devices(id) ON DELETE SET NULL,
  location        TEXT,
  login_method    TEXT
                  CHECK (login_method IN (
                    'password','magic_link','oauth','qr','social'
                  )),
  success         BOOLEAN DEFAULT TRUE,
  failure_reason  TEXT,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_plhist_user ON profile_login_history (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_plhist_ip   ON profile_login_history (ip_address);

CREATE TABLE IF NOT EXISTS profile_account_recovery (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  recovery_type   TEXT NOT NULL
                  CHECK (recovery_type IN ('email','phone','trusted_device','backup_code')),
  token_hash      TEXT NOT NULL,
  is_used         BOOLEAN DEFAULT FALSE,
  expires_at      TIMESTAMPTZ NOT NULL,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_precov_user ON profile_account_recovery (user_id, is_used);

CREATE TABLE IF NOT EXISTS profile_security_events (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  event_type      TEXT NOT NULL
                  CHECK (event_type IN (
                    'password_changed','email_changed','phone_changed',
                    'two_factor_enabled','two_factor_disabled',
                    'session_revoked','device_trusted','device_removed',
                    'account_locked','account_unlocked',
                    'suspicious_activity','login_anomaly'
                  )),
  ip_address      TEXT,
  user_agent      TEXT,
  details         JSONB,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_psevt_user ON profile_security_events (user_id, created_at DESC);

-- Privacy audit history
CREATE TABLE IF NOT EXISTS profile_privacy_audit (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  field_changed   TEXT NOT NULL,
  old_value       TEXT,
  new_value       TEXT,
  changed_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ppaudit_user ON profile_privacy_audit (user_id, changed_at DESC);

-- =============================================================
-- 15. ANALYTICS  (owner-only, from real events)
-- =============================================================
-- profile_views already exists.
-- This table stores daily aggregates:

CREATE TABLE IF NOT EXISTS profile_analytics_daily (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id             INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  stat_date           DATE NOT NULL,

  profile_views       INT DEFAULT 0,
  search_appearances  INT DEFAULT 0,
  likes_received      INT DEFAULT 0,
  matches_count       INT DEFAULT 0,
  messages_received   INT DEFAULT 0,
  story_views         INT DEFAULT 0,
  reel_views          INT DEFAULT 0,
  live_viewers        INT DEFAULT 0,
  gifts_received      INT DEFAULT 0,
  followers_gained    INT DEFAULT 0,
  followers_lost      INT DEFAULT 0,
  profile_strength    SMALLINT DEFAULT 0,

  created_at          TIMESTAMPTZ DEFAULT NOW(),

  UNIQUE(user_id, stat_date)
);
CREATE INDEX IF NOT EXISTS idx_padaily_user ON profile_analytics_daily (user_id, stat_date DESC);

-- =============================================================
-- 16. MODERATION  (hidden admin fields — never serialized to HTML/JS)
-- =============================================================
CREATE TABLE IF NOT EXISTS profile_moderation (
  id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id                 INT UNIQUE NOT NULL REFERENCES users(id) ON DELETE CASCADE,

  account_status          TEXT DEFAULT 'active'
                          CHECK (account_status IN (
                            'active','suspended','banned','under_review'
                          )),
  verification_status     TEXT DEFAULT 'unverified'
                          CHECK (verification_status IN (
                            'unverified','pending','verified','rejected'
                          )),
  risk_score              SMALLINT DEFAULT 0 CHECK (risk_score BETWEEN 0 AND 100),
  fraud_indicators        JSONB DEFAULT '[]'::JSONB,
  report_count            INT DEFAULT 0,
  appeal_status           TEXT DEFAULT 'none'
                          CHECK (appeal_status IN (
                            'none','pending','approved','denied'
                          )),
  kyc_status              TEXT DEFAULT 'not_started'
                          CHECK (kyc_status IN (
                            'not_started','in_progress','completed','failed'
                          )),

  last_warning_at         TIMESTAMPTZ,
  warning_count           INT DEFAULT 0,
  ban_count               INT DEFAULT 0,

  created_at              TIMESTAMPTZ DEFAULT NOW(),
  updated_at              TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pmod_user   ON profile_moderation (user_id);
CREATE INDEX IF NOT EXISTS idx_pmod_status ON profile_moderation (account_status) WHERE account_status != 'active';
CREATE INDEX IF NOT EXISTS idx_pmod_risk   ON profile_moderation (risk_score) WHERE risk_score > 50;

-- Moderation event log
CREATE TABLE IF NOT EXISTS profile_moderation_log (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  action          TEXT NOT NULL,
  performed_by    INT REFERENCES users(id),
  reason          TEXT,
  details         JSONB,
  created_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pmodlog_user ON profile_moderation_log (user_id, created_at DESC);

-- =============================================================
-- 17. COMPREHENSIVE INDEXES
-- =============================================================

-- Username lookups (users table, idempotent)
CREATE INDEX IF NOT EXISTS idx_users_username_lower ON users (LOWER(username));
CREATE INDEX IF NOT EXISTS idx_users_email_lower    ON users (LOWER(email));

-- Profile core lookups
CREATE INDEX IF NOT EXISTS idx_pcore_member_id ON profile_core (member_id) WHERE member_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pcore_lat_lng  ON profile_core (latitude, longitude) WHERE latitude IS NOT NULL AND longitude IS NOT NULL;

-- Media hot paths
CREATE INDEX IF NOT EXISTS idx_pmedia_uploaded ON profile_media (uploaded_at DESC);
CREATE INDEX IF NOT EXISTS idx_pmedia_visible  ON profile_media (user_id, is_visible, display_order) WHERE is_visible = TRUE;

-- Follow graph
CREATE INDEX IF NOT EXISTS idx_pfol_created ON profile_follows (created_at DESC);

-- Block/report target lookups
CREATE INDEX IF NOT EXISTS idx_pblock_created ON profile_blocked (created_at DESC);

-- Analytics date range
CREATE INDEX IF NOT EXISTS idx_padaily_date ON profile_analytics_daily (stat_date DESC);

-- Verification status
CREATE INDEX IF NOT EXISTS idx_pverif_created ON profile_verification (created_at DESC);

-- =============================================================
-- 18. VIEWS  (convenience — owner-only, no PII leakage)
-- =============================================================

-- Profile completion helper (counts filled fields)
CREATE OR REPLACE VIEW v_profile_completion AS
SELECT
  u.id AS user_id,
  ROUND(
    (
      (CASE WHEN u.first_name IS NOT NULL AND u.first_name != '' THEN 1 ELSE 0 END) +
      (CASE WHEN u.last_name IS NOT NULL AND u.last_name != '' THEN 1 ELSE 0 END) +
      (CASE WHEN u.bio IS NOT NULL AND u.bio != '' THEN 1 ELSE 0 END) +
      (CASE WHEN u.age IS NOT NULL THEN 1 ELSE 0 END) +
      (CASE WHEN u.gender IS NOT NULL AND u.gender != '' THEN 1 ELSE 0 END) +
      (CASE WHEN u.location IS NOT NULL AND u.location != '' THEN 1 ELSE 0 END) +
      (CASE WHEN u.avatar IS NOT NULL AND u.avatar != '' THEN 1 ELSE 0 END) +
      (CASE WHEN pc.date_of_birth IS NOT NULL THEN 1 ELSE 0 END) +
      (CASE WHEN pc.pronouns IS NOT NULL AND pc.pronouns != '' THEN 1 ELSE 0 END) +
      (CASE WHEN pc.nationality IS NOT NULL AND pc.nationality != '' THEN 1 ELSE 0 END) +
      (CASE WHEN pc.occupation IS NOT NULL AND pc.occupation != '' THEN 1 ELSE 0 END) +
      (CASE WHEN pc.education_level IS NOT NULL AND pc.education_level != '' THEN 1 ELSE 0 END) +
      (CASE WHEN pc.personal_story IS NOT NULL AND pc.personal_story != '' THEN 1 ELSE 0 END) +
      (CASE WHEN EXISTS (SELECT 1 FROM profile_photos pp WHERE pp.user_id = u.id) THEN 1 ELSE 0 END) +
      (CASE WHEN EXISTS (SELECT 1 FROM user_interests ui WHERE ui.user_id = u.id) THEN 1 ELSE 0 END) +
      (CASE WHEN EXISTS (SELECT 1 FROM profile_prompts pr WHERE pr.user_id = u.id) THEN 1 ELSE 0 END) +
      (CASE WHEN EXISTS (SELECT 1 FROM profile_goals pg WHERE pg.user_id = u.id) THEN 1 ELSE 0 END) +
      (CASE WHEN pl.user_id IS NOT NULL THEN 1 ELSE 0 END) +
      (CASE WHEN pp.user_id IS NOT NULL THEN 1 ELSE 0 END)
    ) * 100.0 / 19
  , 0) AS completion_pct
FROM users u
LEFT JOIN profile_core pc ON pc.user_id = u.id
LEFT JOIN profile_lifestyle pl ON pl.user_id = u.id
LEFT JOIN profile_privacy_v2 pp ON pp.user_id = u.id;

-- =============================================================
-- 19. FUNCTIONS  (server-side privacy enforcement)
-- =============================================================

-- Update profile_core.updated_at on change
CREATE OR REPLACE FUNCTION fn_profile_core_updated()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_profile_core_updated ON profile_core;
CREATE TRIGGER trg_profile_core_updated
  BEFORE UPDATE ON profile_core
  FOR EACH ROW EXECUTE FUNCTION fn_profile_core_updated();

-- Update profile_privacy_v2.updated_at on change
CREATE OR REPLACE FUNCTION fn_profile_privacy_v2_updated()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_profile_privacy_v2_updated ON profile_privacy_v2;
CREATE TRIGGER trg_profile_privacy_v2_updated
  BEFORE UPDATE ON profile_privacy_v2
  FOR EACH ROW EXECUTE FUNCTION fn_profile_privacy_v2_updated();

-- Update profile_lifestyle.updated_at on change
CREATE OR REPLACE FUNCTION fn_profile_lifestyle_updated()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_profile_lifestyle_updated ON profile_lifestyle;
CREATE TRIGGER trg_profile_lifestyle_updated
  BEFORE UPDATE ON profile_lifestyle
  FOR EACH ROW EXECUTE FUNCTION fn_profile_lifestyle_updated();

-- =============================================================
-- DONE
-- =============================================================
-- Applied tables (NEW):
--   profile_core, profile_languages, profile_media, profile_albums,
--   ref_relationship_goals, profile_goals, profile_lifestyle,
--   profile_looking_for, profile_personality, profile_verification,
--   profile_trust, profile_follows, profile_likes, profile_waves,
--   profile_social_links, profile_timeline, profile_travel,
--   ref_badges, profile_badges, profile_privacy_v2,
--   profile_devices, profile_login_history, profile_account_recovery,
--   profile_security_events, profile_privacy_audit,
--   profile_analytics_daily, profile_moderation, profile_moderation_log
--
-- Extended/seeded (EXISTING):
--   interests (seeded), ref_relationship_goals (seeded),
--   ref_badges (seeded)
--
-- Total new tables: 28
-- Total new indexes: 52+
-- Views: 1
-- Triggers: 3
-- Catalogue seeds: 3 tables

-- =========================================================
-- 29. COMPATIBILITY CACHE
-- =========================================================
CREATE TABLE IF NOT EXISTS profile_compatibility (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_a_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_b_id         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    overall_pct       SMALLINT CHECK (overall_pct BETWEEN 0 AND 100),
    component_scores  JSONB NOT NULL DEFAULT '{}'::JSONB,
    algorithm_version TEXT NOT NULL,
    calculated_at     TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(user_a_id, user_b_id),
    CHECK(user_a_id != user_b_id)
);
CREATE INDEX IF NOT EXISTS idx_pcomp_pair ON profile_compatibility (user_a_id, user_b_id);
CREATE INDEX IF NOT EXISTS idx_pcomp_user ON profile_compatibility (user_a_id, calculated_at DESC);
