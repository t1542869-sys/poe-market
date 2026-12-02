"""Local read-only PoE market analytics. Python 3.10+, no dependencies."""
import json, sqlite3, time, threading, urllib.request, urllib.parse, math, os, re, csv, io, sys, webbrowser, secrets
from contextlib import closing
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

if __package__:
    from . import market_data, public_cache, storage_paths, item_catalog, exchange
    from .safe_http import decompress_limited, open_https, read_limited
else:
    import market_data
    import public_cache
    import storage_paths
    import item_catalog
    import exchange
    from safe_http import decompress_limited, open_https, read_limited

ROOT=Path(__file__).resolve().parent
if (ROOT.parent/'integration'/'dashboard.py').is_file():
    sys.path.insert(0,str(ROOT.parent))
    from integration import dashboard
else:
    dashboard = None
DB=ROOT/'analytics.sqlite3'
LOCK=threading.Lock()
CSRF = secrets.token_urlsafe(32)
REPORT_LOCK = threading.Lock()
STATUS={}
GITHUB_MANIFESTS = {}
ASSETS = {
    '/': ('index.html', 'text/html'),
    '/dashboard.css': ('dashboard.css', 'text/css'),
    **{f'/{name}.js': (f'{name}.js', 'text/javascript')
       for name in ('dashboard', 'storage', 'modules', 'item_names', 'navigation', 'exchanges')},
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
        c.executescript('''CREATE TABLE IF NOT EXISTS builds(realm TEXT,league TEXT,day TEXT,build TEXT,item TEXT,affix TEXT,players INTEGER,sample INTEGER,PRIMARY KEY(realm,league,day,build,item,affix));
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT);''')
        if 'material' not in [r[1] for r in c.execute('PRAGMA table_info(builds)')]:c.execute("ALTER TABLE builds ADD COLUMN material TEXT DEFAULT ''")
        public_cache.migrate(c, DB)

def config(k,default=''):
    with db() as c:
        r=c.execute('SELECT value FROM config WHERE key=?',(k,)).fetchone(); return r[0] if r else default

def save(k,v):
    with db() as c:c.execute('INSERT OR REPLACE INTO config VALUES(?,?)',(k,str(v)))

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
            ids = {ident for market in markets for ident in market['market_pair']}
            try:
                labels = local_item_names(realm)
            except (OSError, ValueError):
                labels = item_catalog.builtin(realm)
            progress = dict(latest_hour=hour, last_success_at=int(time.time()),
                            last_hour_status=market_data.hour_status(markets),
                            names_checked=len(ids),
                            names_missing=sum(not item_catalog.bilingual(labels.get(ident)) for ident in ids))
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
    count = integer(count, 1, 168)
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
    with closing(db()) as c, c:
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
    for thread in NAME_BOOTSTRAP.values():
        thread.join()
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

def integer(value, minimum=0, maximum=2**53 - 1):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,16}', value.strip()):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'請輸入 {minimum} 至 {maximum} 的整數')
    return value


def data(realm,league,quote,item,include_history=True,include_series=True,view=''):
    with closing(db()) as c:
        # Sync writes the public cache before its private cursor. Separate read statements
        # let readers wait for the public cache without holding a private read lock.
        leagues = {r[0] for r in c.execute('SELECT DISTINCT league FROM public_market.market WHERE realm=?', (realm,))}
        if realm == 'poe1':
            leagues.update(r[0] for r in c.execute('SELECT DISTINCT league FROM main.builds WHERE realm=?', (realm,)))
        leagues = sorted(leagues)
        if not league and leagues:
            active = c.execute('SELECT league FROM market WHERE realm=? GROUP BY league '
                               'ORDER BY MAX(hour) DESC, COUNT(*) DESC, league LIMIT 1', (realm,)).fetchone()
            league = active[0] if active else leagues[0]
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
        builds=[dict(r) for r in c.execute('SELECT * FROM builds WHERE realm=? AND league=? ORDER BY day DESC,build,item,affix',p)] if realm == 'poe1' and include_history and view in ('', 'research') else []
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
                quote=quote, item=item, last=last, market=market, hist=hist,
                builds=builds, status=feed['status'], market_feed=feed,
                name_version=item_catalog.source_version(realm, storage_paths.private_root()),
                enabled=config('enabled_'+realm)=='1')

def local_item_names(realm):
    return item_catalog.names(realm, storage_paths.private_root())


def market_item_ids(realm):
    with closing(db()) as c:
        cached = c.execute('SELECT item FROM public_market.market WHERE realm=? UNION '
                           'SELECT quote FROM public_market.market WHERE realm=?', (realm, realm))
        return set(item_catalog.bundled_ids(realm)) | {ident for ident, in cached}


NAME_BOOTSTRAP = {}
NAME_WARNINGS = {}


def load_startup_catalogue(realm):
    try:
        result = item_catalog.initialize(realm, storage_paths.private_root(), market_item_ids(realm))
        if result['unresolved']:
            NAME_WARNINGS[realm] = '固定版本字典未涵蓋所有觀測道具，既有字典已保留。'
    except (OSError, ValueError, sqlite3.Error):
        NAME_WARNINGS[realm] = '雙語名稱初始化或來源驗證失敗，已保留本機資料，下次啟動會重試。'
    if realm == 'poe1':
        try:
            item_catalog.initialize_unique_names(storage_paths.private_root())
        except (OSError, ValueError):
            # Listing names remain usable in English if this optional source fails.
            pass


def wait_for_catalogue(realm):
    thread = NAME_BOOTSTRAP.get(realm)
    if thread is not None:
        thread.join()
    return NAME_WARNINGS.get(realm)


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
        known = tuple(ASSETS) + ('/data', '/storage', '/modules', '/exchange')
        method = self.command if self.command in ('GET', 'POST') else '-'
        self.log_message('%s %s %s', method, path if path in known else '[local]', code)

    def log_error(self, *args):
        self.log_message('HTTP request error')

    def send_error(self, code, message=None, explain=None):
        self.reply({'error': 'HTTP 請求無效'}, code)

    def send_local(self, code, content_type, content):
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
                warning = wait_for_catalogue(realm)
                items = {ident: dict(zh=row['zh'], en=row['en'])
                         for ident, row in local_item_names(realm).items() if item_catalog.bilingual(row)}
                return self.reply(dict(items=items, warning=warning))
            if url.path == '/item-names/status':
                warning = wait_for_catalogue(realm)
                directory = storage_paths.private_root()
                result = item_catalog.status(realm, directory, market_item_ids(realm))
                unmatched = item_catalog.unresolved_details(realm, directory, result['unresolved'],
                    online=os.environ.get('POE_ITEM_NAMES_OFFLINE') != '1')
                return self.reply(dict(result, warning=warning, unmatched=unmatched))
            if url.path == '/modules' and dashboard is not None:
                options = {key:values[0] for key,values in query.items()}
                if realm == 'poe2' and options.get('name') in ('research', 'adoption', 'radar', 'estimates'):
                    return self.reply({'error': '此分析僅適用 POE1'}, 404)
                with REPORT_LOCK, db() as c:
                    result=dashboard.load(c,options.get('name'),realm,league,options,config('cloud_repo'))
                    if options.get('name') != 'price':
                        public_cache.prune(c,int(time.time()))
                return self.reply(result)
            if url.path == '/exchange':
                with db() as c:
                    return self.reply(exchange.load(c, DB, realm, league,
                                                    {k: v[0] for k, v in query.items()}, int(time.time())))
            if url.path == '/storage':
                with db() as c:
                    return self.reply(public_cache.usage(c, DB, int(time.time())))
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
            if not 0 < n <= 2_000_000:
                return self.reply({'error': '資料大小無效'}, 413)
            a=json.loads(self.rfile.read(n));realm=a['realm'];league=a.get('league','').strip()
            if realm not in ('poe1','poe2'):raise ValueError('realm')
            if self.path == '/modules/import' and dashboard is not None:
                if realm != 'poe1':
                    return self.reply({'error': '此分析僅適用 POE1'}, 404)
                return self.reply(dashboard.import_local(a.get('name'),realm,league,a.get('payload')))
            if self.path == '/storage':
                with db() as c:
                    c.execute('BEGIN IMMEDIATE')
                    days = integer(a['days'], 1, 365)
                    mib = integer(a['mib'], 16, 4096)
                    c.executemany('INSERT OR REPLACE INTO config VALUES(?,?)',
                                  [('cache_days', str(days)), ('cache_mib', str(mib))])
                    if a.get('clean') is True:
                        public_cache.prune(c, int(time.time()))
                if a.get('clean') is True:
                    with LOCK:
                        maintain_public_cache(force=True)
                return self.reply({'ok': True})
            if self.path == '/storage/restore':
                return self.reply(restore_cloud(realm, integer(a['first']), a['count']))
            if self.path == '/storage/backup':
                with db() as c:
                    public_cache.remove_backup(c, DB, a.get('confirm'))
                return self.reply({'ok': True})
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
            elif self.path in ('/build','/build_csv'):
                if realm != 'poe1':
                    return self.reply({'error': '此分析僅適用 POE1'}, 404)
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
    if os.environ.get('POE_ITEM_NAMES_OFFLINE') != '1':
        for realm in market_data.REALMS:
            thread = threading.Thread(target=load_startup_catalogue, args=(realm,), daemon=True)
            NAME_BOOTSTRAP[realm] = thread
            thread.start()
    threading.Thread(target=worker, daemon=True).start()
    print('PoE Analytics: http://127.0.0.1:8765', flush=True)
    if '--open' in sys.argv:webbrowser.open('http://127.0.0.1:8765')
    server.serve_forever()
