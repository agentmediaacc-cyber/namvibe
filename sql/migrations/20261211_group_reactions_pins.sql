ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS chat_group_reactions (
 message_id BIGINT NOT NULL REFERENCES chat_group_messages(id) ON DELETE CASCADE,
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 emoji TEXT NOT NULL CHECK(emoji IN ('👍','❤️','😂','😮','😢','🔥')),
 PRIMARY KEY(message_id,user_id)
);
ALTER TABLE chat_group_reactions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chat_group_reactions FROM PUBLIC;
