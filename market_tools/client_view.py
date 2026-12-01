"""On-demand views over the existing public SQLite exchange cache."""

from statistics import median

from market_tools.hourly import COINS, HOUR, category, change

WINDOWS = (1, 4, 24, 168)
RANGES = (24, 72, 168)


def point(rows, item, quote, bridge=None):
    if rows is None:
        return dict(state='missing', price=None, units=None, quote_units=None)
    first = rows.get((item, bridge or quote))
    if first is None:
        return dict(state='unreported', price=None, units=None, quote_units=None)
    units, amount = first
    if bridge:
        second = rows.get((bridge, quote))
        price = (amount / units) * (second[1] / second[0]) if units and second and second[0] else None
        return dict(state='converted' if price is not None else 'unavailable_path',
                    price=price, units=units, quote_units=None)
    return dict(state='trades' if units else 'zero_trades', price=amount / units if units else None,
                units=units, quote_units=amount)


def cached_hours(db, realm, league, start, end, quotes, items=None):
    params = [realm, start, end]
    points = {hour: {} for hour, in db.execute("""
        SELECT hour FROM public_market.cached_hours WHERE realm=? AND hour BETWEEN ? AND ?
    """, params)}
    args = [realm, league, start, end, *quotes]
    keys = ','.join('?' for _ in quotes)
    sql = ('SELECT hour,item,quote,units,quote_units FROM public_market.market '
           f'WHERE realm=? AND league=? AND hour BETWEEN ? AND ? AND quote IN ({keys})')
    if items:
        sql += ' AND item IN (' + ','.join('?' for _ in items) + ')'
        args.extend(items)
    for hour,item,quote,units,amount in db.execute(sql,args):
        points.setdefault(hour,{})[(item,quote)] = units,amount
    return points


def latest_hour(db, realm, league):
    return db.execute("""
        SELECT MAX(hour) FROM (
            SELECT hour FROM public_market.cached_hours WHERE realm=?
            UNION ALL SELECT MAX(hour) FROM public_market.market WHERE realm=? AND league=?
        )
    """, (realm,realm,league)).fetchone()[0]


def report(db, realm, league, coin, hour=None):
    if hour is None:
        hour = latest_hour(db, realm, league)
    if hour is None:
        return None
    quote, alt = COINS[coin], COINS['D' if coin == 'C' else 'C']
    base = cached_hours(db, realm, league, hour-24*HOUR, hour, (quote,alt))
    base.update(cached_hours(db, realm, league, hour-168*HOUR, hour-168*HOUR, (quote,alt)))
    current = base.get(hour)
    if current is None:
        return None
    result = []
    for item in sorted({item for item, _ in current} - {quote}):
        bridge = alt if (item,quote) not in current and (item,alt) in current and item != alt else None
        obs = point(current,item,quote,bridge)
        previous = {lag: point(base.get(hour-lag*HOUR),item,quote,bridge) for lag in WINDOWS}
        samples = [point(base.get(hour-lag*HOUR),item,quote,bridge)['units'] for lag in range(1,25)]
        samples = [units for units in samples if units is not None]
        baseline = median(samples) if samples else None
        result.append(dict(item_id=item, quote_id=quote, quote=coin, category=category(item),
                           source_type='exchange_trade_converted' if bridge else 'exchange_trade',
                           unit_basis_quote=bridge or quote, **obs,
                           changes={lag: change(obs['price'], old['price']) for lag,old in previous.items()},
                           volume24_change=change(obs['units'],previous[24]['units']),
                           relative_volume=obs['units']/baseline if baseline and obs['units'] is not None else None,
                           observed_hours=len(samples)))
    return dict(hour=hour, items=sorted({row['item_id'] for row in result}), metrics=result)


def series(db, realm, league, item, quote, bridge, end, duration):
    if end is None:
        end = latest_hour(db, realm, league)
    if end is None:
        return []
    start = end - (duration - 1) * HOUR
    quotes = (quote,bridge) if bridge else (quote,)
    items = (item,bridge) if bridge else (item,)
    raw = cached_hours(db,realm,league,start,end,quotes,items)
    return [dict(hour=hour, **point(raw.get(hour),item,quote,bridge)) for hour in range(start,end+HOUR,HOUR)]
