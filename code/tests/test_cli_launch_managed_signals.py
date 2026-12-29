"""Session-owned inert Ollama child lifecycle at actual CLI signal boundaries."""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

# Real isolated child: only a local synthetic HTTP endpoint, never a model or device.
_MODEL = r'''
import os
import signal
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

assert sys.argv[1:] == ['serve']
root = Path(os.environ['TEST_SIGNAL_ROOT'])

def mark(name):
    with (root / 'trace').open('a') as stream:
        stream.write(name + '\n')

class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass
    def do_GET(self):
        assert self.path == '/api/tags'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"models":[{"name":"qwen3:8b"}]}')
    def do_POST(self):
        assert self.path == '/api/chat'
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"message":{"content":""}}')

def stop(*args):
    mark('terminating')
    if os.environ['TEST_SIGNAL_STAGE'] == 'cleanup':
        deadline = time.monotonic() + 5
        while not (root / 'release-cleanup').exists() and time.monotonic() < deadline:
            time.sleep(.01)
    raise SystemExit(0)

signal.signal(signal.SIGTERM, stop)
server = HTTPServer(('127.0.0.1', int(os.environ['TEST_MODEL_PORT'])), Model)
mark('ready')
(root / 'model-ready').write_text(str(os.getpid()))
try:
    server.serve_forever()
finally:
    server.server_close()
    mark('terminated')
'''

# Only the adoption test holds the real Popen return seam. On every platform
# the serving test uses actual uvicorn/ASGI lifespan without native audio.
_LAUNCH = r'''
import os
import signal
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path
from desk_robot import cli, mac_voice

@asynccontextmanager
async def no_native_audio(*args):
    yield
mac_voice.mac_voice_session = no_native_audio

if os.environ['TEST_SIGNAL_STAGE'] == 'adoption':
    root = Path(os.environ['TEST_SIGNAL_ROOT'])
    real_popen = subprocess.Popen
    def hold_adoption(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 5
        while not (root / 'model-ready').exists() and time.monotonic() < deadline:
            time.sleep(.01)
        (root / 'adoption').touch()
        while not (root / 'release-adoption').exists() and time.monotonic() < deadline:
            time.sleep(.01)
        return proc
    cli.subprocess.Popen = hold_adoption
if os.environ['TEST_SIGNAL_STAGE'] == 'restore':
    def previous_handler(*args):
        (Path(os.environ['TEST_SIGNAL_ROOT']) / 'prior-handler').touch()
    signal.signal(signal.SIGTERM, previous_handler)
    cli.main()
    assert signal.getsignal(signal.SIGTERM) is previous_handler
    signal.raise_signal(signal.SIGTERM)
else:
    cli.main()
'''


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _listening(port):
    with socket.socket() as sock:
        sock.settimeout(.2)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def _await(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(.01)
    assert predicate()


@pytest.mark.parametrize(
    'stage', ['preflight', 'adoption', 'cleanup', 'serving', 'sigint', 'external', 'restore'],
)
def test_launch_signal_retires_only_owned_child(tmp_path, stage):
    model_port, cli_port = _free_port(), _free_port()
    while model_port == cli_port:
        cli_port = _free_port()
    ready, trace = tmp_path / 'model-ready', tmp_path / 'trace'
    binary = tmp_path / 'ollama'
    binary.write_text(f'#!{sys.executable}\n{_MODEL}')
    binary.chmod(0o700)
    env = os.environ.copy()
    for name in ('DESK_ROBOT_API_TOKEN', 'DESK_ROBOT_TOOL_TOKEN',
                 'DESK_ROBOT_HEAD_01_TOKEN', 'DESK_ROBOT_SPEECH_TOKEN'):
        env.pop(name, None)
    env.update(PATH=str(tmp_path) + os.pathsep + env['PATH'],
               TEST_SIGNAL_ROOT=str(tmp_path), TEST_SIGNAL_STAGE=stage,
               TEST_MODEL_PORT=str(model_port))
    probe_entered, allow_probe = threading.Event(), threading.Event()
    if stage in {'cleanup', 'serving', 'adoption', 'restore'}:
        allow_probe.set()

    class Speech(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == '/v1/audio/voices'
            probe_entered.set()
            # Ensure check-only sees the owned child's actual warm endpoint.
            _await(ready.exists)
            allow_probe.wait(4)
            self.send_response(503)
            self.end_headers()

    speech = ThreadingHTTPServer(('127.0.0.1', 0), Speech)
    threading.Thread(target=speech.serve_forever, daemon=True).start()
    shipped = Path(__file__).resolve().parents[1] / 'config/virtual-pet.toml'
    config = tmp_path / 'virtual.toml'
    config.write_text(shipped.read_text().replace(
        'http://127.0.0.1:11434', f'http://127.0.0.1:{model_port}',
    ).replace('http://127.0.0.1:8880', f'http://127.0.0.1:{speech.server_port}').replace(
        'pet_autostart_enabled = true', 'pet_autostart_enabled = false',
    ))
    launcher = external = None
    try:
        if stage == 'external':
            external = subprocess.Popen([str(binary), 'serve'], env=env, start_new_session=True)
            _await(lambda: ready.exists() and _listening(model_port))
        argv = [sys.executable, '-c', _LAUNCH, '--config', str(config), '--secrets',
                str(tmp_path / 'local.env'), 'launch', '--start-ollama', '--no-browser',
                '--port', str(cli_port), '--memory-dir', str(tmp_path / 'memory')]
        if stage in {'cleanup', 'restore'}:
            argv.append('--check-only')
        launcher = subprocess.Popen(argv, cwd=shipped.parents[1], env=env, start_new_session=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if stage == 'restore':
            launcher.communicate(timeout=7)
            assert launcher.returncode == 0
            assert (tmp_path / 'prior-handler').exists()
            assert trace.read_text().splitlines() == ['ready', 'terminating', 'terminated']
            assert not _listening(model_port)
            return
        _await(lambda: ready.exists() and _listening(model_port))
        if stage == 'adoption':
            _await((tmp_path / 'adoption').exists)
        elif stage == 'cleanup':
            _await(lambda: 'terminating' in trace.read_text())
        else:
            assert probe_entered.wait(3)
            if stage == 'serving':
                _await(lambda: _listening(cli_port))
        assert launcher.poll() is None
        launcher.send_signal(signal.SIGINT if stage == 'sigint' else signal.SIGTERM)
        if stage in {'adoption', 'cleanup'}:
            # During real child adoption / bounded cleanup, repeated TERM must
            # not let the sole owning launcher exit before it has retired it.
            time.sleep(.08)
            assert launcher.poll() is None
            launcher.send_signal(signal.SIGTERM)
            time.sleep(.08)
            assert launcher.poll() is None
            (tmp_path / f'release-{stage}').touch()
        _, stderr = launcher.communicate(timeout=7)
        events = trace.read_text().splitlines()
        assert events.count('ready') == 1
        if stage == 'external':
            assert external.poll() is None and _listening(model_port)
            assert events == ['ready']
        else:
            assert not _listening(model_port)
            assert events == ['ready', 'terminating', 'terminated']
            if stage != 'sigint':
                assert launcher.returncode == 128 + signal.SIGTERM
            if stage == 'serving':
                assert 'Application shutdown complete.' in stderr
    finally:
        allow_probe.set()
        (tmp_path / 'release-cleanup').touch()
        (tmp_path / 'release-adoption').touch()
        # Only forcibly clean process groups created by this isolated test.
        for proc in (launcher, external):
            if proc is None:
                continue
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=7)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait(timeout=3)
        speech.shutdown()
        speech.server_close()
