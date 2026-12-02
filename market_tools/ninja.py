"""Centralized opt-in poe.ninja estimates, kept outside the public Git repository."""
import argparse
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from local.safe_http import open_https, read_limited
from market_tools.hourly import save

BASE = 'https://poe.ninja'
CATEGORIES = {
    'poe1': {
        'Wombgift','Corpse','Viscera','Incubator','UniqueWeapon','UniqueArmour','UniqueAccessory',
        'UniqueFlask','UniqueJewel','ForbiddenJewel','ShrineBelt','UniqueTincture','UniqueRelic',
        'SkillGem','ImbuedGem','ClusterJewel','Map','BlightedMap','BlightRavagedMap','UniqueMap',
        'ValdoMap','Invitation','Memory','IncursionTemple','ScryingOrb','BaseType','Flask','Beast','Vial',
    },
    'poe2': {'UniqueWeapons','UniqueArmours','UniqueAccessories','UniqueFlasks','UniqueJewels',
             'UniqueCharms','UniqueSanctumRelics','UniqueTablets','PrecursorTablets'},
}
UA = 'PoE Analytics (contact: https://github.com/t1542869-sys/poe-market/issues)'


def request(path, etag=None):
    headers = {'User-Agent':UA,'Accept':'application/json'}
    if etag:
        headers['If-None-Match'] = etag
    with open_https(Request(BASE + path, headers=headers), 'poe.ninja', timeout=20) as result:
        return json.loads(read_limited(result, 8_000_000)), result.headers.get('ETag')


def estimate(realm, league, kind, data, now):
    result = []
    for line in data['lines']:
        values = {key:line.get(key) for key in ('chaosValue','divineValue','primaryValue')}
        for key, value in values.items():
            if type(value) not in (int,float) or not math.isfinite(value) or value < 0:
                values[key] = None
        result.append(dict(
            realm=realm, league_id=league, category=kind, source_type='listing_estimate',
            seen_at=now, id=line.get('itemId',line['id']), name=line['name'],
            base_type=line.get('baseType'),
            variant={key:line.get(key) for key in ('variant','corrupted','links','gemLevel','gemQuality')},
            values=values, primary_currency=data.get('core',{}).get('primary'),
            listing_count=line.get('listingCount'), observations=line.get('count'), units_traded=None,
        ))
    return result


def update(path, realm, league, kind, now, fetch=request):
    if kind not in CATEGORIES.get(realm, ()) or not league:
        raise ValueError('僅支援公開 stash item economy 分類')
    state = json.loads(path.read_text()) if path.exists() else {}
    identity = [realm,league,kind]
    if state and state.get('scope') != identity:
        raise ValueError('請使用不同檔案保存不同遊戲、聯盟或品類')
    if now < max(state.get('retry_at',0), state.get('checked_at',0) + 3600):
        return 'deferred', state
    endpoint = f'/{realm}/api/economy/stash/current/item/overview?' + urlencode({'league':league,'type':kind})
    try:
        data, etag = fetch(endpoint, state.get('etag'))
        rows = estimate(realm,league,kind,data,now)
        state = dict(scope=identity,schema_version=1,etag=etag,checked_at=now,endpoint=BASE+endpoint,rows=rows)
        outcome = 'ok'
    except (HTTPError, OSError, ValueError, KeyError) as exc:
        state = dict(state,scope=identity,schema_version=1,checked_at=now)
        code = getattr(exc,'code',None)
        if code == 304:
            outcome = 'unchanged'
        else:
            retry = exc.headers.get('Retry-After','') if isinstance(exc,HTTPError) and exc.headers else ''
            delay = min(86400,3600 * 2 ** min(state.get('failures',0),5))
            try:
                deadline = now + int(retry) if retry.isdecimal() else int(parsedate_to_datetime(retry).timestamp())
            except (ValueError, TypeError, OverflowError):
                deadline = now
            state['retry_at'] = max(now+delay,deadline)
            state['failures'] = state.get('failures',0) + 1
            outcome = f'failed_{code or "request"}'
    state['status'] = outcome
    save(path,state)
    return outcome,state


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('realm',choices=CATEGORIES)
    p.add_argument('league')
    p.add_argument('category')
    p.add_argument('--private-cache',type=Path,required=True)
    a = p.parse_args()
    import subprocess
    target = a.private_cache.resolve()
    probe = target.parent
    while not probe.exists():
        probe = probe.parent
    repo = subprocess.run(['git','-C',str(probe),'rev-parse','--show-toplevel'], capture_output=True)
    if repo.returncode == 0:
        p.error('估價快取須在 Git 工作樹之外')
    result,state = update(target,a.realm,a.league,a.category,int(time.time()))
    print(result,len(state.get('rows',[])))
