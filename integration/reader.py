"""Read only supported public report paths, using the bounded public SQLite cache."""
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

from local.safe_http import decompress_limited, open_https, read_limited

PATH = re.compile(
    r'(?:market_index/(?:poe1|poe2)/(?:index\.json|[0-9]{1,12}\.json\.gz)'
    r'|analysis/(?:manifest\.json|health\.json|signals\.json|latest/(?:poe1|poe2)/index\.json'
    r'|events/(?:poe1|poe2)/[a-f0-9]{12}/[a-f0-9]{24}\.json'
    r'|outcomes/(?:poe1|poe2)/[a-f0-9]{24}-(?:3|6|12|24)\.json'
    r'|sources/(?:poe1|poe2)/[a-f0-9]{24}\.json))'
)
REPO = re.compile(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+')
LICENSED_REPO = 't1542869-sys/poe-market'
MAX_RAW = 4 * 1024 * 1024
MAX_JSON = 8 * 1024 * 1024
FRESH = 900


def remote(repo, path, etag):
    if not REPO.fullmatch(repo) or repo.endswith(('/.', '/..')) or not PATH.fullmatch(path):
        raise ValueError('報告位置不在允許範圍')
    headers={'User-Agent':'PoE Analytics (github.com/t1542869-sys/poe-market)','Accept':'application/json'}
    if etag:
        headers['If-None-Match']=etag
    request = Request(f'https://raw.githubusercontent.com/{repo}/main/{path}', headers=headers)
    with open_https(request, 'raw.githubusercontent.com', timeout=12) as response:
        return read_limited(response, MAX_RAW), response.headers.get('ETag')


def decoder(content,path):
    if len(content)>MAX_RAW:
        raise ValueError('報告檔過大')
    raw = decompress_limited(content, MAX_JSON) if path.endswith('.gz') else content
    result=json.loads(raw)
    if not isinstance(result,dict) or result.get('schema_version')!=1:
        raise ValueError('報告版本不符')
    return result


def report(db, repo, path, fetch=remote, now=None):
    if not REPO.fullmatch(repo) or not PATH.fullmatch(path):
        raise ValueError('報告位置不在允許範圍')
    now=int(time.time()) if now is None else now
    existing=db.execute("""
        SELECT etag,verified,content FROM public_market.report_objects WHERE repo=? AND path=?
    """,(repo,path)).fetchone()
    immutable=path.endswith('.gz') or any(f'/{part}/' in path for part in ('events', 'sources', 'outcomes'))
    if existing and (immutable or now-existing[1]<FRESH):
        with db:
            db.execute('UPDATE public_market.report_objects SET accessed=? WHERE repo=? AND path=?',(now,repo,path))
        return decoder(existing[2],path),'cached',existing[1]
    try:
        content,etag=fetch(repo,path,existing[0] if existing else None)
        body=decoder(content,path)
    except HTTPError as error:
        if error.code==304 and existing:
            with db:
                db.execute('UPDATE public_market.report_objects SET verified=?,accessed=? WHERE repo=? AND path=?',
                           (now,now,repo,path))
            return decoder(existing[2],path),'cached',now
        if existing:
            return decoder(existing[2],path),'stale',existing[1]
        if error.code==404:
            return None,'not_published',None
        return None,'source_unavailable',None
    except (OSError,ValueError,URLError):
        if existing:
            return decoder(existing[2],path),'stale',existing[1]
        return None,'source_unavailable',None
    with db:
        db.execute('INSERT OR REPLACE INTO public_market.report_objects VALUES(?,?,?,?,?,?)',
                   (repo,path,etag,now,now,content))
    return body,'ok',now


def local_fixture(directory):
    root=Path(directory).resolve()

    def fetch(_,path,etag):
        actual=(root/path).resolve()
        if not actual.is_relative_to(root) or not actual.is_file():
            raise HTTPError(path,404,'not found',{},None)
        with actual.open('rb') as stream:
            return stream.read(MAX_RAW+1),None

    return fetch
