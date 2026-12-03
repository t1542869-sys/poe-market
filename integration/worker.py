"""One opt-in scheduler for sources requiring private durable storage."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time

from adoption.catalog import database, ingest, reports
from analysis.engine import RESEARCH_REALMS, write
from analysis.operations import alerts
from analysis.pipeline import cycle, read_json
from integration.dashboard import private_root, runtime_state
from local.storage_paths import prepare_directory
from market_tools.ninja_series import due_scopes, open_series, view
from radar.monitor import connect, guides_as_of
from radar.schedule import tick


def load_config(root):
    file=root/'settings.json'
    return read_json(file) if file.is_file() else {}


def import_inbox(root, now, enabled):
    if not enabled:
        return dict(status='no_authorized_automatic_source',imported=0)
    inbox=root/'adoption-inbox'
    if not inbox.is_dir():
        return dict(status='awaiting_authorized_batch',imported=0)
    count=skipped=0
    with closing(database(root/'adoption.sqlite3')) as store:
        for file in sorted(inbox.glob('*.json'))[:100]:
            if file.is_symlink() or file.stat().st_size>2_000_000:
                skipped+=1
                continue
            try:
                payload=read_json(file)
                if payload.get('batch_approved') is not True:
                    skipped+=1
                    continue
                count+=ingest(store,payload,received=now)
            except (ValueError,KeyError,TypeError):
                skipped+=1
    return dict(status='authorized_inbox',imported=count,rejected=skipped)


def listing_evidence(store, mappings, now):
    result=[]
    for mapping in mappings[:200]:
        realm,league,kind=mapping['realm'],mapping['league_id'],mapping['category']
        observations=view(store,realm,league,kind,mapping['item_key'],since=now-86400,limit=2)
        recent=observations['rows']
        if not recent or recent[0]['value'] is None or observations['status'] not in ('ok','unchanged'):
            continue
        row=recent[0]['value']
        earlier=(recent[1]['value'] or {}) if len(recent)>1 else {}
        current,count=row.get('listing_count'),earlier.get('listing_count')
        decline=100*(count-current)/count if type(count) is int and count>0 and type(current) is int else None
        result.append(dict(realm=realm,league=mapping['market_league'],ggg_item_id=mapping['ggg_item_id'],
                           source_type='listing_estimate',source_url=observations['source_url'],
                           observed_at=recent[0]['observed_at'],available_at=recent[0]['observed_at'],
                           listing_count=current,listing_decline_pct=decline,
                           values=row['values'],unit_basis=row.get('primary_currency'),
                           public_aggregation_allowed=False))
    return result


def evidence(root,config,now):
    rows=[]
    adoption=root/'adoption.sqlite3'
    if adoption.is_file():
        with closing(database(adoption)) as store:
            scopes={(parsed['realm'],parsed['league']) for (raw,) in store.execute(
                'SELECT DISTINCT cohort FROM adoption') for parsed in (json.loads(raw),)}
            for realm,league in sorted(scopes):
                rows.extend(reports(store,realm,league,public=True,as_of=now))
    radar=root/'radar.sqlite3'
    if radar.is_file():
        with closing(connect(radar)) as store:
            for realm,league in store.execute('SELECT DISTINCT realm,league FROM guides WHERE permitted'):
                rows.extend(guides_as_of(store,realm,league,now,public_only=True))
    quotes=root/'economy.sqlite3'
    if quotes.is_file():
        with closing(open_series(quotes)) as store:
            rows.extend(listing_evidence(store,config.get('verified_item_mappings',[]),now))
    return rows


def due(state, phase, now, interval):
    return now//interval != state.get(phase,{}).get('slot')


def remember(state, name, now, interval, operation):
    if not due(state,name,now,interval):
        return
    try:
        value=operation()
    except (ValueError,OSError,KeyError,TypeError,sqlite3.DatabaseError) as error:
        value=dict(status='error',error_type=type(error).__name__)
    state[name]=dict(value,slot=now//interval,checked_at=now)


def run(root, market, source_commit, now, youtube_key=None):
    prepare_directory(root)
    config=load_config(root)
    with closing(sqlite3.connect(root/'worker-lock.sqlite3',timeout=1)) as lock:
        try:
            lock.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError:
            return {'status':'busy'}
        state=runtime_state(root)
        def economy():
            scopes=config.get('economy',[])
            if not scopes:
                return dict(status='not_configured')
            with closing(open_series(root/'economy.sqlite3')) as store:
                result=due_scopes(store,scopes,now)
            return dict(status='attempted',scopes=result)

        remember(state,'economy',now,3600,economy)
        remember(state,'radar',now,10800,lambda:tick(root,config.get('radar',{}),now,youtube_key))
        remember(state,'adoption',now,21600,lambda:import_inbox(root,now,config.get('adoption_inbox') is True))

        def research():
            if not config.get('private_research'):
                return dict(status='not_configured')
            out=root/'analysis'
            result=cycle(market,out,now,source_commit,evidence(root,config,now),private=True)
            current=[]
            for realm in RESEARCH_REALMS:
                data=read_json(out/'latest'/realm/'index.json')
                current.extend(row['path'] for row in data['events'])
            prefixes=tuple(f'analysis/events/{realm}/' for realm in RESEARCH_REALMS)
            prior=[path for path in state.get('current_research_paths', []) if path.startswith(prefixes)]
            records=[read_json(out/path.removeprefix('analysis/')) for path in dict.fromkeys(prior+current)]
            markers={key:stamp for key,stamp in state.get('markers',{}).items() if now-stamp<7*86400}
            state['notices']=alerts(records,config.get('alerts',{}),markers,now)
            state['markers']=markers
            state['current_research_paths']=current
            return dict(status='ok',as_of=result['as_of'])
        remember(state,'research',now,10800,research)
        write(root/'runtime-status.json',state)
        lock.commit()
        return {phase:state[phase]['status'] for phase in ('economy','radar','adoption','research')}


if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument('--market',type=Path,default=Path('market'))
    p.add_argument('--source-commit',required=True)
    p.add_argument('--loop',action='store_true')
    args=p.parse_args()
    while True:
        print(json.dumps(run(private_root(),args.market,args.source_commit,int(time.time()),
                             os.environ.get('YOUTUBE_API_KEY')),ensure_ascii=False),flush=True)
        if not args.loop:
            break
        time.sleep(60)
