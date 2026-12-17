# Finding players

- Every play, pitch and per-game table has `batter_name` or `pitcher_name`, written 'First Last' without accents, with initials as 'J.P. Howell'. When the question misspells a name, use the real spelling. Filter on them and show them directly; do not join a player table for batters or pitchers.
- In `retro_plays` and `statcast`, `batter` and `pitcher` hold IDs. Never compare an ID column with a name: `batter = 'Tony Gwynn'` finds nothing.
- Some names belong to several players, such as father and son. The data shows them with their years, as in 'Ken Griffey (1989-2010)'. In the SQL write the plain name, 'Ken Griffey', without Jr. or Sr.; the program adds the years. Only a question about both father and son needs 'Ken Griffey Sr.' and 'Ken Griffey Jr.'. Every name belongs to one player, so `GROUP BY batter_name` is enough.

```sql
SELECT sum(triples) AS triples FROM batter_games
WHERE game_type = 'regular' AND season = 1995 AND batter_name = 'Tony Gwynn'
```

```sql
SELECT count(*) AS doubles_off_four_seamers FROM statcast
WHERE game_year = 2022 AND game_type = 'R' AND events = 'double' AND pitch_type = 'FF' AND batter_name = 'Freddie Freeman'
```

The runners of `retro_plays` also have name columns: `runner_on_1b_name`, `runner_on_2b_name`, `runner_on_3b_name`. Other player columns, such as the fielders `f2` to `f9`, hold Retrosheet IDs only; find the ID with `SELECT id FROM retro_players WHERE first = 'Tony' AND last = 'Gwynn'` inside the SQL.
