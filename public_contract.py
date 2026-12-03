"""Field and type allowlists for the existing, generated public JSON formats."""

import json
import math
import re
from urllib.parse import urlsplit

from local.market_data import validate_markets
from market_tools.hourly import CATEGORIES, CURRENCY_PREFIXES


def matches(value, schema):
    if isinstance(schema, dict):
        required = {key for key in schema if not key.endswith('?')}
        allowed = {key.removesuffix('?') for key in schema}
        return (type(value) is dict and required <= value.keys() <= allowed
                and all(matches(data, schema[key] if key in required else schema[key + '?'])
                        for key, data in value.items()))
    if isinstance(schema, list):
        return type(value) is list and all(matches(entry, schema[0]) for entry in value)
    return schema(value)


def one_of(*choices):
    return lambda value: any(matches(value, choice) for choice in choices)


def literal(*choices):
    return lambda value: any(type(value) is type(choice) and value == choice for choice in choices)


def keyed(key_schema, value_schema):
    return lambda value: (type(value) is dict
                          and all(matches(key, key_schema) and matches(entry, value_schema)
                                  for key, entry in value.items()))


def pattern(expression):
    compiled = re.compile(expression)
    return lambda value: type(value) is str and len(value) <= 4096 and compiled.fullmatch(value) is not None


def nullable(schema):
    return one_of(literal(None), schema)


def number(value):
    return type(value) is int and value.bit_length() <= 128 or type(value) is float and math.isfinite(value)


def https_url(value):
    if not text(value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme == 'https' and bool(url.hostname) and url.username is None
    except ValueError:
        return False


text = pattern(r'[^\x00-\x1f\x7f]{1,4096}')
league = pattern(r'[^\x00-\x1f\x7f]{1,200}')
ggg_id = pattern(r'Metadata/Items/[A-Za-z0-9_./-]{1,510}')
count = lambda value: type(value) is int and 0 <= value < 2**64
timestamp = count
n = nullable(number)
t = nullable(timestamp)
realm = literal('poe1', 'poe2')
season_boards = literal('trades', 'zero_trades')
horizon = literal(3, 6, 12, 24)
sha1 = pattern(r'[0-9a-f]{40}')
sha256 = pattern(r'[0-9a-f]{64}')
event_id = pattern(r'[0-9a-f]{24}')
model_id = pattern(r'[0-9a-f]{20}')
forecast_id = pattern(r'[0-9a-f]{24}:(?:3|6|12|24)')
market_path = pattern(r'market/(?:poe1|poe2)/[0-9]{1,12}\.json\.gz')
event_path = pattern(r'analysis/events/(?:poe1|poe2)/[0-9a-f]{12}/[0-9a-f]{24}\.json')
model_path = pattern(r'analysis/models/[0-9a-f]{20}\.json')
outcome_path = pattern(r'analysis/outcomes/(?:poe1|poe2)/[0-9a-f]{24}-(?:3|6|12|24)\.json')
source_path = pattern(r'analysis/sources/(?:poe1|poe2)/[0-9a-f]{24}\.json')
category = literal(*set(CATEGORIES.values()) | set(CURRENCY_PREFIXES.values()) | {'其他'})
version = literal(1)


def per_realm(schema):
    return {'poe1': schema, 'poe2': schema}


def versioned(**fields):
    return {'schema_version': version, **fields}


def scope_key(value):
    if not text(value):
        return False
    try:
        fields = json.loads(value)
    except (ValueError, RecursionError):
        return False
    return (type(fields) is list and len(fields) == 5
            and all(matches(entry, spec) for entry, spec in zip(fields, (realm, league, ggg_id, text, horizon))))


PUBLIC_MARKET = literal('ok', 'waiting', 'backlog', 'missing', 'error', 'blocked', 'deferred')
MARKET_REALM = dict(first=timestamp, next=timestamp, checked_at=timestamp, status=PUBLIC_MARKET, **{
    'latest_hour?': timestamp, 'last_hour_status?': season_boards, 'last_success_at?': timestamp,
    'detail?': text, 'pending_hour?': timestamp,
})
EXECUTION = dict(event=literal('push', 'schedule', 'workflow_dispatch'), run_id=pattern(r'[0-9]{1,24}'),
                 checked_at=timestamp, **{'latest_due_slot_at?': timestamp})
MARKET_MANIFEST = dict(version=version, realms=per_realm(MARKET_REALM), **{
    'retry_at?': timestamp, 'last_execution?': EXECUTION, 'last_scheduled_execution?': EXECUTION,
})

CATEGORIES_COUNT = keyed(category, count)
OBSERVATION = literal('trades', 'zero_trades', 'missing', 'unavailable_path', 'converted')
CHANGES = {lag: n for lag in ('1', '4', '24', '168')}
EXCHANGE_LEG = dict(item_id=ggg_id, quote_id=ggg_id, state=OBSERVATION, price=n,
                    units=nullable(count), quote_units=nullable(count))
METRIC = dict(item_id=ggg_id, quote_id=ggg_id, quote=literal('C', 'D'), category=category,
              source_type=literal('exchange_trade', 'exchange_trade_converted'), unit_basis_quote=ggg_id,
              state=OBSERVATION, units=nullable(count), quote_units=nullable(count), price=n, changes=CHANGES,
              volume24_change=n, comparison_states={lag: OBSERVATION for lag in CHANGES},
              baseline_units=n, relative_volume=n, observed_hours=count, active_hours=count, direction=text,
              reason=nullable(text), **{'exchange_path?': [EXCHANGE_LEG]})
INDEX = versioned(source_type=literal('exchange_trade'), status=PUBLIC_MARKET, next=timestamp, missing_hour=t,
                  latest=nullable(dict(hour=timestamp, path=pattern(r'(?:poe1|poe2)/[0-9]{1,12}\.json\.gz'),
                                       coverage=keyed(league, CATEGORIES_COUNT))))
INDEX_HOUR = versioned(
    realm=realm, hour=timestamp,
    source=dict(type=literal('GGG Currency Exchange'), path=market_path, sha256=sha256, observed_hour=timestamp),
    leagues=keyed(league, dict(items=[ggg_id], categories=CATEGORIES_COUNT, metrics=[METRIC])),
    thresholds=dict(min_units=count, min_samples=count, baseline_hours=count),
    scenario=dict(candidate_cause=literal(None), status=text, next_hours=[count], observe=text,
                  alternatives=[text], invalidates=text),
)

MARKET_REF = dict(source_type=literal('exchange_trade'), provider=literal('GGG'), raw_path=market_path,
                  raw_sha256=sha256, source_commit=sha1, observed_at=timestamp, completed_at=timestamp)
PRIOR = dict(price=number, volume=number)
FEATURES = dict(price=n, volume=n)
SIGNALS = {field: n for field in ('price_4h', 'relative_volume', 'adoption_pp', 'listings_decline',
                                  'related_materials', 'reversal')}
THRESHOLDS = dict(price_4h=n, relative_volume=n)
QUALITY = literal('ok', 'stale', 'low_liquidity', 'missing_features', 'insufficient_history', 'source_not_ok')
MODEL_STATUS = literal('validated', 'rolled_back')
WEIGHT_STATE = literal('validated', 'rolled_back', 'cold_start')
DIRECTION = literal('偏強', '偏弱', '盤整', '未知')
PROOF = dict(url=https_url, observed_at=timestamp, available_at=timestamp,
             scope=dict(realm=realm, league=league, patch=nullable(text)), item_id=nullable(text))
SUPPORT = one_of(dict(PROOF, source_type=literal('authorized_guide'), related_item_id=nullable(text),
                      relation=literal('required', 'alternative', 'crafts', 'drop_supply'), evidence=text),
                 dict(PROOF, source_type=literal('player_adoption'), material=nullable(text),
                      denominator=count, sample=nullable(count), delta_pp=n))
HYPOTHESIS = dict(kind=text, description=text, support=[SUPPORT], counter=[text], observe=text, confidence=text)
EDGE = dict(build=text, item_id=text, kind=text, role=text, source=https_url, observed_at=timestamp,
            patch=nullable(text), evidence=text, confidence=text, weight=n)
MODEL = dict(scope=scope_key, weights=PRIOR, fallback=PRIOR, activated_at=timestamp,
             prior_id=nullable(model_id), samples=count, id=model_id)
MODEL = one_of(dict(MODEL, status=literal('validated'), holdout=count, pivot=timestamp,
                    holdout_loss=number, baseline_loss=number, flat_loss=number),
               dict(MODEL, status=literal('rolled_back'), reason=literal('out_of_sample_degradation')))
EVENT = versioned(
    id=event_id, realm=realm, league=league, item_id=ggg_id, quote_id=ggg_id, patch=nullable(text),
    as_of=timestamp, observed_at=timestamp, source_type=literal('exchange_trade'), publication_snapshot=sha256,
    source_snapshot=source_path, source_refs=[MARKET_REF], model_version=text, weights=PRIOR,
    weight_id=nullable(model_id), weight_state=WEIGHT_STATE, model_features=nullable(PRIOR), season_state=text,
    price=number, units=dict(item=count, quote=count), changes_pct=CHANGES, volume_baseline=n,
    baseline_window_hours=count, features=FEATURES, contributions=nullable(PRIOR), priority=n,
    direction=DIRECTION, quality=QUALITY, liquidity=dict(observed_hours=count, active_hours=count, active_ratio=n,
        concentration=n, quoted_depth=literal(None), executable_spread=literal(None)),
    horizons_hours=[horizon], forecasts={str(h): dict(direction=DIRECTION, weight_id=nullable(model_id),
        weights=PRIOR, status=WEIGHT_STATE) for h in (3, 6, 12, 24)},
    support=[SUPPORT], relationship_edges=[EDGE], counter_evidence=[text], hypothesis=nullable(HYPOTHESIS),
    hypotheses=[HYPOTHESIS], research_state=text, observations_next=[text], conditions=[text],
    missing_sources={f'{field}?': literal('no_scoped_authorized_observation')
                     for field in ('authorized_guide', 'listing_estimate', 'player_adoption')},
    signal_inputs=SIGNALS, adaptive_thresholds=THRESHOLDS, ai=dict(status=literal('disabled'), provider=literal(None)),
)
ANALYSIS_INDEX = versioned(
    realm=realm, as_of=timestamp,
    health=dict(status=one_of(PUBLIC_MARKET, literal('missing_latest_file', 'not_available_as_of')),
                last_success_at=t, latest_hour=t, pending_hour=t, retry_at=t, as_of=timestamp),
    events=[dict(id=event_id, path=event_path, realm=realm, league=league, item_id=ggg_id, observed_at=timestamp,
                 research_state=text, quality=QUALITY, priority=n)],
)
FEEDBACK = versioned(
    active=keyed(scope_key, MODEL), last_evaluation_day=t, **{'last_slot?': count},
    pending=keyed(forecast_id, dict(realm=realm, league=league, item_id=ggg_id, quote_id=ggg_id, as_of=timestamp,
        maturity=timestamp, hour=timestamp, base=number, scope=scope_key, patch=nullable(text), features=PRIOR,
        model_id=nullable(model_id), horizon=horizon, forecast_id=event_id)),
    labels=keyed(scope_key, [dict(id=forecast_id, as_of=timestamp, matured_at=timestamp, features=PRIOR,
        target=number, model_id=nullable(model_id), outcome=outcome_path)]),
)
REPORTS = {
    'manifest.json': versioned(model_version=text, as_of=timestamp, ai_enabled=literal(False),
                               indexes={'poe1': literal('analysis/latest/poe1/index.json'),
                                        'poe2?': literal('analysis/latest/poe2/index.json')},
                               **{'signals_path?': literal('analysis/signals.json'),
                                  'health_path?': literal('analysis/health.json')}),
    'health.json': versioned(checked_at=timestamp, pending=count, mature_labels=count,
                             active_models=[dict(scope=scope_key, path=model_path, status=MODEL_STATUS)]),
    'signals.json': versioned(generated_at=timestamp, delivery=literal('local_opt_in'),
                              signals={realm: [dict(event_id=event_id, path=event_path,
                                  hits={key + '?': number for key in THRESHOLDS}, thresholds=THRESHOLDS)]
                                  for realm in ('poe1', 'poe2?')}),
    'feedback.json': FEEDBACK,
    'latest': ANALYSIS_INDEX,
    'events': EVENT,
    'sources': versioned(id=sha256, refs=[MARKET_REF]),
    'outcomes': versioned(id=forecast_id, as_of=timestamp, horizon_hours=horizon, forecast_id=event_id,
                          evaluated_at=timestamp, price=n, status=literal('settled', 'unknown'),
                          source=nullable(MARKET_REF), percent_change=n),
    'models': MODEL,
}


def check(relative, data):
    group, family, *rest = relative.split('/')
    filename = rest[-1] if rest else family
    if group == 'market' and family != 'manifest.json':
        if (set(data) != {'next_change_id', 'markets'}
                or data['next_change_id'] != int(filename.split('.')[0]) + 3600
                or validate_markets(data['markets']) != data['markets']):
            raise ValueError('無效的官方成交資料')
        for row in data['markets']:
            if (not matches(row['league'], league) or not matches(row['market_pair'], [ggg_id])
                    or ('market_id' in row and row['market_id'] not in
                        ('|'.join(row['market_pair']), '|'.join(reversed(row['market_pair']))))):
                raise ValueError('無效的官方成交資料')
        return
    if group == 'market':
        schema = MARKET_MANIFEST
    elif group == 'market_index':
        schema = (versioned(realms=per_realm(INDEX)) if family == 'manifest.json' else
                  INDEX if filename == 'index.json' else INDEX_HOUR)
    else:
        schema = REPORTS[family]
    if not matches(data, schema):
        raise ValueError('公開資料含未核准欄位或型別')
    if family == 'models' and data['id'] != filename.removesuffix('.json'):
        raise ValueError('公開模型識別碼與檔名不符')
    path_realm = family if group == 'market_index' else rest[0] if rest else None
    if 'realm' in data and realm(path_realm) and data['realm'] != path_realm:
        raise ValueError('公開資料遊戲別與路徑不符')
    if group == 'market_index' and filename.endswith('.gz') and data['hour'] != int(filename.split('.')[0]):
        raise ValueError('公開資料小時與路徑不符')
