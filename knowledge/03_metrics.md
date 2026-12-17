# Definitions

- Swing and whiff in `statcast`: the columns `is_swing` and `is_whiff` are 1 or 0 for every pitch. Do not rebuild them from `description`.
- Whiff rate in percent = `100.0 * sum(is_whiff) / sum(is_swing)`. The denominator is swings, not pitches, so never divide by `count(*)`.
- Swinging-strike rate in percent (SwStr%) = `100.0 * sum(is_whiff) / count(*)`.
- Exit velocity: `launch_speed`. Pitch speed: `release_speed`. Spin: `release_spin_rate`. Bat speed: `bat_speed`, which is NULL when not measured, so add `bat_speed IS NOT NULL`.
- Hit: single, double, triple or home run.
- Batting average, on-base and slugging are decimals with three digits such as 0.406, never multiplied by 100 or 1000. From `batter_games`: average `round(sum(hits) / sum(at_bats), 3)`; on-base `(hits + walks + hit_by_pitch) / (at_bats + walks + hit_by_pitch + sacrifice_flies)`; slugging `(singles + 2 * doubles + 3 * triples + 4 * home_runs) / at_bats`, each with `sum()` around every column. Only when pitch or play details are needed, at-bats are `sum(is_at_bat)` in `statcast` and `sum(ab::INT)` in `retro_plays`. Other rates stay in percent.
- In `retro_plays`: strikeout `k`, walk `walk`, intentional walk `iw`, hit by pitch `hbp`, home run `hr`.
- A minimum in the question must be in the SQL with the same number, on the thing it names: swings `HAVING sum(is_swing) >= 50`, at-bats `HAVING sum(at_bats) >= 500`, pitches `HAVING count(*) >= 500`.
- Rank by the exact value and round only what is shown: `SELECT round(avg(x), 1) AS avg_x ... ORDER BY avg(x) DESC`. Ordering by a rounded column puts close players in the wrong order.
- For a rate or average ranking, also return the sample size. If the question gives no minimum, choose a sensible one and state it in the interpretation.

## Who a ranking lists

- "Against left- / right-handed batters" describes pitchers: rank pitchers (`pitcher_name`) and filter the batter's side (`stand` or `bathand`).
- "Against left- / right-handed pitchers" describes batters: rank batters (`batter_name`) and filter the pitcher's hand (`p_throws` or `pithand`).
