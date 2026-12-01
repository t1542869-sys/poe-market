"""Read-only strategy summaries made from the saved snapshot quantities."""

from collections import defaultdict
import json
from statistics import median, stdev

if __package__:
    from . import profit
else:
    import profit


def rate(net, seconds):
    return net * 3600 / seconds if seconds else None


def quantities(previous, current, flows):
    """Separate explicit consumables and transfers from observed inventory deltas."""
    net = {item: current[item]['units'] - row['units'] for item, row in previous.items()}
    inside = defaultdict(int)
    outside = defaultdict(int)
    for flow in flows:
        kind, item, units = flow['kind'], flow['item'], flow['units']
        if kind == 'in':
            net[item] -= units
        elif kind == 'out':
            net[item] += units
        elif kind == 'inside_cost':
            inside[item] += units
        elif kind == 'outside_cost':
            outside[item] += units
    # Inside costs are already reflected in inventory deltas. Add only for the
    # product breakdown, and deduct exclusively outside costs from net.
    products = {item: units + inside[item] for item, units in net.items() if units + inside[item] > 0}
    for item, units in outside.items():
        net[item] = net.get(item, 0) - units
    return net, products


def add_item(table, item, units, basis):
    row = table.setdefault(item, dict(units=0, priced_units=0, value=0, extreme=0, manual=False))
    row['units'] += units
    old = basis['value']
    if old is not None:
        row['priced_units'] += units
        row['value'] += units * old
        row['manual'] |= basis['source'] == 'manual'
    return row


def ranked(items, get_price, products=False):
    total = sum(row['value'] for row in items.values())
    results = []
    for item, row in sorted(items.items(), key=lambda entry: (-entry[1]['value'], entry[0]))[:10]:
        price = get_price(item)
        old = row['value'] / row['priced_units'] if row['priced_units'] == row['units'] else None
        now = price['value']
        results.append(dict(item=item, units=row['units'], historical_price=old, price=now,
                            historical_manual=row['manual'],
                            price_hour=min((leg['hour'] for leg in price['legs']), default=None),
                            price_source=price['source'],
                            change=(now / old - 1) * 100 if now is not None and old else None,
                            share=row['value'] / total if products and total and old is not None else None,
                            extreme=row['extreme']))
    return results


def summarize(db, realm, league, quote, now):
    if quote not in profit.COINS:
        raise ValueError('未知計價幣')
    league = profit.text(league)
    session_filter = (realm, league, quote)
    price_scope = dict(realm=realm, league=league, quote=quote)
    prices = {}

    def get_price(item):
        if item not in prices:
            prices[item] = profit.price_at(db, price_scope, item, now)
        return prices[item]

    groups = {}
    sessions = {}
    for row in db.execute("""
        SELECT * FROM profit_sessions WHERE realm=? AND league=? AND quote=? ORDER BY id
    """, session_filter):
        items = json.loads(row['items'])
        key = (row['strategy'], row['scope'], tuple(sorted(items.items())) if row['item_mode'] != 'stash' else (), tuple(sorted(json.loads(row['tabs']))), row['exilence_scope'])
        group = groups.setdefault(key, dict(strategy=row['strategy'], scope=row['scope'],
                                   item_count=len(items), sessions=0, maps=0,
                                   seconds=0, known_seconds=0, net=0, cost=0, cost_known=True,
                                   comparable_seconds=0, comparable_net=0, scenario_net=0,
                                   rates=[], products={}, expenses={}))
        group['sessions'] += 1
        group['seconds'] += row['elapsed']
        sessions[row['id']] = (row['elapsed'], row['state'], group)

    last = None
    rated_net = rated_seconds = 0
    for row in db.execute("""
        SELECT p.* FROM profit_snapshots p JOIN profit_sessions s ON s.id=p.session_id
        WHERE s.realm=? AND s.league=? AND s.quote=? ORDER BY p.session_id,p.id
    """, session_filter):
        sid = row['session_id']
        if last is None or last['session_id'] != sid:
            last, previous = row, profit.saved_items(db, row['id'])
            rated_net = rated_seconds = 0
            continue

        values = json.loads(row['valuation'])
        seconds = row['elapsed'] - last['elapsed']
        current = profit.saved_items(db, row['id'])
        if row['phase'] == last['phase'] and seconds > 0 and values['net'] is not None:
            elapsed, mode, group = sessions[sid]
            old_net = values['net']
            group['net'] += old_net
            group['known_seconds'] += seconds
            group['maps'] += row['maps']
            if values['inside_cost'] is None or values['outside_cost'] is None:
                group['cost_known'] = False
            else:
                group['cost'] += values['inside_cost'] + values['outside_cost']
            rated_net += old_net
            rated_seconds += seconds
            if mode == 'ended' and row['elapsed'] == elapsed and rated_seconds == elapsed:
                group['rates'].append(rate(rated_net, elapsed))

            if (previous.keys() != current.keys()
                    or any(entry['units'] is None for rows in (previous, current) for entry in rows.values())):
                last, previous = row, current
                continue
            flows = list(db.execute("""
                SELECT kind,item,units,price FROM profit_flows WHERE snapshot_id=?
            """, (row['id'],)))
            net, products = quantities(previous, current, flows)
            observed = []
            for item, units in products.items():
                basis = values.get('references', {}).get(item, previous[item]['price'])
                stats = add_item(group['products'], item, units, basis)
                if basis['value'] is not None and basis['value'] > 0:
                    observed.append((units * basis['value'], stats))
            if len(observed) >= 3:
                cutoff = 5 * median(value for value, _ in observed)
                for value, stats in observed:
                    stats['extreme'] += value >= cutoff
            for flow in flows:
                if flow['kind'] in ('inside_cost', 'outside_cost'):
                    add_item(group['expenses'], flow['item'], flow['units'], json.loads(flow['price']))

            priced = {item: get_price(item)['value'] for item in net if net[item] or item in products}
            for flow in flows:
                if flow['kind'] != 'internal':
                    priced[flow['item']] = get_price(flow['item'])['value']
            if all(price is not None for price in priced.values()):
                group['comparable_seconds'] += seconds
                group['comparable_net'] += old_net
                group['scenario_net'] += sum(net[item] * price for item, price in priced.items())
        last, previous = row, current

    results = []
    for group in groups.values():
        rates = group.pop('rates')
        group['rated_sessions'] = len(rates)
        group['median_rate'] = median(rates) if rates else None
        group['volatility'] = stdev(rates) if len(rates) > 1 else None
        group['historical_rate'] = rate(group['net'], group['known_seconds'])
        group['matched_rate'] = rate(group.pop('comparable_net'), group['comparable_seconds'])
        group['current_rate'] = rate(group.pop('scenario_net'), group['comparable_seconds'])
        if not group.pop('cost_known') or not group['known_seconds']:
            group['cost'] = None
        if not group['known_seconds']:
            group['net'] = None
        group['products'] = ranked(group['products'], get_price, products=True)
        group['expenses'] = ranked(group['expenses'], get_price)
        results.append(group)
    results.sort(key=lambda row: (-row['seconds'], row['strategy'], row['scope']))
    return dict(as_of=now, strategies=results)
