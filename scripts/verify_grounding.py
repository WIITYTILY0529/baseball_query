"""Show that answers come from the data and not from the model's memory.

Famous records are changed in a small temporary copy of the data. A model that reads the data reports the changed value;
a model that answers from memory reports the historical one. The raw files are only read, and the copy is deleted.

python scripts/verify_grounding.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from baseball_query import llm  # noqa: E402
from baseball_query.answer import ask, sql_system_prompt  # noqa: E402
from baseball_query.data import DATASETS, VIEWS, Database  # noqa: E402

PLAYS = '03_Retrosheet/raw/plays'
PITCHES = '01_Statcast/raw/pitch_by_pitch'
# question, historical value, value in the changed copy
CHANGED = [
    ('Who was the pitcher when Babe Ruth hit his third home run in 1920?', 'Roy Wilkinson', 'Walter Johnson'),
    ('How many intentional walks did Barry Bonds receive in the 2004 regular season?', '120', '70'),
    ('How many home runs did Aaron Judge hit in the 2022 regular season?', '62', '41'),
]
REMOVED = 'Who was the pitcher when Babe Ruth hit his 60th home run in 1927?'  # the copy has no 1927 season


def make_copy(folder):
    """Copy four Retrosheet seasons, one Statcast season plus the lookup tables, changing one record in each season."""
    for name in ('retro_games', 'retro_players', 'player_ids', 'game_ids'):
        target = folder / VIEWS[name]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(DATASETS / VIEWS[name], target)
    con = duckdb.connect()

    def write(source, change, target):
        (folder / target).parent.mkdir(parents=True, exist_ok=True)
        con.execute(f"COPY (SELECT * REPLACE ({change}) FROM read_parquet('{(DATASETS / source).as_posix()}', union_by_name = true)) "
                    f"TO '{(folder / target).as_posix()}' (FORMAT parquet)")

    write(f'{PLAYS}/1920/plays_1920.parquet',
          "if(batter = 'ruthb101' AND hr = '1' AND date = '19200511' AND pitcher = 'wilkr101', 'johnw102', pitcher) AS pitcher",
          f'{PLAYS}/1920/plays_1920.parquet')
    write(f'{PLAYS}/2004/plays_2004.parquet',
          "if(batter = 'bondb001' AND iw = '1' AND gametype = 'regular' AND row_number() OVER "
          "(PARTITION BY batter, iw, gametype ORDER BY date, gid, pn::INT) > 70, '0', iw) AS iw",
          f'{PLAYS}/2004/plays_2004.parquet')
    # Judge's 2022 is in both sources; the per-game table reads Retrosheet, so change both the same way
    write(f'{PLAYS}/2022/plays_2022.parquet',
          "if(batter = 'judga001' AND hr = '1' AND gametype = 'regular' AND row_number() OVER "
          "(PARTITION BY batter, hr, gametype ORDER BY date, gid, pn::INT) > 41, '0', hr) AS hr",
          f'{PLAYS}/2022/plays_2022.parquet')
    write(f'{PITCHES}/2022/*/*.parquet',
          "if(batter = 592450 AND events = 'home_run' AND game_type = 'R' AND row_number() OVER "
          "(PARTITION BY batter, events, game_type ORDER BY game_date, game_pk, at_bat_number) > 41, 'field_out', events) AS events",
          f'{PITCHES}/2022/01/statcast_2022.parquet')


def result_text(out):
    return ' '.join(str(value) for row in (out['result'] or {'rows': []})['rows'] for value in row)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    llm.ensure_running()
    records = []
    with tempfile.TemporaryDirectory() as folder:
        make_copy(Path(folder))
        raw, copy = Database(), Database(folder)
        for question, history, changed in CHANGED:
            memory = llm.chat([{'role': 'user', 'content': question + ' Answer briefly.'}]).strip()
            original = ask(raw, question, sql_system_prompt(raw))
            altered = ask(copy, question, sql_system_prompt(copy))
            passed = history in result_text(original) \
                and changed in result_text(altered) and history not in result_text(altered) + altered['answer']
            records.append({'question': question, 'passed': passed, 'without_data': memory,
                            'original': [result_text(original), original['answer']],
                            'changed': [result_text(altered), altered['answer']], 'changed_sql': altered['sql']})
        removed = ask(copy, REMOVED, sql_system_prompt(copy))
        records.append({'question': REMOVED + ' (1927 removed)', 'passed': not result_text(removed).strip(' 0') and 'Zachary' not in removed['answer'],
                        'without_data': llm.chat([{'role': 'user', 'content': REMOVED + ' Answer briefly.'}]).strip(),
                        'changed': [result_text(removed), removed['answer']], 'changed_sql': removed['sql']})
        raw.con.close()
        copy.con.close()
    for record in records:
        print('PASS' if record['passed'] else 'FAIL', record['question'])
        for key in ('without_data', 'original', 'changed'):
            if key in record:
                print(f'   {key}: {record[key]}')
    print(f'{sum(r["passed"] for r in records)}/{len(records)} passed')
    (ROOT / 'outputs/reports/grounding.json').write_text(json.dumps(records, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
