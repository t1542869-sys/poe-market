"""Direct hourly exchange rates and theoretical triangles from the existing GGG cache."""

from collections import OrderedDict, defaultdict
from math import isfinite
from threading import RLock

if __package__:
    from .market_data import HOUR
    from .profit import COINS
else:
    from market_data import HOUR
    from profit import COINS

LOCK = RLock()
GRAPHS = OrderedDict()
HISTORY_HOURS = 3
LIMIT = 20
GRAPH_LIMIT = 4


class Graph:
    def __init__(self, db, realm, league, hour):
        self.hour = hour
        self.edges = defaultdict(dict)
        self.past = defaultdict(dict)
        self.cycles = OrderedDict()
        for stamp, item, quote, units, received in db.execute("""
            SELECT m.hour,m.item,m.quote,m.units,m.quote_units FROM public_market.market m
            JOIN public_market.cached_hours h ON h.realm=m.realm AND h.hour=m.hour
            WHERE m.realm=? AND m.league=? AND m.hour BETWEEN ? AND ? AND m.units>0 AND m.quote_units>0
        """, (realm, league, hour - HISTORY_HOURS * HOUR, hour)):
            if stamp == hour:
                self.edges[item][quote] = (received / units, units, received)
            else:
                self.past[item, quote][stamp] = received / units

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
                if all(len(samples) == HISTORY_HOURS for samples in previous):
                    spread = max(abs(value / leg[0] - 1) for samples, leg in zip(previous, legs)
                                 for value in samples.values()) * 100
                capacity = min(first[1], middle[1] / first[0], last[1] / (first[0] * middle[0]))
                rows.append(dict(path=[start, second, third, start], ratio=ratio,
                                 legs=legs, volume=capacity, stability=spread))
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


def metric(query, key):
    try:
        value = float(query.get(key) or 0)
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


def load(db, database, realm, league, query, now):
    expected = now // HOUR * HOUR - HOUR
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
        order = query.get('sort') or 'return'
        if order not in ('return', 'volume', 'stability'):
            raise ValueError('未知套利排序')
        start = query.get('from')
        roots = [start] if start else list(COINS.values())
        paths = [current.triangles(root) for root in roots]
        if query.get('mode') == 'summary':
            best = max((group[0]['ratio'] for group in paths if group), default=None)
            return dict(status='ok', hour=hour, total=sum(map(len, paths)), best=best)
        groups = [[row for row in group if (row['ratio'] - 1)*100 >= minimum and row['volume'] >= volume]
                  for group in paths]

        def rank(row):
            volatility = float('inf') if row['stability'] is None else row['stability']
            metrics = {'return': -row['ratio'], 'volume': -row['volume'], 'stability': volatility}
            return (metrics[order], -row['ratio'], -row['volume'], volatility, row['path'])

        if start or order != 'volume':
            rows = sorted((row for group in groups for row in group), key=rank)
        else:
            for group in groups:
                group.sort(key=rank)
            rows = [group[index] for index in range(min(LIMIT, max(map(len, groups))))
                    for group in groups if index < len(group)]
        return dict(status='ok', hour=hour, items=sorted(current.edges),
                    total=sum(map(len, groups)), rows=rows[:LIMIT])
