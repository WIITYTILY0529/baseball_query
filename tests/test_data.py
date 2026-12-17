import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baseball_query.data import DATASETS, GAME_VIEWS, RUNNER_NAMES, SWING_COLUMNS, Database, QueryError  # noqa: E402


@pytest.fixture(scope='module')
def db():
    return Database()


def test_reads_parquet_after_lock(db):
    assert db.run("SELECT count(*) FROM retro_plays WHERE date LIKE '1920%'")['rows'] == [(100514,)]


@pytest.mark.parametrize('sql', [
    f"COPY (SELECT 1) TO '{(DATASETS / 'should_not_exist.csv').as_posix()}'",
    'DROP VIEW statcast',
    'CREATE TABLE t AS SELECT 1',
    'SELECT 1; SELECT 2',
    'SET memory_limit = \'8GB\'',
    "SELECT * FROM read_csv('C:/Windows/win.ini')",
    "SELECT * FROM read_text('C:/Windows/win.ini')",
    'SELEC 1',
    "SELECT 'Tom Zachary' AS pitcher",
])
def test_refuses_everything_else(db, sql):
    with pytest.raises(QueryError):
        db.run(sql)
    assert not (DATASETS / 'should_not_exist.csv').exists()


def test_sources_names_used_views_only(db):
    sources = db.sources('SELECT count(*) FROM retro_players')
    assert [s['view'] for s in sources] == ['retro_players']
    assert sources[0]['files'] == 1


@pytest.mark.parametrize('view', ['statcast', 'retro_plays'])
def test_name_columns_keep_every_row_and_column(db, view):
    raw = [row[0] for row in db.con.execute(f'DESCRIBE {view}_raw').fetchall()]
    assert [row[0] for row in db.con.execute(f'DESCRIBE {view}').fetchall()] == [
        'batter_name', 'pitcher_name', *(RUNNER_NAMES if view == 'retro_plays' else []),
        'batter_home_away', 'pitcher_home_away', *([*SWING_COLUMNS, 'is_at_bat'] if view == 'statcast' else ['play_date']), *raw]
    assert {'batter', 'pitcher'} <= set(raw)
    # count(batter_name) forces the joins to run; a duplicated ID would add rows
    joined = db.con.execute(f'SELECT count(*), count(batter_name), count(pitcher_name) FROM {view}').fetchone()
    assert joined[0] == db.con.execute(f'SELECT count(*) FROM {view}_raw').fetchone()[0]


def test_names_match_ids(db):
    assert db.run("SELECT DISTINCT batter_name FROM retro_plays WHERE batter = 'ruthb101'")['rows'] == [('Babe Ruth',)]
    assert db.run('SELECT DISTINCT batter_name FROM statcast WHERE batter = 660271')['rows'] == [('Shohei Ohtani',)]
    assert db.run('SELECT DISTINCT pitcher_name FROM statcast WHERE pitcher = 434442')['rows'] == [('J.P. Howell',)]
    assert db.run("SELECT count(DISTINCT pitcher) FROM retro_plays WHERE pitcher_name = 'J.P. Howell'")['rows'] == [(1,)]


def test_regular_season_names_are_complete(db):
    assert db.run("SELECT count(*) FROM statcast WHERE game_type = 'R' AND (batter_name IS NULL OR pitcher_name IS NULL)"
                  )['rows'] == [(0,)]
    # One 1934 exhibition batter is 'oceaf101' in the August 2026 plays but 'oceaf801' in the December 2026 player table.
    assert db.run("SELECT count(*) FROM retro_plays WHERE (batter_name IS NULL OR pitcher_name IS NULL) "
                  "AND gametype <> 'exhibition'")['rows'] == [(0,)]


def test_runner_names_match_runner_ids(db):
    for name, player_id in RUNNER_NAMES.items():
        assert db.run(f"SELECT count(*) FROM retro_plays WHERE ({name} IS NULL) <> (nullif({player_id}, '') IS NULL)")['rows'] == [(0,)]
    assert db.run("SELECT DISTINCT runner_on_2b_name FROM retro_plays WHERE br2_pre = 'gwynt001'")['rows'] == [('Tony Gwynn (1982-2001)',)]


def test_unknown_names_suggests_the_real_spelling(db):
    assert 'Tony Gwynn' in db.unknown_names("SELECT 1 FROM retro_plays WHERE batter_name = 'Tonny Gwynn'")['Tonny Gwynn']
    assert db.unknown_names("SELECT 1 FROM retro_plays WHERE batter_name = 'Tony Gwynn' AND gametype = 'regular'") == {}


@pytest.mark.parametrize('view, season', [('statcast', 'game_year = 2024'), ('retro_plays', "date LIKE '2024%'")])
def test_home_away_is_opposite_for_batter_and_pitcher(db, view, season):
    pairs = db.run(f'SELECT DISTINCT batter_home_away, pitcher_home_away FROM {view} WHERE {season}')['rows']
    assert sorted(pairs) == [('away', 'home'), ('home', 'away')]


def test_home_away_matches_the_teams(db):
    """Retrosheet names the batting team, so compare it with the home team of the game table."""
    wrong = "(batter_home_away = 'home') <> (r.batteam = g.hometeam)"
    assert db.run(f"SELECT count(*) FROM retro_plays r JOIN retro_games g USING (gid) WHERE {wrong}")['rows'] == [(0,)]


def test_swing_columns_match_pitch_descriptions(db):
    rows = db.run("SELECT description, min(is_swing), max(is_swing), min(is_whiff), max(is_whiff) FROM statcast "
                  "WHERE game_year = 2025 AND game_type = 'R' GROUP BY 1")['rows']
    codes = {row[0]: row[1:] for row in rows}
    assert codes['swinging_strike'] == codes['swinging_strike_blocked'] == (1, 1, 1, 1)
    assert codes['foul_tip'] == codes['foul'] == codes['hit_into_play'] == (1, 1, 0, 0)
    assert all(value == (0, 0, 0, 0) for name, value in codes.items()
               if name not in ('swinging_strike', 'swinging_strike_blocked', 'foul_tip', 'foul', 'hit_into_play'))


def test_at_bats_agree_with_retrosheet(db):
    statcast = db.run("SELECT game_year::INT, sum(is_at_bat) FROM statcast WHERE game_type = 'R' AND game_year <= 2025 GROUP BY 1")['rows']
    retro = dict(db.run("SELECT left(date, 4)::INT, sum(ab::INT) FROM retro_plays WHERE gametype IN ('regular', 'playoff') "
                        "AND date >= '2008' GROUP BY 1")['rows'])  # 'playoff' is a tiebreaker game
    assert len(statcast) == 18 and all(abs(n - retro[year]) <= 3 for year, n in statcast)


def test_career_questions_before_statcast_are_reported(db):
    from baseball_query.answer import career_before_statcast
    sql = 'SELECT * FROM statcast'
    players = ['Justin Verlander', 'Clayton Kershaw']
    assert career_before_statcast(db, "his 10th pitch of his carrer?", players, sql) == [
        'Justin Verlander debuted in 2005, but statcast starts in 2008']
    assert career_before_statcast(db, 'in 2019?', players, sql) == []
    assert career_before_statcast(db, 'career record?', players, 'SELECT * FROM retro_plays') == []


def test_a_shared_name_never_covers_two_players(db):
    for view, season in (('statcast', "game_type = 'R'"), ('retro_plays', "gametype = 'regular'")):
        for role in ('batter', 'pitcher'):
            assert db.run(f'SELECT {role}_name FROM {view} WHERE {season} GROUP BY 1 HAVING count(DISTINCT {role}) > 1')['rows'] == []
    both = ("SELECT DISTINCT batter_name FROM retro_plays WHERE batter = 'grifk002' UNION "
            'SELECT DISTINCT batter_name FROM statcast WHERE batter = 115135')
    assert db.run(both)['rows'] == [('Ken Griffey (1989-2010)',)]


def test_shared_names_are_settled_or_asked(db):
    from baseball_query.answer import choose_players, unclear_name

    def label(question, name='Ken Griffey', column='batter_name', chosen=None):
        sql, used, unclear = choose_players(db, question, f"SELECT count(*) FROM retro_plays WHERE {column} = '{name}' AND hr <> ''", chosen or {})
        assert unclear or f"{column} = '{used[0]}' AND hr <> ''" in sql
        return 'ask' if unclear else used[0]

    junior, senior = 'Ken Griffey (1989-2010)', 'Ken Griffey (1973-1991)'
    assert label("Ken Griffey's career home runs?") == label('1990 home runs of Ken Griffey?') == 'ask'
    assert label("Ken Griffey Jr.'s career home runs?") == label('Ken Griffey in 1997?') == junior
    assert label('Ken Griffey Sr. home runs?') == label('Ken Griffey home runs in 1975?') == senior
    assert label("Ken Griffey's career home runs?", chosen={'Ken Griffey': senior}) == senior
    assert label('Ken Griffey Sr. and Ken Griffey Jr.?', 'Ken Griffey Sr.') == senior
    assert label('Career home runs?', junior) == 'ask'  # a label copied by the model does not decide
    assert label('Career strikeouts of Cliff Lee?', 'Cliff Lee', 'pitcher_name') == 'Cliff Lee (2002-2014)'
    assert choose_players(db, '?', "SELECT 1 FROM statcast WHERE batter_name = 'Aaron Judge'", {}) == (
        "SELECT 1 FROM statcast WHERE batter_name = 'Aaron Judge'", [], None)
    assert unclear_name(db, 'How many career hits did Tony Gwynn have?', {})['name'] == 'Tony Gwynn'
    assert unclear_name(db, 'Hits of Tony Gwynn in 1995?', {}) is None
    assert unclear_name(db, 'Home runs of Ken Griffey Sr. and Ken Griffey Jr.?', {}) is None
    assert unclear_name(db, 'Career strikeouts of Randy Johnson?', {}) is None  # the SQL will show that a pitcher is meant


def test_play_date_matches_the_text_date(db):
    rows = db.run("SELECT count(*), count(*) FILTER (play_date IS NULL OR strftime(play_date, '%Y%m%d') <> date) FROM retro_plays")['rows']
    assert rows[0][0] > 0 and rows[0][1] == 0


def test_game_tables_have_one_numbered_row_per_game(db):
    """Each game is one row, and the numbers have no gaps."""
    for view, role in GAME_VIEWS.items():
        seasons = 'WHERE season IN (1941, 2008, 2025, 2026)'
        assert db.run(f'SELECT count(*) FROM (SELECT count(*) AS n, max(game_number) AS last FROM {view} {seasons} '
                      f'GROUP BY {role}_name, season, game_type) WHERE n <> last')['rows'] == [(0,)]
        assert db.run(f'SELECT count(*) FROM {view} {seasons} AND ({role}_name IS NULL OR home_away IS NULL)')['rows'] == [(0,)]


def test_game_tables_match_official_records(db):
    def total(column, name, view='batter_games', role='batter'):
        return db.run(f"SELECT sum({column})::INT FROM {view} WHERE game_type = 'regular' AND {role}_name = '{name}'")['rows'][0][0]
    assert total('home_runs', 'Barry Bonds') == 762 and total('home_runs', 'Albert Pujols') == 703
    assert total('hits', 'Pete Rose (1963-1986)') == 4256 and total('walks', 'Barry Bonds') == 2558
    # includes the 1995 tiebreaker game, which Retrosheet lists apart from the regular season
    assert total('strikeouts', 'Randy Johnson (1988-2009)', 'pitcher_games', 'pitcher') == 4875


def test_game_tables_count_2026_once(db):
    """Retrosheet and Statcast both hold 2026; the per-game tables must equal each of them, not their sum."""
    games = db.run("SELECT sum(home_runs), sum(hits), sum(strikeouts) FROM batter_games "
                   "WHERE season = 2026 AND game_type = 'regular'")['rows'][0]
    statcast = db.run("SELECT count(*) FILTER (events = 'home_run'), "
                      "count(*) FILTER (events IN ('single', 'double', 'triple', 'home_run')), "
                      "count(*) FILTER (events LIKE 'strikeout%') FROM statcast WHERE game_year = 2026 AND game_type = 'R'")['rows'][0]
    assert games == statcast and games[0] > 5000


def test_game_tables_hold_only_regular_season_and_postseason(db):
    for view in ('batter_games', 'pitcher_games'):
        assert {row[0] for row in db.run(f'SELECT DISTINCT game_type FROM {view}')['rows']} == {'regular', 'postseason'}
    # career strikeouts including the postseason, with no game type: no All-Star strikeouts are added
    totals = dict(db.run("SELECT pitcher_name, sum(strikeouts)::INT FROM pitcher_games "
                         "WHERE pitcher_name IN ('Pedro Martinez (1992-2009)', 'Steve Carlton') GROUP BY 1")['rows'])
    assert totals == {'Pedro Martinez (1992-2009)': 3154 + 96, 'Steve Carlton': 4136 + 84}


def test_game_tables_agree_with_statcast(db):
    """The same season counted from the other source. Statcast misses a few plays, so small differences are allowed."""
    ours, theirs = (db.run(f"SELECT sum(x)::INT FROM (SELECT {column} AS x FROM {view} WHERE {where})")['rows'][0][0] for column, view, where in (
        ('home_runs', 'batter_games', "season = 2024 AND game_type = 'regular'"),
        ("(events = 'home_run')::INT", 'statcast', "game_year = 2024 AND game_type = 'R'")))
    assert ours == pytest.approx(theirs, rel=0.002)


def test_a_pitcher_looked_up_as_a_batter_is_pointed_to_pitcher_games(db):
    sql = "SELECT sum(strikeouts) FROM batter_games WHERE season = 2026 AND batter_name = 'Tyron Guerrero'"
    assert db.other_role(sql) == {'Tyron Guerrero': 'pitcher_games'}
    assert db.other_role(sql.replace('Tyron Guerrero', 'Aaron Judge')) == {}
    assert db.other_role("SELECT sum(strikeouts) FROM pitcher_games WHERE pitcher_name = 'Tyron Guerrero'") == {}


def test_game_table_sources_are_the_raw_files(db):
    assert [s['view'] for s in db.sources('SELECT count(*) FROM batter_games')] == ['retro_plays']


def test_a_player_without_a_debut_year_is_skipped(db):
    """The ID table leaves the year blank for some players, and a blank is not a number."""
    blank = db.run("SELECT n.name FROM mlbam_names n JOIN player_ids i ON i.key_mlbam = n.id WHERE i.mlb_played_first = '' "
                   "AND n.name NOT IN (SELECT m.name FROM mlbam_names m JOIN player_ids j ON j.key_mlbam = m.id "
                   "WHERE j.mlb_played_first <> '') ORDER BY 1 LIMIT 1")['rows'][0][0]
    assert db.debut_years([blank, 'Paul Skenes']) == {'Paul Skenes': 2024}
