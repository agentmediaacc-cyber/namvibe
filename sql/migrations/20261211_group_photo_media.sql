ALTER TABLE chat_groups ADD COLUMN IF NOT EXISTS avatar BYTEA CHECK(octet_length(avatar)<=1048576);
ALTER TABLE chat_group_messages ADD COLUMN IF NOT EXISTS photo BYTEA CHECK(octet_length(photo)<=1048576);
