ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS attachment BYTEA CHECK(octet_length(attachment)<=8388608);
ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS attachment_mime TEXT CHECK(attachment_mime IN ('video/mp4','audio/mpeg','application/pdf'));
ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS attachment_name TEXT;
