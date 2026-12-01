"""Scheduled public inference and feedback; no AI provider or private source is required."""
import argparse
import json
from pathlib import Path
import time

from analysis.engine import HOUR, REALMS, generate, write
from analysis.feedback import evaluate_daily, read_state, register, settle
from analysis.knowledge import permitted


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


def cycle(market, out, now, commit, evidence=(), private=False, min_samples=30):
    state_path=out/'feedback.json'
    state=read_state(state_path)
    settle(state,market,out,now,commit)
    for model in evaluate_daily(state,now,min_samples=min_samples):
        write(out/'models'/f"{model['id']}.json",model,immutable=True)
    slot=now//(3*HOUR)
    if state.get('last_slot')!=slot:
        generate(market,out,now,commit,evidence,models=state['active'],private=private)
        summary={}
        for realm in REALMS:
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
    write(state_path,state)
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


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--market',type=Path,default=Path('market'))
    parser.add_argument('--out',type=Path,default=Path('analysis'))
    parser.add_argument('--approved',type=Path,default=Path('analysis/approved'))
    parser.add_argument('--source-commit',required=True)
    parser.add_argument('--if-due', action='store_true', help='Skip all research work in an already-published UTC slot')
    parser.add_argument('--as-of',type=int,default=int(time.time()))
    args=parser.parse_args()
    if args.if_due and read_state(args.out/'feedback.json').get('last_slot') == args.as_of//(3*HOUR):
        print('Research slot already published')
    else:
        cycle(args.market,args.out,args.as_of,args.source_commit,load_approved(args.approved,args.as_of))
