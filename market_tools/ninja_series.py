"""Private centralized observations of opt-in economy estimates."""
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlencode

from market_tools.ninja import CATEGORIES, BASE, estimate, request
from urllib.error import HTTPError
from email.utils import parsedate_to_datetime

HOUR = 3600


def open_series(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ninja_scope(
            scope TEXT PRIMARY KEY, etag TEXT, checked INTEGER NOT NULL,
            observed INTEGER, retry INTEGER NOT NULL, failures INTEGER NOT NULL, status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ninja_changes(
            scope TEXT NOT NULL, item_key TEXT NOT NULL, observed INTEGER NOT NULL, data TEXT,
            PRIMARY KEY(scope,item_key,observed));
        CREATE INDEX IF NOT EXISTS ninja_times ON ninja_changes(scope,observed);
    """)
    return db


def compact(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def allowed_scope(league, kind, realm):
    if kind not in CATEGORIES.get(realm, ()) or not isinstance(league,str) or not 0<len(league)<=100:
        raise ValueError('範圍不在文件的公開 economy 品類內')
    return compact([realm,league,kind])


def current(db, scope):
    return {item:content for (item, content) in db.execute("""
       SELECT o.item_key,o.data FROM ninja_changes o WHERE o.scope=?
         AND o.observed=(SELECT MAX(i.observed) FROM ninja_changes i
                             WHERE i.scope=o.scope AND i.item_key=o.item_key)
        AND o.data IS NOT NULL
    """, (scope,))}


def retry_deadline(exc, now, failures):
    text = exc.headers.get('Retry-After','') if isinstance(exc,HTTPError) and exc.headers else ''
    try:
        deadline = now+int(text) if text.isdecimal() else int(parsedate_to_datetime(text).timestamp())
    except (ValueError,TypeError,OverflowError):
        deadline = now
    return max(deadline, now + min(86400, HOUR*2**min(failures,5)))


def observe(db, realm, league, kind, now, fetch=request):
    scope = allowed_scope(league,kind,realm)
    record = db.execute('SELECT etag,checked,observed,retry,failures,status FROM ninja_scope WHERE scope=?',(scope,)).fetchone()
    etag,checked,last,retry,failures,status = record or (None,0,None,0,0,'pending')
    if record and now < max(checked+HOUR,retry):
        return dict(status='deferred',source_status=status,next=max(checked+HOUR,retry))
    path = f'/{realm}/api/economy/stash/current/item/overview?' + urlencode({'league':league,'type':kind})
    changes = []
    try:
        payload, new_tag = fetch(path,etag)
        before = current(db,scope)
        rows = {}
        for row in estimate(realm,league,kind,payload,now):
            row.pop('seen_at')
            key = compact([row['id'],row['variant']])
            normalized = compact(row)
            if key in rows and rows[key] != normalized:
                raise ValueError('估價有不一致的重複變體')
            rows[key] = normalized
        changes = [(scope,k,now,v) for k,v in rows.items() if before.get(k) != v]
        changes += [(scope,k,now,None) for k in before.keys()-rows.keys()]
        etag,last,retry,failures,status = new_tag,now,0,0,'ok'
    except (OSError,ValueError,KeyError) as exc:
        code = getattr(exc,'code',None)
        if code == 304 and last is not None:
            retry,failures,status = 0,0,'unchanged'
        else:
            retry = retry_deadline(exc,now,failures)
            failures += 1
            status = f'failed_{code or "request"}'
    with db:
        db.executemany('INSERT INTO ninja_changes VALUES(?,?,?,?)',changes)
        db.execute('INSERT OR REPLACE INTO ninja_scope VALUES(?,?,?,?,?,?,?)',
                   (scope,etag,now,last,retry,failures,status))
    return dict(status=status,observed_at=last,retry_at=retry,changed=len(changes))


def view(db, realm, league, kind, item_key=None, since=0, limit=100):
    scope = allowed_scope(league,kind,realm)
    record = db.execute('SELECT checked,observed,status FROM ninja_scope WHERE scope=?',(scope,)).fetchone()
    if item_key is None:
        rows = [dict(item_key=k,**json.loads(v)) for k,v in sorted(current(db,scope).items())[:limit]]
    else:
        rows = [dict(observed_at=at,value=json.loads(value) if value else None) for at,value in db.execute("""
            SELECT observed,data FROM ninja_changes WHERE scope=? AND item_key=? AND observed>=?
            ORDER BY observed DESC LIMIT ?
        """,(scope,item_key,since,limit))]
    return dict(schema_version=1,source_type='listing_estimate',scope=[realm,league,kind],
                status=record[2] if record else 'not_configured',observed_at=record[1] if record else None,
                checked_at=record[0] if record else None,rows=rows,
                source_url=BASE+'/docs/api',publication='private',units_traded=None)


def due_scopes(db, scopes, now, request_budget=16):
    def last(scope):
        record = db.execute('SELECT checked FROM ninja_scope WHERE scope=?',
                            (allowed_scope(scope['league'],scope['category'],scope['realm']),)).fetchone()
        return record[0] if record else 0

    statuses = []
    for scope in sorted(scopes,key=last):
        result = observe(db,scope['realm'],scope['league'],scope['category'],now)
        statuses.append(dict(scope=scope,result=result))
        if result['status'] != 'deferred':
            request_budget -= 1
        if request_budget <= 0 or result['status'] in ('failed_401','failed_403','failed_429'):
            break
    return statuses


def private_series(root):
    root = Path(root).expanduser().resolve()
    if any((p/'.git').is_file() or (p/'.git'/'HEAD').is_file() for p in (root,*root.parents)):
        raise ValueError('估價資料須在 Git 工作樹以外')
    return root/'economy.sqlite3'
