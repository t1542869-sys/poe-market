"""Opt-in YouTube raw observations and separate, authorized guide events."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request
from urllib.error import HTTPError

from local.safe_http import open_https, read_limited
API = 'https://www.googleapis.com/youtube/v3'
WINDOW = 21600
INTERVAL = 10800
TTL = 30 * 86400
VIDEO = re.compile(r'[A-Za-z0-9_-]{11}')
CHANNEL = re.compile(r'UC[A-Za-z0-9_-]{22}')
REALMS = ('poe1', 'poe2')
DEFAULT_CHANNELS = [
    {'name':'Jungroan','id':'UCT6RRo37G6e7GoeZv5pJFBQ','realm':'poe1','enabled':True},
    {'name':'Fubgun','id':'UCPC9EGNDaVOJJyavLfVQpZg','realm':'poe2','enabled':True},
]
PATHS = ('channels', 'playlistItems', 'videos')


class LimitError(ValueError):
    def __init__(self, status, retry_at):
        super().__init__(f'YouTube HTTP {status}；已停止本次請求')
        self.retry_at = retry_at


def at(value):
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())


def youtube(key, budget=20):
    remaining = budget

    def call(endpoint, params, now):
        nonlocal remaining
        if endpoint not in PATHS or remaining <= 0:
            raise LimitError('quota', now + INTERVAL)
        remaining -= 1
        req = Request(f'{API}/{endpoint}?{urlencode(params)}', headers={
            'X-Goog-Api-Key': key, 'Accept': 'application/json',
            'User-Agent': 'PoE Analytics Build Radar (github.com/t1542869-sys/poe-market)',
        })
        try:
            with open_https(req, 'www.googleapis.com', timeout=20, private=True) as response:
                data = json.loads(read_limited(response, 4_000_000))
        except HTTPError as exc:
            retry = exc.headers.get('Retry-After', '') if exc.headers else ''
            raise LimitError(exc.code, now + max(INTERVAL, int(retry) if retry.isdecimal() else 0)) from None
        return data

    return call


def connect(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY, channel_id TEXT, title TEXT, realm TEXT,
            published_at INTEGER, observed_at INTEGER, views INTEGER);
        CREATE TABLE IF NOT EXISTS status(key TEXT PRIMARY KEY,value INTEGER);
        CREATE TABLE IF NOT EXISTS guides(id TEXT PRIMARY KEY, realm TEXT, league TEXT,
            observed_at INTEGER, data TEXT, permitted INTEGER, available_at INTEGER);
        CREATE TABLE IF NOT EXISTS verified_channels(id TEXT PRIMARY KEY, name TEXT, verified_at INTEGER);

    """)
    if 'available_at' not in {row[1] for row in db.execute('PRAGMA table_info(guides)')}:
        db.execute('ALTER TABLE guides ADD COLUMN available_at INTEGER')
        db.execute('UPDATE guides SET available_at=?', (int(time.time()),))
        db.commit()
    return db


def expire(db, now):
    with db:
        db.execute('DELETE FROM videos WHERE observed_at<=?', (now - TTL,))
        db.execute('DELETE FROM verified_channels WHERE verified_at<=?',(now-TTL,))


def discover(db, channels, now, fetch, threshold=0):
    expire(db, now)
    status = dict(db.execute('SELECT key,value FROM status'))
    if now < max(status.get('retry_at', 0), status.get('checked_at', 0) + INTERVAL):
        return 'deferred'
    active = {row['id']: row for row in channels if row.get('enabled', True)}
    if len(active) > 15 or any(not CHANNEL.fullmatch(key) or config.get('realm') not in REALMS
                               for key, config in active.items()):
        raise ValueError('頻道 ID、遊戲或筆數無效')
    if not active:
        return 'disabled'
    try:
        channel_rows = fetch('channels', {'part':'contentDetails,snippet','id':','.join(sorted(active))}, now)
        clips, verified = {}, []
        for official in channel_rows.get('items', []):
            channel_id = official['id']
            if channel_id not in active:
                continue
            playlist = official['contentDetails']['relatedPlaylists']['uploads']
            if not playlist or not isinstance(playlist,str):
                continue
            verified.append((channel_id,official.get('snippet',{}).get('title') or active[channel_id]['name'],now))
            data = fetch('playlistItems', {'part':'contentDetails','playlistId':playlist,'maxResults':50}, now)
            for entry in data.get('items', []):
                item = entry['contentDetails']
                published = item.get('videoPublishedAt')
                ident = str(item.get('videoId', ''))
                if published and now-WINDOW <= at(published) <= now and VIDEO.fullmatch(ident):
                    clips[ident] = channel_id
        observations = []
        ids = sorted(clips)
        for offset in range(0, len(ids), 50):
            data = fetch('videos', {'part':'snippet,statistics','id':','.join(ids[offset:offset+50])}, now)
            for item in data.get('items', []):
                ident = item['id']
                snippet = item['snippet']
                channel = clips.get(ident)
                if channel is None or channel != snippet['channelId']:
                    continue
                published = at(snippet['publishedAt'])
                if not now-WINDOW <= published <= now:
                    continue
                title = snippet['title']
                # Keep tags conservative and do not infer a build or gear from a title.
                if not re.search(r'\b(?:path of exile|poe)\b|流亡黯道', title, re.I):
                    continue
                realm = ('poe2' if re.search(r'\b(?:path of exile|poe)\s*2\b', title, re.I)
                         else active[channel]['realm'])
                raw = item.get('statistics', {}).get('viewCount')
                views = int(raw) if isinstance(raw, str) and raw.isdecimal() else None
                if threshold and (views is None or views < threshold):
                    continue
                observations.append((ident, channel, title, realm, published, now, views))
        with db:
            db.executemany('INSERT OR REPLACE INTO verified_channels VALUES(?,?,?)',verified)
            db.executemany('INSERT OR REPLACE INTO videos VALUES(?,?,?,?,?,?,?)', observations)
            db.execute("INSERT OR REPLACE INTO status VALUES('checked_at',?)", (now,))
        return 'ok'
    except LimitError as exc:
        with db:
            db.execute("INSERT OR REPLACE INTO status VALUES('retry_at',?)", (exc.retry_at,))
        return 'limited'


def snapshots(db, now, realm, min_views=0):
    expire(db, now)
    return [dict(id=vid, realm=game, title=title, published_at=published, observed_at=observed,
                 original_views=views, source_url='https://www.youtube.com/watch?v='+vid,
                 source_type='youtube_original', derived_metrics='disabled')
            for vid, game, title, published, observed, views in db.execute("""
                SELECT id,realm,title,published_at,observed_at,views FROM videos
                WHERE realm=? AND published_at BETWEEN ? AND ? AND (?=0 OR views>=?)
                ORDER BY published_at DESC,id LIMIT 100
            """, (realm, now-WINDOW, now, min_views, min_views))]


def guide(db, data, received=None):
    fields = ('id','realm','league','patch','observed_at','source_url','evidence','build','claims')
    record = {key:data[key] for key in fields}
    url = urlsplit(record['source_url'])
    if (record['realm'] not in REALMS or type(record['observed_at']) is not int or record['observed_at'] <= 0
            or url.scheme != 'https' or not url.hostname or url.username
            or not isinstance(record['evidence'], str) or not record['evidence'].strip()):
        raise ValueError('攻略事件須包含版本、觀測時間和 HTTPS 證據')
    if url.hostname in ('www.youtube.com', 'youtube.com', 'youtu.be'):
        raise ValueError('YouTube 原始監測獨立保存，攻略事件須附獨立可使用的來源')
    claims = []
    for claim in record['claims']:
        if (claim.get('kind') not in ('skill','ascendancy','mechanic','unique','rare','gem','material','alternative')
                or claim.get('role') not in ('required','optional','unknown')
                or not claim.get('id') or not claim.get('evidence')):
            raise ValueError('道具或詞綴須保留來源證據及需求角色')
        claims.append({key:claim[key] for key in
                       ('id','kind','role','evidence','variant','slot','base','affixes','confidence','relation','related_item_id') if key in claim})
    record['claims'] = claims
    record['source_type'] = 'authorized_guide'
    record['published_at'] = data.get('published_at')
    record['causal_claim'] = None
    with db:
        full = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        previous = db.execute('SELECT data FROM guides WHERE id=?', (record['id'],)).fetchone()
        if previous and previous[0] != full:
            raise ValueError('同來源事件 ID 的內容有異')
        db.execute('INSERT OR IGNORE INTO guides VALUES(?,?,?,?,?,?,?)',
                   (record['id'],record['realm'],record['league'],record['observed_at'],full,
                    data.get('public_aggregation_allowed') is True,
                    max(record['observed_at'],int(time.time()) if received is None else received)))
    return record


def guides_as_of(db, realm, league, now, public_only=True, limit=100):
    rows = db.execute("""
        SELECT data,permitted,available_at FROM guides
        WHERE realm=? AND league=? AND available_at<=? AND (NOT ? OR permitted)
        ORDER BY observed_at DESC LIMIT ?
    """,(realm,league,now,public_only,limit))
    return [dict(json.loads(data),public_aggregation_allowed=bool(permitted),available_at=available)
            for data,permitted,available in rows]


def compare_guide(event, series):
    """Compare approved guide events against each independent market series."""
    start = (event.get('published_at') or event['observed_at']) // 3600 * 3600
    items = {claim['id'] for claim in event['claims']}
    groups = {}
    for row in series:
        source = row.get('source_type')
        if (row.get('realm') != event['realm'] or row.get('league') != event['league']
                or row.get('item_id') not in items or source not in ('exchange_trade', 'listing_estimate')):
            continue
        key = (row['item_id'],row['quote_id'],source)
        bucket = groups.setdefault(key,{})
        if row['hour'] in bucket:
            raise ValueError('市場參考資料包含重複時段')
        bucket[row['hour']] = row
    result = []
    for (item, quote, source), points in sorted(groups.items()):
        field = 'units' if source == 'exchange_trade' else 'listing_count'
        windows = []
        for lag in (1,4,6,24):
            before = points.get(start-lag*3600)
            after = points.get(start+lag*3600)
            def slice(row):
                if row is None:
                    return None
                return dict(hour=row['hour'],price=row.get('price'),quantity=row.get(field),
                            source_ref=row.get('source_ref'))
            windows.append(dict(hours=lag,before=slice(before),after=slice(after)))
        result.append(dict(item_id=item,quote_id=quote,source_type=source,quantity_field=field,windows=windows,
                           interpretation='同源時間對照，因果未知'))
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--db', type=Path, required=True)
    p.add_argument('--channels', type=Path)
    p.add_argument('--min-views', type=int, default=0)
    p.add_argument('--realm', choices=REALMS, default='poe1')
    p.add_argument('--guide', type=Path)
    p.add_argument('--market-series', type=Path)
    p.add_argument('--poll', action='store_true')
    p.add_argument('--public-guides', action='store_true')
    args = p.parse_args()
    if args.min_views < 0:
        p.error('原始觀看數門檻須為非負整數')
    now = int(time.time())
    directory = args.db.resolve().parent
    directory.mkdir(parents=True, exist_ok=True)
    probe = subprocess.run(['git','-C',str(directory),'rev-parse','--show-toplevel'], capture_output=True)
    if probe.returncode == 0:
        p.error('原始影片資料與私人攻略須留在 Git 工作樹以外')
    with connect(args.db) as db:
        if args.guide:
            record = guide(db, json.loads(args.guide.read_text(encoding='utf-8-sig')))
            if args.market_series:
                series = json.loads(args.market_series.read_text(encoding='utf-8-sig'))['rows']
                print(json.dumps(dict(schema_version=1, rows=[record],
                                      comparison=compare_guide(record,series)), ensure_ascii=False))
                return
        if args.public_guides:
            print(json.dumps({'schema_version':1,'rows':[json.loads(row[0]) for row in db.execute(
                'SELECT data FROM guides WHERE permitted AND realm=? ORDER BY observed_at DESC LIMIT 100',
                (args.realm,))]}, ensure_ascii=False))
            return
        status = 'not_configured'
        if args.poll and os.getenv('YOUTUBE_API_KEY'):
            channels = json.loads(args.channels.read_text()) if args.channels else DEFAULT_CHANNELS
            status = discover(db, channels, now, youtube(os.environ['YOUTUBE_API_KEY']), args.min_views)
        print(json.dumps(dict(schema_version=1, status=status, rows=snapshots(db,now,args.realm,args.min_views)),
                         ensure_ascii=False))


if __name__ == '__main__':
    main()
