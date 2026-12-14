CREATE INDEX IF NOT EXISTS idx_posts_public_feed_order
ON posts (created_at DESC, id DESC)
WHERE deleted_at IS NULL AND is_draft = FALSE AND is_archived = FALSE
AND is_scheduled = FALSE AND moderation_status = 'approved' AND visibility = 'public';

CREATE INDEX IF NOT EXISTS idx_guest_editions_published_order
ON guest_editions (id DESC) INCLUDE (expires_at)
WHERE state = 'published';
