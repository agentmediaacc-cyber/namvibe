ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS upload_key UUID;
CREATE UNIQUE INDEX IF NOT EXISTS chat_group_upload_key_unique ON chat_group_messages(group_id,sender_id,upload_key) WHERE upload_key IS NOT NULL;
