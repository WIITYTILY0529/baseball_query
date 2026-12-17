"""Run the exam against the local model and grade the SQL result values.

python scripts/evaluate.py --label baseline --no-knowledge
python scripts/evaluate.py --label with_knowledge
python scripts/evaluate.py --label holdout --set holdout
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from baseball_query import llm  # noqa: E402
from baseball_query.answer import ask, plain, sql_system_prompt  # noqa: E402
from baseball_query.data import Database  # noqa: E402

# (seed, temperature): the first run uses the app's setting, the other two check stability.
RUNS = [(0, 0), (1, 0.3), (2, 0.3)]


def value_in(expected, texts):
    """Is one expected value present among the texts of a result row (or an answer)?"""
    joined = plain(' '.join(texts))
    if isinstance(expected, str) and expected.isdigit():  # date YYYYMMDD
        return expected in re.sub(r'\D', '', joined)
    if isinstance(expected, str):  # player name in any order
        words = set(re.findall(r'[a-z]+', joined))
        return all(w in words for w in re.findall(r'[a-z]+', plain(expected)) if w != 'jr')
    numbers = [float(n) for n in re.findall(r'\d+(?:\.\d+)?', joined)]
    tolerance = 0.0 if isinstance(expected, int) else 0.51 if expected >= 200 else 0.06
    return any(abs(n - expected) <= tolerance or (not isinstance(expected, int) and abs(n * 100 - expected) <= tolerance)
               for n in numbers)


def matches(question, rows):
    """Compare with every accepted definition. Row count and order must match, and a number must sit in one column."""
    rows = [[str(v) for v in row] for row in rows]
    for accepted in question['accepted_rows']:
        if not rows or len(rows) != len(accepted['rows']):
            continue
        wanted = [[row[accepted['columns'].index(key)] for row in accepted['rows']] for key in question['key']]
        if all(all(value_in(w, row) for w, row in zip(want, rows)) if isinstance(want[0], str)
               else any(all(value_in(w, [row[c]]) for w, row in zip(want, rows)) for c in range(len(rows[0])))
               for want in wanted):
            return True
    return False


def answer_has_values(question, answer):
    # The app's sentence for a ranking states only the first place; the table shows the rest.
    return any(all(value_in(accepted['rows'][0][accepted['columns'].index(key)], [answer]) for key in question['key'])
               for accepted in question['accepted_rows'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--label', required=True)
    parser.add_argument('--set', default='exam', choices=['exam', 'holdout', 'home_away', 'final', 'whiff', 'checks', 'pitch_order', 'days', 'compare', 'streaks', 'source_rule'])
    parser.add_argument('--no-knowledge', action='store_true')
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    llm.ensure_running()
    db = Database()
    prompt = sql_system_prompt(db, use_knowledge=not args.no_knowledge)
    questions = [q for q in json.loads((ROOT / 'data/reference/exam_questions.json').read_text(encoding='utf-8'))
                 if q['set'] == args.set]
    records = []
    for question in questions:
        for seed, temperature in RUNS:
            started = time.perf_counter()
            try:
                out = ask(db, question['question'], prompt, seed, temperature)
            except (llm.ModelError, json.JSONDecodeError) as error:
                out = {'answer': '', 'sql': '', 'interpretation': '', 'result': None, 'attempts': [], 'unsupported': [],
                       'answer_from_model': False, 'model_error': str(error)}
            rows = out['result']['rows'] if out['result'] else []
            records.append({'id': question['id'], 'seed': seed, 'temperature': temperature,
                            'correct': matches(question, rows), 'answer_ok': answer_has_values(question, out['answer']),
                            'seconds': round(time.perf_counter() - started, 1), 'sql': out['sql'],
                            'interpretation': out['interpretation'], 'rows': [[str(v) for v in r] for r in rows[:15]],
                            'attempts': out['attempts'], 'answer': out['answer'], 'unsupported': out['unsupported'], 'missing': out.get('missing', []),
                            'model_error': out.get('model_error')})
        mine = records[-len(RUNS):]
        print(question['id'], 'PASS' if all(r['correct'] for r in mine) else 'FAIL',
              'sql', [int(r['correct']) for r in mine], 'sentence', [int(r['answer_ok']) for r in mine],
              [r['seconds'] for r in mine], flush=True)
    passed = sum(all(r['correct'] for r in records if r['id'] == q['id']) for q in questions)
    first = sum(r['correct'] for r in records if r['temperature'] == 0)
    print(f'{args.label}: {passed}/{len(questions)} correct in all {len(RUNS)} runs; {first}/{len(questions)} at the app setting')
    report = {'label': args.label, 'set': args.set, 'model': llm.MODEL, 'knowledge': not args.no_knowledge,
              'passed_all_runs': passed, 'passed_app_setting': first, 'questions': len(questions),
              'system_prompt': prompt, 'records': records}
    path = ROOT / 'outputs' / 'reports' / f'eval_{args.label}.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')


if __name__ == '__main__':
    main()
