import email.message
import gzip
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import urllib.response
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import app
import public_cache
import safe_http
import storage_paths
class Tests(unittest.TestCase):
    def test_cloud_cursor_can_commit_while_context_waits_for_public_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'):
            app.init()
            connect = app.db
            connected, read, query = (threading.Event() for _ in range(3))

            def reader_connection():
                conn = connect()
                conn.execute('PRAGMA busy_timeout=2500')
                conn.set_trace_callback(lambda sql: query.set() if 'SELECT' in sql and 'league' in sql else None)
                connected.set()
                if not read.wait(3):
                    conn.close()
                    raise TimeoutError('Writer did not release the read gate')
                return conn

            with ThreadPoolExecutor(max_workers=1) as pool, closing(connect()) as writer, \
                    patch.object(app, 'db', reader_connection):
                pending = pool.submit(app.data, 'poe2', 'Test', '', '', view='context')
                try:
                    self.assertTrue(connected.wait(3))
                    writer.execute('PRAGMA busy_timeout=600')
                    writer.execute('PRAGMA public_market.cache_size=4')
                    with writer:
                        # Force a cache spill so the public file is exclusively locked before commit.
                        writer.execute('BEGIN')
                        writer.execute("INSERT INTO public_market.report_objects VALUES "
                                       "('test/repo','test',NULL,1,1,zeroblob(2000000))")
                        with closing(sqlite3.connect(public_cache.path_for(app.DB), timeout=0)) as probe:
                            with self.assertRaisesRegex(sqlite3.OperationalError, 'locked'):
                                probe.execute('SELECT COUNT(*) FROM market').fetchone()
                        read.set()
                        self.assertTrue(query.wait(3))
                        time.sleep(.07)
                        writer.execute("INSERT INTO main.config VALUES ('enabled_poe2','1')")
                    self.assertTrue(pending.result(timeout=3)['enabled'])
                finally:
                    read.set()

    def test_data(self):
        with tempfile.TemporaryDirectory() as t,patch.object(app,'DB',Path(t)/'db.sqlite'):
            app.init();h=1800000000;h-=h%3600
            def payload(a,b):return {'markets':[{'league':'Test','market_pair':['a','b'],'volume_traded':{'a':a,'b':b}}]}
            for offset,a,b in [(0,10,100),(24,20,300)]:app.ingest('poe1',h+offset*3600,payload(a,b))
            with app.db() as c:
                c.executemany('INSERT INTO builds(realm,league,day,build,item,affix,players,sample,material) VALUES(?,?,?,?,?,?,?,?,?)',[('poe1','Test','2026-11-30','Cyclone','Ring','Life',10,100,'a'),('poe1','Test','2026-12-01','Cyclone','Ring','Life',20,100,'a')])
            d=app.data('poe1','Test','b','a');r=d['market'][0]
            self.assertAlmostEqual(r['change24'],50);self.assertAlmostEqual(r['volume24'],100);self.assertEqual(d['builds'][0]['delta_pp'],10)
            overview = app.data('poe1', 'Test', 'b', 'a', view='overview')
            self.assertFalse(overview['builds'] or overview['market'])
            settings = app.data('poe1', 'Test', 'b', 'a', view='settings')
            self.assertFalse(settings['builds'] or settings['market'])
            research = app.data('poe1', 'Test', 'b', 'a', view='research')
            self.assertEqual(research['builds'][0]['delta_pp'], 10)
            app.save('cloud_repo','test/repo'); manifest={'version':1,'realms':{'poe2':{'first':h,'next':h+3600,'status':'ok'}}}
            with patch.object(app.time, 'time', return_value=h+3600), patch.object(app,'github_json',side_effect=[manifest,{**payload(10,100),'next_change_id':h+3600}]):app.sync_cloud('poe2')
            self.assertEqual(app.data('poe2','Test','b','a')['market'][0]['price'],10)
    def test_hourly_sync_checks_bilingual_ids_without_blocking_market(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'), \
                patch.dict('os.environ', POE_PRIVATE_ROOT=tmp):
            app.init()
            coin = app.market_data.COINS['C']
            missing = 'Metadata/Items/Currency/NewFixture'
            hour = 1_800_000_000
            app.ingest('poe1', hour, {'markets': [
                {'league': 'L', 'market_pair': [coin, missing], 'volume_traded': {coin: 2, missing: 1}},
            ]}, 'test-cursor')
            result = app.data('poe1', 'L', '', '', view='settings')
            self.assertEqual((result['market_feed']['names_checked'], result['market_feed']['names_missing']), (2, 1))
            self.assertIn(missing, app.market_item_ids('poe1'))
            self.assertNotIn(missing, app.market_item_ids('poe2'))

    def test_direct_exchange_and_triangles(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'):
            app.init()
            coin, divine = app.market_data.COINS.values()
            other, old = 'third-currency', 'historical-currency'
            hour = 1_800_000_000
            now = hour + 3600
            def market(a, b, u, v, league='Test'):
                return {'league': league, 'market_pair': [a, b], 'volume_traded': {a: u, b: v}}

            # An exact reciprocal edge is one trade pair. All three edges are needed.
            complete = [market(coin, other, 100, 200), market(other, divine, 40, 120),
                        market(divine, coin, 60, 12)]
            with patch.object(app.time, 'time', return_value=now):
                for previous in range(hour - 3*3600, hour, 3600):
                    app.ingest('poe1', previous, {'markets': complete + [market(coin, old, 6, 2)]})
                app.ingest('poe1', hour, {'markets': complete + [market(coin, old, 0, 0),
                            market(coin, other, 10, 20, 'Other')]})
                app.ingest('poe2', hour, {'markets': complete[:2]})
            cached = app.exchange.GRAPHS[app.DB, 'poe1', 'Test', hour]
            self.assertEqual(set(cached.cycles), {coin, divine})

            def exchange(realm='poe1', league='Test', stamp=now, **query):
                with app.db() as c:
                    return app.exchange.load(c, app.DB, realm, league, {'multiple': '0', **query}, stamp)

            summary = exchange(mode='summary')
            self.assertEqual(summary['total'], 2)
            self.assertAlmostEqual(summary['best'], 1.2)
            self.assertEqual(exchange(**{'from': coin, 'amount': '1', 'multiple': '20'})['total'], 0)
            self.assertEqual(exchange(**{'from': coin, 'amount': '2', 'multiple': '5'})['total'], 1)
            self.assertEqual(exchange(**{'from': coin, 'amount': '3', 'multiple': '5'})['total'], 0)
            self.assertEqual(exchange(**{'from': coin, 'return': '20', 'window': '4'})['total'], 1)
            self.assertEqual(exchange(**{'from': coin, 'window': '24'})['total'], 0)
            routes = exchange(**{'from': coin})['rows']
            self.assertEqual(len(routes), 1)
            self.assertEqual(routes[0]['path'], [coin, other, divine, coin])
            self.assertEqual(routes[0]['volume'], 10)
            self.assertEqual(routes[0]['stability'], 0)
            self.assertEqual(routes[0]['normalized'], [100, 20, 10])
            self.assertEqual(routes[0]['continuity'][4], {'trades': 4, 'zero': 0, 'missing': 0})
            self.assertEqual(exchange(**{'from': coin, 'return': '21'})['rows'], [])
            self.assertEqual(exchange(**{'from': coin, 'volume': '11'})['rows'], [])
            self.assertEqual(exchange(realm='poe2')['rows'], [])
            self.assertEqual(exchange(league='Other')['rows'], [])
            self.assertEqual(exchange(stamp=now + 3600)['status'], 'stale')
            direct = exchange(**{'mode': 'rates', 'from': divine, 'to': coin})['history'][-1]
            self.assertEqual(direct, {'hour': hour, 'units': 60, 'received': 12, 'rate': 0.2})
            historic = exchange(**{'mode': 'rates', 'from': coin, 'to': old})
            self.assertEqual(historic['target'], old)
            self.assertEqual(historic['history'][-2]['rate'], 1/3)
            self.assertIsNone(historic['history'][-1]['rate'])
            with self.assertRaises(ValueError):
                exchange(volume='nan')

    def test_triangles_require_complete_hours_and_limit_results(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'):
            app.init()
            coin, divine = app.market_data.COINS.values()
            hour = 1_800_000_000
            def market(a, b, u, v):
                return {'league': 'Test', 'market_pair': [a, b], 'volume_traded': {a: u, b: v}}

            initial = [market(divine, coin, 1500, 500)]
            for index in range(25):
                name = 'currency-' + str(index)
                initial.extend([market(coin, name, 20, 40), market(name, divine, 10+index, 2*(10+index))])

            with patch.object(app.time, 'time', return_value=hour+3600):
                app.ingest('poe1', hour-3*3600, {'markets': initial})
                app.ingest('poe1', hour-3600, {'markets': [market(divine, coin, 0, 0)]})
                app.ingest('poe1', hour, {'markets': initial})
            with app.db() as c:
                result = app.exchange.load(c, app.DB, 'poe1', 'Test', {'from': coin, 'multiple': '0'}, hour+3600)
                self.assertEqual(result['total'], 25)
                self.assertEqual(len(result['rows']), 20)
                self.assertTrue(all(row['stability'] is None for row in result['rows']))
                self.assertTrue(all(row['continuity'][4] == {'trades': 2, 'zero': 1, 'missing': 1}
                                    for row in result['rows']))
                extended = app.exchange.load(c, app.DB, 'poe1', 'Test',
                                             {'from': coin, 'multiple': '0', 'limit': '50'}, hour+3600)
                self.assertEqual(len(extended['rows']), 25)
                grouped = app.exchange.load(c, app.DB, 'poe1', 'Test',
                                            {'multiple': '0', 'sort': 'volume'}, hour+3600)
                self.assertEqual([(g['currency'], g['total']) for g in grouped['groups']],
                                 [(coin,25), (divine,25)])
                self.assertEqual([r['path'][0] for r in grouped['rows']], [coin]*20 + [divine]*20)
                for start in (coin, divine):
                    volumes = [r['volume'] for r in grouped['rows'] if r['path'][0] == start]
                    self.assertGreater(volumes[0], volumes[-1])
                    self.assertEqual(volumes, sorted(volumes, reverse=True))
                third = app.exchange.load(c, app.DB, 'poe1', 'Test',
                                          {'from': 'currency-0', 'multiple': '0'}, hour+3600)
                self.assertEqual([(g['currency'], g['total']) for g in third['groups']], [('currency-0',1)])
                self.assertEqual(third['rows'][0]['path'][0], 'currency-0')
                path_query = {'mode':'route_history','path':json.dumps(third['rows'][0]['path']),
                              'end':str(hour)}
                history = app.exchange.load(c, app.DB, 'poe1', 'Test', path_query, hour+3600)
                self.assertEqual([point['state'] for point in history['rows'][-4:]],
                                 ['trades','missing','zero_trades','trades'])
                self.assertEqual(history['rows'][-1]['ratio'], third['rows'][0]['ratio'])
                self.assertEqual(history['rows'][-1]['volume'], third['rows'][0]['volume'])
                self.assertEqual(len(history['rows']), 24)
                isolated = app.exchange.load(c, app.DB, 'poe1', 'Other', path_query, hour+3600)
                self.assertEqual(isolated['rows'][-1]['state'], 'unreported')
                with self.assertRaises(ValueError):
                    app.exchange.load(c, app.DB, 'poe1', 'Test',
                                      dict(path_query, end=str(hour+3600)), hour+3600)
                strict = app.exchange.load(c, app.DB, 'poe1', 'Test',
                                           {'from': coin, 'multiple': '0', 'window': '4'}, hour+3600)
                self.assertEqual(strict['total'], 0)
                c.execute('DELETE FROM public_market.cached_hours WHERE realm=? AND hour=?', ('poe1', hour))
            with app.db() as c:
                stale = app.exchange.load(c, app.DB, 'poe1', 'Test', {}, hour+3600)
                self.assertEqual(stale['status'], 'stale')
                self.assertNotIn('rows', stale)

    def test_cloud_zero_then_missing_retains_last_success(self):
        with tempfile.TemporaryDirectory() as t, patch.object(app, 'DB', Path(t)/'db.sqlite'):
            app.init()
            app.save('cloud_repo', 'test/repo')
            h = 1_800_000_000
            manifest = {'version': 1, 'realms': {'poe2': {
                'first': h, 'next': h+7200, 'status': 'ok',
            }}}
            zero = {'next_change_id': h+3600, 'markets': [{
                'league': 'Test', 'market_pair': ['a', 'b'], 'volume_traded': {'a': 0, 'b': 0},
            }]}
            missing = urllib.error.HTTPError('https://example.invalid', 404, 'Not found', {}, None)
            with patch.object(app.time, 'time', return_value=h+7200), patch.object(
                app, 'github_json', side_effect=[manifest, zero, missing],
            ):
                app.sync_cloud('poe2')
                d = app.data('poe2', 'Test', 'b', 'a')
            feed = d['market_feed']
            self.assertEqual(feed['state'], 'missing')
            self.assertEqual(feed['latest_hour'], h)
            self.assertEqual(feed['pending_hour'], h+3600)
            self.assertEqual(feed['last_success_at'], h+7200)
            self.assertEqual(feed['last_hour_status'], 'zero_trades')
            self.assertIn('GitHub test/repo', feed['source'])
            self.assertEqual(d['market'], [])
            self.assertEqual(app.config('cloud_cursor_test/repo_poe2'), str(h+3600))
            self.assertEqual(app.data('poe1', '', '', '')['market_feed']['status'], '尚未更新')

    def test_direct_access_denial_defers_other_game(self):
        with tempfile.TemporaryDirectory() as t, patch.object(app, 'DB', Path(t)/'db.sqlite'):
            app.init()
            denied = urllib.error.HTTPError('https://example.invalid', 403, 'Forbidden', {}, None)
            with patch.object(app.market_data, 'fetch_hour', side_effect=denied) as request:
                app.fetch('poe1')
                app.fetch('poe2')
            request.assert_called_once()
            self.assertEqual(app.data('poe1', '', '', '')['market_feed']['state'], 'blocked')
            self.assertEqual(app.data('poe2', '', '', '')['market_feed']['state'], 'deferred')



NOW = 1_800_000_000
CHAOS = app.market_data.COINS['C']


class CacheTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(app, 'DB', Path(folder.name) / 'db.sqlite')
        database.start()
        self.addCleanup(database.stop)
        app.init()
        self.db = app.db()
        self.addCleanup(self.db.close)
        self.now = NOW

    def test_restore_history_after_eviction_expansion_offline_and_dedup(self):
        repo = 'test/public'
        hour = self.now - 8 * public_cache.DAY
        app.save('cloud_repo', repo)
        app.save('cloud_cursor_test/public_poe1', self.now)
        markets = [{'league':'L','market_pair':['loot',CHAOS],'volume_traded':{'loot':2,CHAOS:10}}]
        manifest = {'version':1,'realms':{'poe1':{'first':hour,'next':self.now}}}
        def fetch(_, path, compressed=False):
            return {'next_change_id':hour+3600,'markets':markets} if compressed else manifest
        with patch.object(app,'github_json',side_effect=fetch) as network:
            with self.assertRaisesRegex(ValueError,'保留期'):
                app.restore_cloud('poe1',hour,1,self.now)
            app.save('cache_days',10)
            self.assertEqual(app.restore_cloud('poe1',hour,1,self.now)['restored'],[hour])
            self.assertEqual(app.restore_cloud('poe1',hour,1,self.now)['cached'],[hour])
            self.assertEqual(sum(call.args[-1] is True for call in network.call_args_list),1)
        with patch.object(app,'github_json',side_effect=OSError('offline')):
            with self.assertRaises(OSError):
                app.restore_cloud('poe1',hour,1,self.now)
        self.assertEqual(app.config('cloud_cursor_test/public_poe1'),str(self.now))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM market WHERE hour=?',(hour,)).fetchone()[0],2)

    def test_compaction_reclaims_only_public_file_and_backup_needs_confirmation(self):
        backup=public_cache.backup_path(app.DB)
        backup.write_bytes(b'test backup')
        with self.assertRaises(ValueError):
            public_cache.remove_backup(self.db,app.DB,None)
        self.assertTrue(backup.exists())
        private_before=app.DB.stat().st_size
        with self.db:
            self.db.executemany('INSERT INTO market VALUES(?,?,?,?,?,?,?,?,?,?)',[
                ('poe1','L',self.now-9*public_cache.DAY,f'{i}'+'q'*1000,CHAOS,1,2,2,self.now,'test')
                for i in range(250)])
            public_cache.prune(self.db,self.now)
        physical=public_cache.path_for(app.DB)
        before=physical.stat().st_size
        public_cache.reclaim(self.db)
        self.assertLess(physical.stat().st_size,before)
        public_cache.remove_backup(self.db,app.DB,'清理遷移備份')
        self.assertFalse(backup.exists())
        self.assertEqual(app.DB.stat().st_size,private_before)


class PrivacyTests(unittest.TestCase):
    def test_relocates_legacy_records_cache_and_backup_outside_worktree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            worktree = root / 'checkout'
            worktree.mkdir()
            (worktree / '.git').write_text('gitdir: fixture')
            legacy = worktree / 'analytics.sqlite3'
            paths = [legacy, public_cache.path_for(legacy), public_cache.backup_path(legacy)]
            for path in paths:
                with sqlite3.connect(path) as c:
                    c.executescript("CREATE TABLE fixture(value); INSERT INTO fixture VALUES ('synthetic');")
                c.close()
            with patch.dict(os.environ, {'POE_PRIVATE_ROOT': str(worktree / 'data')}):
                with self.assertRaisesRegex(ValueError, 'Git'):
                    storage_paths.private_root()
            private = root / 'data'
            target = storage_paths.relocate_database(legacy, private)
            self.assertEqual(storage_paths.relocate_database(legacy, private), target)
            for path in paths:
                self.assertFalse(path.exists())
                moved = private / path.name
                with sqlite3.connect(moved) as c:
                    self.assertEqual(c.execute('SELECT value FROM fixture').fetchone(), ('synthetic',))
                c.close()
                if os.name == 'posix':
                    self.assertEqual(moved.stat().st_mode & 0o777, 0o600)
            if os.name == 'posix':
                self.assertEqual(private.stat().st_mode & 0o777, 0o700)

    def handler(self, host='127.0.0.1:8765', origin=None, token=None):
        handler = app.Handler.__new__(app.Handler)
        handler.server = SimpleNamespace(server_port=8765)
        body = b'{"realm":"poe1","league":"League"}'
        handler.headers = email.message.Message()
        handler.headers['Host'] = host
        handler.headers['Content-Length'] = str(len(body))
        handler.headers['Content-Type'] = 'application/json'
        if origin is not None:
            handler.headers['Origin'] = origin
        if token is not None:
            handler.headers['X-CSRF-Token'] = token
        handler.path = '/enable'
        handler.rfile = io.BytesIO(body)
        replies = []
        handler.reply = lambda value, code=200: replies.append(code)
        return handler, replies

    def test_post_rejects_missing_csrf_cross_origin_and_rebinding(self):
        cases = [
            {'origin': 'http://127.0.0.1:8765'},
            {'origin': 'http://127.0.0.1:8765', 'token': '錯'},
            {'origin': 'https://example.invalid', 'token': app.CSRF},
            {'host': 'example.invalid:8765', 'origin': 'http://example.invalid:8765', 'token': app.CSRF},
        ]
        for case in cases:
            handler, replies = self.handler(**case)
            handler.do_POST()
            self.assertEqual(replies, [403])
        handler, replies = self.handler(origin='http://127.0.0.1:8765', token=app.CSRF)
        handler.path = '/cloud'
        with patch.object(app, 'save') as save:
            handler.do_POST()
        save.assert_called_once_with('cloud_repo', '')
        self.assertEqual(replies, [200])

    def test_removed_routes_are_unavailable(self):
        handler, replies = self.handler()
        for route in ('/profit', '/profit/insights', '/oauth/callback', '/profit.js'):
            handler.path = route
            handler.do_GET()
        self.assertEqual(replies, [404] * 4)
        handler.headers['Sec-Fetch-Site'] = 'cross-site'
        handler.path = '/data'
        handler.do_GET()
        self.assertEqual(replies[-1], 403)

    def test_startup_leaves_legacy_private_profit_records_untouched(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'):
            with sqlite3.connect(app.DB) as c:
                c.executescript('''
                    PRAGMA user_version=3;
                    CREATE TABLE runs (league TEXT);
                    CREATE TABLE profit_sessions (state TEXT);
                    CREATE TABLE profit_snapshots (value TEXT);
                    INSERT INTO runs VALUES ('private-league');
                    INSERT INTO profit_sessions VALUES ('running');
                    INSERT INTO profit_snapshots VALUES ('private-snapshot');
                ''')
            app.init()
            with app.db() as c:
                self.assertEqual(c.execute('SELECT * FROM runs').fetchone()[0], 'private-league')
                self.assertEqual(c.execute('SELECT * FROM profit_sessions').fetchone()[0], 'running')
                self.assertEqual(c.execute('SELECT * FROM profit_snapshots').fetchone()[0], 'private-snapshot')
                self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], 3)
                c.execute("INSERT INTO market VALUES ('poe1','Test',1,'a','b',1,1,1,1,'GGG')")
                public_cache.prune(c, NOW)
                self.assertEqual(c.execute('SELECT COUNT(*) FROM market').fetchone()[0], 0)
                self.assertEqual(c.execute('SELECT COUNT(*) FROM profit_snapshots').fetchone()[0], 1)
            result = app.data('poe1', '', '', '', view='overview')
            self.assertNotIn('private-league', json.dumps(result))
            self.assertNotIn('runs', result)

    def test_http_response_security_policy_and_post_limits(self):
        handler, replies = self.handler(origin='http://127.0.0.1:8765', token=app.CSRF)
        handler.headers.replace_header('Content-Length', '2000001')
        handler.do_POST()
        self.assertEqual(replies, [413])
        handler.headers.replace_header('Content-Type', 'text/plain')
        handler.do_POST()
        self.assertEqual(replies, [413, 415])
        headers = {}
        handler.send_response = lambda code: None
        handler.send_header = headers.__setitem__
        handler.end_headers = lambda: None
        handler.wfile = io.BytesIO()
        handler.send_local(200, 'text/html; charset=utf-8', b'')
        self.assertIn("connect-src 'self'", headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
        self.assertEqual(headers['Cross-Origin-Resource-Policy'], 'same-origin')
        self.assertEqual(headers['Cache-Control'], 'no-store')

    def test_outbound_rejects_unapproved_host_redirect_and_large_body(self):
        calls = []
        real_build = urllib.request.build_opener

        class SyntheticHTTPS(urllib.request.HTTPSHandler):
            def https_open(self, request):
                calls.append((request.get_method(), request.full_url))
                headers = email.message.Message()
                headers['Location'] = 'https://outside.invalid/'
                response = urllib.response.addinfourl(io.BytesIO(b''), headers, request.full_url, 302)
                response.msg = 'Found'
                return response

        with patch.object(safe_http, 'build_opener',
                          side_effect=lambda *handlers: real_build(*handlers, SyntheticHTTPS())):
            with self.assertRaises(ValueError):
                safe_http.open_https(urllib.request.Request('https://outside.invalid/'),
                                     'api.pathofexile.com', timeout=1)
            with self.assertRaises(urllib.error.HTTPError) as redirect:
                safe_http.open_https(urllib.request.Request('https://api.pathofexile.com/'),
                                     'api.pathofexile.com', timeout=1, private=True)
            self.assertEqual(redirect.exception.code, 302)
            redirect.exception.close()
        self.assertEqual(calls, [('GET', 'https://api.pathofexile.com/')])
        with self.assertRaises(ValueError):
            safe_http.read_limited(io.BytesIO(b'12345'), 4)
        with self.assertRaises(ValueError):
            safe_http.decompress_limited(gzip.compress(b'12345'), 4)
