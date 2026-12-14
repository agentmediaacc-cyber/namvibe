CREATE TABLE IF NOT EXISTS chat_groups (
 id BIGSERIAL PRIMARY KEY, owner_id BIGINT NOT NULL REFERENCES users(id),
 name VARCHAR(80) NOT NULL, description VARCHAR(300) NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chat_group_members (
 group_id BIGINT REFERENCES chat_groups(id) ON DELETE CASCADE, user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
 joined_at TIMESTAMPTZ NOT NULL DEFAULT now(), PRIMARY KEY(group_id,user_id)
);
CREATE TABLE IF NOT EXISTS chat_group_messages (
 id BIGSERIAL PRIMARY KEY, group_id BIGINT NOT NULL REFERENCES chat_groups(id) ON DELETE CASCADE,
 sender_id BIGINT NOT NULL REFERENCES users(id), content VARCHAR(4000) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_group_messages_group_idx ON chat_group_messages(group_id,id DESC);
ALTER TABLE chat_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_group_members ENABLE ROW LEVEL SECURITY;
ALTER TABLE chat_group_messages ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chat_groups,chat_group_members,chat_group_messages FROM PUBLIC;
