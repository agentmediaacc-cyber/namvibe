ALTER TABLE chat_group_reports ADD COLUMN IF NOT EXISTS message_id BIGINT REFERENCES chat_group_messages(id) ON DELETE SET NULL;
DROP INDEX IF EXISTS group_reports_pending_unique;
CREATE UNIQUE INDEX IF NOT EXISTS group_reports_pending_scope ON chat_group_reports(group_id,reporter_id,COALESCE(message_id,0)) WHERE status='pending';
