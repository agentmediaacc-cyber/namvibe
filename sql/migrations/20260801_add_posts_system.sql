-- Posts and social feed tables
-- Idempotent migration

CREATE TABLE IF NOT EXISTS posts (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  content           TEXT,
  content_html      TEXT,
  post_type         TEXT NOT NULL DEFAULT 'post'
                    CHECK (post_type IN ('post','poll','story')),
  visibility        TEXT NOT NULL DEFAULT 'public'
                    CHECK (visibility IN ('public','followers','friends','private')),
  allow_comments    BOOLEAN DEFAULT TRUE,
  allow_sharing     BOOLEAN DEFAULT TRUE,
  is_archived       BOOLEAN DEFAULT FALSE,
  is_draft          BOOLEAN DEFAULT FALSE,
  is_scheduled      BOOLEAN DEFAULT FALSE,
  scheduled_at      TIMESTAMPTZ,
  location_name     TEXT,
  location_lat      DECIMAL(10,7),
  location_lng      DECIMAL(11,7),
  is_nsfw           BOOLEAN DEFAULT FALSE,
  moderation_status TEXT NOT NULL DEFAULT 'approved'
                    CHECK (moderation_status IN ('pending','approved','rejected','flagged')),
  moderation_reason TEXT,
  impression_count  INTEGER DEFAULT 0,
  view_count        INTEGER DEFAULT 0,
  like_count        INTEGER DEFAULT 0,
  comment_count     INTEGER DEFAULT 0,
  share_count       INTEGER DEFAULT 0,
  save_count        INTEGER DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  deleted_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS post_media (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  media_type        TEXT NOT NULL
                    CHECK (media_type IN ('image','video','gif')),
  storage_path      TEXT NOT NULL,
  thumbnail_path    TEXT,
  width             INTEGER,
  height            INTEGER,
  file_size         INTEGER,
  mime_type         TEXT,
  exif_stripped     BOOLEAN DEFAULT TRUE,
  sort_order        INTEGER DEFAULT 0,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_likes (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS post_comments (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  parent_id         INT REFERENCES post_comments(id) ON DELETE CASCADE,
  content           TEXT NOT NULL,
  content_html      TEXT,
  is_pinned         BOOLEAN DEFAULT FALSE,
  like_count        INTEGER DEFAULT 0,
  reply_count       INTEGER DEFAULT 0,
  is_edited         BOOLEAN DEFAULT FALSE,
  moderation_status TEXT NOT NULL DEFAULT 'approved'
                    CHECK (moderation_status IN ('pending','approved','rejected','flagged')),
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  deleted_at        TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS comment_likes (
  id                SERIAL PRIMARY KEY,
  comment_id        INT NOT NULL REFERENCES post_comments(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (comment_id, user_id)
);

CREATE TABLE IF NOT EXISTS post_reactions (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reaction          TEXT NOT NULL
                    CHECK (reaction IN ('like','love','laugh','wow','sad','angry')),
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (post_id, user_id)
);

CREATE TABLE IF NOT EXISTS saved_posts (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  collection_name   TEXT DEFAULT 'default',
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (user_id, post_id)
);

CREATE TABLE IF NOT EXISTS shared_posts (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  shared_to         TEXT
                    CHECK (shared_to IN ('feed','story','message','external')),
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_reports (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  reporter_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reason            TEXT NOT NULL,
  description       TEXT,
  status            TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','reviewed','dismissed','action_taken')),
  resolved_by       INT REFERENCES users(id) ON DELETE SET NULL,
  resolved_at       TIMESTAMPTZ,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_mentions (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  mentioned_by      INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  comment_id        INT REFERENCES post_comments(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hashtags (
  id                SERIAL PRIMARY KEY,
  tag               TEXT NOT NULL UNIQUE,
  usage_count       INTEGER DEFAULT 1,
  first_post_id     INT REFERENCES posts(id) ON DELETE SET NULL,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_hashtags (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  hashtag_id        INT NOT NULL REFERENCES hashtags(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_views (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  viewer_id         INT REFERENCES users(id) ON DELETE SET NULL,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS post_polls (
  id                SERIAL PRIMARY KEY,
  post_id           INT NOT NULL UNIQUE REFERENCES posts(id) ON DELETE CASCADE,
  question          TEXT NOT NULL,
  expires_at        TIMESTAMPTZ,
  is_multiple_choice BOOLEAN DEFAULT FALSE,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS poll_options (
  id                SERIAL PRIMARY KEY,
  poll_id           INT NOT NULL REFERENCES post_polls(id) ON DELETE CASCADE,
  option_text       TEXT NOT NULL,
  vote_count        INTEGER DEFAULT 0,
  sort_order        INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS poll_votes (
  id                SERIAL PRIMARY KEY,
  poll_option_id    INT NOT NULL REFERENCES poll_options(id) ON DELETE CASCADE,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE (poll_option_id, user_id)
);

CREATE TABLE IF NOT EXISTS scheduled_posts (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  post_id           INT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  scheduled_at      TIMESTAMPTZ NOT NULL,
  status            TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','published','failed')),
  error_message     TEXT,
  created_at        TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS draft_posts (
  id                SERIAL PRIMARY KEY,
  user_id           INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  content           TEXT,
  visibility        TEXT DEFAULT 'public',
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for posts
CREATE INDEX IF NOT EXISTS idx_posts_user_id ON posts (user_id);
CREATE INDEX IF NOT EXISTS idx_posts_visibility ON posts (visibility);
CREATE INDEX IF NOT EXISTS idx_posts_created_at ON posts (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_posts_moderation_status ON posts (moderation_status);
CREATE INDEX IF NOT EXISTS idx_posts_is_draft ON posts (is_draft);
CREATE INDEX IF NOT EXISTS idx_posts_is_archived ON posts (is_archived);
CREATE INDEX IF NOT EXISTS idx_posts_is_scheduled ON posts (is_scheduled);
CREATE INDEX IF NOT EXISTS idx_posts_is_nsfw ON posts (is_nsfw);

-- Indexes for post_media
CREATE INDEX IF NOT EXISTS idx_pm_post_id ON post_media (post_id);
CREATE INDEX IF NOT EXISTS idx_pm_user_id ON post_media (user_id);

-- Indexes for post_likes
CREATE INDEX IF NOT EXISTS idx_pl_post_id ON post_likes (post_id);
CREATE INDEX IF NOT EXISTS idx_pl_user_id ON post_likes (user_id);

-- Indexes for post_comments
CREATE INDEX IF NOT EXISTS idx_pc_post_id ON post_comments (post_id);
CREATE INDEX IF NOT EXISTS idx_pc_user_id ON post_comments (user_id);
CREATE INDEX IF NOT EXISTS idx_pc_parent_id ON post_comments (parent_id);
CREATE INDEX IF NOT EXISTS idx_pc_created_at ON post_comments (created_at DESC);

-- Indexes for comment_likes
CREATE INDEX IF NOT EXISTS idx_cl_comment_id ON comment_likes (comment_id);
CREATE INDEX IF NOT EXISTS idx_cl_user_id ON comment_likes (user_id);

-- Indexes for post_reactions
CREATE INDEX IF NOT EXISTS idx_pr_post_id ON post_reactions (post_id);
CREATE INDEX IF NOT EXISTS idx_pr_user_id ON post_reactions (user_id);

-- Indexes for saved_posts
CREATE INDEX IF NOT EXISTS idx_sp_user_id ON saved_posts (user_id);
CREATE INDEX IF NOT EXISTS idx_sp_post_id ON saved_posts (post_id);

-- Indexes for shared_posts
CREATE INDEX IF NOT EXISTS idx_shp_post_id ON shared_posts (post_id);
CREATE INDEX IF NOT EXISTS idx_shp_user_id ON shared_posts (user_id);

-- Indexes for post_reports
CREATE INDEX IF NOT EXISTS idx_prep_post_id ON post_reports (post_id);
CREATE INDEX IF NOT EXISTS idx_prep_reporter_id ON post_reports (reporter_id);
CREATE INDEX IF NOT EXISTS idx_prep_status ON post_reports (status);

-- Indexes for post_mentions
CREATE INDEX IF NOT EXISTS idx_pmnt_post_id ON post_mentions (post_id);
CREATE INDEX IF NOT EXISTS idx_pmnt_user_id ON post_mentions (user_id);

-- Indexes for post_hashtags
CREATE INDEX IF NOT EXISTS idx_ph_post_id ON post_hashtags (post_id);
CREATE INDEX IF NOT EXISTS idx_ph_hashtag_id ON post_hashtags (hashtag_id);

-- Indexes for hashtags
CREATE INDEX IF NOT EXISTS idx_ht_tag ON hashtags (tag);

-- Indexes for post_views
CREATE INDEX IF NOT EXISTS idx_pv_post_id ON post_views (post_id);
CREATE INDEX IF NOT EXISTS idx_pv_viewer_id ON post_views (viewer_id);

-- Indexes for post_polls
CREATE INDEX IF NOT EXISTS idx_pp_poll_post_id ON post_polls (post_id);

-- Indexes for poll_options
CREATE INDEX IF NOT EXISTS idx_po_poll_id ON poll_options (poll_id);

-- Indexes for poll_votes
CREATE INDEX IF NOT EXISTS idx_pvot_poll_option_id ON poll_votes (poll_option_id);
CREATE INDEX IF NOT EXISTS idx_pvot_user_id ON poll_votes (user_id);

-- Indexes for scheduled_posts
CREATE INDEX IF NOT EXISTS idx_schp_user_id ON scheduled_posts (user_id);
CREATE INDEX IF NOT EXISTS idx_schp_scheduled_at ON scheduled_posts (scheduled_at);
CREATE INDEX IF NOT EXISTS idx_schp_status ON scheduled_posts (status);

-- Indexes for draft_posts
CREATE INDEX IF NOT EXISTS idx_dp_user_id ON draft_posts (user_id);
