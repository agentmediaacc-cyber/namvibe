CREATE TABLE IF NOT EXISTS chat_group_invites (
 group_id BIGINT REFERENCES chat_groups(id) ON DELETE CASCADE,
 user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
 inviter_id BIGINT NOT NULL REFERENCES users(id),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY(group_id,user_id)
);
ALTER TABLE chat_group_invites ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chat_group_invites FROM PUBLIC;
