"""As-of outcome settlement and daily bounded model promotion / rollback."""
import json
import math
from pathlib import Path

from analysis.engine import HOUR, PRIOR, digest, write, load_hour

DAY = 24*HOUR
HORIZONS = (3,6,12,24)


def key(row, horizon=3):
    return json.dumps([row['realm'],row['league'],row['quote_id'],row.get('patch') or 'unknown',horizon],
                      ensure_ascii=False,separators=(',',':'))


def empty():
    return dict(schema_version=1,active={},labels={},pending={},last_evaluation_day=None)


def read_state(path):
    return json.loads(path.read_text()) if path.exists() else empty()


def register(state, event):
    features=event.get('model_features')
    if (event.get('quality')!='ok' or not isinstance(features,dict)
            or set(features)!=set(PRIOR) or any(type(v) not in (int,float) or not math.isfinite(v) for v in features.values())
            or not event.get('price')):
        return
    for horizon in HORIZONS:
        maturity = event['as_of']+horizon*HOUR
        test_hour = (event['as_of']//HOUR+horizon-1)*HOUR
        ident = f"{event['id']}:{horizon}"
        if ident in state['pending']:
            continue
        state['pending'][ident]=dict(realm=event['realm'],league=event['league'],item_id=event['item_id'],
                                      quote_id=event['quote_id'],as_of=event['as_of'],maturity=maturity,
                                      hour=test_hour,base=event['price'],scope=key(event,horizon),
                                      patch=event.get('patch'),features=features,
                                      model_id=event.get('forecasts',{}).get(str(horizon),{}).get('weight_id',
                                                                                              event.get('weight_id')),
                                      horizon=horizon,forecast_id=event['id'])


def settle(state, root, out, now, commit):
    manifest=json.loads((root/'manifest.json').read_text())
    hours={}
    for ident,row in sorted(state['pending'].copy().items()):
        if row['maturity'] > now:
            continue
        remote=manifest['realms'][row['realm']]
        hour_id=(row['realm'],row['hour'])
        known=(remote.get('last_success_at',now+1)<=now and row['hour']<remote['next']
               and row['hour']+HOUR<=now)
        if not known and now<row['maturity']+3*DAY:
            continue
        if known and hour_id not in hours:
            hours[hour_id]=load_hour(root,*hour_id,commit)
        latest=hours.get(hour_id)
        value=latest[1].get((row['league'],row['item_id'],row['quote_id'])) if latest else None
        price=value and value.get('price')
        outcome=dict(schema_version=1,id=ident,as_of=row['as_of'],horizon_hours=row['horizon'],
                     forecast_id=row['forecast_id'],evaluated_at=now,price=price,
                     status='settled' if price else 'unknown',source=latest[0] if latest else None,
                     percent_change=(price/row['base']-1)*100 if price else None)
        path=out/'outcomes'/row['realm']/f'{ident.replace(":","-")}.json'
        if path.is_file():
            saved=json.loads(path.read_text())
            if saved.get('id')!=ident or saved.get('forecast_id')!=row['forecast_id']:
                raise ValueError('既有回測結果與待處理項目不符')
            outcome=saved
            price=outcome['price']
        else:
            write(path,outcome,immutable=True)
        if price:
            target=max(-1,min(1,(price/row['base']-1)*5))
            label=dict(id=ident,as_of=row['as_of'],matured_at=outcome['evaluated_at'],features=row['features'],
                       target=target,model_id=row['model_id'],outcome='analysis/'+str(path.relative_to(out)))
            state['labels'].setdefault(row['scope'],[]).append(label)
        del state['pending'][ident]


def loss(rows, weights):
    return sum(abs(sum(r['features'][k]*v for k,v in weights.items())-r['target'])
               for r in rows)/len(rows)


def temporal_split(rows):
    pivot = rows[len(rows)*2//3]['as_of']
    train = [row for row in rows if row['matured_at'] + HOUR < pivot]
    holdout = [row for row in rows if row['as_of'] >= pivot]
    return pivot, train, holdout


def eligible_labels(cache, now):
    return sorted((row for row in cache if now-21*DAY <= row['as_of'] < row['matured_at'] <= now),
                  key=lambda row: (row['as_of'], row['id']))


def evaluate_daily(state, now, min_samples=30):
    day=now//DAY
    if state['last_evaluation_day'] == day:
        return []
    state['last_evaluation_day']=day
    changes=[]
    for scope, cache in sorted(state['labels'].items()):
        rows = eligible_labels(cache, now)
        state['labels'][scope]=rows
        incumbent=state['active'].get(scope)
        if incumbent:
            fresh=[r for r in rows if r['model_id']==incumbent['id'] and r['as_of']>incumbent['activated_at']]
            before=incumbent.get('fallback', PRIOR)
            if len(fresh)>=min_samples and loss(fresh,incumbent['weights'])>loss(fresh,before)+.02:
                outcome=dict(status='rolled_back',weights=before,fallback=PRIOR,activated_at=now,samples=len(fresh),
                             prior_id=incumbent['id'],reason='out_of_sample_degradation')
                changes.append(publish(state,scope,outcome))
                continue
        if len(rows)<2*min_samples:
            continue
        pivot, train, test = temporal_split(rows)
        if min(len(train),len(test))<min_samples:
            continue
        baseline=incumbent['weights'] if incumbent else PRIOR
        center=baseline['price']
        values=sorted({round(max(.25,min(.75,center+i*.05)),6) for i in (-2,-1,0,1,2)})
        weights=[{'price':v,'volume':1-v} for v in values]
        best=min(weights,key=lambda w:loss(train,w)+.04*abs(w['price']-.5))
        new_loss=loss(test,best)
        old_loss=loss(test,baseline)
        flat_loss=sum(abs(r['target']) for r in test)/len(test)
        if new_loss+.005>=min(old_loss,flat_loss):
            continue
        outcome=dict(status='validated',weights=best,fallback=baseline,activated_at=now,
                     prior_id=incumbent['id'] if incumbent else None,samples=len(train),
                     holdout=len(test),pivot=pivot,holdout_loss=new_loss,baseline_loss=old_loss,
                     flat_loss=flat_loss)
        changes.append(publish(state,scope,outcome))
    return changes


def publish(state,scope,outcome):
    report=dict(scope=scope,**outcome)
    report['id']=digest(report)[:20]
    state['active'][scope]=report
    return report
