"""Local read-only PoE market analytics. Python 3.10+, no dependencies."""
import json, sqlite3, time, threading, urllib.request, urllib.parse, math, statistics, os, gzip, re, csv, io, sys, webbrowser
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

if __package__:
    from . import market_data
else:
    import market_data

ROOT=Path(__file__).resolve().parent
DB=ROOT/'analytics.sqlite3'
LOCK=threading.Lock()
STATUS={}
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
    c=sqlite3.connect(DB,timeout=30); c.row_factory=sqlite3.Row; return c

def init():
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS market(realm TEXT,league TEXT,hour INTEGER,item TEXT,quote TEXT,units REAL,quote_units REAL,price REAL,PRIMARY KEY(realm,league,hour,item,quote));
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,realm TEXT,league TEXT,ts INTEGER,strategy TEXT,minutes REAL,maps INTEGER,loot REAL,cost REAL);
        CREATE TABLE IF NOT EXISTS builds(realm TEXT,league TEXT,day TEXT,build TEXT,item TEXT,affix TEXT,players INTEGER,sample INTEGER,PRIMARY KEY(realm,league,day,build,item,affix));
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT);
        CREATE INDEX IF NOT EXISTS market_series ON market(realm,league,quote,item,hour);''')
        if 'material' not in [r[1] for r in c.execute('PRAGMA table_info(builds)')]:c.execute("ALTER TABLE builds ADD COLUMN material TEXT DEFAULT ''")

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
    for market in markets:
        a, b = market['market_pair']
        va, vb = (market['volume_traded'][item] for item in (a, b))
        if va and vb:
            league = market['league']
            rows.extend([
                (realm, league, hour, a, b, float(va), float(vb), vb / va),
                (realm, league, hour, b, a, float(vb), float(va), va / vb),
            ])
    with db() as c:
        c.executemany('INSERT OR REPLACE INTO market VALUES(?,?,?,?,?,?,?,?)', rows)
        if cursor_key is not None:
            progress = dict(latest_hour=hour, last_success_at=int(time.time()),
                            last_hour_status=market_data.hour_status(markets))
            c.executemany('INSERT OR REPLACE INTO config VALUES(?,?)', [
                (cursor_key, str(hour + HOUR)),
                (progress_key(realm, repo), json.dumps(progress)),
            ])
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
    url = f'https://raw.githubusercontent.com/{repo}/main/{path}'
    req = urllib.request.Request(url, headers={
        'User-Agent': market_data.USER_AGENT, 'Cache-Control': 'no-cache',
    })
    limit = 32_000_000
    with urllib.request.urlopen(req, timeout=35) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('雲端檔案超出大小限制')
    if compressed:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as file:
            raw = file.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('解壓縮後的雲端檔案超出大小限制')
    return json.loads(raw)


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
            hour = market_data.cursor(int(config(cursor_key, first)))
            if hour < first:
                raise market_data.MissingHour('雲端歷史資料缺少尚未同步的時段')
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
        time.sleep(max(1, (900 - time.time()) % HOUR))


def nonneg(x):
    x=float(x)
    if not math.isfinite(x) or x<0:raise ValueError('請輸入有限的非負數')
    return x

def data(realm,league,quote,item):
    with db() as c:
        leagues=[r[0] for r in c.execute('SELECT league FROM market WHERE realm=? UNION SELECT league FROM runs WHERE realm=? UNION SELECT league FROM builds WHERE realm=? ORDER BY league',(realm,realm,realm))]
        if not league and leagues:league=leagues[0]
        p=(realm,league)
        quotes=[r[0] for r in c.execute('SELECT quote FROM market WHERE realm=? AND league=? GROUP BY quote ORDER BY COUNT(*) DESC LIMIT 150',p)]
        if quote not in quotes and quotes:quote=quotes[0]
        last=c.execute('SELECT MAX(hour) FROM market WHERE realm=? AND league=?',p).fetchone()[0]
        market=[];hist=[]
        if last is not None:
            for r in c.execute('SELECT * FROM market WHERE realm=? AND league=? AND quote=? AND hour=? ORDER BY quote_units DESC',(*p,quote,last)):
                a=dict(r)
                for h in (1,4,24,168):
                    prev=c.execute('SELECT price,units FROM market WHERE realm=? AND league=? AND quote=? AND item=? AND hour=?',(*p,quote,r['item'],last-h*3600)).fetchone()
                    a['change'+str(h)]=(r['price']/prev[0]-1)*100 if prev and prev[0]>0 else None
                    if h==24:a['volume24']=(r['units']/prev[1]-1)*100 if prev and prev[1]>0 else None
                market.append(a)
            if (not item or item not in [r['item'] for r in market]) and market:item=market[0]['item']
            hist=[dict(r) for r in c.execute('SELECT hour,price,units FROM market WHERE realm=? AND league=? AND quote=? AND item=? ORDER BY hour DESC LIMIT 168',(*p,quote,item))][::-1]
        runs=[dict(r) for r in c.execute('SELECT * FROM runs WHERE realm=? AND league=? ORDER BY ts DESC,id DESC',p)]
        builds=[dict(r) for r in c.execute('SELECT * FROM builds WHERE realm=? AND league=? ORDER BY day DESC,build,item,affix',p)]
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
                builds=builds, status=feed['status'], market_feed=feed,
                enabled=config('enabled_'+realm)=='1')

class Handler(BaseHTTPRequestHandler):
    def reply(self,obj,code=200):
        b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8');self.end_headers();self.wfile.write(b)
    def do_GET(self):
        u=urllib.parse.urlsplit(self.path);q=urllib.parse.parse_qs(u.query)
        if u.path=='/':
            b=(ROOT/'index.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(b)
        elif u.path=='/data':self.reply(data(*[q.get(k,[d])[0] for k,d in [('realm','poe1'),('league',''),('quote',''),('item','')]]))
        else:self.reply({'error':'not found'},404)
    def do_POST(self):
        # Reject cross-origin requests to the local service.
        origin=self.headers.get('Origin');host=self.headers.get('Host')
        if origin and origin!='http://'+host:return self.reply({'error':'origin'},403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if n>2_000_000:raise ValueError('資料太大')
            a=json.loads(self.rfile.read(n));realm=a['realm'];league=a.get('league','').strip()
            if realm not in ('poe1','poe2'):raise ValueError('realm')
            if self.path=='/enable':
                save('enabled_'+realm,'1' if a['enabled'] else '0')
                if a['enabled']:threading.Thread(target=update,args=(realm,),daemon=True).start()
            elif self.path=='/refresh':
                threading.Thread(target=update,args=(realm,),daemon=True).start()
            elif self.path=='/cloud':
                repo=a.get('repo','').strip()
                if repo and not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo):raise ValueError('格式為 GitHub 帳號/儲存庫名稱')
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
        except Exception as e:self.reply({'error':str(e)},400)

if __name__=='__main__':
    init();server=ThreadingHTTPServer(('127.0.0.1',8765),Handler);threading.Thread(target=worker,daemon=True).start();print('PoE Analytics: http://127.0.0.1:8765',flush=True)
    if '--open' in sys.argv:webbrowser.open('http://127.0.0.1:8765')
    server.serve_forever()
