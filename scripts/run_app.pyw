"""Desktop question window. Double-click the shortcut, or run with pythonw.exe."""
import base64
import sys
import threading
from pathlib import Path

import webview

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from baseball_query import llm  # noqa: E402
from baseball_query.answer import ask, sql_system_prompt  # noqa: E402
from baseball_query.data import Database, QueryError  # noqa: E402


def to_json(result):
    """Keep numbers as numbers and turn everything else into text for the page."""
    rows = [[v if v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
             else str(v).removesuffix(' 00:00:00') for v in row] for row in result['rows']]
    return {**result, 'rows': rows}


class Api:
    def __init__(self):
        self._window = None
        self._db = None
        self._prompt = ''
        self._results = []
        self._lock = threading.Lock()

    def _step(self, step):
        self._window.evaluate_js(f'showStep({step!r})')

    def _open(self):
        if self._db is None:
            self._db = Database()
            self._prompt = sql_system_prompt(self._db)

    def status(self):
        """Open the data when the window appears and describe it for the side panel."""
        with self._lock:
            try:
                self._open()
                pitches, first_day, last_day = self._db.run('SELECT count(*), min(game_date), max(game_date) FROM statcast')['rows'][0]
                plays, first, last = self._db.run('SELECT count(*), min(left(date, 4)), max(left(date, 4)) FROM retro_plays')['rows'][0]
            except Exception as error:  # shown in the window; there is no console
                return {'error': f'{type(error).__name__}: {error}'}
        return {'pitches': f'{pitches:,}', 'pitch_days': [f'{first_day:%Y-%m-%d}', f'{last_day:%Y-%m-%d}'],
                'plays': f'{plays:,}', 'play_years': [first, last], 'model': llm.MODEL}

    def ask(self, question, chosen):
        with self._lock:
            try:
                self._open()
                if not llm.is_running():
                    self._step('server')
                    llm.ensure_running()
                out = ask(self._db, question, self._prompt, on_step=self._step, chosen=chosen)
            except llm.ModelError as error:
                return {'error': str(error)}
            except Exception as error:  # shown in the window; there is no console
                return {'error': f'{type(error).__name__}: {error}'}
            if out['result']:
                out['result'] = to_json(out['result'])
            self._results.append(out)
            out['id'] = len(self._results) - 1
            return out

    def rerun(self, result_id):
        """Run the stored SQL again without the model and compare the rows."""
        before = self._results[result_id]
        with self._lock:
            try:
                again = to_json(self._db.run(before['sql']))
            except QueryError as error:
                return {'error': str(error)}
        return {'same': again['rows'] == before['result']['rows'], 'rows': len(again['rows']), 'seconds': again['seconds']}

    def save_file(self, name, content, kind):
        """Ask where to save, then write a chart (PNG, base64) or a table (CSV text, UTF-8 that Excel reads)."""
        folder = Path.home() / 'Downloads'
        chosen = self._window.create_file_dialog(webview.FileDialog.SAVE, directory=str(folder if folder.is_dir() else Path.home()),
                                                 save_filename=name, file_types=({'png': 'PNG image (*.png)', 'csv': 'CSV file (*.csv)'}[kind],))
        if not chosen:
            return {}
        path = Path(chosen if isinstance(chosen, str) else chosen[0])
        if path.suffix.lower() != f'.{kind}':
            path = path.with_name(f'{path.name}.{kind}')
        try:
            if kind == 'png':
                path.write_bytes(base64.b64decode(content))
            else:
                path.write_text(content, encoding='utf-8-sig', newline='')
        except OSError as error:
            return {'error': f'Not saved: {error}'}
        return {'path': str(path)}


def free_gpu():
    try:
        llm.unload()
    except llm.ModelError:
        pass  # the server is already stopped, so nothing is loaded


if __name__ == '__main__':
    api = Api()
    api._window = webview.create_window('Baseball Data Query System', js_api=api, width=980, height=860, min_size=(560, 480),
                                        html=(ROOT / 'src/baseball_query/ui/index.html').read_text(encoding='utf-8'))
    api._window.events.closed += free_gpu
    webview.start()
