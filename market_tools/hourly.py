"""Index GGG exchange digests and compare identical pairs at completed hours."""
import argparse
import collections
import gzip
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import time

from local.market_data import MARKET_LIMIT
from local.safe_http import decompress_limited, read_limited
HOUR = 3600
VERSION = 1
REALMS = ('poe1', 'poe2')
COINS = {'C': 'Metadata/Items/Currency/CurrencyRerollRare',
         'D': 'Metadata/Items/Currency/CurrencyModValues'}
CATEGORIES = {
    'DivinationCards': '命運卡', 'Essences': '精髓', 'Maps': '地圖',
    'MapFragments': '地圖碎片與門票', 'Currency': '通貨', 'Scarabs': '聖甲蟲',
    'Gem': '寶石', 'Gems': '寶石', 'SoulCores': '靈魂核心', 'Pinnacle': '門票',
}
CURRENCY_PREFIXES = {
    'CurrencyEssence': '精髓', 'CurrencyGreaterEssence': '精髓', 'CurrencyCorruptedEssence': '精髓', 'CurrencyFossil': '化石',
    'CurrencyCatalyst': '催化劑', 'CurrencyScarab': '聖甲蟲',
    'CurrencyDelveCrafting': '化石', 'CurrencyItemised': '其他',
}


def category(item):
    parts = item.split('/')
    if len(parts) < 4 or parts[:2] != ['Metadata', 'Items']:
        return '其他'
    if parts[2] == 'Currency':
        return next((label for prefix, label in CURRENCY_PREFIXES.items()
                     if parts[-1].startswith(prefix)), '通貨')
    return CATEGORIES.get(parts[2], '其他')


def read_hour(root, realm, hour):
    path = root / realm / f'{hour}.json.gz'
    if not path.exists():
        return None
    with path.open('rb') as stream:
        data = json.loads(decompress_limited(read_limited(stream, MARKET_LIMIT), MARKET_LIMIT))
    if data['next_change_id'] != hour + HOUR:
        raise ValueError(f'錯誤的時段游標 {path}')
    pairs = {}
    for market in data['markets']:
        a, b = market['market_pair']
        va, vb = (market['volume_traded'][item] for item in (a, b))
        if a == b or any(type(v) is not int or v < 0 for v in (va, vb)) or bool(va) != bool(vb):
            raise ValueError(f'無效交易對 {path}')
        for item, quote, units, proceeds in ((a, b, va, vb), (b, a, vb, va)):
            key = (market['league'], item, quote)
            if key in pairs:
                raise ValueError(f'重複交易對 {path}')
            pairs[key] = (units, proceeds)
    return pairs


def observation(market, key):
    if market is None:
        return dict(state='missing', price=None, units=None, quote_units=None)
    units, proceeds = market.get(key, (0, 0))
    return dict(state='trades' if units else 'zero_trades', units=units,
                quote_units=proceeds, price=proceeds / units if units else None)


def quoted_observation(market, key, bridge=None):
    if bridge is None:
        return observation(market, key)
    if market is None:
        return dict(state='missing', price=None, units=None, quote_units=None)
    league, item, quote = key
    first = observation(market, (league,item,bridge))
    second = observation(market, (league,bridge,quote))
    if first['price'] is None or second['price'] is None:
        return dict(state='unavailable_path',price=None,units=None,quote_units=None)
    return dict(state='converted',price=first['price']*second['price'],units=first['units'],
                quote_units=None, exchange_path=[dict(item_id=item,quote_id=bridge,**first),
                                                  dict(item_id=bridge,quote_id=quote,**second)])


def change(current, previous):
    return (current / previous - 1) * 100 if current is not None and previous else None


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
    if path.suffix == '.gz':
        content = gzip.compress(content, mtime=0)
    if path.exists() and path.read_bytes() == content:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temporary = Path(tmp.name)
        tmp.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def hourly_report(root, realm, hour, min_units=10, min_samples=6, preloaded=None):
    windows = set(range(25)) | {168}
    hours = preloaded if preloaded is not None else {lag: read_hour(root, realm, hour - lag * HOUR) for lag in windows}
    current = hours[0]
    if current is None:
        return None
    coverage = collections.defaultdict(set)
    metrics = collections.defaultdict(list)
    keys = {}
    for league,item,quote in current:
        coverage[league].add(item)
        if quote in COINS.values():
            keys[(league,item,quote)] = None
    for league,item,bridge in sorted(keys.copy()):
        quote = COINS['D'] if bridge == COINS['C'] else COINS['C']
        alternative = (league,item,quote)
        if alternative not in keys and item != quote and (league,bridge,quote) in current:
            if quoted_observation(current, alternative, bridge)['price'] is not None:
                keys[alternative] = bridge
    for key, bridge in sorted(keys.items()):
        league,item,quote = key
        coin = next(c for c, code in COINS.items() if code == quote)
        now = quoted_observation(current, key, bridge)
        prior = {lag: quoted_observation(hours[lag], key, bridge) for lag in (1,4,24,168)}
        base = [quoted_observation(hours[lag], key, bridge) for lag in range(1,25)]
        observed = [x['units'] for x in base if x['units'] is not None]
        median = statistics.median(observed) if observed else None
        relative = now['units'] / median if median else None
        active = sum(v > 0 for v in observed)
        reason = ('zero_trades' if not now['units'] else 'low_volume' if now['units'] < min_units else
                  'insufficient_samples' if len(observed) < min_samples or active < 2 else None)
        price_changes = {lag: change(now['price'], old['price']) for lag, old in prior.items()}
        direction = '資料不足'
        if reason is None:
            recent = [quoted_observation(hours[lag], key, bridge)['price'] for lag in (0, 1, 2, 3, 4)]
            if all(x is not None for x in recent):
                delta = price_changes[4]
                consistent = sum((a > b) - (a < b) for a, b in zip(recent, recent[1:]))
                direction = ('偏強' if delta >= 5 and consistent >= 2 else
                             '偏弱' if delta <= -5 and consistent <= -2 else '盤整')
            else:
                reason = 'missing_consecutive_price'
        facts = dict(item_id=item, quote_id=quote, quote=coin, category=category(item),
                     source_type='exchange_trade' if bridge is None else 'exchange_trade_converted',
                     unit_basis_quote=bridge or quote, **now, changes=price_changes,
                     volume24_change=change(now['units'], prior[24]['units']),
                     comparison_states={lag: old['state'] for lag, old in prior.items()},
                     baseline_units=median, relative_volume=relative,
                     observed_hours=len(observed), active_hours=active,
                     direction=direction, reason=reason)
        metrics[league].append(facts)
    raw = root / realm / f'{hour}.json.gz'
    source = dict(type='GGG Currency Exchange', path=f'market/{realm}/{raw.name}',
                  sha256=hashlib.sha256(raw.read_bytes()).hexdigest(), observed_hour=hour)
    leagues = {}
    for league, item_ids in sorted(coverage.items()):
        leagues[league] = dict(items=sorted(item_ids),
                               categories=dict(collections.Counter(category(item) for item in item_ids)),
                               metrics=metrics[league])
    return dict(schema_version=VERSION, realm=realm, hour=hour, source=source, leagues=leagues,
                thresholds=dict(min_units=min_units, min_samples=min_samples, baseline_hours=24),
                scenario=dict(candidate_cause=None, status='待研究', next_hours=[4,24],
                              observe='驗證同交易對的價格方向與量能是否持續',
                              alternatives=['價量持續同向','成交均價回落且量能轉弱','價格與量能回到基準'],
                              invalidates='樣本不足或方向不能持續'))


def update(root, out, now, max_hours=24, min_units=10, min_samples=6):
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest['version'] != 1:
        raise ValueError('unsupported market manifest')
    result = {}
    for realm in REALMS:
        state = manifest['realms'][realm]
        destination = out / realm
        destination.mkdir(parents=True, exist_ok=True)
        index = destination / 'index.json'
        previous = json.loads(index.read_text()) if index.is_file() else {}
        end = min(state['next'], now // HOUR * HOUR)
        cursor = previous.get('next', max(state['first'], end - max_hours * HOUR))
        last = previous.get('latest')
        missing = None
        loaded = {}
        for hour in range(cursor, min(end, cursor + max_hours * HOUR), HOUR):
            needed = {lag: hour - lag * HOUR for lag in set(range(25)) | {168}}
            for point in needed.values():
                if point not in loaded:
                    loaded[point] = read_hour(root, realm, point)
            report = hourly_report(root, realm, hour, min_units, min_samples,
                                   {lag: loaded[point] for lag, point in needed.items()})
            if report is None:
                missing = hour
                break
            name = f'{hour}.json.gz'
            save(destination / name, report)
            last = dict(hour=hour, path=f'{realm}/{name}',
                        coverage={league: value['categories'] for league, value in report['leagues'].items()})
            cursor = hour + HOUR
            loaded = {point: value for point, value in loaded.items() if point in needed.values()}
        result[realm] = dict(schema_version=VERSION, source_type='exchange_trade', status=state['status'],
                             next=cursor, latest=last, missing_hour=missing)
        save(index, result[realm])
    save(out / 'manifest.json', dict(schema_version=VERSION, realms=result))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--market', type=Path, default=Path('market'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--max-hours', type=int, default=24)
    parser.add_argument('--min-units', type=int, default=10)
    parser.add_argument('--min-samples', type=int, default=6)
    args = parser.parse_args()
    if min(args.max_hours, args.min_units, args.min_samples) < 1:
        parser.error('門檻與時段上限須為正數')
    update(args.market, args.out, int(time.time()), args.max_hours, args.min_units, args.min_samples)


if __name__ == '__main__':
    main()
