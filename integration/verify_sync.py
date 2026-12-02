"""Replay the real sync and restore pipeline from immutable, published GGG archives."""

import argparse
from collections import Counter
from contextlib import closing
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from local import app, market_data, public_cache


def verify(snapshot):
    manifest = json.loads((snapshot/'manifest.json').read_text())
    boundary = max(info['next'] for info in manifest['realms'].values())
    counts = Counter()

    def published(_, path, compressed=False):
        path = Path(path).relative_to('market')
        counts['hour_files' if compressed else 'manifests'] += 1
        if compressed:
            with gzip.open(snapshot/path, 'rt', encoding='utf-8') as stream:
                return json.load(stream)
        return json.loads((snapshot/path).read_text())

    result = {}
    repo = 't1542869-sys/poe-market'
    with TemporaryDirectory() as temp, patch.object(app, 'DB', Path(temp)/'analytics.sqlite3'), \
            patch.dict('os.environ', POE_PRIVATE_ROOT=temp), patch.object(app, 'github_json', side_effect=published), \
            patch('time.time', return_value=boundary):
        app.init()
        app.save('cloud_repo', repo)
        for realm in market_data.REALMS:
            info = manifest['realms'][realm]
            last = info['next'] - market_data.HOUR
            for _ in range(1 + (last-info['first']) // (48*market_data.HOUR)):
                app.sync_cloud(realm)
            feed = app.data(realm, '', '', '', view='context')['market_feed']
            assert feed['latest_hour'] == last
            with closing(app.db()) as db, db:
                raw_count = db.execute('SELECT COUNT(*) FROM market WHERE realm=?', (realm,)).fetchone()[0]
                prior = db.execute("""
                    SELECT league,item,quote,units,quote_units FROM market WHERE realm=? AND hour=?
                    ORDER BY league,item,quote LIMIT 1
                """, (realm, last)).fetchone()
                db.execute('DELETE FROM market WHERE realm=? AND hour=?', (realm, last))
                db.execute('DELETE FROM public_market.cached_hours WHERE realm=? AND hour=?', (realm, last))
            restored = app.restore_cloud(realm, last, 1, boundary)
            assert restored == dict(restored=[last], cached=[], missing=[])
            assert app.restore_cloud(realm, last, 1, boundary) == dict(restored=[], cached=[last], missing=[])
            with closing(app.db()) as db:
                after = db.execute("""
                    SELECT units,quote_units FROM market WHERE realm=? AND hour=? AND league=? AND item=? AND quote=?
                """, (realm, last, *prior[:3])).fetchone()
                assert tuple(after) == tuple(prior[3:])
                assert db.execute('SELECT COUNT(*) FROM market WHERE realm=?', (realm,)).fetchone()[0] == raw_count
            result[realm] = dict(latest=last, cached_rows=raw_count, restored_and_deduplicated=last)
        cache_bytes = public_cache.path_for(app.DB).stat().st_size
    return dict(realms=result, fixture_reads=dict(counts), public_cache_bytes=cache_bytes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('market', type=Path)
    print(json.dumps(verify(parser.parse_args().market), indent=2))


if __name__ == '__main__':
    main()
