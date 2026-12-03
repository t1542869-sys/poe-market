"""Loopback client adapter for public reports and user-authorized local stores."""
from contextlib import closing
import json
import math
import os
import re
import time

from adoption.catalog import database, ingest, reports
from analysis.operations import alerts
from integration import prices
from integration.reader import LICENSED_REPO, decoder, local_fixture, remote, report
from local import item_catalog
from local.safe_http import read_limited
from local.storage_paths import prepare_directory, private_root
from market_tools.ninja_series import compact, open_series, view
from market_tools import client_view
from radar.monitor import connect, guide, guides_as_of, snapshots

ITEM_QUOTES={'C':'Metadata/Items/Currency/CurrencyRerollRare',
             'D':'Metadata/Items/Currency/CurrencyModValues'}


def runtime_state(root):
    path=root/'runtime-status.json'
    if not path.is_file():
        return {}
    with path.open('rb') as stream:
        return json.loads(read_limited(stream, 4_000_000))


def fetcher():
    root=os.environ.get('POE_REPORT_FIXTURE_ROOT')
    return local_fixture(root) if root else remote


def cached_health(db, repo, realm, state, now):
    results = []
    reports = [('交易所索引', f'market_index/{realm}/index.json')]
    if realm == 'poe1':
        reports.append(('公開供需研究', 'analysis/latest/poe1/index.json'))
    for label, path in reports:
        row = db.execute("""
            SELECT content,verified FROM public_market.report_objects WHERE repo=? AND path=?
        """, (repo, path)).fetchone()
        if row is None:
            results.append(dict(name=label, status='not_read'))
            continue
        report = decoder(row[0], path)
        hour = (report.get('latest') or {}).get('hour', (report.get('health') or {}).get('latest_hour'))
        status = report.get('status') or report.get('health', {}).get('status')
        if type(hour) is int and now - hour >= 5 * 3600:
            status = 'stale'
        results.append(dict(name=label, status=status, observed_at=hour, checked_at=row[1]))
    if realm == 'poe1':
        for name, label in [('economy', '獨立估價'), ('radar', 'Build Radar'), ('adoption', '合法樣本')]:
            worker = state.get(name, {})
            results.append(dict(name=label + '（本機排程）', status=worker.get('status', 'not_configured'),
                                checked_at=worker.get('checked_at')))
    return results


def equipment_cost(path, guide, realm, league, now):
    """Estimate the required equipment from explicit, exact same-league listing keys."""
    required = {(compact([claim['id'], claim.get('variant')]), compact(claim.get('slot'))): claim
                for claim in guide['claims'] if claim['role'] == 'required' and claim['kind'] in ('unique', 'rare')}
    prices = {key: [] for (key, _), claim in required.items()
              if claim['kind'] == 'unique' and type(claim.get('variant')) is dict}
    has_local_listings = path.is_file()
    if required and has_local_listings:
        with closing(open_series(path)) as store:
            for scope, stamp in store.execute(
                    'SELECT scope,observed FROM ninja_scope WHERE observed<=?', (now,)):
                if json.loads(scope)[:2] != [realm, league]:
                    continue
                for key in prices:
                    latest = store.execute("""
                        SELECT data FROM ninja_changes WHERE scope=? AND item_key=? AND observed<=?
                        ORDER BY observed DESC LIMIT 1
                    """, (scope, key, stamp)).fetchone()
                    if latest is None or latest[0] is None:
                        continue
                    raw = json.loads(latest[0])
                    price = raw.get('values', {}).get('chaosValue')
                    if type(price) in (int, float) and math.isfinite(price) and price >= 0:
                        prices[key].append((price, stamp, raw['name']))
    translations = item_catalog.unique_names(realm, path.parent)
    rows = []
    for (key, _), claim in required.items():
        matches = prices.get(key, [])
        price, stamp, name = matches[0] if len(matches) == 1 else (None, None, None)
        if price is not None:
            state = 'priced'
        elif not has_local_listings:
            state = 'no_local_listings'
        elif claim['kind'] == 'rare':
            state = 'rare_profile_unavailable'
        elif len(matches) > 1:
            state = 'ambiguous'
        elif claim.get('variant') is None:
            state = 'unspecified_variant'
        else:
            state = 'no_exact_listing'
        rows.append(dict(item=claim['id'], slot=claim.get('slot'), variant=claim.get('variant'),
                         name=name, name_zh=translations.get(name),
                         price=price, observed_at=stamp, state=state))
    known = [row['price'] for row in rows if row['price'] is not None]
    return dict(rows=rows, coverage=len(known), total=len(rows), subtotal=sum(known) if known else None,
                source_type='listing_estimate', quote='C')


def load(db, name, realm, league, query, repo=None, now=None):
    now=int(time.time()) if now is None else now
    direct_local = not repo
    repo=repo or LICENSED_REPO
    root=private_root()
    def public(path):
        return report(db,repo,path,fetcher(),now)

    if name == 'price':
        return prices.quote(db, root/'economy.sqlite3', realm, league, query, now)

    if name=='health':
        return dict(rows=cached_health(db,repo,realm,runtime_state(root),now))

    if name=='market':
        requested = query.get('hour')
        hour = int(requested) if requested else None
        coin = query.get('coin','C')
        if coin not in ITEM_QUOTES:
            raise ValueError('未知計價幣')
        if hour is not None and (hour<0 or hour%3600 or hour>=now//3600*3600):
            raise ValueError('請選擇已結束的 UTC 整點')
        archive, archive_state, verified, index = None, 'not_published', None, None
        book = client_view.report(db,realm,league,coin,hour) if direct_local else None
        if book is not None:
            archive_state, hour = 'ok', book['hour']
        else:
            index,status,received=public(f'market_index/{realm}/index.json')
            latest = (index or {}).get('latest')
            local_hour = client_view.latest_hour(db,realm,league) if hour is None else None
            if local_hour is not None and (not latest or local_hour > latest['hour']):
                book = client_view.report(db,realm,league,coin,local_hour)
                hour, archive_state = local_hour, 'cached'
            else:
                if hour is None and not latest:
                    return dict(status=status,rows=[],index=index)
                path=(f'market_index/{realm}/{hour}.json.gz' if hour is not None
                      else 'market_index/'+latest['path'])
                archive,archive_state,verified=public(path)
                if archive is None:
                    book = client_view.report(db,realm,league,coin,hour)
                    if book is None:
                        return dict(status=archive_state, rows=[], index=index)
                    hour, archive_state = book['hour'], 'cached'
                else:
                    if archive['realm']!=realm:
                        raise ValueError('行情檔遊戲別不符')
                    hour, book = archive['hour'], archive['leagues'].get(league)
                    if book is None:
                        return dict(status='league_unavailable',leagues=sorted(archive['leagues']),rows=[])
                    if status == 'stale':
                        archive_state = 'stale'
        watch = json.loads(query.get('watch', '[]'))
        if (not isinstance(watch, list) or len(watch)>30
                or any(not isinstance(item, str) or not 0 < len(item) <= 300 for item in watch)):
            raise ValueError('自選資料格式不符')
        metrics = [row for row in book['metrics'] if row['quote']==coin]
        watched = set(watch)
        changes = [row for row in metrics if row['item_id'] in watched]
        if query.get('summary') == '1':
            def four_hour_change(row):
                return row['changes'].get(4, row['changes'].get('4'))

            direct = [row for row in metrics if row['state'] == 'trades' and four_hour_change(row) is not None]
            direct.sort(key=lambda row: (-abs(four_hour_change(row)), row['item_id']))
            return dict(status=archive_state, observed_at=hour, movers=direct[:3], watch_rows=changes)
        try:
            names = item_catalog.names(realm, root)
        except (OSError, ValueError):
            names = item_catalog.builtin(realm)
        search = query.get('search','')[:100]
        category = query.get('category','')
        trade_state = query.get('trade_state', '')
        if trade_state not in ('', 'trades', 'converted', 'zero_trades'):
            raise ValueError('未知的行情口徑')
        rows = [row for row in metrics if item_catalog.matches(names,row['item_id'],search)
                and (not category or row['category']==category)
                and (not trade_state or row['state'] == trade_state)
                and (query.get('only_watch') != '1' or row['item_id'] in watched)]
        sort = query.get('sort','amount')
        metric = {'amount':'quote_units','volume':'units','price':'price','relative':'relative_volume'}.get(sort)
        if sort=='name':
            rows.sort(key=lambda row: (names.get(row['item_id'],{}).get('en',row['item_id']).casefold(), row['item_id']))
        else:
            if metric is None:
                raise ValueError('未知行情排序')
            rows.sort(key=lambda row: (row[metric] is not None, row[metric] or 0, row['item_id']),reverse=True)
        offset=max(0,min(int(query.get('offset',0)),100_000))
        return dict(status=archive_state, observed_at=hour, verified_at=verified,
                    source=archive.get('source') if archive else None,
                    scenario=archive.get('scenario') if archive else None,
                    categories=sorted({row['category'] for row in metrics}),coverage=len(book['items']),
                    items=book['items'],rows=rows[offset:offset+50],total=len(rows),
                    leagues=sorted(archive['leagues']) if archive else [league], watch_rows=changes)
    if name=='history':
        item=query.get('item','')
        quote=ITEM_QUOTES.get(query.get('coin','C'))
        bridge=ITEM_QUOTES.get(query.get('bridge',''))
        if not item or len(item)>300 or quote is None or bridge in (quote,item):
            raise ValueError('道具或計價幣無效')
        if 'duration' in query:
            duration=int(query['duration'])
            end=int(query['end'])
            if duration not in client_view.RANGES or end < 0 or end%3600 or end>=now//3600*3600:
                raise ValueError('圖表區間無效')
            points=client_view.series(db,realm,league,item,quote,bridge,end,duration)
            return dict(status='ok' if any(p['units'] is not None for p in points) else 'not_cached',
                        source_type='exchange_trade_converted' if bridge else 'exchange_trade', rows=points)
        points=[dict(hour=h,price=p,units=q,quote_units=v,source_origin=src) for h,p,q,v,src in db.execute(
            'SELECT hour,price,units,quote_units,price_origin FROM public_market.market '
            'WHERE realm=? AND league=? AND item=? AND quote=? ORDER BY hour DESC LIMIT 168',
            (realm,league,item,quote))]
        return dict(status='ok' if points else 'not_cached',source_type='exchange_trade',rows=list(reversed(points)))
    state=runtime_state(root)
    if name=='estimates':
        path=root/'economy.sqlite3'
        if not path.is_file():
            return dict(status='not_configured',source_type='listing_estimate',rows=[],scopes=[])
        with closing(open_series(path)) as store:
            scopes=[json.loads(scope) for scope, in store.execute('SELECT scope FROM ninja_scope ORDER BY scope')
                    if json.loads(scope)[:2]==[realm, league]]
            scope=next((s for s in scopes if s[1:]==[query.get('league_id'),query.get('category')]),None)
            if scope is None and scopes:
                scope=scopes[0]
            if scope is None:
                return dict(status='not_configured',rows=[],scopes=[])
            response=view(store,*scope,item_key=query.get('item_key'))
            if 'item_key' not in query and scope[2].startswith('Unique'):
                translations = item_catalog.unique_names(realm, root)
                for row in response['rows']:
                    row['name_zh'] = translations.get(row['name'])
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
            guides = guides_as_of(store,realm,league,now,public_only=False)
            if query.get('guide'):
                guide = next((row for row in guides if row['id'] == query['guide']), None)
                if guide is None:
                    raise ValueError('攻略未取得或遊戲／聯盟不符')
                result = equipment_cost(root/'economy.sqlite3', guide, realm, league, now)
                materials = sorted({claim['id'] for claim in guide['claims']
                                    if claim['kind'] == 'material' and item_catalog.valid_id(claim['id'])})
                result['materials'] = [
                    prices.quote(db, root/'economy.sqlite3', realm, league, {'item': item}, now)
                    for item in materials[:30]
                ]
                result['material_count'] = len(materials)
                return result
            return dict(status=state.get('radar',{}).get('status','not_configured'),
                        videos=snapshots(store,now,realm), guides=guides)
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
            if event and query.get('outcomes') == '1':
                ident = event['id']
                if not re.fullmatch('[a-f0-9]{24}', ident):
                    raise ValueError('事件識別碼格式無效')
                outcomes = []
                for horizon in (3, 6, 12, 24):
                    if now < event['as_of'] + horizon * 3600:
                        outcomes.append(dict(horizon=horizon, status='not_due'))
                        continue
                    result, outcome_status, _ = public(f'analysis/outcomes/{realm}/{ident}-{horizon}.json')
                    if result and result.get('forecast_id') != ident:
                        raise ValueError('回測結果與研究事件不符')
                    outcomes.append(dict(horizon=horizon, status=result['status'] if result else outcome_status,
                                         change=result.get('percent_change') if result else None,
                                         evaluated_at=result.get('evaluated_at') if result else None))
                return dict(outcomes=outcomes)
            return dict(status=status,event=event,verified_at=verified)
        index,status,verified=public(f'analysis/latest/{realm}/index.json')
        if query.get('summary') == '1':
            evidence = root/'adoption.sqlite3'
            adoption = []
            if evidence.is_file():
                with closing(database(evidence)) as store:
                    adoption = reports(store, realm, league, limit=3, as_of=now)
            events = [row for row in (index or {}).get('events', []) if row['league'] == league]
            return dict(status=status, as_of=(index or {}).get('as_of'), events=events[:3], adoption=adoption)
        health,_,_=public('analysis/health.json')
        return dict(status=status,index=index,health=health,verified_at=verified,
                    notices=state.get('notices',[]))
    raise ValueError('未知模組')


def report_private(root, path, realm, now):
    from integration.reader import PATH, MAX_RAW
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
    prepare_directory(root)
    if name=='adoption':
        with closing(database(root/'adoption.sqlite3')) as store:
            return dict(status='imported' if ingest(store,payload) else 'unchanged')
    if name=='radar':
        with closing(connect(root/'radar.sqlite3')) as store:
            return dict(status='imported',id=guide(store,payload)['id'])
    raise ValueError('只接受合法玩家或攻略樣本')
