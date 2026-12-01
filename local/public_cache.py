"""Bounded, rebuildable public market cache. Private profit stays in main."""

from contextlib import closing
from pathlib import Path
import sqlite3

DAY = 86_400
DEFAULT_DAYS = 7
DEFAULT_MIB = 256
HOUR = 3600

LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS main.market(
    realm TEXT, league TEXT, hour INTEGER, item TEXT, quote TEXT, units REAL,
    quote_units REAL, price REAL, PRIMARY KEY(realm,league,hour,item,quote)
);
"""
PUBLIC_SCHEMA = """
CREATE TABLE IF NOT EXISTS public_market.market(
    realm TEXT, league TEXT, hour INTEGER, item TEXT, quote TEXT, units REAL,
    quote_units REAL, price REAL, observed_at INTEGER, price_origin TEXT,
    PRIMARY KEY(realm,league,hour,item,quote)
);
CREATE INDEX IF NOT EXISTS public_market.market_series ON market(realm,league,quote,item,hour);
CREATE INDEX IF NOT EXISTS public_market.market_oldest ON market(hour);
CREATE TABLE IF NOT EXISTS public_market.cached_hours(
    realm TEXT NOT NULL, hour INTEGER NOT NULL, repo TEXT NOT NULL, accessed INTEGER NOT NULL,
    PRIMARY KEY(realm,hour)
);
CREATE INDEX IF NOT EXISTS public_market.cached_lru ON cached_hours(accessed,hour);
CREATE TABLE IF NOT EXISTS public_market.report_objects(
    repo TEXT NOT NULL, path TEXT NOT NULL, etag TEXT, verified INTEGER NOT NULL,
    accessed INTEGER NOT NULL, content BLOB NOT NULL, PRIMARY KEY(repo,path)
);
CREATE INDEX IF NOT EXISTS public_market.report_lru ON report_objects(accessed);


"""


def path_for(private_path):
    return Path(private_path).with_suffix('.public.sqlite3')


def backup_path(private_path):
    return Path(private_path).with_suffix('.before-public-cache.sqlite3')


def attach(conn, private_path):
    conn.execute('ATTACH DATABASE ? AS public_market', (str(path_for(private_path)),))


def has_legacy(conn):
    return conn.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='market'").fetchone()


def settings(conn):
    values = dict(conn.execute("SELECT key,value FROM main.config WHERE key IN ('cache_days','cache_mib')"))
    return int(values.get('cache_days', DEFAULT_DAYS)), int(values.get('cache_mib', DEFAULT_MIB))


def migrate(conn, private_path):
    # Set auto_vacuum before allocating the first table in a new cache.
    conn.execute('PRAGMA public_market.auto_vacuum=INCREMENTAL')
    conn.executescript(PUBLIC_SCHEMA)
    if not has_legacy(conn):
        return
    expected = conn.execute('SELECT COUNT(*) FROM main.market').fetchone()[0]
    if expected:
        # SQLite's online backup includes committed WAL data. Publish it before moving rows.
        backup = backup_path(private_path)
        if not backup.exists():
            temporary = backup.with_suffix('.tmp')
            try:
                with closing(sqlite3.connect(private_path)) as source, closing(sqlite3.connect(temporary)) as dest:
                    source.backup(dest)
                    if dest.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise ValueError('本機備份驗證失敗')
                temporary.replace(backup)
            finally:
                temporary.unlink(missing_ok=True)
    with conn:
        conn.execute('INSERT OR REPLACE INTO public_market.market SELECT * FROM main.market')
        copied = conn.execute("""
            SELECT COUNT(*) FROM (
                SELECT * FROM main.market EXCEPT SELECT * FROM public_market.market
            )
        """).fetchone()[0]
        if copied:
            raise ValueError('公開市場快取遷移驗證失敗')
        conn.execute('DROP TABLE main.market')


def usage(conn, private_path, now):
    def bytes_at(schema):
        page = conn.execute(f'PRAGMA {schema}.page_size').fetchone()[0]
        pages = conn.execute(f'PRAGMA {schema}.page_count').fetchone()[0]
        free = conn.execute(f'PRAGMA {schema}.freelist_count').fetchone()[0]
        return page * pages, page * free

    public_bytes, free = bytes_at('public_market')
    private_bytes, _ = bytes_at('main')
    days, mib = settings(conn)
    oldest, latest, hours = conn.execute(
        'SELECT MIN(hour),MAX(hour),COUNT(DISTINCT hour) FROM public_market.market'
    ).fetchone()
    cutoff = now // HOUR * HOUR - days * DAY
    expired = conn.execute('SELECT COUNT(*) FROM public_market.market WHERE hour<?', (cutoff,)).fetchone()[0]
    backup = backup_path(private_path)
    path = path_for(private_path)
    physical = sum(p.stat().st_size for p in (path, Path(str(path)+'-wal'), Path(str(path)+'-journal')) if p.exists())
    report_bytes=conn.execute('SELECT COALESCE(SUM(LENGTH(content)),0) FROM public_market.report_objects').fetchone()[0]
    return dict(public_bytes=physical, public_live_bytes=public_bytes-free, private_bytes=private_bytes,
                public_report_bytes=report_bytes,
                public_free_bytes=free, backup_bytes=backup.stat().st_size if backup.exists() else 0,
                oldest=oldest, latest=latest, hours=hours, expired_rows=expired, days=days, mib=mib)


def prune(conn, now):
    days, mib = settings(conn)
    cutoff = now // HOUR * HOUR - days * DAY
    conn.execute('DELETE FROM public_market.market WHERE hour<?', (cutoff,))
    conn.execute('DELETE FROM public_market.cached_hours WHERE hour<?', (cutoff,))
    conn.execute('DELETE FROM public_market.report_objects WHERE accessed<?', (cutoff,))
    page = conn.execute('PRAGMA public_market.page_size').fetchone()[0]
    cap = mib * 1024 * 1024
    while True:
        pages = conn.execute('PRAGMA public_market.page_count').fetchone()[0]
        free = conn.execute('PRAGMA public_market.freelist_count').fetchone()[0]
        if (pages - free) * page <= cap:
            return
        oldest = conn.execute("""
            SELECT realm,hour,accessed FROM public_market.cached_hours ORDER BY accessed,hour LIMIT 1
        """).fetchone()
        report = conn.execute('SELECT repo,path,accessed FROM public_market.report_objects ORDER BY accessed LIMIT 1').fetchone()
        if report and (not oldest or report[2] <= oldest[2]):
            conn.execute('DELETE FROM public_market.report_objects WHERE repo=? AND path=?',tuple(report[:2]))
            continue
        if oldest is None:
            oldest = conn.execute('SELECT realm,hour FROM public_market.market ORDER BY hour LIMIT 1').fetchone()
            if oldest is None:
                return
        conn.execute('DELETE FROM public_market.market WHERE realm=? AND hour=?', tuple(oldest[:2]))
        conn.execute('DELETE FROM public_market.cached_hours WHERE realm=? AND hour=?', tuple(oldest[:2]))


def reclaim(conn):
    """Compact only the attached public cache, outside the write transaction."""
    if conn.execute('PRAGMA public_market.auto_vacuum').fetchone()[0] != 2:
        conn.execute('PRAGMA public_market.auto_vacuum=INCREMENTAL')
        conn.execute('VACUUM public_market')
    else:
        conn.execute('PRAGMA public_market.incremental_vacuum')


def remove_backup(conn, private_path, confirmed):
    if confirmed != '清理遷移備份':
        raise ValueError('請確認清理遷移備份')
    if has_legacy(conn) or conn.execute('PRAGMA main.quick_check').fetchone()[0] != 'ok':
        raise ValueError('私人資料庫尚未通過檢查，請保留遷移備份')
    backup_path(private_path).unlink(missing_ok=True)
