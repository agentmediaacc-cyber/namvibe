-- Phase 5A: real engagement, games, streaks and achievements.
-- Additive only. Content is intentionally not seeded.

CREATE TABLE IF NOT EXISTS engagement_questions (
  id BIGSERIAL PRIMARY KEY,
  question_date DATE NOT NULL UNIQUE,
  prompt TEXT NOT NULL CHECK (length(trim(prompt)) BETWEEN 1 AND 500),
  privacy TEXT NOT NULL DEFAULT 'public' CHECK (privacy IN ('public','connections','private')),
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  published_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS engagement_question_answers (
  id BIGSERIAL PRIMARY KEY,
  question_id BIGINT NOT NULL REFERENCES engagement_questions(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  answer TEXT NOT NULL CHECK (length(trim(answer)) BETWEEN 1 AND 2000),
  visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public','connections','private')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE(question_id, user_id)
);

CREATE TABLE IF NOT EXISTS engagement_quizzes (
  id BIGSERIAL PRIMARY KEY,
  title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 180),
  description TEXT NOT NULL DEFAULT '',
  publish_date DATE NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS engagement_quiz_questions (
  id BIGSERIAL PRIMARY KEY,
  quiz_id BIGINT NOT NULL REFERENCES engagement_quizzes(id) ON DELETE CASCADE,
  prompt TEXT NOT NULL CHECK (length(trim(prompt)) BETWEEN 1 AND 500),
  position INTEGER NOT NULL CHECK (position > 0),
  UNIQUE(quiz_id, position)
);

CREATE TABLE IF NOT EXISTS engagement_quiz_options (
  id BIGSERIAL PRIMARY KEY,
  question_id BIGINT NOT NULL REFERENCES engagement_quiz_questions(id) ON DELETE CASCADE,
  option_text TEXT NOT NULL CHECK (length(trim(option_text)) BETWEEN 1 AND 300),
  position INTEGER NOT NULL CHECK (position > 0),
  is_correct BOOLEAN NOT NULL DEFAULT FALSE,
  UNIQUE(question_id, position)
);

CREATE TABLE IF NOT EXISTS engagement_quiz_attempts (
  id BIGSERIAL PRIMARY KEY,
  quiz_id BIGINT NOT NULL REFERENCES engagement_quizzes(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  score INTEGER NOT NULL DEFAULT 0 CHECK (score >= 0),
  correct_count INTEGER NOT NULL DEFAULT 0 CHECK (correct_count >= 0),
  completed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE(quiz_id, user_id)
);

CREATE TABLE IF NOT EXISTS engagement_quiz_attempt_answers (
  id BIGSERIAL PRIMARY KEY,
  attempt_id BIGINT NOT NULL REFERENCES engagement_quiz_attempts(id) ON DELETE CASCADE,
  question_id BIGINT NOT NULL REFERENCES engagement_quiz_questions(id) ON DELETE CASCADE,
  option_id BIGINT NOT NULL REFERENCES engagement_quiz_options(id) ON DELETE RESTRICT,
  is_correct BOOLEAN NOT NULL,
  UNIQUE(attempt_id, question_id)
);

CREATE TABLE IF NOT EXISTS engagement_challenges (
  id BIGSERIAL PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 180),
  description TEXT NOT NULL DEFAULT '',
  rule_type TEXT NOT NULL CHECK (rule_type IN ('profile_photo_added','profile_completed','daily_question_answered','quiz_completed','first_post_created')),
  starts_on DATE NOT NULL,
  ends_on DATE,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  CHECK (ends_on IS NULL OR ends_on >= starts_on)
);

CREATE TABLE IF NOT EXISTS engagement_user_challenges (
  challenge_id BIGINT NOT NULL REFERENCES engagement_challenges(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  completed_at TIMESTAMPTZ,
  PRIMARY KEY(challenge_id, user_id)
);

CREATE TABLE IF NOT EXISTS engagement_achievements (
  id BIGSERIAL PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
  description TEXT NOT NULL DEFAULT '',
  icon TEXT NOT NULL DEFAULT '*',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS engagement_user_achievements (
  achievement_id BIGINT NOT NULL REFERENCES engagement_achievements(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  earned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY(achievement_id, user_id)
);

CREATE TABLE IF NOT EXISTS engagement_user_streaks (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  current_streak INTEGER NOT NULL DEFAULT 0 CHECK (current_streak >= 0),
  longest_streak INTEGER NOT NULL DEFAULT 0 CHECK (longest_streak >= 0),
  last_qualified_date DATE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_eng_questions_published ON engagement_questions(status, question_date DESC);
CREATE INDEX IF NOT EXISTS idx_eng_answers_question_visibility ON engagement_question_answers(question_id, visibility, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_eng_quizzes_published ON engagement_quizzes(status, publish_date DESC);
CREATE INDEX IF NOT EXISTS idx_eng_attempts_user ON engagement_quiz_attempts(user_id, completed_at DESC);
CREATE INDEX IF NOT EXISTS idx_eng_challenges_active ON engagement_challenges(status, starts_on, ends_on);
CREATE INDEX IF NOT EXISTS idx_eng_user_achievements_user ON engagement_user_achievements(user_id, earned_at DESC);
