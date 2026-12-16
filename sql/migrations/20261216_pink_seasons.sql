ALTER TABLE pink_friday ADD COLUMN city text CHECK(length(city) BETWEEN 2 AND 48);
DROP INDEX pink_one_active;
CREATE UNIQUE INDEX pink_one_broadcast ON pink_friday ((true)) WHERE phase='live';
INSERT INTO pink_friday(season,episode,edition,city,player_limit)
 SELECT season,episode+1,'Khomas','Windhoek',player_limit FROM pink_friday
 WHERE season=1 AND episode=1 AND NOT EXISTS (SELECT FROM pink_friday WHERE season=1 AND episode=2);
