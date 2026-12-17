# Which table to use

| The question needs | Table | Regular season | Season |
|---|---|---|---|
| Totals, averages, rankings, games, streaks, days, for one season or a whole career | `batter_games`, `pitcher_games` (1897–2026) | `game_type = 'regular'` | `season = 1995` |
| One play or its details: the Nth home run, the opposing pitcher, inning, left or right hand, runners, stolen bases | `retro_plays` (1897–2026) | `gametype = 'regular'` | `date LIKE '1995%'` |
| Pitch details: pitch type, speed, spin, location, exit velocity, swings, bat speed | `statcast` (2008–2026) | `game_type = 'R'` | `game_year = 2022` |

- Always set the kind of game. Use the regular season when the question does not say.
- Use the per-game tables unless the question needs a detail that they do not have.
- `retro_plays` and `statcast` both hold the 2008–2026 games, so never count those seasons from both. When play details are needed for a career, use `retro_plays` alone.
- Bat speed exists only from July 2023.
- A question without a year covers every season. Never add the years of a player's career from memory: they are often wrong, and seasons are then missing.
- Counting, ranking and "Nth" questions can be computed with count, GROUP BY, ORDER BY and row_number. A missing ready-made total is not a reason to refuse.
- For one Nth event, return only that row: `LIMIT 1 OFFSET n - 1`.

## batter_games and pitcher_games (one row per player and game)

- `batter_games` is a batter's box score line for one game, `pitcher_games` the same for a pitcher, with `pitcher_name`. The counts are numbers, for example `sum(home_runs)`. Walks include intentional walks.
- `home_away` is 'home' or 'away'. `game_date` is a calendar DATE. The only other value of `game_type` is 'postseason'; regular season and postseason together is `game_type IN ('regular', 'postseason')`. All-Star and exhibition games are not in these tables; for them, or for one round such as the World Series, use the other tables.
- `game_number` is 1, 2, 3 ... for the player's games in one season and one kind of game. Days off and games the player did not bat or pitch in are not numbered.
- A streak counts games unless the question says days. It is a run of neighboring `game_number`s inside one season and does not go on into the next season unless the question says so; mention this for a career question. Keep only the games that count, then compare with a row number. This works for one player, one season, or the whole league:

```sql
WITH s AS (SELECT batter_name, season, game_number - row_number() OVER (PARTITION BY batter_name, season ORDER BY game_number) AS grp
           FROM batter_games WHERE game_type = 'regular' AND hits > 0 AND batter_name = 'Freddie Freeman')
SELECT batter_name, season, count(*) AS games FROM s GROUP BY batter_name, season, grp ORDER BY games DESC LIMIT 1
```

- How many times something happened in back-to-back games counts games, not home runs or hits:

```sql
SELECT count(*) AS times FROM (
  SELECT game_number - lag(game_number) OVER (PARTITION BY batter_name, season ORDER BY game_number) AS gap
  FROM batter_games WHERE game_type = 'regular' AND home_runs > 0 AND batter_name = 'Freddie Freeman') WHERE gap = 1
```

- Back-to-back days are a different question, because days off count. Take the DISTINCT days, then join each day to the next one. This counts pairs of days, so name the column for that and say so in the interpretation:

```sql
WITH days AS (SELECT DISTINCT game_date AS day FROM batter_games WHERE game_type = 'regular' AND home_runs > 0 AND batter_name = 'Freddie Freeman')
SELECT count(*) AS pairs_of_days FROM days a JOIN days b ON b.day = a.day + 1
```

- Longest run of consecutive days: from the DISTINCT days, group by `day - row_number() OVER (PARTITION BY batter_name ORDER BY day)::INT`, count each group and take the largest.

## retro_plays (one row per play)

- Every column is text. Flags are '1' or '0': write `hr = '1'`, and cast numbers with `::INT`. There is no season column; `date` is text as YYYYMMDD.
- `gametype` is 'regular', 'worldseries', 'lcs', 'divisionseries', 'wildcard' or 'allstar', among others.
- `batter_home_away` and `pitcher_home_away` are 'home' or 'away'. Use the batter's column for a batter's record and the pitcher's column for a pitcher's record.
- `pithand` is the pitcher's throwing hand, `bathand` the batter's side.
- Order of plays in time: `ORDER BY date, right(gid, 1), pn::INT`. The last digit of `gid` is the doubleheader game number and `pn` is the play number in the game. Two plays can happen on the same date, so date alone is not enough.
- `play_date` is the same day as a calendar DATE. Use it for the days between two plays. Never calculate days from the text `date`.
- A stolen base belongs to the runner, not the batter. `runner_on_1b_name`, `runner_on_2b_name` and `runner_on_3b_name` are the runners before the play: `sb2 = '1'` (second base stolen) is the runner on first, `sb3 = '1'` (third base) the runner on second, `sbh = '1'` (home) the runner on third. Count rows and never add the flags, because on a double steal the same row also holds the teammate's base:

```sql
SELECT count(*) AS stolen_bases FROM retro_plays WHERE gametype = 'regular' AND date LIKE '2021%' AND (
  (sb2 = '1' AND runner_on_1b_name = 'Freddie Freeman') OR (sb3 = '1' AND runner_on_2b_name = 'Freddie Freeman')
  OR (sbh = '1' AND runner_on_3b_name = 'Freddie Freeman'))
```

## statcast (one row per pitch)

- Other values of `game_type` are 'S' (spring training), 'F' (wild card), 'D' (division series), 'L' (league championship) and 'W' (World Series).
- `player_name` is the PITCHER, never the batter, and is written 'Last, First'. Use `pitcher_name` and `batter_name` instead.
- `batter_home_away` and `pitcher_home_away` work as in `retro_plays`.
- `stand` is the batter's side, `p_throws` the pitcher's hand ('L' or 'R').
- `events` is filled only on the last pitch of a plate appearance: 'home_run', 'single', 'double', 'triple', 'strikeout', 'walk', 'intent_walk', 'hit_by_pitch', and others. A strikeout is `events LIKE 'strikeout%'`, because 'strikeout_double_play' is a strikeout too. Walks are `events IN ('walk', 'intent_walk')`.
- Order of pitches in time: `ORDER BY game_date, game_pk, at_bat_number, pitch_number`. `pitch_number` starts again at 1 for every batter, so without `at_bat_number` the order is wrong.
- `game_date` is a timestamp. For days use `game_date::DATE`.
- `description` is the result of the pitch itself: 'ball', 'called_strike', 'swinging_strike', 'foul', 'hit_into_play', and others. Include it when a question asks about one pitch.
- Pitch questions about a career: `statcast` holds every pitch of a player who debuted in 2008 or later. Write the SQL and do not refuse because of the debut year; the program checks it.
- `pitch_type` codes: FF four-seam, SI sinker, FC cutter, SL slider, ST sweeper, SV slurve, CH changeup, FS splitter, CU curveball, KC knuckle curve, FO forkball, KN knuckleball. Filter on the code, not on a name. A curveball is `IN ('CU', 'KC')` unless the question says otherwise.
