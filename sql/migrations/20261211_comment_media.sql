CREATE TABLE IF NOT EXISTS post_comment_media (
 comment_id INTEGER PRIMARY KEY REFERENCES post_comments(id) ON DELETE CASCADE,
 mime_type TEXT NOT NULL CHECK(mime_type IN ('image/jpeg','video/mp4')),
 payload BYTEA NOT NULL CHECK(octet_length(payload) BETWEEN 1 AND 20971520)
);
ALTER TABLE post_comment_media ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON post_comment_media FROM PUBLIC;
