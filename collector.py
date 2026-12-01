"""Public hourly market collector. No player data or credentials."""

import gzip
import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError

from local.market_data import (
    BLOCKED_CODES, HOUR, MARKET_LIMIT, REALMS, MissingHour, cursor, fetch_hour,
    hour_status, normalize_hour, retry_after,
)
from local.safe_http import decompress_limited, read_limited

ROOT = Path(__file__).resolve().parent / 'market'


def atomic_write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(data)
            file.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def save_manifest(path, state):
    atomic_write(path, (json.dumps(state, indent=2) + '\n').encode())


def collect(fetch=fetch_hour, now=None, root=ROOT, pause=time.sleep, max_hours=24, execution=None):
    root.mkdir(parents=True, exist_ok=True)
    manifest = root / 'manifest.json'
    checked_at = int(time.time() if now is None else now)
    boundary = checked_at // HOUR * HOUR
    state = json.loads(manifest.read_text()) if manifest.exists() else {'version': 1, 'realms': {}}
    if state['version'] != 1:
        raise ValueError('Unsupported manifest version')

    if execution:
        event, run_id = execution
        record = dict(event=event,run_id=run_id,checked_at=checked_at)
        if event == 'schedule':
            expected = boundary + 12 * 60
            if expected > checked_at:
                expected -= HOUR
            record['latest_due_slot_at'] = expected
            state['last_scheduled_execution'] = record
        state['last_execution'] = record
    realms = state['realms']
    for realm in REALMS:
        realms.setdefault(realm, {'first': boundary - 2 * HOUR, 'next': boundary - 2 * HOUR})

    limited_until = state.get('retry_at', 0)
    if checked_at < limited_until:
        print(f'GGG requests paused until UTC timestamp {limited_until}')
        if execution:
            save_manifest(manifest,state)
        return ['GGG requests paused']
    state.pop('retry_at', None)

    errors = []
    for realm in REALMS:
        current = realms[realm]
        current['checked_at'] = checked_at
        current.pop('detail', None)
        current.pop('pending_hour', None)
        current['status'] = 'backlog'
        try:
            hour = cursor(current['next'])
            first = cursor(current['first'])
            if not first <= hour <= boundary:
                raise ValueError('Invalid manifest cursor range')
            for _ in range(max_hours):
                if hour >= boundary:
                    break
                folder = root / realm
                folder.mkdir(exist_ok=True)
                path = folder / f'{hour}.json.gz'
                recover = path.is_file()
                if recover:
                    with path.open('rb') as file:
                        data = json.loads(decompress_limited(read_limited(file, MARKET_LIMIT), MARKET_LIMIT))
                else:
                    data = fetch(realm, hour)
                    pause(1)

                payload = normalize_hour(data, hour, boundary)
                if payload is None:
                    if recover:
                        raise ValueError(f'Saved hour {hour} is incomplete')
                    current['status'] = 'waiting'
                    break

                if not recover:
                    encoded = json.dumps(payload, separators=(',', ':')).encode()
                    atomic_write(path, gzip.compress(encoded, mtime=0))
                current.update(
                    latest_hour=hour,
                    last_hour_status=hour_status(payload['markets']),
                    last_success_at=checked_at,
                    next=payload['next_change_id'],
                )
                hour = current['next']
                save_manifest(manifest, state)
            if hour >= boundary:
                current['status'] = 'ok'
        except Exception as error:
            missing = isinstance(error, MissingHour) or isinstance(error, HTTPError) and error.code in (404, 410)
            current['status'] = 'missing' if missing else 'error'
            current['detail'] = str(error)
            errors.append(f'{realm}: {error}')
            if isinstance(error, HTTPError) and error.code in BLOCKED_CODES:
                current['status'] = 'blocked'
                state['retry_at'] = retry_after(error, checked_at)
                for remaining in REALMS[REALMS.index(realm) + 1:]:
                    deferred = realms[remaining]
                    deferred.update(status='deferred', checked_at=checked_at, detail=f'{realm}: HTTP {error.code}')
                    if deferred['next'] < boundary:
                        deferred['pending_hour'] = deferred['next']

        if current['next'] < boundary:
            current['pending_hour'] = current['next']
        save_manifest(manifest, state)
        if 'retry_at' in state:
            break

    print(json.dumps(state, indent=2))
    for realm, current in realms.items():
        if current['next'] == current['first'] and not any(error.startswith(f'{realm}:') for error in errors):
            errors.append(f'{realm}: no complete hour saved')
    for error in errors:
        print(error)
    return errors


if __name__ == '__main__':
    event = os.environ.get('GITHUB_EVENT_NAME')
    run = os.environ.get('GITHUB_RUN_ID')
    execution = (event,run) if event in ('schedule','workflow_dispatch','push') and run and run.isdecimal() else None
    raise SystemExit(1 if collect(execution=execution) else 0)
