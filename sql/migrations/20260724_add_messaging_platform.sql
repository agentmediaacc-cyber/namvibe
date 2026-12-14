-- =========================================================
-- NamVibe Messaging Platform
-- Idempotent migration for one-to-one conversations.
-- =========================================================

CREATE TABLE IF NOT EXISTS conversations (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id_1         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  user_id_2         INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at        TIMESTAMPTZ DEFAULT NOW(),
  updated_at        TIMESTAMPTZ DEFAULT NOW(),
  last_message_at   TIMESTAMPTZ,
  last_message_id   INT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_pair_unique
  ON conversations (LEAST(user_id_1, user_id_2), GREATEST(user_id_1, user_id_2));
CREATE INDEX IF NOT EXISTS idx_conversations_user1 ON conversations (user_id_1, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversations_user2 ON conversations (user_id_2, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversations_last  ON conversations (last_message_at DESC);

ALTER TABLE messages
  ADD COLUMN IF NOT EXISTS conversation_id UUID,
  ADD COLUMN IF NOT EXISTS recipient_id INT,
  ADD COLUMN IF NOT EXISTS reply_to_id INT,
  ADD COLUMN IF NOT EXISTS message_type TEXT DEFAULT 'text',
  ADD COLUMN IF NOT EXISTS attachment_url TEXT,
  ADD COLUMN IF NOT EXISTS attachment_name TEXT,
  ADD COLUMN IF NOT EXISTS attachment_mime TEXT,
  ADD COLUMN IF NOT EXISTS attachment_size BIGINT,
  ADD COLUMN IF NOT EXISTS edited_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS deleted_for_everyone_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS read_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS is_read BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS forwarded_from_id INT,
  ADD COLUMN IF NOT EXISTS pinned_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS is_draft BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS muted_until TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS delivery_status TEXT DEFAULT 'sent',
  ADD COLUMN IF NOT EXISTS client_request_id TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_sender_request_unique
  ON messages (sender_id, client_request_id);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_messages_conversation'
  ) THEN
    ALTER TABLE messages
      ADD CONSTRAINT fk_messages_conversation
      FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE;
  END IF;
END $$;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'fk_messages_reply'
  ) THEN
    ALTER TABLE messages
      ADD CONSTRAINT fk_messages_reply
      FOREIGN KEY (reply_to_id) REFERENCES messages(id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_messages_conversation_created ON messages (conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_recipient_unread     ON messages (recipient_id, read_at, deleted_for_everyone_at, deleted_at);
CREATE INDEX IF NOT EXISTS idx_messages_sender_created       ON messages (sender_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_type                  ON messages (message_type);

CREATE TABLE IF NOT EXISTS message_reactions (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  message_id    INT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  emoji         TEXT NOT NULL,
  created_at    TIMESTAMPTZ DEFAULT NOW(),
  updated_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(message_id, user_id, emoji)
);
CREATE INDEX IF NOT EXISTS idx_msg_react_message ON message_reactions (message_id);
CREATE INDEX IF NOT EXISTS idx_msg_react_user    ON message_reactions (user_id);

CREATE TABLE IF NOT EXISTS message_typing_state (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  is_typing     BOOLEAN DEFAULT FALSE,
  typing_until  TIMESTAMPTZ,
  updated_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_typing_conversation ON message_typing_state (conversation_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS message_drafts (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  draft_text    TEXT DEFAULT '',
  attachment_url TEXT DEFAULT '',
  attachment_name TEXT DEFAULT '',
  attachment_mime TEXT DEFAULT '',
  attachment_size BIGINT,
  updated_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_drafts_user ON message_drafts (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS message_read_receipts (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  message_id    INT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  read_at       TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(message_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_reads_user ON message_read_receipts (user_id, read_at DESC);

CREATE TABLE IF NOT EXISTS conversation_participants (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  user_id       INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  archived_at   TIMESTAMPTZ,
  muted_until   TIMESTAMPTZ,
  pinned_at     TIMESTAMPTZ,
  hidden_at     TIMESTAMPTZ,
  last_seen_at  TIMESTAMPTZ,
  last_read_message_id INT,
  updated_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(conversation_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_participant_user ON conversation_participants (user_id, updated_at DESC);
