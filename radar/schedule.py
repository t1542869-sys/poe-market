"""Durable private Radar schedule. An authorized host calls tick periodically."""
from contextlib import closing
from pathlib import Path

from radar.monitor import INTERVAL, DEFAULT_CHANNELS, connect, discover, expire, youtube


def tick(directory, config, now, key=None, fetch=None):
    root = Path(directory).expanduser().resolve()
    if any((p/'.git').is_file() or (p/'.git'/'HEAD').is_file() for p in (root,*root.parents)):
        raise ValueError('私人監測資料不得放進 Git 工作樹')
    root.mkdir(parents=True,exist_ok=True)
    with closing(connect(root/'radar.sqlite3')) as db:
        expire(db,now)
        state = dict(db.execute('SELECT key,value FROM status'))
        due = max(state.get('checked_at',0)+INTERVAL,state.get('retry_at',0))
        if not config.get('enabled') or not key and fetch is None:
            return dict(status='not_configured', next_at=None)
        if now < due:
            return dict(status='deferred',next_at=due)
        status = discover(db, config.get('channels',DEFAULT_CHANNELS), now,
                          fetch if fetch is not None else youtube(key,config.get('budget',20)),
                          config.get('min_views',0))
        state = dict(db.execute('SELECT key,value FROM status'))
        return dict(status=status,next_at=max(state.get('checked_at',now)+INTERVAL,state.get('retry_at',0)),
                    verified=[dict(id=i,name=n,observed_at=t) for i,n,t in db.execute(
                        'SELECT * FROM verified_channels ORDER BY verified_at DESC LIMIT 15')])
