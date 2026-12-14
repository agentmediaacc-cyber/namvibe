CREATE TABLE guest_editions (
 id bigserial PRIMARY KEY,
 kind text NOT NULL CHECK(kind IN ('Story','Status','Sponsored')),
 title varchar(90) NOT NULL,
 caption varchar(600) NOT NULL,
 media bytea,
 mime text CHECK(mime IN ('image/jpeg','image/png','video/mp4')),
 state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','blocked')),
 author integer REFERENCES users(id),
 created_at timestamptz NOT NULL DEFAULT now(),
 published_at timestamptz,
 expires_at timestamptz,
 CHECK ((media IS NULL) = (mime IS NULL))
);
INSERT INTO guest_editions(kind,title,caption,state,published_at)
VALUES ('Status','Start with a hello.','Welcome to NamVibe. Meet people across Namibia for dating, friendship and conversation. Register free to start your profile.','published',now());
