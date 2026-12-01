"""Review immutable research events using explicit as-of outcome data."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import time

from analysis.engine import HORIZONS, evaluate, notify, train_candidate, write

CONTEXT = ('realm','league','item_id','quote_id')


def events(root):
    return [json.loads(p.read_text()) for p in sorted((root/'events').glob('*/*/*.json'))]


def backtest(records, market, cutoff):
    # Verification remains on the same public source and archive coordinate.
    series = {}
    for row in market:
        if row.get('source_type') != 'exchange_trade':
            continue
        key = (*(row[k] for k in CONTEXT),row['hour'])
        if key in series:
            raise ValueError('重複複驗行情')
        series[key] = row
    result = {}
    for horizon in HORIZONS:
        matched, missing = evaluate(records,series,cutoff,horizon)
        by_status = defaultdict(list)
        for row, actual, delta in matched:
            by_status[actual].append((row,delta))
        def balanced(direction):
            return (sum(sum(direction(row)==status for row,_ in rows)/len(rows)
                        for status,rows in by_status.items()) / len(by_status)) if by_status else None
        active = [r for r in records if r['as_of'] + horizon*3600 <= cutoff]
        result[horizon] = dict(duration_hours=horizon, mature=len(active), evaluated=len(matched),
                               missing_outcomes=missing, no_direction=len(active)-len(matched)-missing,
                               coverage=len(matched)/len(active) if active else None,
                               direction_balanced=balanced(lambda row:row['direction']),
                               flat_baseline_balanced=balanced(lambda row:'盤整'),
                               sample_by_direction={label:len(rows) for label,rows in by_status.items()})
    return dict(schema_version=1, cutoff=cutoff, model_outcomes=result)


def alerts(records, config, markers, now):
    result = []
    latest = {}
    for row in records:
        scope = '|'.join(row[key] for key in CONTEXT)
        if scope not in latest or row['as_of'] > latest[scope]['as_of']:
            latest[scope] = row
    for scope,row in latest.items():
        recent = abs(now-row['as_of']) < 4*3600
        # Only a repeatedly observed condition is eligible. A report without a
        # prior eligible event starts a new persistence streak.
        prior = [r for r in records if all(r.get(k)==row[k] for k in CONTEXT)
                 and 0 < row['as_of']-r['as_of'] <= 4*3600 and r['quality']=='ok']
        adverse = row['changes_pct'].get('1')
        trend = row['changes_pct'].get('4')
        same = any(p['direction']==row['direction'] for p in prior)
        inputs = row.get('signal_inputs',{})
        values = dict(id=scope, health=row['quality'] if recent else 'stale',
                      price_4h=trend, relative_volume=row['features'].get('volume'),
                      adoption_pp=inputs.get('adoption_pp'),listings_decline=inputs.get('listings_decline'),
                      related_materials=inputs.get('related_materials'),
                      reversal=abs(adverse) if adverse is not None and trend is not None and adverse*trend<0 else None,
                      adaptive_thresholds=row.get('adaptive_thresholds',{}),
                      persistence=2 if same else 1, evidence=row['source_refs'])
        for hit in notify(values,config,markers,now):
            markers[hit['id']]=now
            result.append(hit)
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,default=Path('analysis'))
    parser.add_argument('--as-of',type=int,default=int(time.time()))
    sub=parser.add_subparsers(dest='action',required=True)
    back=sub.add_parser('backtest')
    back.add_argument('series',type=Path)
    train=sub.add_parser('weights')
    train.add_argument('labels',type=Path)
    train.add_argument('--realm',required=True)
    train.add_argument('--league',required=True)
    train.add_argument('--patch',required=True)
    train.add_argument('--hour',type=int,choices=HORIZONS,required=True)
    alert=sub.add_parser('alerts')
    alert.add_argument('config',type=Path)
    alert.add_argument('private_state',type=Path)
    args=parser.parse_args()
    if args.action=='backtest':
        output=backtest(events(args.root),json.loads(args.series.read_text())['rows'],args.as_of)
    elif args.action=='weights':
        labels=json.loads(args.labels.read_text())['rows']
        scope=dict(realm=args.realm,league=args.league,patch=args.patch,horizon=args.hour)
        output=train_candidate([label for label in labels if all(label.get(k)==v for k,v in scope.items())],args.as_of)
        output['context']=scope
    else:
        config=json.loads(args.config.read_text())
        markers=json.loads(args.private_state.read_text()) if args.private_state.is_file() else {}
        markers={key:stamp for key,stamp in markers.items() if args.as_of-stamp<7*86400}
        output=alerts(events(args.root),config,markers,args.as_of)
        if config.get('enabled'):
            write(args.private_state,markers)
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':
    main()
