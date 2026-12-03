"""Launch the real client in a clean temporary profile and check loopback routes."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]


def main():
    opener = build_opener(ProxyHandler({}))
    base = 'http://127.0.0.1:8765/'

    def data(path):
        with opener.open(base + path, timeout=2) as response:
            assert "connect-src 'self'" in response.headers['Content-Security-Policy']
            return json.load(response)

    with TemporaryDirectory() as temporary:
        profile = Path(temporary) / 'fresh'
        env = dict(os.environ, POE_PRIVATE_ROOT=str(profile), POE_ITEM_NAMES_OFFLINE='1', PYTHONUTF8='1')
        server = subprocess.Popen([sys.executable, 'local/app.py'], cwd=ROOT, env=env)
        try:
            deadline = monotonic() + 15
            while True:
                if server.poll() is not None:
                    raise RuntimeError(f'Client exited with {server.returncode}')
                try:
                    first = data('data?realm=poe1&view=context')
                    break
                except URLError:
                    if monotonic() >= deadline:
                        raise
                    sleep(.2)
            assert server.poll() is None and profile.is_dir()
            assert first['realm'] == 'poe1' and not first['market']
            assert data('data?realm=poe2&view=context')['realm'] == 'poe2'
            assert data('item-names/status?realm=poe1')['bilingual'] > 0
            for path in ('profit', 'stash', 'boss', 'oauth/callback', 'exilence',
                         'modules?realm=poe2&name=research'):
                try:
                    data(path)
                except HTTPError as error:
                    assert error.code == 404
                else:
                    raise AssertionError(f'Unexpected route remains available: {path}')
            with closing(sqlite3.connect(profile/'analytics.sqlite3')) as db:
                assert not db.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'profit_%'").fetchone()
            print('Clean startup and scoped loopback API passed')
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=10)


if __name__ == '__main__':
    main()
