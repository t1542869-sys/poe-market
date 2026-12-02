"""Deterministic public supply/demand research. No model service is called."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import tempfile
import time

from analysis.knowledge import explain, permitted
from local.market_data import MARKET_LIMIT
from local.safe_http import decompress_limited, read_limited

VERSION = 1
MODEL = 'market-evidence-v2'
REALMS = ('poe1', 'poe2')
RESEARCH_REALMS = ('poe1',)
C = 'Metadata/Items/Currency/CurrencyRerollRare'
D = 'Metadata/Items/Currency/CurrencyModValues'
HOUR = 3600
HORIZONS = [3, 6, 12, 24]
PRIOR = {'price': .5, 'volume': .5}
SIGNALS = ('price_4h', 'relative_volume', 'adoption_pp', 'listings_decline', 'related_materials', 'reversal')


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else encode(value).encode()).hexdigest()


def write(path, value, immutable=False):
    content = (encode(value) + '\n').encode()
    if path.exists():
        if path.read_bytes() == content:
            return
        if immutable:
            raise ValueError(f'已發布事件不可覆蓋 {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_hour(root, realm, hour, commit):
    path = root / realm / f'{hour}.json.gz'
    if not path.is_file():
        return None
    with path.open('rb') as stream:
        raw = read_limited(stream, MARKET_LIMIT)
    data = json.loads(decompress_limited(raw, MARKET_LIMIT))
    if data['next_change_id'] != hour + HOUR:
        raise ValueError('market cursor mismatch')
    pairs = {}
    for row in data['markets']:
        a, b = row['market_pair']
        volume = row['volume_traded']
        for item,quote in ((a,b),(b,a)):
            if quote not in (C,D):
                continue
            q,v = volume[item],volume[quote]
            if type(q) is not int or type(v) is not int or q<0 or v<0 or bool(q)!=bool(v):
                raise ValueError('invalid volume')
            pair=(row['league'],item,quote)
            if pair in pairs:
                raise ValueError('duplicate price series')
            pairs[pair]={'units':q,'quote_units':v,'price':v/q if q else None}
    ref = dict(source_type='exchange_trade', provider='GGG', raw_path=f'market/{realm}/{path.name}',
               raw_sha256=digest(raw), source_commit=commit, observed_at=hour, completed_at=hour+HOUR)
    return ref, pairs


def evidence_edges(rows, realm, league, as_of):
    edges = []
    for row in rows:
        if row.get('realm') != realm or row.get('league') != league or not 0 < row.get('observed_at', 0) <= as_of:
            continue
        source = row.get('source_url') or row.get('source') or ''
        if not source.startswith('https://'):
            continue
        if row.get('source_type') == 'authorized_guide':
            for claim in row.get('claims', []):
                if claim.get('id') and claim.get('evidence'):
                    edges.append(dict(build=row['build'], item_id=claim['id'], kind=claim['kind'],
                                      role=claim['role'], source=source, observed_at=row['observed_at'],
                                      patch=row.get('patch'), evidence=claim['evidence'],
                                      confidence=claim.get('confidence', 'unverified'), weight=None))
        elif row.get('source_type') == 'player_adoption':
            item = row.get('feature', {})
            if item.get('material') and row.get('denominator'):
                edges.append(dict(build=item['id'], item_id=item['material'], kind='material', role='unknown',
                                  source=source, observed_at=row['observed_at'], patch=row.get('patch'),
                                  evidence='樣本採用率', confidence='sample_proxy', weight=row['rate']))
    return sorted({encode(edge):edge for edge in edges}.values(), key=encode)


def linked(edges):
    index = {'by_item': {}, 'by_build': {}}
    for edge in edges:
        index['by_item'].setdefault(edge['item_id'], []).append(edge)
        index['by_build'].setdefault(edge['build'], []).append(edge)
    return index


def metrics(hours, pair, state, now, latest, weights=None):
    current = hours[0][1][pair]
    back = {lag: (data[1].get(pair, {'units':0, 'price':None}) if data else None)
            for lag, data in hours.items() if lag}
    observed = [x['units'] for lag, x in back.items() if lag <= 24 and x is not None]
    volume_base = median(observed) if observed else None
    relative = current['units'] / volume_base if volume_base else None
    price = current['price']
    changes = {}
    for lag in (1,4,24,168):
        old = back.get(lag)
        changes[str(lag)] = (price / old['price'] - 1) * 100 if price is not None and old and old['price'] else None
    ago = now - latest - HOUR
    health = ('source_not_ok' if state['status'] not in ('ok','waiting') else 'stale' if ago >= 4*HOUR else
              'low_liquidity' if current['units'] < 10 else 'insufficient_history' if len(observed) < 6 else
              'missing_features' if changes['4'] is None or relative is None else 'ok')
    activity = sum(unit > 0 for unit in observed)
    nonzero = sum(observed)
    liquidity = dict(observed_hours=len(observed), active_hours=activity,
                     active_ratio=activity/len(observed) if observed else None,
                     concentration=max(observed)/nonzero if nonzero else None,
                     quoted_depth=None, executable_spread=None)
    inputs = dict(price=changes['4'], volume=relative)
    adaptive = {'price_4h':None,'relative_volume':None}
    threshold_samples = [abs(x['price']/back[lag+4]['price']-1)*100 for lag,x in back.items()
                         if lag<=20 and x and x['price'] and back.get(lag+4) and back[lag+4]['price']]
    if threshold_samples:
        adaptive['price_4h']=max(5,median(threshold_samples)*2)
    if volume_base:
        adaptive['relative_volume']=max(1.5,1+median(abs(q-volume_base) for q in observed)/volume_base*2)
    if health != 'ok':
        return current,changes,volume_base,liquidity,health,inputs,None,'未知',None,adaptive
    sign=1 if changes['4']>0 else -1 if changes['4']<0 else 0
    model=dict(price=max(-1,min(1,changes['4']/20)),volume=sign*max(-1,min(1,(relative-1)/3)))
    weights=weights or PRIOR
    contributions={k:model[k]*weights[k] for k in model}
    score=math.fsum(contributions.values())
    floor=min(.65,max(.15,(adaptive['price_4h'] or 5)/25))
    direction='偏強' if score>=floor else '偏弱' if score<=-floor else '盤整'
    return current,changes,volume_base,liquidity,health,inputs,contributions,direction,model,adaptive


def notify(values, config, previous, now):
    """Local, opt-in alerts. Data holes and cooldown stop an alert before ranking."""
    if not config.get('enabled') or values['health'] != 'ok':
        return []
    key = values['id']
    if config.get('watchlist') and key not in config['watchlist']:
        return []
    if config.get('muted') or values.get('persistence', 0) < config.get('min_persistence', 2):
        return []
    budget = max(0, config.get('daily_limit', 10) - sum(now - at < 86400 for at in previous.values()))
    hits = []
    for field in SIGNALS:
        threshold = config.get('thresholds', {}).get(field)
        if config.get('adaptive'):
            threshold = values.get('adaptive_thresholds', {}).get(field, threshold)
        value = values.get(field)
        marker = key + ':' + field
        if (threshold is not None and value is not None and value >= threshold
                and now - previous.get(marker, -10**12) >= config.get('cooldown', 4*HOUR)):
            hits.append(dict(id=marker, signal=field, value=value, threshold=threshold, at=now,
                             evidence=values.get('evidence'), invalidates='資料品質下降或數值回落'))
    return hits[:budget]


def evaluate(records, series, cutoff, horizon):
    """As-of evaluation with no inferred labels for missing same-source prices."""
    accepted = []
    missing = 0
    for row in sorted(records, key=lambda r:r['as_of']):
        target_at = (row['as_of'] // HOUR + horizon - 1) * HOUR
        decision = row.get('forecasts',{}).get(str(horizon),{}).get('direction',row['direction'])
        if row['as_of'] + horizon * HOUR > cutoff or decision not in ('偏強','偏弱','盤整'):
            continue
        key = (row['realm'],row['league'],row['item_id'],row['quote_id'],target_at)
        target = series.get(key)
        if not target or target['published_at'] > cutoff or target['price'] is None or not row['price']:
            missing += 1
            continue
        delta = target['price']/row['price']-1
        actual = '偏強' if delta > .02 else '偏弱' if delta < -.02 else '盤整'
        accepted.append((dict(row,direction=decision), actual, delta))
    return accepted, missing


def train_candidate(labels, cutoff, embargo=HOUR, min_samples=30):
    """Bounded, shrunk candidate adjustment. Same-denominator chronological holdout."""
    eligible = sorted((x for x in labels if x['matured_at'] <= cutoff), key=lambda x:x['as_of'])
    if len(eligible) < 2 * min_samples:
        return dict(status='cold_start',weights=PRIOR,cutoff=cutoff,samples=len(eligible))
    split = len(eligible) * 3 // 4
    holdout = eligible[split:]
    train = [x for x in eligible[:split] if x['matured_at'] + embargo < holdout[0]['as_of']]
    if len(train) < min_samples or len(holdout) < 10:
        return dict(status='insufficient_holdout',weights=PRIOR,cutoff=cutoff,samples=len(train))
    def errors(items, w):
        return sum(abs(w*x['price_feature']+(1-w)*x['volume_feature']-x['target']) for x in items)/len(items)
    grid = [.4,.45,.5,.55,.6]
    chosen = min(grid,key=lambda w: errors(train,w)+abs(.5-w)*.1)
    if errors(holdout,chosen) >= errors(holdout,.5):
        return dict(status='rejected',weights=PRIOR,cutoff=cutoff,samples=len(train))
    return dict(status='validated_candidate',weights={'price':chosen,'volume':1-chosen},
                cutoff=cutoff,samples=len(train),holdout=len(holdout),rollback=PRIOR)


def forecast_range(models, realm, pair, patch, as_of, features, adaptive):
    league, _, quote = pair
    decisions = {}
    for horizon in HORIZONS:
        key = encode([realm,league,quote,patch or 'unknown',horizon])
        active = models.get(key)
        if active and active['activated_at'] > as_of:
            active = None
        weights = active['weights'] if active else PRIOR
        direction = '未知'
        if features is not None:
            score = math.fsum(features[name]*weight for name,weight in weights.items())
            floor = min(.65,max(.15,(adaptive['price_4h'] or 5)/25))
            direction = '偏強' if score>=floor else '偏弱' if score<=-floor else '盤整'
        decisions[str(horizon)] = dict(direction=direction,weight_id=active['id'] if active else None,
            weights=weights,status=active['status'] if active else 'cold_start')
    return decisions


def generate(root, out, as_of, commit, rows=(), limit=6, models=None, private=False, *, realms=REALMS):
    rows = [row for row in rows if permitted(row,as_of,private)]
    models = models or {}
    market = json.loads((root/'manifest.json').read_text())
    if market['version'] != 1:
        raise ValueError('unsupported market manifest')
    index_paths = {}
    for realm in realms:
        state = market['realms'][realm]
        latest = state.get('latest_hour')
        index_path = f'latest/{realm}/index.json'
        index_paths[realm] = index_path
        entries = []
        # Local backdated generation must not treat a newer publication as available.
        known = (latest is not None and state.get('last_success_at', as_of+1) <= as_of
                 and latest + HOUR <= as_of)
        health = dict(status=state['status'], last_success_at=state.get('last_success_at'),
                      latest_hour=latest, pending_hour=state.get('pending_hour'),
                      retry_at=market.get('retry_at'), as_of=as_of)
        if known:
            hours = {lag: load_hour(root,realm,latest-lag*HOUR,commit)
                     for lag in set(range(25))|{168}}
            if hours[0]:
                refs = [hour[0] for _,hour in sorted(hours.items()) if hour]
                snapshot_id = digest(refs)
                snapshot_path = f'sources/{realm}/{snapshot_id[:24]}.json'
                write(out/snapshot_path, dict(schema_version=VERSION,id=snapshot_id,refs=refs), immutable=True)
                candidates = []
                for pair in hours[0][1]:
                    league,item,quote=pair
                    published_patch=next((row.get('patch') for row in sorted(
                        rows,key=lambda r:r['available_at'],reverse=True)
                        if row.get('realm')==realm and row.get('league')==league and row.get('patch')),None)
                    context=encode([realm,league,quote,published_patch or 'unknown',3])
                    active = models.get(context)
                    if active and active['activated_at']>as_of:
                        active=None
                    weights=active['weights'] if active else PRIOR
                    observation=metrics(hours,pair,state,as_of,latest,weights)
                    current=observation[0]
                    contributions=observation[6]
                    priority=math.fsum(abs(v) for v in contributions.values()) if contributions else None
                    if current['units']:
                        candidates.append((pair,observation,priority,active,published_patch))
                candidates.sort(key=lambda v:(v[2] is not None,v[2] or 0,v[1][0]['quote_units']),reverse=True)
                for pair,obs,priority,active,patch in candidates[:limit]:
                    league,item,quote=pair
                    data,changes,base,liquid,condition,factors,contributions,direction,features,adaptive=obs
                    ident=digest([realm,league,item,quote,as_of,MODEL])[:24]
                    path=f'events/{realm}/{digest(league)[:12]}/{ident}.json'
                    forecasts=forecast_range(models,realm,pair,patch,as_of,features,adaptive)
                    derived=explain(rows,realm,league,item,direction,condition)
                    edges=linked(evidence_edges(rows,realm,league,as_of))['by_item'].get(item,[])
                    counter=['行情與樣本關聯只可作觀察線索']
                    hypotheses=derived['hypotheses']
                    related_ids={e.get('related_item_id') for e in derived['evidence'] if e.get('related_item_id')}
                    related=[]
                    for other in related_ids:
                        related_pair=(league,other,quote)
                        if related_pair in hours[0][1]:
                            other_obs=metrics(hours,related_pair,state,as_of,latest)
                            if other_obs[4]=='ok' and other_obs[1]['4'] is not None:
                                related.append(other_obs[1]['4'])
                    reversal=abs(changes['1']) if changes['1'] is not None and changes['4'] is not None and changes['1']*changes['4']<0 else None
                    signals=dict(price_4h=changes['4'],relative_volume=factors['volume'],
                                 adoption_pp=derived['adoption_pp'],listings_decline=derived['listings_decline'],
                                 related_materials=max(related,key=abs) if related else None,reversal=reversal)
                    event=dict(schema_version=VERSION,id=ident,realm=realm,league=league,item_id=item,
                               quote_id=quote,patch=patch,as_of=as_of,observed_at=latest,source_type='exchange_trade',
                               publication_snapshot=snapshot_id,source_snapshot=f'analysis/{snapshot_path}',
                               source_refs=[refs[0]],model_version=MODEL,weights=active['weights'] if active else PRIOR,
                               weight_id=active['id'] if active else None,
                               weight_state=active['status'] if active else 'cold_start',model_features=features,
                               season_state='未知' if condition!='ok' else
                                    '活躍度偏低' if liquid['active_ratio'] < .4 else '持續活躍',
                               price=data['price'],units={'item':data['units'],'quote':data['quote_units']},
                               changes_pct=changes,volume_baseline=base,baseline_window_hours=24,
                               features=factors,contributions=contributions,priority=priority,direction=direction,
                               quality=condition,liquidity=liquid,horizons_hours=HORIZONS,forecasts=forecasts,
                               support=derived['evidence'],relationship_edges=edges,counter_evidence=counter,
                               hypothesis=derived['hypothesis'],hypotheses=hypotheses,
                               research_state='有候選，待驗證' if hypotheses else '待研究',
                               observations_next=['查看同交易對量能及方向是否持續']+[h['observe'] for h in hypotheses],
                               conditions=['同源成交活躍且方向持續','樣本不足或方向反轉時重新評估'],
                               missing_sources=derived['missing'],signal_inputs=signals,adaptive_thresholds=adaptive,
                               ai={'status':'disabled','provider':None})
                    write(out/path,event,immutable=True)
                    entries.append(dict(id=ident,path=f'analysis/{path}',realm=realm,league=league,item_id=item,
                                        observed_at=latest,research_state=event['research_state'],quality=condition,priority=priority))
            else:
                health['status'] = 'missing_latest_file'
        else:
            health['status'] = 'not_available_as_of'
        write(out/index_path,dict(schema_version=VERSION,realm=realm,as_of=as_of,health=health,events=entries))
    write(out/'manifest.json',dict(schema_version=VERSION,model_version=MODEL,as_of=as_of,ai_enabled=False,
                                   indexes={realm:'analysis/'+path for realm,path in index_paths.items()}))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--market',type=Path,default=Path('market'))
    p.add_argument('--out',type=Path,default=Path('analysis'))
    p.add_argument('--source-commit',required=True)
    p.add_argument('--as-of',type=int,default=int(time.time()))
    p.add_argument('--evidence',action='append',type=Path,default=[])
    a = p.parse_args()
    evidence = [row for file in a.evidence for row in json.loads(file.read_text())['rows']]
    generate(a.market,a.out,a.as_of,a.source_commit,evidence,realms=RESEARCH_REALMS)


if __name__ == '__main__':
    main()
