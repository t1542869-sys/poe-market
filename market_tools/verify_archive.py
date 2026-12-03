"""Replay already published GGG data locally and verify prices against raw side quantities."""

import argparse
from collections import Counter
from contextlib import closing
from fractions import Fraction
import gzip
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from local import app, market_data
from market_tools import client_view


def replay(root, realm):
    archive = {}
    fields = Counter()
    for file in sorted((root / realm).glob('*.json.gz')):
        hour = market_data.cursor(int(file.name.split('.')[0]))
        with gzip.open(file, 'rt', encoding='utf-8') as stream:
            payload = market_data.normalize_hour(json.load(stream), hour, hour + market_data.HOUR)
        if payload is None:
            raise ValueError(f'{realm}: {hour} 未完成')
        book = {}
        for row in payload['markets']:
            a, b = row['market_pair']
            u, v = (row['volume_traded'][key] for key in (a, b))
            fields.update(key for key in market_data.METRICS if key in row)
            book[row['league'], a, b] = (u, v)
            book[row['league'], b, a] = (v, u)
        archive[hour] = book
        app.ingest(realm, hour, payload)
    if not archive:
        raise ValueError(f'{realm}: 找不到已發布時段')
    return archive, fields


def audit_market(db, realm, archive):
    counts, seen, seen_items = Counter(), set(), set()
    examples = {}
    hours = sorted(archive)
    h = market_data.HOUR

    for hour in hours:
        book, previous = archive[hour], archive.get(hour - h, {})
        for pair, (u, v) in book.items():
            if pair not in seen and hour != hours[0]:
                counts['new_directed_pairs'] += 1
            seen.add(pair)
            if pair[1] not in seen_items and hour != hours[0]:
                counts['new_items_in_window'] += 1
            seen_items.add(pair[1])
            if not u:
                counts['zero'] += 1
                examples.setdefault('zero', (hour, *pair))
            if pair not in previous and hour - h in archive:
                counts['previous_unreported'] += 1
                examples.setdefault('unreported', (hour, *pair))
            if u and v and (old := previous.get(pair)) and all(old):
                change = (Fraction(v, u) / Fraction(old[1], old[0]) - 1) * 100
                if change >= 50 or change <= -50:
                    counts['hourly_up_50' if change > 0 else 'hourly_down_50'] += 1
                    examples.setdefault('up' if change > 0 else 'down', (hour, *pair))
                    if min(u, v) <= 5:
                        counts['thin_extremes'] += 1
                        examples.setdefault('thin', (hour, *pair, u, v, float(change)))
    counts['missing_files'] = (hours[-1] - hours[0]) // h + 1 - len(hours)
    latest = archive[hours[-1]]
    scopes = sorted({pair[0] for pair in latest})
    for league in scopes:
        for coin, quote in market_data.COINS.items():
            report = client_view.report(db, realm, league, coin, hours[-1])
            for row in report['metrics']:
                if row['state'] not in ('trades', 'zero_trades'):
                    continue
                pair = (league, row['item_id'], quote)
                u, v = latest[pair]
                assert (row['units'], row['quote_units']) == (u, v)
                if not u:
                    assert row['price'] is None
                    continue
                counts['verified_direct_rows'] += 1
                assert math.isclose(row['price'], float(Fraction(v, u)))
                for lag in (1, 4, 24, 168):
                    old = archive.get(hours[-1] - lag*h, {}).get(pair)
                    if old is None or not all(old):
                        assert row['changes'][lag] is None
                    else:
                        expected = (Fraction(v, u) / Fraction(old[1], old[0]) - 1)*100
                        assert math.isclose(row['changes'][lag], float(expected), abs_tol=1e-10)
                sampled = [old[pair][0] for i in range(1, 25)
                           if pair in (old := archive.get(hours[-1] - i*h, {}))]
                if sampled and median(sampled):
                    ratio = u / median(sampled)
                    assert math.isclose(row['relative_volume'], ratio)
                    if ratio >= 5:
                        counts['relative_volume_5x'] += 1
                        examples.setdefault('relative_volume', (hours[-1], *pair, u, ratio))

    for kind, sample in examples.items():
        if kind not in ('zero', 'unreported'):
            continue
        hour, league, item, quote = sample
        series = client_view.series(db, realm, league, item, quote, None, hour, 2)
        row = series[-1] if kind == 'zero' else series[0]
        assert row['state'] == ('zero_trades' if kind == 'zero' else 'unreported')
        assert row['units'] == (0 if kind == 'zero' else None)
    if latest:
        league, item, quote = next(iter(latest))
        end = hours[-1]
        db.execute('SAVEPOINT missing_hour')
        try:
            db.execute('DELETE FROM public_market.market WHERE realm=? AND hour=?', (realm, end))
            db.execute('DELETE FROM public_market.cached_hours WHERE realm=? AND hour=?', (realm, end))
            point = client_view.series(db, realm, league, item, quote, None, end, 1)[0]
            assert (point['state'], point['units']) == ('missing', None)
        finally:
            db.execute('ROLLBACK TO missing_hour')
            db.execute('RELEASE missing_hour')
        repaired = client_view.series(db, realm, league, item, quote, None, end, 1)[0]
        assert repaired['units'] == latest[league, item, quote][0]
    return dict(hours=len(hours), first=hours[0], last=hours[-1], leagues=scopes,
                counts=dict(counts), examples=examples)


def audit_routes(db, realm, archive):
    wall, cpu = perf_counter(), process_time()
    verified, examples, scopes = 0, [], set()
    for hour in sorted(archive)[-3:]:
        book = archive[hour]
        for league in sorted({pair[0] for pair in book}):
            routes = app.exchange.load(db, app.DB, realm, league, {}, hour + market_data.HOUR)
            if not routes['rows']:
                continue
            sample = routes['rows'][:3]
            scopes.add(league)
            for row in sample:
                path = row['path']
                def raw_metrics(at):
                    rate, capacities = Fraction(1), []
                    for a, b in zip(path, path[1:]):
                        units, received = archive.get(at, {}).get((league, a, b), (0, 0))
                        if not units or not received:
                            return None
                        capacities.append(Fraction(units) / rate)
                        rate *= Fraction(received, units)
                    return float(rate), float(min(capacities))

                ratio, bottleneck = raw_metrics(hour)
                assert math.isclose(ratio, row['ratio']) and math.isclose(bottleneck, row['volume'])
                history = app.exchange.route_history(db, realm, league, hour,
                                                    {'path': json.dumps(path), 'end': str(hour)})
                assert history['rows'][-1]['hour'] == hour
                for point in history['rows']:
                    raw = raw_metrics(point['hour'])
                    if raw is None:
                        assert 'ratio' not in point
                    else:
                        assert math.isclose(raw[0], point['ratio']) and math.isclose(raw[1], point['volume'])
                verified += 1
                if len(examples) < 2 and not any(example['league'] == league for example in examples):
                    examples.append(dict(hour=hour, league=league, path=path,
                                         return_pct=round((ratio-1)*100, 4), capacity=round(bottleneck, 4)))
    return dict(verified=verified, leagues=sorted(scopes), examples=examples,
                wall_seconds=round(perf_counter()-wall, 3), cpu_seconds=round(process_time()-cpu, 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--market', type=Path, default=Path('market'))
    parser.add_argument('--arbitrage', action='store_true')
    args = parser.parse_args()
    result = {}
    with TemporaryDirectory() as tmp:
        app.DB = Path(tmp) / 'market.sqlite'
        app.init()
        for realm in market_data.REALMS:
            archive, fields = replay(args.market, realm)
            with closing(app.db()) as db:
                result[realm] = audit_market(db, realm, archive)
                if args.arbitrage:
                    result[realm]['arbitrage'] = audit_routes(db, realm, archive)
            result[realm]['historical_fields'] = dict(fields)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
