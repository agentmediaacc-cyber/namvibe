CREATE TABLE edition_likes (
 edition_id bigint REFERENCES guest_editions ON DELETE CASCADE,
 user_id integer REFERENCES users ON DELETE CASCADE,
 PRIMARY KEY(edition_id,user_id)
);
CREATE TABLE edition_followers (user_id integer PRIMARY KEY REFERENCES users ON DELETE CASCADE);
CREATE TABLE edition_comments (
 id bigserial PRIMARY KEY, edition_id bigint NOT NULL REFERENCES guest_editions ON DELETE CASCADE,
 user_id integer NOT NULL REFERENCES users ON DELETE CASCADE,
 body varchar(500) NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX edition_comments_item ON edition_comments(edition_id,id DESC);
