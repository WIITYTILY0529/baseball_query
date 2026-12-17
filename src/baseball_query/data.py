"""Read-only SQL access to the shared Statcast and Retrosheet Parquet files."""
import re
import threading
import time
from pathlib import Path

import duckdb

DATASETS = Path(__file__).resolve().parents[4] / '07_Datasets'

# view name -> Parquet files (relative to the datasets folder)
VIEWS = {
    'statcast': '01_Statcast/raw/pitch_by_pitch/*/*/*.parquet',
    'retro_plays': '03_Retrosheet/raw/plays/*/*.parquet',
    'retro_games': '03_Retrosheet/raw/reference/gameinfo.parquet',
    'retro_players': '03_Retrosheet/raw/reference/allplayers.parquet',
    'player_ids': '04_Crosswalk/processed/player_ids.parquet',
    'game_ids': '04_Crosswalk/processed/game_ids.parquet',
}
# One 'First Last' name per player ID, without accents and with initials as 'J.P.' (player_ids has 'J. P.').
# Retrosheet spellings vary by season, so the latest is used.
NAME_TABLES = {
    'mlbam_names': "SELECT key_mlbam AS id, strip_accents(name_first || ' ' || name_last) AS name FROM player_ids",
    'retro_names': "SELECT id, arg_max(strip_accents(first || ' ' || last), season) AS name FROM retro_players GROUP BY id",
}
# Pitch and play views get the two name columns next to every original column. Minor leaguers in spring training are
# missing from player_ids, so a pitcher's name then comes from Statcast's own 'Last, First'; a batter's stays NULL.
NAMED_VIEWS = {
    'statcast': ('mlbam_names', "coalesce(p.name, strip_accents(regexp_replace(r.player_name, '^(.*), (.*)$', '\\2 \\1')))"),
    'retro_plays': ('retro_names', 'p.name'),
}
# Retrosheet runners before the play: new name column -> ID column
RUNNER_NAMES = {'runner_on_1b_name': 'br1_pre', 'runner_on_2b_name': 'br2_pre', 'runner_on_3b_name': 'br3_pre'}
# Condition that is true when the batter is on the home team. Retrosheet's vis_home is used because the home team
# batted first in some games (1897-1901 and relocated games); Statcast's home team always bats in the bottom half.
HOME_BATTING = {'statcast': "r.inning_topbot = 'Bot'", 'retro_plays': "r.vis_home = '1'"}
# Whiff rate = sum(is_whiff) / sum(is_swing). A foul tip is a swing but not a whiff; bunts are neither.
SWING_COLUMNS = {
    'is_swing': "('swinging_strike', 'swinging_strike_blocked', 'foul_tip', 'foul', 'hit_into_play')",
    'is_whiff': "('swinging_strike', 'swinging_strike_blocked')",
}
# Plate appearances that are not at-bats. Retrosheet has its own at-bat flag, ab; the season totals agree within 3.
NOT_AT_BAT = ('walk', 'intent_walk', 'hit_by_pitch', 'sac_fly', 'sac_bunt', 'sac_fly_double_play', 'sac_bunt_double_play',
              'catcher_interf', 'truncated_pa', 'game_advisory', 'ejection')
# One row per (name, player) for names that belong to several players. Both name tables then use the label, such as
# 'Tony Gwynn (1982-2001)', so the same person has the same name in both sources and two people never share one.
SAME_NAME_TABLE = """CREATE TABLE same_name AS
WITH seasons AS (SELECT id, min(season) AS first, max(season) AS last FROM retro_players GROUP BY id),
people AS (
    SELECT coalesce(i.key_mlbam::VARCHAR, s.id) AS person, i.key_mlbam, coalesce(i.key_retro, s.id) AS key_retro,
           coalesce(nullif(i.mlb_played_first, ''), s.first)::INT AS first, coalesce(nullif(i.mlb_played_last, ''), s.last)::INT AS last
    FROM (SELECT * FROM player_ids WHERE mlb_played_first <> '') i FULL JOIN seasons s ON s.id = i.key_retro),
named AS (SELECT p.*, m.name AS mlbam_name, r.name AS retro_name FROM people p
          LEFT JOIN mlbam_names m ON m.id = p.key_mlbam LEFT JOIN retro_names r ON r.id = p.key_retro),
pairs AS (SELECT DISTINCT person, unnest([mlbam_name, retro_name]) AS name FROM named),
shared AS (SELECT name FROM pairs WHERE name IS NOT NULL GROUP BY name HAVING count(*) > 1),
batting AS (SELECT batter AS id, count(*) AS n FROM retro_plays_raw WHERE gametype = 'regular' GROUP BY 1),
pitching AS (SELECT pitcher AS id, count(*) AS n FROM retro_plays_raw WHERE gametype = 'regular' GROUP BY 1),
counted AS (SELECT n.*, (SELECT coalesce(sum(b.n), 0) FROM batting b WHERE b.id IN (n.key_retro, n.key_mlbam::VARCHAR)) AS batted,
                   (SELECT coalesce(sum(b.n), 0) FROM pitching b WHERE b.id IN (n.key_retro, n.key_mlbam::VARCHAR)) AS pitched
            FROM named n WHERE person IN (SELECT person FROM pairs JOIN shared USING (name))),
years AS (SELECT *, coalesce(mlbam_name, retro_name) || ' (' || first || if(last = first, '', '-' || last) AS start,
                 if(batted >= pitched, 'batter', 'pitcher') AS role FROM counted),
labeled AS (SELECT *, start || CASE WHEN count(*) OVER (PARTITION BY start) = 1 THEN ')'
                                    WHEN count(*) OVER (PARTITION BY start, role) = 1 THEN ', ' || role || ')'
                                    ELSE ', ' || coalesce(key_retro, person) || ')' END AS label FROM years)
SELECT p.name, l.label, l.first, l.last, l.role, l.batted, l.pitched, l.key_mlbam, l.key_retro
FROM pairs p JOIN shared USING (name) JOIN labeled l USING (person)"""
# Per-game tables: one row per player and game, counted from the Retrosheet plays (every season, 1897 on) only when a
# query reads them. Statcast is not used, so no game is counted twice.
GAME_VIEWS = {'batter_games': 'batter', 'pitcher_games': 'pitcher'}
# column -> condition in retro_plays. Retrosheet's walk includes intentional walks.
GAME_COUNTS = {
    'plate_appearances': "r.pa = '1'",
    'at_bats': "r.ab = '1'",
    'hits': "r.single = '1' OR r.double = '1' OR r.triple = '1' OR r.hr = '1'",
    'singles': "r.single = '1'",
    'doubles': "r.double = '1'",
    'triples': "r.triple = '1'",
    'home_runs': "r.hr = '1'",
    'walks': "r.walk = '1'",
    'intentional_walks': "r.iw = '1'",
    'hit_by_pitch': "r.hbp = '1'",
    'sacrifice_flies': "r.sf = '1'",
    'strikeouts': "r.k = '1'",
}
PITCHER_COUNTS = {'plate_appearances': 'batters_faced', 'hits': 'hits_allowed', 'home_runs': 'home_runs_allowed'}  # other names


def game_view_sql(view, role):
    """SQL of one per-game table: regular season and postseason only, as official career totals count them.

    All-Star and exhibition games are left out, so a query without a game type cannot add them to a total.
    'playoff' is a tiebreaker, which counts as regular season, except one 1936 series game.
    """
    skipped = () if role == 'batter' else ('singles', 'doubles', 'triples')
    counts = {name: condition for name, condition in GAME_COUNTS.items() if name not in skipped}
    names = [PITCHER_COUNTS.get(name, name) if role == 'pitcher' else name for name in counts]
    sums = ', '.join(f'(count(*) FILTER ({condition}))::INT AS {name}' for name, condition in zip(names, counts.values()))
    kind = ("CASE WHEN r.gametype = 'regular' OR (r.gametype = 'playoff' AND r.date > '1940') THEN 'regular' "
            "ELSE 'postseason' END")
    games = (f"SELECT r.{role}_name, left(r.date, 4)::INT AS season, {kind} AS game_type, r.play_date AS game_date, "
             f"right(r.gid, 1) AS game_order, r.gid AS game, any_value(r.{role}_home_away) AS home_away, {sums} "
             f"FROM retro_plays r WHERE r.gametype NOT IN ('allstar', 'exhibition') GROUP BY ALL")
    number = f'row_number() OVER (PARTITION BY {role}_name, season, game_type ORDER BY game_date, game_order, game)::INT'
    return (f'CREATE VIEW {view} AS SELECT {role}_name, season, game_type, {number} AS game_number, game_date, home_away, '
            f'{", ".join(names)} FROM ({games}) WHERE {names[0]} > 0')


MAX_ROWS = 200
TIMEOUT_SECONDS = 60


class QueryError(Exception):
    """The SQL was refused or failed; the message can be shown to the model."""


class Database:
    def __init__(self, datasets=DATASETS):
        self.datasets = Path(datasets).resolve()
        self.con = duckdb.connect()
        self.con.execute("SET memory_limit = '4GB'")
        for name, pattern in VIEWS.items():
            files = self.files(name)
            if not files:
                raise FileNotFoundError(f'{name}: no files match {self.datasets / pattern}')
            view = f'{name}_raw' if name in NAMED_VIEWS else name
            self.con.execute(f"CREATE VIEW {view} AS SELECT * FROM "
                             f"read_parquet({[f.as_posix() for f in files]}, union_by_name = true)")
        for name, sql in NAME_TABLES.items():
            self.con.execute(f"CREATE TABLE {name} AS SELECT id, regexp_replace(name, '^([A-Z]\\.) ([A-Z]\\.)', '\\1\\2') AS name "
                             f'FROM ({sql})')
        self.con.execute(SAME_NAME_TABLE)
        for names, key in (('mlbam_names', 'key_mlbam'), ('retro_names', 'key_retro')):
            self.con.execute(f'UPDATE {names} SET name = s.label FROM (SELECT DISTINCT {key}, label FROM same_name) s WHERE id = s.{key}')
        self.same_names = {}  # name -> the players who share it, most playing time first
        for name, *player in self.con.execute('SELECT name, label, first, last, role, batted, pitched FROM same_name '
                                              'ORDER BY name, batted + pitched DESC, label').fetchall():
            self.same_names.setdefault(name, []).append(dict(zip(('label', 'first', 'last', 'role', 'batted', 'pitched'), player)))
        for name, (names, pitcher_name) in NAMED_VIEWS.items():
            runners = RUNNER_NAMES if name == 'retro_plays' else {}
            columns = ''.join(f'{id_column}_n.name AS {column}, ' for column, id_column in runners.items())
            joins = ''.join(f' LEFT JOIN {names} {i}_n ON {i}_n.id = r.{i}' for i in runners.values())
            home = HOME_BATTING[name]
            columns += (f"if({home}, 'home', 'away') AS batter_home_away, if({home}, 'away', 'home') AS pitcher_home_away, ")
            if name == 'retro_plays':
                columns += "try_strptime(r.date, '%Y%m%d')::DATE AS play_date, "  # the original date is text
            if name == 'statcast':
                columns += ''.join(f'(r.description IN {codes})::INT AS {column}, ' for column, codes in SWING_COLUMNS.items())
                columns += f'(r.events IS NOT NULL AND r.events NOT IN {NOT_AT_BAT})::INT AS is_at_bat, '
            self.con.execute(f'CREATE VIEW {name} AS SELECT b.name AS batter_name, {pitcher_name} AS pitcher_name, {columns}r.* '
                             f'FROM {name}_raw r LEFT JOIN {names} b ON b.id = r.batter LEFT JOIN {names} p ON p.id = r.pitcher'
                             + joins)
        for view, role in GAME_VIEWS.items():
            self.con.execute(game_view_sql(view, role))
        # Order matters: the allow list cannot change after external access is off.
        self.con.execute(f"SET allowed_directories = ['{self.datasets.as_posix()}']")
        self.con.execute('SET enable_external_access = false')
        self.con.execute('SET lock_configuration = true')

    def files(self, view):
        return sorted(self.datasets.glob(VIEWS[view]))

    def schema(self):
        """Return {view: [(column, type), ...]}."""
        return {name: [(row[0], row[1]) for row in self.con.execute(f'DESCRIBE {name}').fetchall()] for name in (*GAME_VIEWS, *VIEWS)}

    def check(self, sql):
        """Allow exactly one SELECT. allowed_directories also permits writes, so this check protects the raw files."""
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as error:
            raise QueryError(str(error)) from error
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise QueryError('Only a single SELECT statement is allowed.')
        if not self.used_views(sql):
            raise QueryError('The query must read at least one of the tables; typed-in answers are not allowed.')

    def used_views(self, sql):
        words = set(re.findall(r'\w+', sql.lower()))
        return [name for name in (*GAME_VIEWS, *VIEWS) if name in words]

    def run(self, sql):
        """Run one SELECT and return columns, rows (at most MAX_ROWS), truncated, seconds."""
        self.check(sql)
        timer = threading.Timer(TIMEOUT_SECONDS, self.con.interrupt)
        started = time.perf_counter()
        timer.start()
        try:
            cursor = self.con.execute(sql)
            columns = [column[0] for column in cursor.description]
            rows = cursor.fetchmany(MAX_ROWS + 1)
        except duckdb.InterruptException as error:
            raise QueryError(f'The query took longer than {TIMEOUT_SECONDS} seconds.') from error
        except duckdb.Error as error:
            raise QueryError(str(error)) from error
        finally:
            timer.cancel()
        return {'columns': columns, 'rows': rows[:MAX_ROWS], 'truncated': len(rows) > MAX_ROWS,
                'seconds': round(time.perf_counter() - started, 2)}

    def debut_years(self, names):
        """Return {name: first MLB season}. When players share a name, the latest debut is used."""
        return dict(self.con.execute(
            "SELECT n.name, max(nullif(i.mlb_played_first, '')::INT) FROM mlbam_names n JOIN player_ids i ON i.key_mlbam = n.id "
            "WHERE n.name IN (SELECT unnest($1::VARCHAR[])) AND i.mlb_played_first <> '' GROUP BY 1", [names]).fetchall())

    def unknown_names(self, sql):
        """Return {name typed in the SQL: closest real names} for full names that no player has."""
        found = {}
        for text in set(re.findall(r"'\s*([A-Z][\w.'-]*(?: [A-Z][\w.'-]*)+)\s*'", sql)):
            rows = self.con.execute(
                r"SELECT name FROM (SELECT regexp_replace(name, ' \(\d{4}.*\)$', '') AS name FROM mlbam_names "
                r"UNION SELECT regexp_replace(name, ' \(\d{4}.*\)$', '') FROM retro_names) "
                'ORDER BY jaro_winkler_similarity(name, $1) DESC, name LIMIT 3', [text]).fetchall()
            if text not in [row[0] for row in rows]:
                found[text] = [row[0] for row in rows]
        return found

    def other_role(self, sql):
        """Return {name: table} for names looked up in one per-game table that appear only in the other one."""
        found = {}
        for view, role, other, other_role in (('batter_games', 'batter', 'pitcher_games', 'pitcher'),
                                              ('pitcher_games', 'pitcher', 'batter_games', 'batter')):
            if not re.search(rf'\b{view}\b', sql, re.I):
                continue
            for name in set(re.findall(rf"\b{role}_name\s*(?:=|LIKE|ILIKE)\s*'([^'%]+)'", sql, re.I)):
                here = self.con.execute(f'SELECT count(*) FROM {view} WHERE {role}_name = $1', [name]).fetchone()[0]
                there = self.con.execute(f'SELECT count(*) FROM {other} WHERE {other_role}_name = $1', [name]).fetchone()[0]
                if not here and there:
                    found[name] = other
        return found

    def sources(self, sql):
        """Describe the raw files behind each view the SQL names."""
        used = set(self.used_views(sql))
        return [{'view': name, 'path': f'07_Datasets/{VIEWS[name]}', 'files': len(self.files(name)),
                 'rows': self.con.execute(f'SELECT count(*) FROM {name}').fetchone()[0]}
                for name in VIEWS if name in used or (name == 'retro_plays' and used & GAME_VIEWS.keys())]
