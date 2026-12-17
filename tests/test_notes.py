"""The notes for the model and the checks in the code must agree: an example the notes teach may not be rejected."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baseball_query import answer  # noqa: E402
from baseball_query.data import Database  # noqa: E402

NOTES = answer.knowledge_text()
EXAMPLES = re.findall(r'```sql\n(.*?)```', NOTES, re.S)
PLAYER = 'Freddie Freeman'
# A question that each kind of example answers, found by a word in the SQL
QUESTIONS = {'AS grp': f"{PLAYER}'s longest career hitting streak?", 'AS gap': f'How many times did {PLAYER} homer in back-to-back games?',
             'pairs_of_days': f'How many times did {PLAYER} homer on back-to-back days?', 'stolen_bases': f'How many stolen bases did {PLAYER} have in 2021?'}


@pytest.fixture(scope='module')
def db():
    return Database()


def found(db, question, players, sql):
    return (answer.missing_conditions(question, players, sql) + answer.career_before_statcast(db, question, players, sql)
            + answer.counted_twice(sql) + answer.teammates_steals(sql) + answer.streak_across_seasons(question, sql)
            + answer.years_from_memory(question, sql) + answer.game_type_unset(question, sql))


def test_every_example_runs_and_passes_every_check(db):
    assert len(EXAMPLES) >= 6
    used = set()
    for sql in EXAMPLES:
        word = next((word for word in QUESTIONS if word in sql), None)
        used.add(word)
        year = re.search(r'(?:season|game_year) = (\d{4})', sql)
        question = QUESTIONS[word] if word else f'How many in {year[1]}?'
        sql = answer.choose_players(db, question, sql, {})[0]  # adds the years to a shared name, as in the app
        assert not answer.is_blank(db.run(sql)), sql
        assert found(db, question, [PLAYER] if word else [], sql) == [], sql
    assert set(QUESTIONS) <= used


def test_every_column_in_the_notes_exists(db):
    columns = {name for view in db.schema().values() for name, _ in view} | set(db.schema())
    made_up = {'day', 'days', 'grp', 'gap'}  # names inside the examples
    words = {word for code in re.findall(r'`([a-z][a-z0-9_]+)`', NOTES) for word in [code]}
    assert words - columns - made_up == set()


def test_inning_and_two_events_are_not_taken_for_one_nth_event():
    plays = "SELECT count(*) FROM retro_plays WHERE gametype = 'regular' AND hr = '1' AND inning = '9' AND batter_name = 'A B'"
    assert answer.missing_conditions('How many home runs did A B hit in the 9th inning?', ['A B'], plays) == []
    both = 'SELECT n FROM (SELECT row_number() OVER (ORDER BY date, right(gid, 1), pn::INT) AS n FROM retro_plays) WHERE n IN (714, 715)'
    assert answer.missing_conditions('Days between the 714th and 715th home run?', [], both) == []
