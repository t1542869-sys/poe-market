"""Scheduled public inference and feedback; no AI provider or private source is required."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import time

from analysis.engine import HOUR, RESEARCH_REALMS, generate, write
from analysis.feedback import evaluate_daily, read_state, register, settle
from analysis.knowledge import permitted
from market_tools.hourly import read_hour


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def load_approved(directory, now):
    if not directory.is_dir():
        return []
    rows=[]
    candidates=sorted(directory.glob('*.json'))
    if len(candidates)>100:
        raise ValueError('公開證據清單過大')
    for file in candidates:
        if file.is_symlink() or file.stat().st_size>2_000_000:
            raise ValueError('公開證據檔須為有界的一般檔案')
        data=read_json(file)
        if data.get('schema_version')!=1 or not isinstance(data.get('rows'),list):
            raise ValueError('不支援的證據契約')
        rows.extend(row for row in data['rows'] if permitted(row,now))
    return rows


def cycle(market, out, now, commit, evidence=(), private=False, min_samples=30,
          *, scheduled=False, fresh=True):
    state_path=out/'feedback.json'
    state=read_state(state_path)
    previous=deepcopy(state) if scheduled else None
    settle(state,market,out,now,commit)
    for model in evaluate_daily(state,now,min_samples=min_samples):
        write(out/'models'/f"{model['id']}.json",model,immutable=True)
    slot=now//(3*HOUR)
    if fresh and state.get('last_slot')!=slot:
        generate(market,out,now,commit,evidence,models=state['active'],private=private,realms=RESEARCH_REALMS)
        summary={}
        for realm in RESEARCH_REALMS:
            data=read_json(out/'latest'/realm/'index.json')
            alerts=[]
            for entry in data['events']:
                event=read_json(out/entry['path'].removeprefix('analysis/'))
                register(state,event)
                signals=event['signal_inputs']
                thresholds=event['adaptive_thresholds']
                if event['quality']=='ok':
                    hits={key:signals[key] for key,threshold in thresholds.items()
                          if threshold is not None and signals.get(key) is not None and signals[key]>=threshold}
                    if hits:
                        alerts.append(dict(event_id=event['id'],path=entry['path'],hits=hits,thresholds=thresholds))
            summary[realm]=alerts
        write(out/'signals.json',dict(schema_version=1,generated_at=now,signals=summary,
                                      delivery='local_opt_in'))
        state['last_slot']=slot
    if scheduled and state==previous:
        return None
    write(state_path,state)
    if not (out/'manifest.json').is_file():
        return {}
    result=read_json(out/'manifest.json')
    health=dict(schema_version=1,checked_at=now,pending=len(state['pending']),
                mature_labels=sum(len(rows) for rows in state['labels'].values()),
                active_models=[dict(scope=scope,path=f"analysis/models/{row['id']}.json",
                                    status=row['status']) for scope,row in sorted(state['active'].items())])
    write(out/'health.json',health)
    result['health_path']='analysis/health.json'
    result['signals_path']='analysis/signals.json'
    write(out/'manifest.json',result)
    return result


def scheduled_cycle(market, out, now, commit, approved=None):
    boundary=now//HOUR*HOUR
    manifest=read_json(market/'manifest.json')['realms']
    fresh=all(manifest[realm].get('latest_hour')==boundary-HOUR
              and manifest[realm]['next']==boundary
              and read_hour(market,realm,boundary-HOUR) is not None for realm in RESEARCH_REALMS)
    due=read_state(out/'feedback.json').get('last_slot')!=now//(3*HOUR)
    if not due:
        print('Research slot already published; checking due outcomes')
    elif not fresh:
        print('Research deferred: the latest complete PoE1 hour is not available')
    evidence=load_approved(approved or out/'approved',now) if due and fresh else ()
    return cycle(market,out,now,commit,evidence,scheduled=True,fresh=fresh) is not None


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--market',type=Path,default=Path('market'))
    parser.add_argument('--out',type=Path,default=Path('analysis'))
    parser.add_argument('--approved',type=Path,default=Path('analysis/approved'))
    parser.add_argument('--source-commit',required=True)
    parser.add_argument('--if-due', action='store_true', help='Generate only a new, current-data slot; settle outcomes every run')
    parser.add_argument('--as-of',type=int,default=int(time.time()))
    args=parser.parse_args()
    if args.if_due:
        scheduled_cycle(args.market,args.out,args.as_of,args.source_commit,args.approved)
    else:
        cycle(args.market,args.out,args.as_of,args.source_commit,load_approved(args.approved,args.as_of))
