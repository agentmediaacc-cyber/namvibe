ALTER TABLE pink_friday ADD COLUMN player_limit integer NOT NULL DEFAULT 5 CHECK(player_limit BETWEEN 1 AND 30),
 ADD COLUMN edition text NOT NULL DEFAULT 'National';
ALTER TABLE pink_entries ADD COLUMN answers smallint[] CHECK(array_length(answers,1)=30 AND array_position(answers,NULL) IS NULL AND 1<=ALL(answers) AND 5>=ALL(answers)),
 ADD COLUMN min_age int CHECK(min_age>=18), ADD COLUMN max_age int CHECK(max_age BETWEEN min_age AND 110),
 ADD COLUMN goal text, ADD COLUMN local_only boolean, ADD COLUMN preview boolean NOT NULL DEFAULT false;
CREATE TABLE pink_votes (
 show_id integer NOT NULL, voter integer REFERENCES users(id) ON DELETE CASCADE, player integer NOT NULL,
 PRIMARY KEY(show_id,voter), FOREIGN KEY(show_id,player) REFERENCES pink_entries(show_id,user_id) ON DELETE CASCADE
);
CREATE INDEX pink_votes_count ON pink_votes(show_id,player);
CREATE TABLE pink_features (
 show_id integer REFERENCES pink_friday(id) ON DELETE CASCADE, author integer REFERENCES users(id) ON DELETE CASCADE,
 partner integer REFERENCES users(id) ON DELETE CASCADE, story text NOT NULL CHECK(length(story) BETWEEN 1 AND 400),
 approved boolean NOT NULL DEFAULT false, published boolean NOT NULL DEFAULT false,
 PRIMARY KEY(show_id,author,partner), CHECK(author<>partner)
);
