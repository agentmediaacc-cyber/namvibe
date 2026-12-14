CREATE TABLE IF NOT EXISTS chat_group_reports (
 id BIGSERIAL PRIMARY KEY,
 group_id BIGINT NOT NULL REFERENCES chat_groups(id) ON DELETE CASCADE,
 reporter_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 reason TEXT NOT NULL CHECK(reason IN ('harassment','spam','threats','sexual_content','other')),
 details TEXT NOT NULL DEFAULT '' CHECK(length(details)<=500),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','reviewed','dismissed')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 reviewed_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
 reviewed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS group_reports_pending_unique ON chat_group_reports(group_id,reporter_id) WHERE status='pending';
ALTER TABLE chat_group_reports ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON chat_group_reports FROM PUBLIC;
