"""Minimal client for the local Ollama server (this PC only)."""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = 'http://127.0.0.1:11434'
MODEL = 'qwen3.8:27b-gsq-iq2_s'
NUM_CTX = 16384


class ModelError(Exception):
    """The local model server is missing, stopped, or returned an error."""


def _post(path, body, timeout=600):
    request = urllib.request.Request(URL + path, json.dumps(body).encode(), {'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise ModelError(f'Ollama: {error.read().decode(errors="replace")}') from error
    except OSError as error:
        raise ModelError(f'Cannot connect to Ollama: {error}') from error


def is_running():
    try:
        with urllib.request.urlopen(URL + '/api/version', timeout=2):
            return True
    except OSError:
        return False


def ensure_running():
    """Start the installed Ollama server if it is not running."""
    if is_running():
        return
    exe = Path(os.environ['LOCALAPPDATA']) / 'Programs' / 'Ollama' / 'ollama.exe'
    if not exe.exists():
        raise ModelError('Ollama is not installed.')
    subprocess.Popen([str(exe), 'serve'], creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(30):
        time.sleep(1)
        if is_running():
            return
    raise ModelError('Ollama could not be started.')


def chat(messages, schema=None, seed=0, temperature=0, think=False):
    """Return the model's reply text. With a JSON schema, the reply is JSON that follows it."""
    body = {'model': MODEL, 'messages': messages, 'stream': False, 'think': think, 'keep_alive': '5m',
            'options': {'temperature': temperature, 'seed': seed, 'num_ctx': NUM_CTX,
                        'num_predict': 8000 if think else 2048}}
    if schema:
        body['format'] = schema
    reply = _post('/api/chat', body)
    if reply.get('done_reason') == 'length':  # the model sometimes thinks in circles; another seed usually gets out of it
        body['options'].update(seed=seed + 1, temperature=0.3)
        reply = _post('/api/chat', body)
    if reply.get('done_reason') == 'length':
        raise ModelError('The model reply was too long and was cut off.')
    return reply['message']['content']


def unload():
    """Free the GPU memory."""
    _post('/api/generate', {'model': MODEL, 'keep_alive': 0}, timeout=10)
