CREATE TABLE IF NOT EXISTS chat_group_audit (
 id BIGSERIAL PRIMARY KEY,
 group_id BIGINT NOT NULL REFERENCES chat_groups(id) ON DELETE CASCADE,
 actor_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
 target_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
 action TEXT NOT NULL CHECK(action IN ('settings','avatar','transfer','promote','demote','ban','unban','remove','add','revoke_invite')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS group_audit_recent ON chat_group_audit(group_id,id DESC);
ALTER TABLE chat_group_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chat_group_audit FROM PUBLIC;
