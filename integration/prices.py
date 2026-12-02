"""Exact, read-only price quotations against the existing scoped market caches."""

from contextlib import closing
import json
from math import isfinite
import sqlite3

from local.market_data import COINS, HOUR
from market_tools.ninja_series import compact


def positive_volumes(values):
    return all(value is not None and value > 0 for value in values)


def market_quote(db, realm, league, item, coin, as_of):
    expected = as_of // HOUR * HOUR - HOUR
    hour = db.execute("""
        SELECT MAX(hour) FROM public_market.cached_hours WHERE realm=? AND hour<=?
    """, (realm, expected)).fetchone()[0]
    if hour is None:
        return dict(quality='missing_hour', observed_at=None, price=None)
    row = db.execute("""
        SELECT units,quote_units FROM public_market.market
        WHERE realm=? AND league=? AND hour=? AND item=? AND quote=?
    """, (realm, league, hour, item, COINS[coin])).fetchone()
    if row is None:
        return dict(quality='unreported', observed_at=hour, price=None)
    units, quote_units = row
    if not positive_volumes(row):
        quality = 'zero_trades' if units == quote_units == 0 else 'incomplete_volume'
        return dict(quality=quality, observed_at=hour, price=None, units=units, quote_units=quote_units)
    previous = db.execute("""
        SELECT m.units,m.quote_units FROM public_market.market m
        JOIN public_market.cached_hours h ON h.realm=m.realm AND h.hour=m.hour
        WHERE m.realm=? AND m.league=? AND m.hour=? AND m.item=? AND m.quote=?
    """, (realm, league, hour-24*HOUR, item, COINS[coin])).fetchone()
    price = quote_units / units
    change = (price / (previous[1] / previous[0]) - 1) * 100 if previous and positive_volumes(previous) else None
    return dict(quality='direct' if hour == expected else 'older_cached_hour', observed_at=hour,
                price=price, units=units, quote_units=quote_units, change24=change)


def listing_quote(path, realm, league, item, variant, coin, as_of):
    quotes = []
    key = compact([item, variant])
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            for scope, in db.execute('SELECT scope FROM ninja_scope'):
                if json.loads(scope)[:2] != [realm, league]:
                    continue
                # Scope metadata only tracks the latest fetch. Use the retained
                # variant record at the cutoff, including removal markers.
                row = db.execute("""
                    SELECT observed,data FROM ninja_changes WHERE scope=? AND item_key=? AND observed<=?
                    ORDER BY observed DESC LIMIT 1
                """, (scope, key, as_of)).fetchone()
                if row and row[1] is not None:
                    stamp, payload = row
                    price = json.loads(payload).get('values', {}).get({'C':'chaosValue','D':'divineValue'}[coin])
                    if type(price) in (int, float) and isfinite(price) and price >= 0:
                        quotes.append((price, stamp))
    if len(quotes) != 1:
        return dict(quality='ambiguous' if quotes else 'no_exact_listing', observed_at=None, price=None)
    return dict(quality='listing_estimate', observed_at=quotes[0][1], price=quotes[0][0])


def quote(db, path, realm, league, query, now):
    item, coin = query.get('item'), query.get('coin', 'C')
    source = query.get('source', 'exchange_trade')
    variant = json.loads(query.get('variant', 'null'))
    affixes = json.loads(query.get('affixes', '[]'))
    level = int(query['item_level']) if query.get('item_level') else None
    as_of = int(query.get('as_of', now))
    if (not item or len(item) > 300 or not league or coin not in COINS or
            source not in ('exchange_trade','listing_estimate') or not 0 < as_of <= now or
            variant is not None and type(variant) is not dict or
            not isinstance(affixes, list) or len(affixes) > 30 or
            level is not None and not 1 <= level <= 100):
        raise ValueError('道具、範圍、估價口徑或觀測時間無效')
    base = query.get('base')
    if base and len(base) > 300:
        raise ValueError('基底長度無效')
    if affixes or level is not None or base or query.get('kind') == 'rare':
        result = dict(quality='rare_profile_unavailable', observed_at=None, price=None)
    elif source == 'exchange_trade' and variant is None:
        result = market_quote(db, realm, league, item, coin, as_of)
    elif source == 'listing_estimate' and variant is not None:
        result = listing_quote(path, realm, league, item, variant, coin, as_of)
    else:
        result = dict(quality='variant_unavailable', observed_at=None, price=None)
    link = ('https://www.pathofexile.com/developer/docs/reference#currencyexchange'
            if source == 'exchange_trade' else 'https://poe.ninja/docs/api')
    return dict(realm=realm, league=league, item_id=item, variant=variant, affixes=affixes,
                item_level=level, base=base, quote=coin, as_of=as_of,
                source_type=source, source_url=link, **result)
