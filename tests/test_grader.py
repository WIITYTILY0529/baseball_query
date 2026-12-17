import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from evaluate import matches  # noqa: E402

QUESTIONS = json.loads((ROOT / 'data/reference/exam_questions.json').read_text(encoding='utf-8'))


def test_accepted_answers_pass_and_altered_answers_fail():
    for question in QUESTIONS:
        for accepted in question['accepted_rows']:
            assert matches(question, accepted['rows']), question['id']
        accepted = question['accepted_rows'][0]
        for key in question['key']:
            altered = copy.deepcopy(accepted['rows'])
            column = accepted['columns'].index(key)
            altered[0][column] = 'Nobody Here' if isinstance(altered[0][column], str) else altered[0][column] + 2
            assert not matches(question, altered), (question['id'], key)
        assert not matches(question, accepted['rows'] * 2)
        assert not matches(question, [])
