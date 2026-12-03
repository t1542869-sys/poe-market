"""Shared parser for the public GGG Currency Exchange hourly digests."""

import json
import urllib.request
from email.utils import parsedate_to_datetime
if __package__:
    from .safe_http import open_https, read_limited
else:
    from safe_http import open_https, read_limited

REALMS = ('poe1', 'poe2')
COINS = {'C': 'Metadata/Items/Currency/CurrencyRerollRare',
         'D': 'Metadata/Items/Currency/CurrencyModValues'}
HOUR = 3600
BLOCKED_CODES = (401, 403, 429)
API = 'https://web.poecdn.com/api/currency-exchange'
MARKET_LIMIT = 32_000_000
USER_AGENT = 'PoE-Analytics/0.2.2 (contact: https://github.com/t1542869-sys/poe-market/issues)'
METRICS = ('lowest_stock', 'highest_stock', 'lowest_ratio', 'highest_ratio')


class MissingHour(ValueError):
    """The upstream cursor skipped a requested hour."""


def fetch_hour(realm, hour):
    if realm not in REALMS:
        raise ValueError('Unknown realm')
    suffix = '/poe2' if realm == 'poe2' else ''
    req = urllib.request.Request(
        f'{API}{suffix}/{cursor(hour)}',
        headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'},
    )
    with open_https(req, 'web.poecdn.com', timeout=30) as response:
        return json.loads(read_limited(response, MARKET_LIMIT))


def retry_after(error, now):
    """Wait at least until the next hourly boundary after an access limit."""
    next_hour = (now // HOUR + 1) * HOUR
    value = error.headers.get('Retry-After')
    if not value:
        return next_hour
    try:
        deadline = now + int(value) if value.isdecimal() else int(parsedate_to_datetime(value).timestamp())
    except (ValueError, TypeError, OverflowError):
        return next_hour
    return max(next_hour, deadline)


def cursor(value):
    if type(value) is not int or value < 0 or value % HOUR:
        raise ValueError(f'Invalid hourly cursor: {value!r}')
    return value


def amounts(market, field, pair):
    values = market[field]
    if not isinstance(values, dict) or values.keys() != set(pair):
        raise ValueError(f'Invalid keys in {field}')
    if any(type(n) is not int or n < 0 or n >= 2**64 for n in values.values()):
        raise ValueError(f'Invalid quantity in {field}')
    return values


def validate_markets(markets):
    if not isinstance(markets, list):
        raise ValueError('Expected an array of markets')
    seen = set()
    rows = []
    for market in markets:
        pair = market['market_pair']
        league = market['league']
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(item, str) or not item for item in pair)
                or pair[0] == pair[1] or not isinstance(league, str) or not league):
            raise ValueError('Invalid market identity')
        identity = (league, *sorted(pair))
        if identity in seen:
            raise ValueError(f'Duplicate market in {league}: {pair}')
        seen.add(identity)
        volume = amounts(market, 'volume_traded', pair)
        if sum(n > 0 for n in volume.values()) == 1:
            raise ValueError(f'One-sided traded volume in {league}: {pair}')
        row = {'league': league, 'market_pair': pair, 'volume_traded': volume}
        if 'market_id' in market:
            if not isinstance(market['market_id'], str):
                raise ValueError('Invalid market_id')
            row['market_id'] = market['market_id']
        for field in METRICS:
            if field in market:
                row[field] = amounts(market, field, pair)
        rows.append(row)
    return rows


def normalize_hour(data, hour, completed_before):
    end = cursor(data['next_change_id'])
    markets = data['markets']
    if hour >= completed_before:
        raise ValueError(f'Hour {hour} has not ended')
    if end == hour and markets == []:
        return None
    if end > hour + HOUR:
        raise MissingHour(f'Missing hour {hour}; upstream cursor advanced to {end}')
    if end != hour + HOUR or end > completed_before:
        raise ValueError(f'Invalid cursor {hour} -> {end}')
    return {'next_change_id': end, 'markets': validate_markets(markets)}


def hour_status(markets):
    return 'trades' if any(any(row['volume_traded'].values()) for row in markets) else 'zero_trades'
