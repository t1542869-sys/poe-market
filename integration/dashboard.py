"""Loopback client adapter for public reports and user-authorized local stores."""
from contextlib import closing
import json
import os
from pathlib import Path
import time

from adoption.catalog import database, ingest, reports
from analysis.operations import alerts
from integration.reader import LICENSED_REPO, local_fixture, remote, report
from market_tools.ninja_series import open_series, view
from radar.monitor import connect, guide, guides_as_of, snapshots

ITEM_QUOTES={'C':'Metadata/Items/Currency/CurrencyRerollRare',
             'D':'Metadata/Items/Currency/CurrencyModValues'}


def private_root():
    root=Path(os.environ.get('POE_PRIVATE_ROOT',str(Path.home()/'.poe-analytics'))).expanduser().resolve()
    if any((p/'.git').is_file() or (p/'.git'/'HEAD').is_file() for p in (root,*root.parents)):
        raise ValueError('私人資料夾須在 Git 工作樹以外')
    return root


def runtime_state(root):
    path=root/'runtime-status.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def fetcher():
    root=os.environ.get('POE_REPORT_FIXTURE_ROOT')
    return local_fixture(root) if root else remote


def load(db, name, realm, league, query, repo=None, now=None):
    now=int(time.time()) if now is None else now
    repo=repo or LICENSED_REPO
    root=private_root()
    state=runtime_state(root)
    def public(path):
        return report(db,repo,path,fetcher(),now)

    if name=='market':
        requested=query.get('hour')
        index,status,received=public(f'market_index/{realm}/index.json')
        if requested:
            hour=int(requested)
            if hour<0 or hour%3600 or hour>=now//3600*3600:
                raise ValueError('請選擇已結束的 UTC 整點')
            path=f'market_index/{realm}/{hour}.json.gz'
        else:
            if not index or not index.get('latest'):
                return dict(status=status,rows=[],index=index)
            path='market_index/'+index['latest']['path']
        archive,archive_state,verified=public(path)
        if archive is None:
            return dict(status=archive_state, rows=[], index=index)
        if archive['realm']!=realm:
            raise ValueError('行情檔遊戲別不符')
        book=archive['leagues'].get(league)
        if book is None:
            return dict(status='league_unavailable',leagues=sorted(archive['leagues']),rows=[])
        offset=max(0,min(int(query.get('offset',0)),100_000))
        coin=query.get('coin','C')
        if coin not in ITEM_QUOTES:
            raise ValueError('未知計價幣')
        rows=[r for r in book['metrics'] if r['quote']==coin and query.get('search','').casefold() in r['item_id'].casefold()]
        rows.sort(key=lambda row:(row['quote_units'] is not None,row['quote_units'] or 0,row['units'] or 0),
                  reverse=True)
        return dict(status='stale' if status=='stale' or archive_state=='stale' else archive_state,
                    observed_at=archive['hour'],verified_at=verified,source=archive['source'],scenario=archive['scenario'],
                    categories=book['categories'],coverage=len(book['items']),items=book['items'],
                    rows=rows[offset:offset+50],total=len(rows),leagues=sorted(archive['leagues']))
    if name=='history':
        item=query.get('item','')
        quote=ITEM_QUOTES.get(query.get('coin','C'))
        if not item or len(item)>300 or quote is None:
            raise ValueError('道具或計價幣無效')
        points=[dict(hour=h,price=p,units=q,quote_units=v,source_origin=src) for h,p,q,v,src in db.execute("""
            SELECT hour,price,units,quote_units,price_origin FROM public_market.market
            WHERE realm=? AND league=? AND item=? AND quote=? ORDER BY hour DESC LIMIT 168
        """,(realm,league,item,quote))]
        return dict(status='ok' if points else 'not_cached',source_type='exchange_trade',rows=list(reversed(points)))
    if name=='estimates':
        path=root/'economy.sqlite3'
        if not path.is_file():
            return dict(status='not_configured',source_type='listing_estimate',rows=[],scopes=[])
        with closing(open_series(path)) as store:
            scopes=[json.loads(scope) for scope, in store.execute('SELECT scope FROM ninja_scope ORDER BY scope')
                    if json.loads(scope)[0]==realm]
            scope=next((s for s in scopes if s[1:]==[query.get('league_id'),query.get('category')]),None)
            if scope is None and scopes:
                scope=scopes[0]
            if scope is None:
                return dict(status='not_configured',rows=[],scopes=[])
            response=view(store,*scope,item_key=query.get('item_key'))
            return dict(response,scopes=scopes)
    if name=='adoption':
        path=root/'adoption.sqlite3'
        if not path.is_file():
            return dict(status='manual_or_unavailable',rows=[])
        with closing(database(path)) as store:
            return dict(status=state.get('adoption',{}).get('status','manual_import'),
                        rows=reports(store,realm,league,limit=100,as_of=now))
    if name=='radar':
        path=root/'radar.sqlite3'
        if not path.is_file():
            return dict(status='not_configured',videos=[],guides=[])
        with closing(connect(path)) as store:
            return dict(status=state.get('radar',{}).get('status','not_configured'),
                        videos=snapshots(store,now,realm),
                        guides=guides_as_of(store,realm,league,now,public_only=False))
    if name=='research':
        branch=root/'analysis'
        local=branch/'latest'/realm/'index.json'
        if local.is_file():
            def public(path):
                return report_private(branch,path,realm,now)
        target=query.get('event')
        if target:
            if not target.startswith(f'analysis/events/{realm}/'):
                raise ValueError('事件遊戲別不符')
            event,status,verified=public(target)
            if event and (event['realm']!=realm or event['league']!=league):
                raise ValueError('事件聯盟不符')
            return dict(status=status,event=event,verified_at=verified)
        index,status,verified=public(f'analysis/latest/{realm}/index.json')
        health,_,_=public('analysis/health.json')
        return dict(status=status,index=index,health=health,verified_at=verified,
                    notices=state.get('notices',[]))
    raise ValueError('未知模組')


def report_private(root, path, realm, now):
    from integration.reader import PATH, MAX_RAW, decoder
    if not PATH.fullmatch(path) or not path.startswith('analysis/'):
        raise ValueError('報告位置不在允許範圍')
    actual=(root/path.removeprefix('analysis/')).resolve()
    if not actual.is_relative_to(root.resolve()) or not actual.is_file():
        return None,'not_published',None
    with actual.open('rb') as stream:
        body=decoder(stream.read(MAX_RAW+1),path)
    if body.get('realm',realm)!=realm:
        raise ValueError('報告遊戲不符')
    return body,'private',now


def import_local(name, realm, league, payload):
    if not isinstance(payload,dict) or (payload.get('realm'),payload.get('league'))!=(realm,league):
        raise ValueError('樣本遊戲或聯盟須符合目前選擇')
    root=private_root()
    root.mkdir(parents=True,exist_ok=True)
    if name=='adoption':
        with closing(database(root/'adoption.sqlite3')) as store:
            return dict(status='imported' if ingest(store,payload) else 'unchanged')
    if name=='radar':
        with closing(connect(root/'radar.sqlite3')) as store:
            return dict(status='imported',id=guide(store,payload)['id'])
    raise ValueError('只接受合法玩家或攻略樣本')
