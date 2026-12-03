"""Direct hourly exchange rates and theoretical triangles from the existing GGG cache."""

from collections import OrderedDict, defaultdict
import json
from math import isfinite
from threading import RLock

if __package__:
    from .market_data import COINS, HOUR
else:
    from market_data import COINS, HOUR

LOCK = RLock()
GRAPHS = OrderedDict()
STABILITY_HOURS = 3
CONTINUITY_HOURS = (1, 4, 24)
HISTORY_HOURS = max(CONTINUITY_HOURS) - 1
LIMIT = 20
GRAPH_LIMIT = 4


class Graph:
    def __init__(self, db, realm, league, hour):
        self.hour = hour
        self.edges = defaultdict(dict)
        self.past = defaultdict(dict)
        self.trading = defaultdict(int)
        self.zero = defaultdict(int)
        self.cycles = OrderedDict()
        for stamp, item, quote, units, received in db.execute("""
            SELECT m.hour,m.item,m.quote,m.units,m.quote_units FROM public_market.market m
            JOIN public_market.cached_hours h ON h.realm=m.realm AND h.hour=m.hour
            WHERE m.realm=? AND m.league=? AND m.hour BETWEEN ? AND ?
            ORDER BY m.hour DESC
        """, (realm, league, hour - HISTORY_HOURS * HOUR, hour)):
            if units is None or received is None:
                continue
            offset = (hour - stamp) // HOUR
            pair = item, quote
            if units > 0 and received > 0:
                rate = received / units
                if offset == 0:
                    self.edges[item][quote] = (rate, units, received)
                elif quote not in self.edges.get(item, {}):
                    continue
                elif offset <= STABILITY_HOURS:
                    self.past[pair][stamp] = rate
                self.trading[pair] |= 1 << offset
            elif units == received == 0 and quote in self.edges.get(item, {}):
                self.zero[pair] |= 1 << offset

    def continuity(self, pairs):
        trading = self.trading[pairs[0]] & self.trading[pairs[1]] & self.trading[pairs[2]]
        zero = self.zero.get(pairs[0], 0) | self.zero.get(pairs[1], 0) | self.zero.get(pairs[2], 0)
        windows = {}
        for hours in CONTINUITY_HOURS:
            mask = (1 << hours) - 1
            trades, no_trades = (trading & mask).bit_count(), (zero & mask).bit_count()
            windows[hours] = dict(trades=trades, zero=no_trades, missing=hours-trades-no_trades)
        return windows

    def triangles(self, start):
        if start in self.cycles:
            self.cycles.move_to_end(start)
            return self.cycles[start]
        rows = []
        for second, first in self.edges.get(start, {}).items():
            for third, middle in self.edges.get(second, {}).items():
                last = self.edges.get(third, {}).get(start)
                if third == start or last is None:
                    continue
                ratio = first[0] * middle[0] * last[0]
                if ratio <= 1 + 1e-10:
                    continue
                pairs = [(start, second), (second, third), (third, start)]
                previous = [self.past.get(pair, {}) for pair in pairs]
                legs = [first, middle, last]
                spread = None
                if all(len(samples) == STABILITY_HOURS for samples in previous):
                    spread = max(abs(value / leg[0] - 1) for samples, leg in zip(previous, legs)
                                 for value in samples.values()) * 100
                volumes = [first[1], middle[1] / first[0], last[1] / (first[0] * middle[0])]
                rows.append(dict(path=[start, second, third, start], ratio=ratio, legs=legs,
                                 normalized=volumes, volume=min(volumes), stability=spread,
                                 continuity=self.continuity(pairs)))
        rows.sort(key=lambda row: (-row['ratio'], row['path']))
        self.cycles[start] = rows
        if len(self.cycles) > 4:
            self.cycles.popitem(last=False)
        return rows


def invalidate(database, realm, hour):
    with LOCK:
        for key in list(GRAPHS):
            if key[:2] == (database, realm) and key[3] - HISTORY_HOURS * HOUR <= hour <= key[3]:
                del GRAPHS[key]


def graph(db, database, realm, league, hour):
    key = (database, realm, league, hour)
    if key not in GRAPHS:
        GRAPHS[key] = Graph(db, realm, league, hour)
        if len(GRAPHS) > GRAPH_LIMIT:
            GRAPHS.popitem(last=False)
    GRAPHS.move_to_end(key)
    return GRAPHS[key]


def prewarm(db, database, realm, leagues, hour):
    with LOCK:
        for league in leagues:
            current = graph(db, database, realm, league, hour)
            for start in COINS.values():
                current.triangles(start)


def metric(query, key, default=0):
    try:
        value = float(query.get(key) or default)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('請輸入有效的套利門檻') from None
    if not isfinite(value) or value < 0:
        raise ValueError('請輸入有限且非負的套利門檻')
    return value


def history(db, realm, league, hour, expected, query):
    scope = (realm, league, hour - 167 * HOUR, hour)
    active = """
        FROM public_market.market m JOIN public_market.cached_hours h ON h.realm=m.realm AND h.hour=m.hour
        WHERE m.realm=? AND m.league=? AND m.hour BETWEEN ? AND ?
    """
    traded = ' AND m.units>0 AND m.quote_units>0'
    items = [item for item, in db.execute('SELECT DISTINCT m.item ' + active + traded + ' ORDER BY m.item', scope)]
    source, target = query.get('from'), query.get('to')
    if source not in items:
        source = next((ident for ident in COINS.values() if ident in items), items[0] if items else '')
    targets = [item for item, in db.execute(
        'SELECT DISTINCT m.quote ' + active + traded + ' AND m.item=? ORDER BY m.quote', (*scope, source))]
    if target not in targets:
        target = next((ident for ident in COINS.values() if ident in targets), targets[0] if targets else '')
    series = [dict(hour=h, units=u, received=v, rate=v/u if u>0 and v>0 else None)
              for h,u,v in db.execute('SELECT m.hour,m.units,m.quote_units ' + active +
                                      ' AND m.item=? AND m.quote=? ORDER BY m.hour', (*scope, source, target))]
    return dict(status='ok' if hour == expected else 'stale', hour=hour, expected=expected,
                items=items, targets=targets, source=source, target=target, history=series)


def route_history(db, realm, league, expected, query):
    path = json.loads(query.get('path', 'null'))
    end = int(query.get('end', '-1'))
    if (type(path) is not list or len(path) != 4 or
            any(type(item) is not str or not 0 < len(item) <= 300 for item in path) or
            path[0] != path[3] or len(set(path[:3])) != 3 or
            end < 0 or end % HOUR or end > expected):
        raise ValueError('路徑或時段無效')
    start = end - 23 * HOUR
    pairs = list(zip(path, path[1:]))
    books = {hour: {} for hour, in db.execute(
        'SELECT hour FROM public_market.cached_hours WHERE realm=? AND hour BETWEEN ? AND ?', (realm, start, end))}
    for hour, item, quote, units, received in db.execute("""
        SELECT hour,item,quote,units,quote_units FROM public_market.market
        WHERE realm=? AND league=? AND hour BETWEEN ? AND ?
          AND (item,quote) IN ((?,?),(?,?),(?,?))
    """, (realm, league, start, end, *(item for pair in pairs for item in pair))):
        if hour in books:
            books[hour][item, quote] = (units, received)
    rows = []
    for hour in range(start, end + HOUR, HOUR):
        if hour not in books:
            rows.append(dict(hour=hour, state='missing'))
            continue
        legs = [books[hour].get(pair) for pair in pairs]
        if (0, 0) in legs:
            rows.append(dict(hour=hour, state='zero_trades'))
        elif not all(leg and all(value and value > 0 for value in leg) for leg in legs):
            rows.append(dict(hour=hour, state='unreported'))
        else:
            ratio, sizes = 1, []
            for units, received in legs:
                sizes.append(units / ratio)
                ratio *= received / units
            rows.append(dict(hour=hour, state='trades', ratio=ratio, volume=min(sizes)))
    return dict(status='ok', hour=end, path=path, rows=rows)


def load(db, database, realm, league, query, now):
    expected = now // HOUR * HOUR - HOUR
    if query.get('mode') == 'route_history':
        return route_history(db, realm, league, expected, query)
    hour = db.execute('SELECT MAX(hour) FROM public_market.cached_hours WHERE realm=? AND hour<=?',
                      (realm, expected)).fetchone()[0]
    if hour is None:
        return dict(status='missing', expected=expected)
    if query.get('mode') == 'rates':
        return history(db, realm, league, hour, expected, query)
    if hour != expected:
        return dict(status='stale', hour=hour, expected=expected)
    with LOCK:
        current = graph(db, database, realm, league, hour)
        minimum, volume = metric(query, 'return'), metric(query, 'volume')
        amount = metric(query, 'amount', 1)
        if not amount.is_integer() or not 1 <= amount <= 1_000_000_000:
            raise ValueError('本金須為 1 至十億的整數')
        multiple = metric(query, 'multiple', 20)
        stability = metric(query, 'stability') if query.get('stability') else None
        window = query.get('window') or '0'
        limit = query.get('limit') or str(LIMIT)
        order = query.get('sort') or 'return'
        if (window not in ('0', '1', '4', '24') or limit not in ('20', '50', '100')
                or order not in ('return', 'volume', 'liquidity', 'stability')):
            raise ValueError('未知的持續性、筆數或排序條件')
        window, limit = int(window), int(limit)
        start = query.get('from')
        roots = [start] if start else list(COINS.values())
        minimum_volume = max(volume, amount * multiple)

        def eligible(row):
            return ((row['ratio'] - 1)*100 + 1e-8 >= minimum
                    and row['volume'] >= minimum_volume
                    and (not window or row['continuity'][window]['trades'] == window)
                    and (stability is None or row['stability'] is not None and row['stability'] <= stability))

        groups = [[row for row in current.triangles(root) if eligible(row)] for root in roots]
        counts = [dict(currency=root, total=len(group), best=group[0]['ratio'] if group else None)
                  for root, group in zip(roots, groups)]
        total = sum(group['total'] for group in counts)
        if query.get('mode') == 'summary':
            best = max((group['best'] for group in counts if group['best'] is not None), default=None)
            return dict(status='ok', hour=hour, total=total, best=best, groups=counts)

        def rank(row):
            volatility = float('inf') if row['stability'] is None else row['stability']
            metrics = {'return': -row['ratio'], 'volume': -row['volume'],
                       'liquidity': -row['volume'] / amount, 'stability': volatility}
            return (metrics[order], -row['ratio'], -row['volume'], volatility, row['path'])

        # A volume and a bankroll are in the group's native currency. Rank only within that currency.
        rows = [row for group in groups for row in sorted(group, key=rank)[:limit]]
        return dict(status='ok', hour=hour, items=sorted(current.edges), amount=amount, multiple=multiple,
                    minimum_return=minimum, minimum_volume=minimum_volume, total=total, groups=counts, rows=rows)
