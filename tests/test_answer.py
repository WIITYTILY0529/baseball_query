import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baseball_query import answer  # noqa: E402
from baseball_query.answer import unsupported  # noqa: E402

ROWS = [('Muñoz, Andrés', 47.234, 233)]
COLUMNS = ['player_name', 'whiff_pct', 'swings']


def test_accepts_values_from_rows():
    assert unsupported('Andrés Muñoz led with 47.2% on 233 swings.', 'Who led in 2024?', COLUMNS, ROWS) == []


def test_reports_invented_number_and_name():
    assert unsupported('The leader was Emmanuel Clase with 51.0%.', 'Who led in 2024?', COLUMNS, ROWS) == ['51.0', 'Emmanuel', 'Clase']


def test_reports_wrong_unit_and_a_left_out_name():
    rows = [('Tony Gwynn', 70.1)]
    assert unsupported('It was Tony Gwynn at 70.1 mph.', 'Who?', ['name', 'speed'], rows) == []
    assert unsupported('It was Tony Gwynn at 70.1 km/h.', 'Who?', ['name', 'speed'], rows) == ['km/h']
    assert unsupported('The speed was 70.1 mph.', 'Who?', ['name', 'speed'], rows) == ['Tony Gwynn']


def test_spin_is_not_in_miles_per_hour():
    columns, rows = ['pitcher_name', 'avg_spin_rate', 'avg_speed'], [('Mark Leiter', 675.1, 86.2)]
    assert unsupported('Mark Leiter averaged 675.1 rpm at 86.2 mph.', 'Lowest spin?', columns, rows) == []
    assert unsupported('Mark Leiter averaged 675.1 mph at 86.2 mph.', 'Lowest spin?', columns, rows) == ['675.1 rpm']
    assert unsupported('Mark Leiter averaged 675 mph.', 'Lowest spin?', columns, rows) == ['675.1 rpm']
    assert unsupported('Seth Lugo averaged 3,283.4 mph.', 'Top spin?', ['pitcher_name', 'spin'], [('Seth Lugo', 3283.4)]) == ['3283.4 rpm']


def test_accepts_written_out_date_but_not_another_day():
    rows = [('19950718', 'Tony Gwynn')]
    assert unsupported('It was Tony Gwynn on July 18, 1995.', 'When?', ['date', 'name'], rows) == []
    assert unsupported('It was Tony Gwynn on July 19, 1995.', 'When?', ['date', 'name'], rows) == ['19']


class FakeDatabase:
    """Returns the given results in order."""
    same_names = {}

    def __init__(self, *rows):
        self.rows = list(rows)

    def run(self, sql):
        return {'columns': ['n'], 'rows': self.rows.pop(0), 'truncated': False, 'seconds': 0}

    def unknown_names(self, sql):
        return {}

    def other_role(self, sql):
        return {}

    def sources(self, sql):
        return []


def ask_with_replies(monkeypatch, database, *plans, question='How many?'):
    replies = [json.dumps({'interpretation': '', 'players': [], 'answerable': bool(sql), 'sql': sql}) for sql in plans] + ['There were 34.']
    monkeypatch.setattr(answer.llm, 'chat', lambda *args, **kwargs: replies.pop(0))
    return answer.ask(database, question, '')


def test_blank_result_is_rechecked_once(monkeypatch):
    out = ask_with_replies(monkeypatch, FakeDatabase([(0,)], [(34,)]), 'first', 'second')
    assert (out['sql'], out['answer'], len(out['attempts'])) == ('second', 'There were 34.', 1)


def test_zero_is_never_stated_as_fact(monkeypatch):
    out = ask_with_replies(monkeypatch, FakeDatabase([(0,)], [(0,)]), 'first', 'first')
    assert out['answer'].startswith('No matching records') and not out['answer_from_model']


def test_refusal_is_confirmed_once(monkeypatch):
    assert ask_with_replies(monkeypatch, FakeDatabase(), '', '')['answer'] == 'This data cannot answer the question.'


def test_missing_conditions():
    check = answer.missing_conditions
    sql = "SELECT count(*) FROM retro_plays WHERE date LIKE '1995%' AND gametype = 'regular' AND batter_name = 'Tony Gwynn'"
    assert check('Tony Gwynn hits in the 1995 regular season?', ['Tony Gwynn'], sql) == []
    assert check('Tony Gwynn hits in home games of the 1995 regular season?', ['Tony Gwynn'], sql) == ['home/away']
    assert check('Tony Gwynn hits against left-handed pitchers in 1994?', ['Tony Gwynn'], sql) == ['pitcher hand', '1994']
    assert check('Wade Boggs hits?', ['Wade Boggs'], sql) == ['Wade Boggs']


def test_ordering_by_rounded_value_is_reported():
    sql = 'SELECT batter_name, round(avg(x), 1) AS avg_x FROM statcast GROUP BY 1 ORDER BY {} DESC'
    assert answer.missing_conditions('Top 5?', [], sql.format('avg_x')) == ['order by the value before rounding']
    assert answer.missing_conditions('Top 5?', [], sql.format('avg(x)')) == []
    nested = 'SELECT round(100.0 * sum(CASE WHEN (a) THEN 1 END) / count(*), 1) AS pct FROM statcast ORDER BY pct'
    assert answer.missing_conditions('Top 5?', [], nested) == ['order by the value before rounding']


def test_unresolved_condition_hides_the_sentence(monkeypatch):
    out = ask_with_replies(monkeypatch, FakeDatabase([(34,)], [(34,)]), 'first', 'first', question='Hits in home games?')
    assert out['missing'] == ['home/away'] and not out['answer_from_model'] and out['answer'] == 'Query result: n 34'


def test_players_in_the_query_may_be_named():
    sentence = 'In all, Wade Boggs had 5 hits.'
    assert unsupported(sentence, 'How many?', ['n'], [(5,)]) == ['Wade', 'Boggs']
    assert unsupported(sentence, 'How many?', ['n'], [(5,)], ['Wade Boggs']) == []


def test_wrong_pitch_code_and_batter_ranking_are_reported():
    question = 'Top 3 in changeup whiff rate against right-handed batters in 2022?'
    sql = "SELECT {} FROM statcast WHERE game_year = 2022 AND stand = 'R' AND pitch_type = '{}'"
    assert answer.missing_conditions(question, [], sql.format('pitcher_name', 'CH')) == []
    assert answer.missing_conditions(question, [], sql.format('pitcher_name', 'CU')) == ["changeup = 'CH'"]
    assert len(answer.missing_conditions(question, [], sql.format('batter_name', 'CH'))) == 1


def test_order_minimum_and_stolen_base_rules():
    check = answer.missing_conditions
    nth = "SELECT pitcher_name FROM retro_plays WHERE date LIKE '1971%' ORDER BY date, right(gid, 1){}"
    question = 'Who was the pitcher for his third home run in 1971?'
    assert check(question, [], nth.format(', pn::INT LIMIT 1 OFFSET 2')) == []
    assert len(check(question, [], nth.format(', CAST(pn AS INT) LIMIT 1 OFFSET 2'))) == 0
    assert len(check(question, [], nth.format(', pn LIMIT 1 OFFSET 2'))) == 1  # text order
    assert check(question, [], nth.format(', pn::INT LIMIT 3')) == ['select only event number 3 (LIMIT 1 OFFSET 2)']
    assert check('Who hit the 3rd most home runs in 1971?', [], "date LIKE '1971%' LIMIT 1 OFFSET 2") == []
    having = 'SELECT batter_name FROM statcast GROUP BY 1 HAVING sum(is_swing) >= {}'
    assert check('Top 3? Minimum 150 swings.', [], having.format(1500)) == ['minimum 150']
    assert check('Top 3? Minimum 150 swings.', [], having.format(150)) == []
    percent = 'SELECT 100.0 * sum(is_whiff) / sum(is_swing) FROM statcast GROUP BY pitcher_name'
    assert check('Top 3? Minimum of 100 swings.', [], percent) == ['minimum 100']
    steal = "SELECT count(*) FROM retro_plays WHERE sb3 = '1' AND {}"
    assert check('How many times did he steal third?', [], steal.format("runner_on_2b_name = 'A B'")) == []
    assert len(check('How many times did he steal third?', [], steal.format("(runner_on_1b_name = 'A B' OR runner_on_2b_name = 'A B')"))) == 1
    assert len(check('How many times did he steal third?', [], steal.format("batter_name = 'A B'"))) == 2


def test_player_from_the_question_may_be_shortened():
    columns, rows = ['pitcher_name', 'batter_name'], [('Jerry Johnson', 'Hank Aaron')]
    question = 'Who was the pitcher for the Hank Aaron homer?'
    assert unsupported('The pitcher facing Aaron was Jerry Johnson.', question, columns, rows, ['Hank Aaron']) == []
    assert unsupported('The pitcher facing Aaron was not named.', question, columns, rows, ['Hank Aaron']) == ['Jerry Johnson']


def test_capital_inside_a_name_is_one_word():
    assert unsupported('It was Andrew McCutchen.', 'Who?', ['name'], [('Andrew McCutchen',)]) == []


def test_sentences():
    columns, rows = ['pitcher_name', 'date'], [('Jerry Johnson', '19710910')]
    def check(text):
        return unsupported(text, '40th homer?', columns, rows, ['Hank Aaron'])
    assert check('The pitcher was Jerry Johnson. In that game, on September 10, 1971, Hank Aaron hit it.') == []
    assert check('The pitcher was Jerry Johnson, on August 10, 1971.') == ['August']
    assert 'Seaver' in check('The pitcher was Tom Seaver, not Jerry Johnson.')


def test_ordinals_steals_and_minimums_in_questions():
    def check(question, sql):
        return answer.missing_conditions(question, [], sql)
    assert check('Who was the pitcher for his third home run in 1971?', "date LIKE '1971%' ORDER BY date, pn::INT LIMIT 1 OFFSET 2") == []
    assert len(check('Who was the pitcher for his third home run in 1971?', "date LIKE '1971%' ORDER BY date LIMIT 3")) == 2
    assert check('How often did he steal third base in 1971?', "date LIKE '1971%' AND runner_on_2b_name = 'A B'") == []
    assert check('Top 3 in whiff rate, at least 100 swings?', 'HAVING sum(is_swing) >= 50') == ['minimum 100']


def test_cut_off_reply_is_tried_once_more(monkeypatch):
    replies = [{'done_reason': 'length'}, {'done_reason': 'stop', 'message': {'content': 'ok'}}]
    sent = []
    monkeypatch.setattr(answer.llm, '_post', lambda path, body: sent.append(dict(body['options'])) or replies.pop(0))
    assert answer.llm.chat([]) == 'ok' and [options['seed'] for options in sent] == [0, 1]


def test_order_of_pitches_needs_the_plate_appearance():
    question = "What is Clayton Kershaw's 10th pitch of his career?"
    sql = "SELECT * FROM statcast WHERE pitcher_name = 'Clayton Kershaw' ORDER BY game_date, game_pk, {}pitch_number LIMIT 1 OFFSET 9"
    assert answer.missing_conditions(question, ['Clayton Kershaw'], sql.format('at_bat_number, ')) == []
    assert len(answer.missing_conditions(question, ['Clayton Kershaw'], sql.format(''))) == 2


def test_first_last_name_in_player_name_is_reported():
    sql = "SELECT count(*) FROM statcast WHERE {}"
    assert len(answer.missing_conditions('?', [], sql.format("player_name = 'Tarik Skubal'"))) == 1
    assert answer.missing_conditions('?', [], sql.format("player_name = 'Skubal, Tarik'")) == []
    assert answer.missing_conditions('?', [], sql.format("pitcher_name = 'Tarik Skubal'")) == []


def test_homemade_date_math_is_reported():
    question = 'How many back-to-back day homerun did he hit?'
    homemade = 'SELECT CAST(substring(date, 1, 4) AS INT) * 365 + CAST(substring(date, 5, 2) AS INT) * 30 FROM retro_plays'
    assert len(answer.missing_conditions(question, [], homemade)) == 2
    assert answer.missing_conditions(question, [], 'SELECT 1 FROM d a JOIN d b ON b.play_date = a.play_date + 1') == []


def test_kind_of_game_must_be_set():
    check = answer.game_type_unset
    assert len(check('10th pitch of his career?', "SELECT * FROM statcast WHERE pitcher_name = 'A B'")) == 1
    assert check('10th pitch of his career?', "SELECT * FROM statcast WHERE game_type = 'R'") == []
    assert check('World Series home runs?', "SELECT * FROM retro_plays WHERE gametype = 'worldseries'") == []
    assert check('Who is he?', 'SELECT * FROM player_ids') == []


def test_kind_of_game_follows_the_question():
    check = answer.game_type_unset
    games = "SELECT sum(strikeouts) FROM pitcher_games WHERE pitcher_name = 'A B'"
    both = " AND game_type IN ('regular', 'postseason')"
    assert check('career strikeouts, including postseason', games) == []  # the per-game tables hold only these two
    assert check('career strikeouts, including postseason', games + both) == []
    assert 'regular season + postseason' in check('career strikeouts, including postseason', games + " AND game_type = 'regular'")[0]
    assert 'regular season only' in check('career strikeouts', games + " AND game_type = 'postseason'")[0]
    assert 'regular season only' in check('career strikeouts', games)[0]
    assert 'postseason only' in check('playoff home runs', games + " AND game_type = 'regular'")[0]
    assert check('playoff home runs', games + " AND game_type = 'postseason'") == []
    assert check('World Series strikeouts', "SELECT count(*) FROM statcast WHERE game_type IN ('W')") == []
    assert check('home runs by both players in the playoffs', games + " AND game_type = 'postseason'") == []
    assert 'All-Star' in check('All-Star game strikeouts', games)[0]
    assert check('All-Star game strikeouts', "SELECT count(*) FROM retro_plays WHERE gametype = 'allstar'") == []
    assert check('career strikeouts', games + " AND game_type <> 'postseason'") == []  # unclear, left to the model
    allstar = " + (SELECT count(*) FROM retro_plays WHERE gametype = 'allstar' AND hr = '1')"
    asked = 'home runs in regular season + all-star game?'
    assert 'regular season + All-Star games' in check(asked, games + " AND game_type = 'regular'")[0]
    assert check(asked, f"SELECT ({games} AND game_type = 'regular'){allstar}") == []
    assert check('home runs in the regular season, postseason and All-Star games', f'SELECT ({games}){allstar}') == []


def test_career_years_from_memory_are_reported():
    sql = "SELECT count(*) FROM retro_plays WHERE gametype = 'regular' AND batter_name = 'Ken Griffey (1989-2010)'{}"
    check = lambda question, extra: answer.years_from_memory(question, sql.format(extra))
    career = "Ken Griffey Jr.'s career home runs?"
    assert '1995' in check(career, " AND date >= '19950101' AND date < '20080101'")[0]
    assert '1989' in check(career, ' AND left(date, 4)::INT BETWEEN 1989 AND 2010')[0] and '2010' in check(career, ' AND game_year BETWEEN 2008 AND 2010')[0]
    assert check(career, " AND date < '2008'") == check(career, '') == check(career, ' AND game_year >= 2008') == []
    assert check('home runs in 1995?', " AND date LIKE '1995%'") == check('home runs in the 90s?', " AND date >= '1990'") == []
    assert check('rookie season home runs?', " AND date LIKE '1989%'") == []


def test_streaks_stay_within_a_season():
    question = 'how many times hank greenerg hit back-to-back game homerun?'
    sql = "SELECT lag(ok) OVER (PARTITION BY {} ORDER BY date, right(gid, 1)) FROM retro_plays WHERE gametype = 'regular'{}"
    assert len(answer.streak_across_seasons(question, sql.format('batter', ''))) == 1
    assert len(answer.streak_across_seasons('longest career hitting streak of DiMaggio?', sql.format('batter', ''))) == 1
    assert answer.streak_across_seasons(question, sql.format('batter, season', '')) == []
    assert answer.streak_across_seasons(question, sql.format('batter, left(date, 4)', '')) == []
    joined = ('WITH t AS (SELECT season, ok, row_number() OVER (PARTITION BY season ORDER BY date) AS rn FROM g) '
              'SELECT count(*) FROM t a JOIN t b ON b.rn = a.rn + 1{} WHERE a.ok = 1 AND b.ok = 1')
    assert len(answer.streak_across_seasons(question, joined.format(''))) == 1
    assert answer.streak_across_seasons(question, joined.format(' AND b.season = a.season')) == []
    assert answer.streak_across_seasons('longest hitting streak in 1941?', sql.format('batter', " AND date LIKE '1941%'")) == []
    assert answer.streak_across_seasons('longest career hitting streak across seasons?', sql.format('batter', '')) == []
    assert answer.streak_across_seasons('homers on back-to-back days?', sql.format('batter', '')) == []
    assert 'consecutive games' in answer.missing_conditions(question, [], 'SELECT play_date - 1 FROM retro_plays')[0]


def test_adding_steal_flags_counts_teammates():
    pairs = "(sb2 = '1' AND runner_on_1b_name = 'A B') OR (sb3 = '1' AND runner_on_2b_name = 'A B')"
    select = 'SELECT {} FROM retro_plays WHERE ' + pairs
    assert len(answer.teammates_steals(select.format("sum((sb2 = '1')::INT) + sum((sb3 = '1')::INT)"))) == 1
    assert len(answer.teammates_steals(select.format('sum(sb2::INT + sb3::INT)'))) == 1
    assert answer.teammates_steals(select.format('count(*)')) == []
    assert answer.teammates_steals(f'SELECT sum(({pairs})::INT) FROM retro_plays') == []
    assert answer.teammates_steals("SELECT sum(sb2::INT) FROM retro_plays WHERE runner_on_1b_name = 'A B'") == []


def test_batting_average_uses_the_at_bat_column():
    sql = "SELECT sum(hit) / {} FROM statcast WHERE batter_name = 'A B'"
    assert len(answer.missing_conditions('batting average of A B?', [], sql.format("count(*) FILTER (events <> 'walk')"))) == 1
    assert answer.missing_conditions('batting average of A B?', [], sql.format('sum(is_at_bat)')) == []
    assert answer.missing_conditions('A B batting average?', [], sql.format("count(*) FILTER (ab = '1')")) == []


def test_two_sources_must_split_the_seasons():
    retro = "SELECT (SELECT count(*) FROM retro_plays WHERE gametype = 'regular' AND hr = '1'{})"
    both = retro + " + (SELECT count(*) FROM statcast WHERE game_type = 'R' AND events = 'home_run'{})"
    assert len(answer.counted_twice(both.format('', ''))) == 1
    assert len(answer.counted_twice(both.format(" AND date >= '2001'", ' AND game_year >= 2008'))) == 1
    assert answer.counted_twice(both.format(" AND date < '2008'", '')) == []
    assert answer.counted_twice(both.format(" AND date < '20080101'", '')) == []
    assert answer.counted_twice(both.format(" AND left(date, 4)::INT BETWEEN 2005 AND 2007", '')) == []
    assert answer.counted_twice(both.format(" AND date LIKE '1927%'", ' AND game_year = 2022')) == []
    assert len(answer.counted_twice(both.format('', ' AND game_year = 2026'))) == 1  # Retrosheet also holds 2026
    assert answer.counted_twice(retro.format('')) == []


def test_consecutive_games_are_not_counted_by_dates():
    question = "How long was Joe DiMaggio's longest hitting streak in 1941?"
    by_days = "SELECT play_date - rn::INTEGER FROM retro_plays WHERE batter_name = 'Joe DiMaggio' AND gametype = 'regular' AND date LIKE '1941%' AND gid > ''"
    by_games = "SELECT gid, row_number() OVER (ORDER BY play_date, gid) FROM retro_plays WHERE batter_name = 'Joe DiMaggio' AND date LIKE '1941%'"
    assert 'consecutive games' in answer.missing_conditions(question, [], by_days)[0]
    assert 'consecutive games' in answer.missing_conditions(question, [], by_games.replace('gid', 'date'))[0]
    assert answer.missing_conditions(question, [], by_games) == []
    assert answer.missing_conditions('How many back-to-back days with a home run in 1941?', [], by_days) == []
    assert answer.missing_conditions('Most consecutive games with a home run in 1993?', [], "SELECT play_date - 1, gid, '1993'") != []


def test_strikeout_double_play_is_a_strikeout():
    assert answer.missing_conditions('Most strikeouts?', [], "SELECT count(*) FROM statcast WHERE events = 'strikeout'") != []
    assert answer.missing_conditions('Most strikeouts?', [], "SELECT count(*) FROM statcast WHERE events LIKE 'strikeout%'") == []
    assert answer.missing_conditions('Most strikeouts?', [], "SELECT 1 WHERE events IN ('strikeout', 'strikeout_double_play')") == []


def test_league_wide_streak_keeps_players_separate():
    sql = ("SELECT row_number() OVER ({}ORDER BY date, right(gid, 1)) - row_number() OVER (PARTITION BY {}ok ORDER BY date, right(gid, 1)) "
           "FROM g WHERE gametype = 'regular' AND date LIKE '2006%'")
    question = 'Which batter had the longest hitting streak of the 2006 regular season?'
    assert 'each player separately' in answer.missing_conditions(question, [], sql.format('', ''))[0]
    assert 'each player separately' in answer.missing_conditions(question, [], sql.format('', 'batter, '))[0]
    assert answer.missing_conditions(question, [], sql.format('PARTITION BY batter ', 'batter, ')) == []
    one_player = sql.format('', '') + " AND batter_name = 'Chase Utley'"
    assert answer.missing_conditions(question, ['Chase Utley'], one_player) == []


def test_checks_accept_the_per_game_tables():
    run = ("WITH s AS (SELECT batter_name, season, game_number - row_number() OVER (PARTITION BY batter_name, season ORDER BY game_number) AS grp "
           "FROM batter_games WHERE game_type = 'regular' AND hits > 0{}) SELECT batter_name, season, count(*) AS games FROM s "
           'GROUP BY batter_name, season, grp ORDER BY games DESC LIMIT 1')
    question = "Joe DiMaggio's longest career hitting streak?"
    sql = run.format(" AND batter_name = 'Joe DiMaggio'")
    for check in (answer.streak_across_seasons, answer.years_from_memory, answer.game_type_unset):
        assert check(question, sql) == []
    assert answer.missing_conditions(question, ['Joe DiMaggio'], sql) == []
    assert answer.counted_twice(sql) == []
    one_season = run.format(' AND season = 1941').replace('PARTITION BY batter_name, season', 'PARTITION BY batter_name')
    assert answer.streak_across_seasons('longest hitting streak in 1941?', one_season) == []
    league = run.format(' AND season = 1941').replace('PARTITION BY batter_name, season', 'PARTITION BY season')
    assert any('each player' in part for part in answer.missing_conditions('longest hitting streak in 1941?', [], league))
    assert answer.missing_conditions('Ted Williams batting average in 1941?', [], "SELECT sum(hits) / sum(at_bats) FROM batter_games WHERE season = 1941") == []


def test_a_copied_table_is_dropped_from_the_sentence():
    said = ('Sam Moll leads with a 51.0% whiff rate. The full list is in the table below.\n\n'
            '| Pitcher | Whiff Rate |\n| :--- | :--- |\n| Sam Moll | 51.0 |\n| Tyler Holton | 50.5 |')
    assert answer.without_table(said) == 'Sam Moll leads with a 51.0% whiff rate. The full list is in the table below.'
    assert answer.without_table('Judge hit 58 home runs.') == 'Judge hit 58 home runs.'
