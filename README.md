# 04_Baseball_Query

A personal desktop app that answers baseball questions written in English. A language model on this PC writes SQL, DuckDB runs it on the Statcast and Retrosheet files in `07_Datasets`, and the window shows the answer with its evidence.

**How to use the app:** [User instructions](docs/user_instruction.md).

## Why I made this app

I had a dream: to build my own data center. I have had this dream since I was 16, when I first discovered Retrosheet.

We live in an age of abundant data, and AI can do things we could not imagine before. In this situation, downloading a local LLM and building an app around my own data might seem easy, pointless, and inefficient.

More and more of what we imagine becomes reality, and faster than ever. Building this app did not take long either: about three or four days. But I am so glad that my old dream has come true. It is not deployed, but it is a fun toy of my own.

## Run

Double-click **Baseball Data Query** on the desktop, or:

```powershell
.\.venv\Scripts\pythonw.exe scripts\run_app.pyw
```

Closing the window removes the model from GPU memory.

### Charts and downloads

An answer with two or more rows and a number column, or one row with two or more number columns that measure the same thing, gets a chart above its table, drawn in matplotlib's default style (640 × 480). The program draws it from the query result; the model plays no part.

- **Chart:** Line, Bar, Scatter or Table only. **X:** any column. **Y:** tick one or more number columns. **Groups:** one line or bar per value of a text column, or of a time column with at most 20 values.
- Defaults: X is the time column with the most values (season, year, month, date, day, inning, week, game number, or dates), otherwise the first text column, otherwise a number column (scatter). Y is the column the SQL sorts by, otherwise the first number column, plus the columns with the same ending (`judge_home_runs`, `ohtani_home_runs`). Groups is a text column when X is a time column.
- **Download PNG** saves the chart at 1280 × 960. **Download CSV** saves the table's rows (UTF-8, which Excel opens), at most the 200 rows a query returns. Both open a Save dialog in Downloads.
- The font is Verdana where DejaVu Sans, matplotlib's font, is not installed.
- When a question asks for a chart, graph or trend, the model is told to return one row per point.

## Set up

Needs Python 3.12, [Ollama](https://ollama.com), and the Microsoft Edge WebView2 runtime.

The data is not in this repository. The app reads Parquet files from a `07_Datasets` folder two levels above this one (`../../07_Datasets`), in this layout:

| View | Files |
|---|---|
| `statcast` | `01_Statcast/raw/pitch_by_pitch/*/*/*.parquet` (one row per pitch, Baseball Savant columns) |
| `retro_plays` | `03_Retrosheet/raw/plays/*/*.parquet` (Retrosheet parsed play-by-play) |
| `retro_games`, `retro_players` | `03_Retrosheet/raw/reference/gameinfo.parquet`, `allplayers.parquet` |
| `player_ids`, `game_ids` | `04_Crosswalk/processed/player_ids.parquet`, `game_ids.parquet` (Statcast and Retrosheet ID crosswalk) |

Most tests in `tests/` also need these files. Then run from this folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
```

The model is Qwen3.8 27B, compressed to fit a 12 GB graphics card. Download `Qwen3.8-27B-GSQ-RCO-IQ2_S.gguf` (9.3 GB) from Hugging Face `ISTA-DASLab/Qwen3.8-27B-GSQ-RCO-GGUF`. In the folder that holds it, create a text file named `Modelfile`:

```text
FROM ./Qwen3.8-27B-GSQ-RCO-IQ2_S.gguf
TEMPLATE {{ .Prompt }}
RENDERER qwen3.5
PARSER qwen3.5
PARAMETER top_p 0.95
PARAMETER top_k 20
PARAMETER temperature 1
```

Then add it to Ollama, which keeps its own copy:

```powershell
ollama create qwen3.8:27b-gsq-iq2_s -f Modelfile
```

It uses about 10.7 GB of graphics memory, so close games and other heavy graphics programs first. To go back to the smaller model (6.6 GB), run `ollama pull qwen3.5:9b-q4_K_M` and set `MODEL` in `src/baseball_query/llm.py` to that name. It makes more mistakes.

## How an answer is made

1. The model gets the question, the table and column names, and `knowledge/*.md`. It returns its reading of the question, the player names, and one SQL query. It never opens the data files.
2. The program accepts a single `SELECT` on the known views only, then runs it with DuckDB (60 seconds, 4 GB, 200 rows at most).
3. The program asks the model to check its SQL again after an SQL error, an empty or zero result, a refusal, or when something in the question is not in the SQL: year, player, home/away, handedness, regular season, pitch type, minimum, the order of an "Nth" event, the runner for a stolen base, real calendar dates for questions about days, the kind of game (regular season unless the question names the postseason or the All-Star game, alone or added to the regular season; the check compares the kinds of game the question asks for with the ones the SQL counts), consecutive games counted as games and for each player separately, strikeouts that were part of a double play, streaks that cross seasons, years the question doesn't mention (career years from memory), a total counted from both sources (both hold the 2008–2025 games), the at-bat column for averages, or a stolen base total that would include a teammate's steal. A career question about a player who debuted before 2008 is flagged when only Statcast is used.
4. The model gets up to 30 result rows and writes a sentence. A table it copies into the sentence is dropped, since the window shows the table.
5. The program looks for the sentence's numbers and names in the rows, and checks that spin rates are not given in mph. If any is missing, the model rewrites the sentence once. If that fails too, only the values are shown.

### Players who share a name

Both sources drop Jr. and Sr., so 784 names belong to more than one player. The name columns show these players with their years, such as `Tony Gwynn (1982-2001)`, with the same label in both sources. The program picks the player when the question settles it: a season in which only one of them played, Jr. or Sr., or pitching when only one of them pitched. Otherwise the window shows a button for each player and answers after the choice. The player used is shown under the answer.

### Views

Original columns are unchanged. The views add:

| Column | View |
|---|---|
| `batter_name`, `pitcher_name`, `batter_home_away`, `pitcher_home_away` | `statcast`, `retro_plays` |
| `is_swing`, `is_whiff`, `is_at_bat` | `statcast` |
| `runner_on_1b_name`, `runner_on_2b_name`, `runner_on_3b_name` | `retro_plays` |
| `play_date` (the text `date` as a calendar date) | `retro_plays` |

`retro_games`, `retro_players`, `player_ids`, and `game_ids` are the files as they are.

### Per-game tables

`batter_games` and `pitcher_games` have one row for each player in each game, like a box score line: `season`, `game_type` (`regular` or `postseason`), `game_number` (order within the player's season and game type), `game_date`, the player's name, and counts (`plate_appearances`, `at_bats`, `hits`, `singles`, `doubles`, `triples`, `home_runs`, `walks`, `intentional_walks`, `hit_by_pitch`, `sacrifice_flies`, `strikeouts`; pitchers have `batters_faced`, `hits_allowed`, `home_runs_allowed` and no singles, doubles or triples).

- Every season, 1897–2026, comes from Retrosheet alone, so no game is counted twice. Retrosheet tiebreaker games count as regular season.
- All-Star and exhibition games are left out, as in official career totals, so a query without a game type cannot add them. Questions about All-Star games use `retro_plays`.
- They are views: DuckDB builds the rows only when a query uses them (about 0.3 s for one player, about 3 s for the whole league) and stores nothing. The raw files are not changed.
- The model is told to use them for totals, averages, rankings, streaks and questions about days.

## Check

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
.\.venv\Scripts\python.exe scripts\evaluate.py --label my_run --set exam
.\.venv\Scripts\python.exe scripts\verify_grounding.py
```

- `evaluate.py` asks each question three times. A question passes only if all three SQL results are right. Sets: `exam`, `holdout`, `home_away`, `final`, `whiff`, `checks`, `pitch_order`, `days`, `compare`, `streaks`, `source_rule`.
- `verify_grounding.py` changes famous records in a temporary copy and checks that the answers follow the changed values.

### Results

**Retrosheet 2026 update (2026-12-17).** The per-game tables now read every season from Retrosheet, and `retro_plays` covers 2026. Sixteen 2026 and regression questions, one run each (`retrosheet_2026.json`): 16 of 16 correct, including 2026 stolen bases, caught stealing, the All-Star Game and Greenberg's 69. A first run got 15 of 16: Tayron Guerrero's strikeouts were looked up in `batter_games`. A query that finds nothing is now rechecked once for each different hint, and the hint names the other per-game table when the player is only there; the Guerrero question then passed 3 of 3 (`pitcher_table_hint.json`). The 2026 per-game totals equal both Retrosheet and Statcast (5,575 home runs). Grounding check: 4 of 4. The full question set was not rerun, because seasons before 2026 did not change.

Measured on 2026-12-15 with `qwen3.8:27b-gsq-iq2_s` on the English-only version with the per-game tables. Every question ran once in English; `compare`, `streaks` and `source_rule` and the Paul Skenes question ran three times (seeds 0–2).

| Check | Result |
|---|---|
| All 199 runs (`full_english_only.json`) | 193 by the `correct` flags, 199 read by hand |
| `exam`, `holdout`, `home_away`, `final`, `whiff`, `checks`, `pitch_order`, `days` | 46 of 46 |
| `streaks`, 17 questions, three runs each | 51 of 51 |
| `source_rule`, 14 questions, three runs each | 42 of 42 |
| `compare`, 20 questions, three runs each | 54 of 60 by the flags; the 6 flagged runs are X11 and X20, read by hand and right (two rows) |
| Changed-data proof (`grounding.json`) | 4 of 4 |

After this run, All-Star and exhibition games were taken out of the per-game tables and the kind-of-game check was rewritten. Twelve questions on the postseason, the All-Star game and months were then run (`game_kinds_and_months.json`): all right, including Pedro Martinez and Steve Carlton's career strikeouts with the postseason (−970) in three runs. The check was then extended to mixes such as "regular season + All-Star game"; five such questions (Pujols 703 in three runs, Musial 481 and 482, Williams 525, Musial's 6 All-Star home runs) were all right. The full set was not rerun; the 194 correct English SQL queries from earlier runs pass the new check unchanged.

Median answer time 22 s, 90% within 43 s, slowest 69 s. The changed-data proof first gave 3 of 4: the changed copy altered Judge's 2022 home runs only in Statcast, while the model correctly read `batter_games`, which uses Retrosheet for 2022. The copy now changes both sources the same way.

The app was improved using failures on these questions, so the figures overstate accuracy on new kinds of question.

### Limits

- The app asks for a choice only when players share a name. Other unclear wording, such as a missing minimum, is settled by the model; its reading is in the evidence.
- In `retro_plays`, `regular` leaves out tiebreaker games, which officially count as regular season. The per-game tables include them (Randy Johnson: 4,875 career strikeouts, the official figure), but a question that needs play details, such as strikeouts against left-handed batters, can be slightly low.
- Hitting streaks are counted as consecutive games with a hit. The official rule, under which a game with only walks or sacrifices does not end a streak, is not modeled.
- The kind-of-game check knows phrases such as postseason, playoffs, World Series, including and All-Star. Other wording falls back to the regular season.
- The checks confirm that an answer matches the query result. They cannot confirm that the query matches the question, so read the interpretation and SQL for anything important.
- In 43 relocated games, Statcast and Retrosheet label the home team differently. Each view keeps its own source's label.
- Retrosheet seasons 1897–2025 are its August 2026 release; 2026 and the game and player tables are its December 2026 release. One 1934 exhibition batter has a different ID in the two releases, so his 6 plays have no name.

## Layout

| Path | Contents |
|---|---|
| `src/baseball_query/data.py` | Views, SQL check, query execution |
| `src/baseball_query/llm.py` | Calls to the local Ollama server |
| `src/baseball_query/answer.py` | Question to SQL to answer, and the checks |
| `src/baseball_query/ui/index.html` | The window's page, with the charts and downloads |
| `scripts/` | `run_app.pyw`, `evaluate.py`, `verify_grounding.py` |
| `knowledge/` | Notes given to the model |
| `data/reference/exam_questions.json` | Questions, answer SQL, and expected rows |
| `docs/user_instruction.md` | How to use the app |
| `outputs/reports/` | Evaluation and grounding records (on this PC only, not in Git) |
| `archive/bilingual_version/` | The Korean and English version before Korean was removed (on this PC only, not in Git) |
| `tests/` | `pytest` checks |
| `LICENSE` | MIT License for the code |

## Data notice

The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at 20 Sunset Rd., Newark, DE 19711.

## License

The code is released under the [MIT License](LICENSE). It does not cover the Statcast or Retrosheet data, which are not included and keep their own terms.
