"""Local read-only PoE market analytics. Python 3.10+, no dependencies."""
import json, sqlite3, time, threading, urllib.request, urllib.parse, math, os, re, csv, io, sys, webbrowser, secrets
from contextlib import closing
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

if __package__:
    from . import market_data, profit, stash_oauth, public_cache, storage_paths, profit_insights, exilence, item_catalog, exilence_identity, exchange
    from .safe_http import decompress_limited, open_https, read_limited
else:
    import market_data
    import profit
    import public_cache
    import stash_oauth
    import storage_paths
    import profit_insights
    import exilence
    import item_catalog
    import exilence_identity
    import exchange
    from safe_http import decompress_limited, open_https, read_limited

ROOT=Path(__file__).resolve().parent
if (ROOT.parent/'integration'/'dashboard.py').is_file():
    sys.path.insert(0,str(ROOT.parent))
    from integration import dashboard
else:
    dashboard = None
DB=ROOT/'analytics.sqlite3'
EXILENCE = None
EXILENCE_STATUS = ''
EXILENCE_CONFIG = threading.Lock()
LOCK=threading.Lock()
CSRF = secrets.token_urlsafe(32)
PROFIT_ACTIVE = threading.Event()
PROFIT_STATE = threading.Lock()
REPORT_LOCK = threading.Lock()
STATUS={}
GITHUB_MANIFESTS = {}
ASSETS = {
    '/': ('index.html', 'text/html'),
    '/dashboard.css': ('dashboard.css', 'text/css'),
    **{f'/{name}.js': (f'{name}.js', 'text/javascript')
       for name in ('dashboard', 'profit', 'profit_report', 'modules', 'item_names', 'navigation', 'exchanges')},
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
       "img-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
HOUR = market_data.HOUR
DIRECT_SOURCE = 'GGG Currency Exchange'
STATUS_LABELS = {
    'ok': '已同步至最近完成的小時',
    'waiting': '等待 GGG 發布',
    'missing': '缺少時段',
    'backlog': '尚待補齊',
    'blocked': 'GGG 存取受限',
    'deferred': '因 GGG 存取受限而暫緩',
    'error': '更新失敗',
    'waiting_or_backlog': '等待發布或尚待補齊',
    'pending': '等待更新',
}

def db():
    c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    public_cache.attach(c, DB)
    return c

def init():
    with db() as c:
        if c.execute('PRAGMA user_version').fetchone()[0] == 0:
            c.executescript(public_cache.LEGACY_SCHEMA)
        c.executescript('''CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,realm TEXT,league TEXT,ts INTEGER,strategy TEXT,minutes REAL,maps INTEGER,loot REAL,cost REAL);
        CREATE TABLE IF NOT EXISTS builds(realm TEXT,league TEXT,day TEXT,build TEXT,item TEXT,affix TEXT,players INTEGER,sample INTEGER,PRIMARY KEY(realm,league,day,build,item,affix));
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT);''')
        if 'material' not in [r[1] for r in c.execute('PRAGMA table_info(builds)')]:c.execute("ALTER TABLE builds ADD COLUMN material TEXT DEFAULT ''")
        c.execute('PRAGMA main.secure_delete=ON')
        c.execute("DELETE FROM config WHERE key='stash_client_id'")
        c.commit()
        profit.migrate(c, int(time.time()))
        c.execute('CREATE INDEX IF NOT EXISTS profit_flows_snapshot ON profit_flows(snapshot_id)')
        public_cache.migrate(c, DB)
        profit.recover(c)

def config(k,default=''):
    with db() as c:
        r=c.execute('SELECT value FROM config WHERE key=?',(k,)).fetchone(); return r[0] if r else default

def save(k,v):
    with db() as c:c.execute('INSERT OR REPLACE INTO config VALUES(?,?)',(k,str(v)))

STASH = stash_oauth.StashOAuth(
    client_id=os.environ.get('POE_OAUTH_CLIENT_ID', ''),
    cooldown=lambda: int(config('stash_retry_at', 0)),
    set_cooldown=lambda deadline: save('stash_retry_at', deadline),
)


def market_source(repo):
    return f'GitHub {repo}（GGG Currency Exchange）' if repo else DIRECT_SOURCE


def progress_key(realm, repo):
    return f'market_progress:{repo}:{realm}'


def ingest(realm, hour, data, cursor_key=None, repo=''):
    markets = market_data.validate_markets(data['markets'])
    rows = []
    observed = int(time.time())
    origin = market_source(repo)
    for market in markets:
        a, b = market['market_pair']
        va, vb = (market['volume_traded'][item] for item in (a, b))
        league = market['league']
        rows.extend([
            (realm, league, hour, a, b, float(va), float(vb), vb / va if va else None, observed, origin),
            (realm, league, hour, b, a, float(vb), float(va), va / vb if vb else None, observed, origin),
        ])
    with db() as c:
        changes_before = c.total_changes
        c.executemany('''
            INSERT INTO market(realm,league,hour,item,quote,units,quote_units,price,observed_at,price_origin)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(realm,league,hour,item,quote) DO UPDATE SET
                units=excluded.units, quote_units=excluded.quote_units, price=excluded.price,
                observed_at=excluded.observed_at, price_origin=excluded.price_origin
            WHERE excluded.units != market.units OR excluded.quote_units != market.quote_units
               OR excluded.price IS NOT market.price OR market.observed_at IS NULL
        ''', rows)
        changed = c.total_changes != changes_before
        c.execute('INSERT OR REPLACE INTO public_market.cached_hours VALUES(?,?,?,?)',
                  (realm,hour,repo,observed))
        if cursor_key is not None:
            progress = dict(latest_hour=hour, last_success_at=int(time.time()),
                            last_hour_status=market_data.hour_status(markets))
            c.executemany('INSERT OR REPLACE INTO config VALUES(?,?)', [
                (cursor_key, str(hour + HOUR)),
                (progress_key(realm, repo), json.dumps(progress)),
            ])
    if changed:
        exchange.invalidate(DB, realm, hour)
        if hour == observed // HOUR * HOUR - HOUR:
            try:
                with db() as c:
                    exchange.prewarm(c, DB, realm, {row['league'] for row in markets}, hour)
            except sqlite3.Error:
                # Readers can retry the scan. Market ingestion is already committed.
                pass
    return len(rows)


def set_status(realm, repo, state, pending_hour=None, detail='', **fields):
    STATUS[(realm, repo)] = dict(state=state, pending_hour=pending_hour, detail=detail, **fields)


def describe_error(error):
    if isinstance(error, market_data.MissingHour):
        return 'missing'
    if isinstance(error, urllib.error.HTTPError):
        if error.code in (404, 410):
            return 'missing'
        if error.code in market_data.BLOCKED_CODES:
            return 'blocked'
    return 'error'


def fetch(realm):
    if realm not in market_data.REALMS:
        raise ValueError('realm')
    with LOCK:
        checked_at = int(time.time())
        boundary = checked_at // HOUR * HOUR
        cursor_key = 'cursor_' + realm
        hour = None
        retry_at = int(config('market_direct_retry_at', 0))
        if checked_at < retry_at:
            set_status(realm, '', 'deferred', retry_at=retry_at)
            return
        try:
            hour = market_data.cursor(int(config(cursor_key, boundary - 2 * HOUR)))
            for _ in range(6):
                if hour >= boundary:
                    break
                response = market_data.fetch_hour(realm, hour)
                payload = market_data.normalize_hour(response, hour, boundary)
                if payload is None:
                    set_status(realm, '', 'waiting', hour)
                    return
                ingest(realm, hour, payload, cursor_key)
                hour = payload['next_change_id']
                if hour < boundary:
                    time.sleep(1)
            set_status(realm, '', 'ok' if hour >= boundary else 'backlog',
                       hour if hour < boundary else None)
        except Exception as error:
            state = describe_error(error)
            fields = {}
            if state == 'blocked':
                fields['retry_at'] = market_data.retry_after(error, checked_at)
                save('market_direct_retry_at', fields['retry_at'])
            set_status(realm, '', state, hour, str(error), **fields)


def github_json(repo, path, compressed=False):
    if (not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo) or repo.endswith(('/.', '/..'))
            or not re.fullmatch(r'market/(?:manifest\.json|(?:poe1|poe2)/[0-9]{1,12}\.json\.gz)', path)):
        raise ValueError('雲端市場位置不在允許範圍')
    url = f'https://raw.githubusercontent.com/{repo}/main/{path}'
    headers = {'User-Agent': market_data.USER_AGENT}
    cached = GITHUB_MANIFESTS.get(repo) if path == 'market/manifest.json' else None
    if cached:
        headers['If-None-Match'] = cached[0]
    req = urllib.request.Request(url, headers=headers)
    limit = 32_000_000
    try:
        with open_https(req, 'raw.githubusercontent.com', timeout=35) as response:
            raw = read_limited(response, limit)
            etag = response.headers.get('ETag')
    except urllib.error.HTTPError as error:
        if error.code == 304 and cached:
            return cached[1]
        raise
    if compressed:
        raw = decompress_limited(raw, limit)
    data = json.loads(raw)
    if path == 'market/manifest.json' and etag:
        if len(GITHUB_MANIFESTS) >= 4 and repo not in GITHUB_MANIFESTS:
            GITHUB_MANIFESTS.pop(next(iter(GITHUB_MANIFESTS)))
        GITHUB_MANIFESTS[repo] = (etag, data)
    return data


def sync_cloud(realm):
    with LOCK:
        repo = config('cloud_repo')
        if not repo:
            return
        hour = None
        try:
            manifest = github_json(repo, 'market/manifest.json')
            if manifest['version'] != 1:
                raise ValueError('雲端資料版本不符')
            remote = manifest['realms'][realm]
            first = market_data.cursor(remote['first'])
            end = market_data.cursor(remote['next'])
            boundary = int(time.time()) // HOUR * HOUR
            if not first <= end <= boundary:
                raise ValueError('雲端資料時段超出範圍')
            cursor_key = f'cloud_cursor_{repo}_{realm}'
            floor = max(first, boundary - int(config('cache_days', public_cache.DEFAULT_DAYS)) * public_cache.DAY)
            hour = market_data.cursor(int(config(cursor_key, floor)))
            if hour < first:
                raise market_data.MissingHour('雲端歷史資料缺少尚未同步的時段')
            hour = max(hour, floor)
            for _ in range(48):
                if hour >= end:
                    break
                raw = github_json(repo, f'market/{realm}/{hour}.json.gz', True)
                payload = market_data.normalize_hour(raw, hour, boundary)
                if payload is None:
                    raise market_data.MissingHour('雲端清單列出的時段尚無完整資料')
                ingest(realm, hour, payload, cursor_key, repo)
                hour = payload['next_change_id']

            state = remote.get('status', 'pending')
            pending = remote.get('pending_hour')
            if hour < end:
                state, pending = 'backlog', hour
            elif hour > end:
                state, pending = 'error', end
            elif pending is None and end < boundary:
                pending = end
                if state == 'ok':
                    state = 'pending'
            detail = remote.get('detail', '')
            if hour > end:
                detail = '雲端清單落後於本機同步紀錄'
            set_status(realm, repo, state, pending, detail,
                       upstream_success_at=remote.get('last_success_at'),
                       upstream_checked_at=remote.get('checked_at'),
                       retry_at=manifest.get('retry_at'))
        except Exception as error:
            set_status(realm, repo, describe_error(error), hour, str(error))


def restore_cloud(realm, first, count, checked_at=None):
    """Refill only missing requested completed hours without rewinding the sync cursor."""
    first = market_data.cursor(first)
    count = profit.integer(count, 1, 168)
    if realm not in market_data.REALMS:
        raise ValueError('遊戲代號無效')
    repo = config('cloud_repo')
    if not repo:
        raise ValueError('請先設定公開市場 GitHub 儲存庫')
    now = int(time.time()) if checked_at is None else checked_at
    boundary = now // HOUR * HOUR
    with LOCK:
        manifest = github_json(repo, 'market/manifest.json')
        if manifest['version'] != 1:
            raise ValueError('雲端清單版本不符')
        remote = manifest['realms'][realm]
        published_first = market_data.cursor(remote['first'])
        published_end = market_data.cursor(remote['next'])
        with db() as c:
            days, _ = public_cache.settings(c)
        floor = max(published_first, boundary - days * public_cache.DAY)
        end = min(published_end, boundary)
        if first < floor or first + count * HOUR > end:
            raise ValueError('選取時段須在已發布歷史及目前快取保留期內')
        restored, cached, missing = [], [], []
        for hour in range(first, first + count * HOUR, HOUR):
            with db() as c:
                found = c.execute("""
                    UPDATE public_market.cached_hours SET accessed=? WHERE realm=? AND hour=? AND repo=?
                """, (now,realm,hour,repo)).rowcount
            if found:
                cached.append(hour)
                continue
            try:
                data = github_json(repo, f'market/{realm}/{hour}.json.gz', True)
                payload = market_data.normalize_hour(data, hour, boundary)
            except urllib.error.HTTPError as error:
                if error.code not in (404, 410):
                    raise
                payload = None
            if payload is None:
                missing.append(hour)
            else:
                ingest(realm, hour, payload, repo=repo)
                restored.append(hour)
        with db() as c:
            public_cache.prune(c, now)
        maintain_public_cache()
        return dict(restored=restored,cached=cached,missing=missing)


def maintain_public_cache(force=False):
    if PROFIT_ACTIVE.is_set():
        return
    with PROFIT_STATE, db() as c:
        if not PROFIT_ACTIVE.is_set():
            _, limit = public_cache.settings(c)
            page = c.execute('PRAGMA public_market.page_size').fetchone()[0]
            pages = c.execute('PRAGMA public_market.page_count').fetchone()[0]
            if force or page * pages > limit * 1024 * 1024:
                public_cache.reclaim(c)


def update(realm):
    if config('cloud_repo'):
        sync_cloud(realm)
    else:
        fetch(realm)


def worker():
    while True:
        for realm in market_data.REALMS:
            if config('enabled_' + realm) == '1':
                update(realm)
        with LOCK:
            with db() as c:
                public_cache.prune(c, int(time.time()))
            maintain_public_cache()
        time.sleep(max(1, (900 - time.time()) % HOUR))


def nonneg(x):
    x=float(x)
    if not math.isfinite(x) or x<0:raise ValueError('請輸入有限的非負數')
    return x

def data(realm,league,quote,item,include_history=True,include_series=True,view=''):
    with db() as c:
        leagues=[r[0] for r in c.execute('SELECT league FROM market WHERE realm=? UNION SELECT league FROM runs WHERE realm=? UNION SELECT league FROM builds WHERE realm=? UNION SELECT league FROM profit_sessions WHERE realm=? UNION SELECT league FROM profit_trades WHERE realm=? ORDER BY league',(realm,realm,realm,realm,realm))]
        if not league and leagues:league=leagues[0]
        p=(realm,league)
        full_market = view in ('', 'research')
        quotes=[r[0] for r in c.execute('SELECT quote FROM market WHERE realm=? AND league=? AND price > 0 GROUP BY quote ORDER BY COUNT(*) DESC LIMIT 150',p)] if full_market else []
        if quote not in quotes and quotes:quote=quotes[0]
        last=c.execute('SELECT MAX(hour) FROM market WHERE realm=? AND league=? AND price > 0',p).fetchone()[0] if full_market else None
        market=[];hist=[]
        if last is not None:
            for r in c.execute('SELECT * FROM market WHERE realm=? AND league=? AND quote=? AND hour=? AND price > 0 ORDER BY quote_units DESC',(*p,quote,last)):
                a=dict(r)
                for h in (1,4,24,168):
                    prev=c.execute('SELECT price,units FROM market WHERE realm=? AND league=? AND quote=? AND item=? AND hour=?',(*p,quote,r['item'],last-h*3600)).fetchone()
                    a['change'+str(h)]=(r['price']/prev[0]-1)*100 if prev and prev[0] else None
                    if h==24:a['volume24']=(r['units']/prev[1]-1)*100 if prev and prev[1]>0 else None
                market.append(a)
            if (not item or item not in [r['item'] for r in market]) and market:item=market[0]['item']
            if include_series:
                hist=[dict(r) for r in c.execute('SELECT hour,price,units FROM market WHERE realm=? AND league=? AND quote=? AND item=? ORDER BY hour DESC LIMIT 168',(*p,quote,item))][::-1]
        if view == 'profit':
            market = [dict(r) for r in c.execute(
                'SELECT DISTINCT item FROM market WHERE realm=? AND league=? AND hour=('
                'SELECT MAX(hour) FROM market WHERE realm=? AND league=?) AND price>0', (*p, *p))]
        summary = None
        if view == 'overview':
            latest = c.execute('''
                SELECT p.ts,p.valuation,s.quote FROM profit_snapshots p
                JOIN profit_sessions s ON p.session_id=s.id
                WHERE s.realm=? AND s.league=? ORDER BY p.ts DESC,p.id DESC LIMIT 1
            ''', p).fetchone()
            if latest:
                valuation = json.loads(latest['valuation'])
                summary = dict(ts=latest['ts'], quote=latest['quote'], net=valuation.get('net'))
            else:
                net = c.execute('SELECT SUM(loot-cost) FROM runs WHERE realm=? AND league=?', p).fetchone()[0]
                if net is not None:
                    summary = dict(net=net)
        runs=[dict(r) for r in c.execute('SELECT * FROM runs WHERE realm=? AND league=? ORDER BY ts DESC,id DESC',p)] if include_history and view in ('', 'profit') else []
        builds=[dict(r) for r in c.execute('SELECT * FROM builds WHERE realm=? AND league=? ORDER BY day DESC,build,item,affix',p)] if include_history and view in ('', 'research') else []
    for b in builds:
        prev=next((x for x in builds if x['day']<b['day'] and all(x[k]==b[k] for k in ('build','item','affix','material'))),None)
        b['delta_pp']=100*(b['players']/b['sample']-prev['players']/prev['sample']) if prev else None
        b['previous_day']=prev['day'] if prev else None
    repo = config('cloud_repo')
    feed = dict(STATUS.get((realm, repo), {}))
    feed.update(json.loads(config(progress_key(realm, repo), '{}')))
    feed['source'] = market_source(repo)
    expected = int(time.time()) // HOUR * HOUR - HOUR
    if feed.get('state') in (None, 'ok') and 'latest_hour' in feed:
        if feed['latest_hour'] < expected:
            feed.update(state='pending', pending_hour=feed['latest_hour'] + HOUR)
    feed['status'] = STATUS_LABELS.get(feed.get('state'), '尚未更新')
    if feed.get('state') is None and 'latest_hour' in feed:
        feed['status'] = '已保留上次同步資料'
    return dict(cloud_repo=repo, realm=realm, league=league, leagues=leagues, quotes=quotes,
                quote=quote, item=item, last=last, market=market, hist=hist, runs=runs,
                builds=builds, summary=summary, status=feed['status'], market_feed=feed,
                enabled=config('enabled_'+realm)=='1')

def refresh_profit_activity():
    with PROFIT_STATE, db() as c:
        if c.execute("SELECT 1 FROM profit_sessions WHERE state='running'").fetchone():
            PROFIT_ACTIVE.set()
        else:
            PROFIT_ACTIVE.clear()


def clock_worker():
    while True:
        PROFIT_ACTIVE.wait()
        with db() as c, profit.write(c):
            profit.advance(c, int(time.time()))
        refresh_profit_activity()
        time.sleep(5)


def try_automatic():
    with db() as c:
        candidate = profit.automatic_candidate(c, int(time.time()))
    if candidate is None:
        return
    epoch = STASH.connected_epoch()
    if epoch is None:
        return
    session, previous = candidate
    realm, league, sid = (session[name] for name in ('realm', 'league', 'id'))
    if realm != 'poe1':
        return
    try:
        def still_active():
            with db() as c:
                row = profit.session_row(c, sid, realm, league)
                return row['state'] == 'running' and row['revision'] == session['revision']

        counts = STASH.counts(realm, league, json.loads(session['tabs']),
                              json.loads(session['items']), still_active, epoch=epoch)
        values = {item: {'quantity': qty} for item, qty in counts.items()}
        with STASH.lock, db() as c:
            if STASH.connected_epoch() != epoch:
                return
            key = f'auto-{session["phase"]}-{previous}'
            profit.snapshot(c, realm, league, sid, key, {'values': values},
                            int(time.time()), 'auto', due_from=previous, revision=session['revision'])
    except (ValueError, KeyError, TypeError) as error:
        retry_at = max(int(time.time()) + 60, STASH.blocked_until())
        with db() as c:
            message = str(error) if isinstance(error, ValueError) else '倉庫回應格式不完整'
            profit.automatic_failure(c, sid, message, retry_at)


def stash_worker():
    while True:
        PROFIT_ACTIVE.wait()
        try_automatic()
        time.sleep(10)


def local_item_names(realm):
    return item_catalog.names(realm, storage_paths.private_root())


def market_item_ids(realm):
    with closing(db()) as c:
        cached = c.execute('SELECT DISTINCT item FROM public_market.market WHERE realm=?', (realm,))
        return set(item_catalog.bundled_ids(realm)) | {ident for ident, in cached}


def profit_action(action, realm, league, a):
    global EXILENCE, EXILENCE_STATUS
    at_ms = int(time.time() * 1000)
    now = at_ms // 1000
    if action in ('exilence_inspect', 'exilence_setup'):
        if realm != 'poe1' or not league or a.get('acknowledge_upload') is not True:
            raise ValueError('請選擇 PoE1 聯盟並確認對 Exilence 自身傳輸的同意')
        existing = EXILENCE
        selected_path = a.get('database') or (str(existing.path) if existing else '')
        if action == 'exilence_inspect':
            exilence.compression()
            profiles = exilence.discover(exilence.find_database(selected_path), league)
            return dict(profiles=profiles, saved_profile=existing.profile if existing else None,
                        saved_tabs=existing.tabs if existing else [],
                        saved_executable=str(existing.executable) if existing and existing.executable else '')
        with EXILENCE_CONFIG, db() as c:
            if c.execute("SELECT 1 FROM profit_sessions WHERE exilence_scope IS NOT NULL AND state<>'ended'").fetchone():
                raise ValueError('請先結束現有 Exilence 場次再更換來源')
            EXILENCE = exilence.setup(storage_paths.private_root(), selected_path, league,
                                      a.get('profile'), a.get('tabs'), a.get('executable'), EXILENCE)
            EXILENCE_STATUS = '來源設定已儲存，請等 Exilence 完成一次快照'
        return {}
    if action == 'timezone':
        zone = a['timezone']
        if not isinstance(zone, str) or not re.fullmatch(r'[A-Za-z_+-]+(?:/[A-Za-z0-9_+-]+){0,2}', zone):
            raise ValueError('請輸入有效的 IANA 時區，例如 Asia/Taipei')
        save('profit_timezone', zone)
        return {}
    if action == 'oauth_begin':
        return {'url': STASH.begin(realm)}
    if action == 'oauth_logout':
        if realm != 'poe1':
            raise ValueError('PoE2 請使用手動／CSV 快照')
        STASH.logout()
        return {}
    if action == 'stash_tabs':
        return {'tabs': STASH.list_tabs(realm, profit.text(league))}

    def from_exilence(items):
        if EXILENCE is None:
            raise ValueError('Exilence 唯讀來源尚未啟用')
        if items is not None:
            return EXILENCE.capture(realm, league, items, at_ms)
        catalogue = local_item_names(realm)
        exact = {ident: exilence.text_identity(row['identity']) for ident, row in catalogue.items()
                 if 'identity' in row}
        legacy_scope = {}
        for ident, row in item_catalog.builtin('poe1').items():
            en = row['en']
            legacy_scope[ident] = (en, en, 5, 0, '', False)
        reference = exilence_identity.load(storage_paths.private_root())
        return EXILENCE.capture(realm, league, None, at_ms, exact, reference, legacy_scope=legacy_scope)

    if action == 'exilence_mapping':
        return from_exilence(None).mapping

    with db() as c:
        if action == 'price':
            quote = a['quote']
            if quote not in profit.COINS:
                raise ValueError('未知計價幣')
            items = a['items']
            if not isinstance(items, list) or not 1 <= len(items) <= profit.MAX_ITEMS:
                raise ValueError('估價道具數超出上限')
            scope = dict(realm=realm, league=league, quote=quote)
            return {'prices': {item: profit.price_at(c, scope, item, now)
                               for item in {profit.item_id(raw) for raw in items}}}

        if action == 'start':
            if a.get('exilence') is True:
                if a.get('tabs') or realm != 'poe1':
                    raise ValueError('請只選 Exilence 快照來源')
                with EXILENCE_CONFIG:
                    capture = from_exilence(None if a.get('auto_items') is True else profit.parse_items(a['items']))
                    return {'session_id': profit.start(c, realm, league, a, now, capture=capture)}
            if a.get('tabs') and not STASH.status()['connected']:
                raise ValueError('請先完成 PoE1 倉庫授權')
            return {'session_id': profit.start(c, realm, league, a, now)}
        if action == 'trade':
            profit.trade(c, realm, league, a, now)
            return {}
        sid = profit.integer(a['session_id'], 1)
        if action in ('pause', 'resume', 'end'):
            session = profit.session_row(c, sid, realm, league)
            capture = (from_exilence(None if session['item_mode'] == 'stash' else json.loads(session['items']))
                       if action == 'resume' and session['state'] == 'paused' and session['exilence_scope'] else None)
            profit.transition(c, realm, league, sid, action, now, discard=a.get('discard', False), capture=capture)
        elif action == 'snapshot':
            key = profit.text(a['key'], 100)
            if key.startswith(('auto-', 'exilence-')):
                raise ValueError('快照識別碼無效')
            session = profit.session_row(c, sid, realm, league)
            if session['exilence_scope']:
                if session['state'] != 'running':
                    raise ValueError('請先繼續正在計時的場次')
                capture = from_exilence(None if session['item_mode'] == 'stash' else json.loads(session['items']))
                return {'snapshot_id': profit.snapshot(c, realm, league, sid, key, a, now,
                                                        'exilence', capture=capture)}
            source = 'csv' if 'csv' in a else 'manual'
            csv_values = None
            if source == 'csv' and session['item_mode'] == 'editable':
                csv_values = profit.csv_items(a['csv'], item_catalog.resolver(local_item_names(realm), profit.item_id))
            return {'snapshot_id': profit.snapshot(c, realm, league, sid, key, a, now, source,
                                                    csv_values=csv_values)}
        elif action == 'review':
            profit.review(c, realm, league, sid, profit.integer(a['snapshot_id'], 1), a)
        else:
            raise ValueError('未知收益操作')
    return {}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def valid_host(self):
        port = self.server.server_port
        hosts = self.headers.get_all('Host', [])
        return len(hosts) == 1 and hosts[0] in (f'127.0.0.1:{port}', f'localhost:{port}')

    def same_origin(self, require_origin=False):
        origins = self.headers.get_all('Origin', [])
        return ((origins == ['http://' + self.headers['Host']] or not origins and not require_origin)
                and self.headers.get('Sec-Fetch-Site') in (None, 'none', 'same-origin'))

    def log_request(self, code='-', size='-'):
        path = getattr(self, 'path', '').partition('?')[0]
        known = tuple(ASSETS) + ('/oauth/callback', '/data', '/profit', '/storage', '/modules', '/exchange')
        method = self.command if self.command in ('GET', 'POST') else '-'
        self.log_message('%s %s %s', method, path if path in known else '[local]', code)

    def log_error(self, *args):
        self.log_message('HTTP request error')

    def send_error(self, code, message=None, explain=None):
        self.reply({'error': 'HTTP 請求無效'}, code)

    def send_local(self, code, content_type, content, location=None):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-DNS-Prefetch-Control', 'off')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        if location is not None:
            self.send_header('Location', location)
        self.end_headers()
        self.wfile.write(content)

    def reply(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_local(code, 'application/json; charset=utf-8', body)

    def do_GET(self):
        if not self.valid_host():
            return self.reply({'error': '本機來源無效'}, 403)
        try:
            if not self.path.startswith('/') or self.path.startswith('//') or len(self.path) > 8192:
                raise ValueError
            url = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(url.query, max_num_fields=24)
        except ValueError:
            return self.reply({'error': '本機網址無效'}, 400)
        if url.path == '/oauth/callback':
            if (self.headers['Host'] != urllib.parse.urlsplit(stash_oauth.REDIRECT).netloc
                    or self.headers.get('Sec-Fetch-Mode') not in (None, 'navigate')
                    or self.headers.get('Sec-Fetch-Dest') not in (None, 'document')
                    or self.headers.get_all('Origin', []) not in ([], ['https://www.pathofexile.com'])):
                return self.reply({'error': '授權回呼來源無效'}, 403)
            try:
                if len(query.get('state', [])) != 1 or len(query.get('code', [])) > 1:
                    raise stash_oauth.StashError('授權回呼參數無效')
                STASH.callback(query['state'][0], '' if 'error' in query else query.get('code', [''])[0])
                self.send_local(303, 'text/plain; charset=utf-8', b'', location='/#profit')
            except stash_oauth.StashError as error:
                self.reply({'error': str(error)}, 400)
            return
        if not self.same_origin():
            return self.reply({'error': '本機來源無效'}, 403)
        if url.path in ASSETS:
            file, kind = ASSETS[url.path]
            return self.send_local(200, kind + '; charset=utf-8', (ROOT/file).read_bytes())
        realm = query.get('realm', ['poe1'])[0]
        league = query.get('league', [''])[0].strip()
        if realm not in market_data.REALMS:
            return self.reply({'error': '遊戲代號無效'}, 400)
        if url.path == '/data':
            return self.reply(dict(data(realm, league, query.get('quote', [''])[0],
                                        query.get('item', [''])[0], query.get('history') != ['0'],
                                        query.get('series') != ['0'], query.get('view', [''])[0]), csrf=CSRF))
        try:
            if url.path == '/item-names':
                result = {}
                try:
                    result['items'] = local_item_names(realm)
                except (ValueError, OSError):
                    result.update(items=item_catalog.builtin(realm), warning='本機名稱檔無法使用，請重新匯入')
                result['items'] = {ident: dict(zh=row['zh'], en=row['en'])
                                   for ident, row in result['items'].items() if item_catalog.bilingual(row)}
                return self.reply(result)
            if url.path == '/item-names/status':
                return self.reply(item_catalog.status(realm, storage_paths.private_root(), market_item_ids(realm)))
            if url.path == '/modules' and dashboard is not None:
                options = {key:values[0] for key,values in query.items()}
                with REPORT_LOCK, db() as c:
                    result=dashboard.load(c,options.get('name'),realm,league,options,config('cloud_repo'))
                    public_cache.prune(c,int(time.time()))
                return self.reply(result)
            if url.path == '/exchange':
                with db() as c:
                    return self.reply(exchange.load(c, DB, realm, league,
                                                    {k: v[0] for k, v in query.items()}, int(time.time())))
            if url.path == '/storage':
                with db() as c:
                    return self.reply(public_cache.usage(c, DB, int(time.time())))
            if url.path == '/profit':
                settings = dict(
                    csrf=CSRF, timezone=config('profit_timezone', 'Asia/Taipei'),
                    exilence=bool(EXILENCE and realm == 'poe1' and league == EXILENCE.league),
                    exilence_status=EXILENCE_STATUS if realm == 'poe1' else '',
                    stash=STASH.status() if realm == 'poe1' else dict(configured=False, connected=False, retry_at=0))
                if query.get('settings') == ['1']:
                    return self.reply(settings)
                with db() as c:
                    c.execute('BEGIN')
                    before = query.get('before', [None])[0]
                    cursor = tuple(map(int, before.split(','))) if before else None
                    if cursor and (len(cursor) != 2 or not all(-(2**63) < v < 2**63 for v in cursor)):
                        raise ValueError('分頁游標無效')
                    result = profit.view(c, realm, league, query.get('history') != ['0'], before=cursor,
                                         before_trade=profit.integer(query.get('before_trade', ['0'])[0]),
                                         limit=100)
                return self.reply(dict(result, **settings))
            if url.path == '/profit/insights':
                with db() as c:
                    c.execute('BEGIN')
                    result = profit_insights.summarize(
                        c, realm, league, query.get('coin', ['D'])[0], int(time.time()))
                return self.reply(result)
            if url.path == '/profit/snapshot':
                with db() as c:
                    result = profit.detail(c, realm, league, profit.integer(query.get('sid', [''])[0], 1),
                                           profit.integer(query.get('snapshot', [''])[0], 1))
                return self.reply(result)
        except ValueError as error:
            return self.reply({'error': str(error)}, 400)
        self.reply({'error': '找不到頁面'}, 404)

    def do_POST(self):
        csrf = self.headers.get('X-CSRF-Token', '')
        if (not self.valid_host() or not self.same_origin(require_origin=True)
                or not csrf.isascii() or not secrets.compare_digest(csrf, CSRF)):
            return self.reply({'error': '本機來源或 CSRF 驗證失敗，請重新整理頁面'}, 403)
        try:
            lengths = self.headers.get_all('Content-Length', [])
            if self.headers.get('Transfer-Encoding') or self.headers.get_content_type() != 'application/json':
                return self.reply({'error': '只接受本機 JSON 資料'}, 415)
            if len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,7}', lengths[0]):
                return self.reply({'error': '資料大小無效'}, 400)
            n = int(lengths[0])
            identity_import = self.path == '/profit/exilence_reference'
            limit = exilence_identity.MAX_REFERENCE if identity_import else 2_000_000
            if not 0 < n <= limit:
                return self.reply({'error': '資料大小無效'}, 413)
            if identity_import:
                reference = exilence_identity.install(storage_paths.private_root(), self.rfile.read(n))
                ids = item_catalog.bundled_ids('poe1')
                return self.reply(dict(eligible=reference.potential(ids), market_total=len(ids)))
            a=json.loads(self.rfile.read(n));realm=a['realm'];league=a.get('league','').strip()
            if realm not in ('poe1','poe2'):raise ValueError('realm')
            if self.path == '/item-names/import':
                result = item_catalog.install(realm, storage_paths.private_root(), a['english'],
                                              a['traditional'], market_item_ids(realm))
                return self.reply(result, 200 if result['saved'] else 422)
            if self.path == '/modules/import' and dashboard is not None:
                return self.reply(dashboard.import_local(a.get('name'),realm,league,a.get('payload')))
            if self.path == '/storage':
                with db() as c, profit.write(c):
                    days = profit.integer(a['days'], 1, 365)
                    mib = profit.integer(a['mib'], 16, 4096)
                    c.executemany('INSERT OR REPLACE INTO config VALUES(?,?)',
                                  [('cache_days', str(days)), ('cache_mib', str(mib))])
                    if a.get('clean') is True:
                        public_cache.prune(c, int(time.time()))
                if a.get('clean') is True:
                    with LOCK:
                        maintain_public_cache(force=True)
                return self.reply({'ok': True})
            if self.path == '/storage/restore':
                return self.reply(restore_cloud(realm, profit.integer(a['first']), a['count']))
            if self.path == '/storage/backup':
                if PROFIT_ACTIVE.is_set():
                    raise ValueError('請暫停收益計時再清理備份')
                with db() as c:
                    public_cache.remove_backup(c, DB, a.get('confirm'))
                return self.reply({'ok': True})
            if self.path.startswith('/profit/'):
                action = self.path.removeprefix('/profit/')
                result = profit_action(action, realm, league, a)
                if action in ('start', 'pause', 'resume', 'end') or action == 'snapshot' and a.get('finish'):
                    refresh_profit_activity()
                return self.reply(dict(result, ok=True))
            if self.path=='/enable':
                save('enabled_'+realm,'1' if a['enabled'] else '0')
                if a['enabled']:threading.Thread(target=update,args=(realm,),daemon=True).start()
            elif self.path=='/refresh':
                threading.Thread(target=update,args=(realm,),daemon=True).start()
            elif self.path=='/cloud':
                repo=a.get('repo','').strip()
                if repo and (not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+',repo)
                             or repo.endswith(('/.', '/..'))):
                    raise ValueError('格式為 GitHub 帳號/儲存庫名稱')
                save('cloud_repo',repo)
                if repo:
                    for r in ('poe1','poe2'):save('enabled_'+r,'1')
                    def both():
                        for r in ('poe1','poe2'):sync_cloud(r)
                    threading.Thread(target=both,daemon=True).start()
            elif self.path=='/run':
                if not league:raise ValueError('請填聯盟')
                m=nonneg(a['minutes']);maps=nonneg(a['maps']);loot=nonneg(a['loot']);cost=nonneg(a['cost'])
                if m<=0 or not maps.is_integer():raise ValueError('時間須大於零，場數須為整數')
                with db() as c:c.execute('INSERT INTO runs(realm,league,ts,strategy,minutes,maps,loot,cost) VALUES(?,?,?,?,?,?,?,?)',(realm,league,int(time.time()),a['strategy'].strip(),m,int(maps),loot,cost))
            elif self.path in ('/build','/build_csv'):
                if not league:raise ValueError('請填聯盟')
                rows=[]
                for r in (csv.DictReader(io.StringIO(a['csv'].lstrip('\ufeff'))) if self.path=='/build_csv' else a['rows']):
                    players=nonneg(r['players']);sample=nonneg(r['sample'])
                    if not players.is_integer() or not sample.is_integer() or not 0<sample or players>sample:raise ValueError('使用人數及樣本數須為有效整數')
                    rows.append((realm,league,r['day'],r['build'],r['item'],r.get('affix',''),int(players),int(sample),r.get('material','')))
                with db() as c:c.executemany('INSERT OR REPLACE INTO builds(realm,league,day,build,item,affix,players,sample,material) VALUES(?,?,?,?,?,?,?,?,?)',rows)
            else:return self.reply({'error':'not found'},404)
            self.reply({'ok':True})
        except (OSError, urllib.error.URLError):
            self.reply({'error': '目前無法取得雲端資料，本機既有資料仍可使用'}, 503)
        except Exception as e:self.reply({'error':str(e)},400)

if __name__=='__main__':
    server = ThreadingHTTPServer(('127.0.0.1', 8765), Handler)
    os.umask(0o077)
    try:
        DB = storage_paths.relocate_database(DB, storage_paths.private_root())
    except (OSError, ValueError, sqlite3.Error):
        server.server_close()
        raise SystemExit('私人資料夾或舊資料庫無法安全搬移。請關閉舊版並確認備份及權限。') from None
    init()
    if '--exilence' in sys.argv:
        try:
            adapter = exilence.load(storage_paths.private_root())
            adapter.preflight()
            EXILENCE = adapter
            adapter.launch()
            EXILENCE_STATUS = '已啟用 Exilence 本機快照'
        except FileNotFoundError:
            EXILENCE_STATUS = '尚未設定 Exilence 來源，仍可使用手動及 CSV'
        except exilence.ExilenceError as error:
            EXILENCE_STATUS = str(error)
        except (OSError, ValueError):
            EXILENCE_STATUS = 'Exilence 設定或執行檔無法使用，仍可使用其他來源'
    for background in (worker, clock_worker, stash_worker):
        threading.Thread(target=background, daemon=True).start()
    print('PoE Analytics: http://127.0.0.1:8765', flush=True)
    if '--open' in sys.argv:webbrowser.open('http://127.0.0.1:8765')
    server.serve_forever()
