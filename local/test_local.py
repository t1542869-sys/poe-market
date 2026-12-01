import base64
import email.message
import gzip
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import urllib.response
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from unittest.mock import patch
import app
import profit
import public_cache
import safe_http
import stash_oauth
import storage_paths
class Tests(unittest.TestCase):
    def test_data(self):
        with tempfile.TemporaryDirectory() as t,patch.object(app,'DB',Path(t)/'db.sqlite'):
            app.init();h=1800000000;h-=h%3600
            def payload(a,b):return {'markets':[{'league':'Test','market_pair':['a','b'],'volume_traded':{'a':a,'b':b}}]}
            for offset,a,b in [(0,10,100),(24,20,300)]:app.ingest('poe1',h+offset*3600,payload(a,b))
            with app.db() as c:
                c.execute('INSERT INTO runs(realm,league,ts,strategy,minutes,maps,loot,cost) VALUES(?,?,?,?,?,?,?,?)',('poe1','Test',h,'T17',30,2,8,2))
                c.executemany('INSERT INTO builds(realm,league,day,build,item,affix,players,sample,material) VALUES(?,?,?,?,?,?,?,?,?)',[('poe1','Test','2026-11-30','Cyclone','Ring','Life',10,100,'a'),('poe1','Test','2026-12-01','Cyclone','Ring','Life',20,100,'a')])
            d=app.data('poe1','Test','b','a');r=d['market'][0]
            self.assertAlmostEqual(r['change24'],50);self.assertAlmostEqual(r['volume24'],100);self.assertEqual(d['builds'][0]['delta_pp'],10);self.assertEqual(d['runs'][0]['loot']-d['runs'][0]['cost'],6)
            overview = app.data('poe1', 'Test', 'b', 'a', view='overview')
            self.assertEqual(overview['summary'], {'net': 6})
            self.assertFalse(overview['runs'] or overview['builds'] or overview['market'])
            settings = app.data('poe1', 'Test', 'b', 'a', view='settings')
            self.assertFalse(settings['summary'] or settings['runs'] or settings['builds'] or settings['market'])
            research = app.data('poe1', 'Test', 'b', 'a', view='research')
            self.assertFalse(research['runs'])
            self.assertEqual(research['builds'][0]['delta_pp'], 10)
            profits = app.data('poe1', 'Test', 'b', 'a', view='profit')
            self.assertFalse(profits['builds'])
            self.assertCountEqual(profits['market'], [{'item': 'a'}, {'item': 'b'}])
            app.save('cloud_repo','test/repo'); manifest={'version':1,'realms':{'poe2':{'first':h,'next':h+3600,'status':'ok'}}}
            with patch.object(app.time, 'time', return_value=h+3600), patch.object(app,'github_json',side_effect=[manifest,{**payload(10,100),'next_change_id':h+3600}]):app.sync_cloud('poe2')
            self.assertEqual(app.data('poe2','Test','b','a')['market'][0]['price'],10)
    def test_direct_exchange_and_triangles(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, 'DB', Path(tmp) / 'db.sqlite'):
            app.init()
            coin, divine = profit.COINS.values()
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
                    return app.exchange.load(c, app.DB, realm, league, query, stamp)

            summary = exchange(mode='summary')
            self.assertEqual(summary['total'], 2)
            self.assertAlmostEqual(summary['best'], 1.2)
            routes = exchange(**{'from': coin})['rows']
            self.assertEqual(len(routes), 1)
            self.assertEqual(routes[0]['path'], [coin, other, divine, coin])
            self.assertEqual(routes[0]['volume'], 10)
            self.assertEqual(routes[0]['stability'], 0)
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
            coin, divine = profit.COINS.values()
            hour = 1_800_000_000
            def market(a, b, u, v):
                return {'league': 'Test', 'market_pair': [a, b], 'volume_traded': {a: u, b: v}}

            initial = [market(divine, coin, 15, 5)]
            for index in range(25):
                name = 'currency-' + str(index)
                initial.extend([market(coin, name, 20, 40), market(name, divine, 10, 20)])

            with patch.object(app.time, 'time', return_value=hour+3600):
                app.ingest('poe1', hour-3600, {'markets': initial})
                app.ingest('poe1', hour, {'markets': initial})
            with app.db() as c:
                result = app.exchange.load(c, app.DB, 'poe1', 'Test', {'from': coin}, hour+3600)
                self.assertEqual(result['total'], 25)
                self.assertEqual(len(result['rows']), 20)
                self.assertTrue(all(row['stability'] is None for row in result['rows']))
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
CHAOS, DIVINE = profit.COINS['C'], profit.COINS['D']


def session_form(**fields):
    return dict(strategy='T17', scope='通貨與掉落頁', items='loot', quote='C', cadence=30) | fields


class ProfitTests(unittest.TestCase):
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

    def tick(self, seconds):
        while seconds:
            step = min(seconds, 10)
            self.now += step
            seconds -= step
            with profit.write(self.db):
                profit.advance(self.db, self.now)

    def start(self, realm='poe1', league='League', **fields):
        return profit.start(self.db, realm, league, session_form(**fields), self.now)

    def snap(self, sid, key, quantities, manual_prices=None, realm='poe1', league='League', **fields):
        values = {item: dict(quantity=qty, price=(manual_prices or {}).get(item))
                  for item, qty in quantities.items()}
        return profit.snapshot(self.db, realm, league, sid, key, dict(values=values) | fields, self.now)

    def summary(self, sid, snapshot_id, realm='poe1', league='League'):
        return profit.detail(self.db, realm, league, sid, snapshot_id)['valuation']

    def put_price(self, item, quote, price, hour, observed, realm='poe1', league='League'):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO market VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (realm, league, hour, item, quote, 10, 10 * price, price, observed, 'GGG test fixture'))

    def test_versioned_migration_keeps_all_old_records(self):
        other = app.DB.with_name('legacy.sqlite')
        with sqlite3.connect(other) as c:
            c.executescript("""
                CREATE TABLE runs(id INTEGER PRIMARY KEY,realm TEXT,league TEXT,ts INTEGER,
                                  strategy TEXT,minutes REAL,maps INTEGER,loot REAL,cost REAL);
                INSERT INTO runs VALUES(1,'poe1','League',1,'legacy',15,1,5,2);
                CREATE TABLE market(realm TEXT,league TEXT,hour INTEGER,item TEXT,quote TEXT,
                                    units REAL,quote_units REAL,price REAL,PRIMARY KEY(realm,league,hour,item,quote));
                INSERT INTO market VALUES('poe1','League',0,'a','b',1,2,2);
                CREATE TABLE builds(realm TEXT,league TEXT,day TEXT,build TEXT,item TEXT,affix TEXT,players INTEGER,sample INTEGER,
                                    PRIMARY KEY(realm,league,day,build,item,affix));
                INSERT INTO builds VALUES('poe1','League','2026-12-01','test','item','affix',1,2);
            """)
        with patch.object(app, 'DB', other), patch.object(app.time, 'time', return_value=NOW):
            app.init()
            app.init()
            result = app.data('poe1', 'League', 'b', 'a')
            with app.db() as c:
                self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0], profit.SCHEMA_VERSION)
            self.assertEqual(result['runs'][0]['strategy'], 'legacy')
            self.assertEqual(result['builds'][0]['build'], 'test')
            self.assertEqual(result['market'][0]['price'], 2)
            self.assertEqual(result['market'][0]['observed_at'], NOW)

    def test_pause_resume_and_recover_do_not_add_offline_time(self):
        sid = self.start()
        self.tick(30)
        profit.transition(self.db, 'poe1', 'League', sid, 'pause', self.now)
        self.now += 1200
        profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
        self.tick(20)
        self.now += 7200
        with patch.object(app.time, 'time', return_value=self.now):
            app.init()
        session = profit.view(self.db, 'poe1', 'League')['session']
        self.assertEqual((session['state'], session['elapsed']), ('paused', 50))
        profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
        self.tick(10)
        profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now, discard=True)
        self.assertEqual(profit.session_row(self.db, sid, 'poe1', 'League')['elapsed'], 60)

    def test_sleep_gap_pauses_checkpoint(self):
        sid = self.start()
        self.tick(10)
        self.now += 600
        with profit.write(self.db):
            profit.advance(self.db, self.now)
        row = profit.session_row(self.db, sid, 'poe1', 'League')
        self.assertEqual((row['state'], row['elapsed']), ('paused', 10))

    def test_cadence_15_and_30_from_baseline(self):
        for cadence in (15, 30):
            sid = self.start(cadence=cadence, tabs=['aaaaaaaaaa'], items='loot | Known Orb')
            running, previous = profit.automatic_candidate(self.db, self.now)
            self.assertEqual(previous, 0)
            baseline = profit.snapshot(self.db, 'poe1', 'League', sid, 'auto-0',
                                       {'values': {'loot': {'quantity': 0}}}, self.now,
                                       'auto', due_from=previous, revision=running['revision'])
            self.tick(cadence * 60 - 1)
            self.assertEqual(profit.view(self.db, 'poe1', 'League')['session']['remaining'], 1)
            self.assertIsNone(profit.automatic_candidate(self.db, self.now))
            self.tick(1)
            self.assertEqual(profit.automatic_candidate(self.db, self.now)[1], baseline)
            profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now, discard=True)

    def test_duplicate_requests_and_concurrent_manual_saves(self):
        sid = self.start()
        request = {'values': {'loot': {'quantity': 10, 'price': 100}}}

        def save(_):
            with app.db() as c:
                return profit.snapshot(c, 'poe1', 'League', sid, 'same-key', request, self.now)

        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(save, range(8)))
        self.assertEqual(len(set(ids)), 1)
        with self.assertRaisesRegex(ValueError, '有效時間'):
            profit.snapshot(self.db, 'poe1', 'League', sid, 'different-key', request, self.now)
        self.assertEqual(len(profit.view(self.db, 'poe1', 'League')['history']), 1)

    def test_auto_result_discarded_after_resume(self):
        sid = self.start(tabs=['aaaaaaaaaa'], items='loot | Known Orb')
        candidate, previous = profit.automatic_candidate(self.db, self.now)
        profit.transition(self.db, 'poe1', 'League', sid, 'pause', self.now)
        profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
        result = profit.snapshot(self.db, 'poe1', 'League', sid, 'auto-0',
                                 {'values': {'loot': {'quantity': 0}}}, self.now,
                                 'auto', due_from=previous, revision=candidate['revision'])
        self.assertIsNone(result)
        self.assertEqual(profit.view(self.db, 'poe1', 'League')['history'], [])

    def test_realms_leagues_and_scope_boundaries(self):
        sid1 = self.start()
        self.snap(sid1, 'start', {'loot': 10}, {'loot': 100})
        with self.assertRaisesRegex(ValueError, '暫停'):
            self.start(realm='poe2')
        profit.transition(self.db, 'poe1', 'League', sid1, 'pause', self.now)
        sid2 = self.start(realm='poe2')
        self.assertFalse(profit.view(self.db, 'poe2', 'League')['history'])
        with self.assertRaisesRegex(ValueError, '找不到'):
            self.snap(sid1, 'bad', {'loot': 15}, league='Other')
        with self.assertRaisesRegex(ValueError, '範圍'):
            self.snap(sid2, 'outside', {'other': 1}, realm='poe2')
        profit.transition(self.db, 'poe2', 'League', sid2, 'end', self.now, discard=True)
        profit.transition(self.db, 'poe1', 'League', sid1, 'end', self.now)
        sid3 = self.start(scope='另一個倉庫', items='loot\nnew')
        new = self.snap(sid3, 'start', {'loot': 12, 'new': 1}, {'loot': 120})
        self.assertEqual(self.summary(sid3, new)['state'], 'baseline')

    def test_fixed_beginning_price_and_incoming_transfer(self):
        sid = self.start()
        self.snap(sid, 'start', {'loot': 10}, {'loot': 100})
        self.tick(900)
        finish = self.snap(sid, 'finish', {'loot': 12}, {'loot': 120}, reviewed=True, maps=2)
        valuation = self.summary(sid, finish)
        self.assertEqual([valuation[k] for k in ('quantity', 'change', 'asset', 'net')], [200, 240, 440, 200])
        profit.review(self.db, 'poe1', 'League', sid, finish, dict(reviewed=True, maps=2, flows=[
            {'kind': 'in', 'item': 'loot', 'units': 2},
        ]))
        after = self.summary(sid, finish)
        self.assertEqual([after[k] for k in ('quantity', 'change', 'asset', 'external', 'net')], [200, 240, 440, 200, 0])

    def test_on_demand_strategy_revaluation_preserves_recorded_costs_and_history(self):
        self.now -= 120
        self.put_price('loot', CHAOS, 100, NOW-7200, NOW-3599)
        self.put_price('loot', CHAOS, 120, NOW-3600, NOW+1)
        sid = self.start(items='loot\nC')
        self.snap(sid, 'start', {'loot': 10, CHAOS: 20})
        self.tick(300)
        end = self.snap(sid, 'end', {'loot': 12, CHAOS: 10}, reviewed=True, finish='end', maps=2, flows=[
            dict(kind='inside_cost', item='C', units=10),
            dict(kind='outside_cost', item='C', units=30),
        ])
        before = profit.view(self.db, 'poe1', 'League')
        after = app.profit_insights.summarize(self.db, 'poe1', 'League', 'C', self.now)['strategies'][0]
        self.assertEqual((after['net'], after['cost'], after['maps'], after['sessions']), (160, 40, 2, 1))
        self.assertEqual((after['historical_rate'], after['current_rate'], after['comparable_seconds']),
                         (1920, 2400, 300))
        self.assertEqual(after['products'][0]['share'], 1)
        self.assertEqual(after['products'][0]['historical_price'], 100)
        self.assertEqual(after['expenses'][0]['units'], 40)
        self.assertEqual(after['rated_sessions'], 1)
        self.assertIsNone(after['volatility'])
        self.assertEqual(before, profit.view(self.db, 'poe1', 'League'))
        self.assertEqual(before['latest']['ts'], self.now)
        self.assertEqual(len(before['setup']['costs']), 2)
        self.assertEqual(self.summary(sid, end)['net'], 160)
        unavailable = app.profit_insights.summarize(self.db, 'poe1', 'League', 'C', self.now+8*3600)['strategies'][0]
        self.assertIsNone(unavailable['current_rate'])
        self.assertEqual(unavailable['comparable_seconds'], 0)
        self.assertEqual(app.profit_insights.summarize(self.db, 'poe2', 'League', 'C', self.now)['strategies'], [])
        self.assertIsNone(profit.last_setup(self.db, 'poe1', 'Other'))

    def test_strategy_rates_use_total_time_and_flag_high_value_output(self):
        items = 'rare\nrefund\nminor'
        for item, price in [('rare', 1000), ('refund', 2), ('minor', 1)]:
            self.put_price(item, CHAOS, price, NOW-3600, NOW)
        for seconds, quantity in [(120, 1), (480, 2)]:
            sid = self.start(items=items)
            self.snap(sid, 'start', {'rare': 0, 'refund': 0, 'minor': 0})
            self.tick(seconds)
            self.snap(sid, 'end', {'rare': quantity, 'refund': 1, 'minor': 1}, reviewed=True, finish='end')
        row = app.profit_insights.summarize(self.db, 'poe1', 'League', 'C', self.now)['strategies'][0]
        self.assertEqual(row['rated_sessions'], 2)
        self.assertAlmostEqual(row['historical_rate'], 3006 * 3600 / 600)
        self.assertAlmostEqual(row['median_rate'], (1003 * 3600 / 120 + 2003 * 3600 / 480) / 2)
        self.assertGreater(row['volatility'], 0)
        self.assertEqual(row['products'][0]['extreme'], 2)
        same_name = self.start(items=items, scope='不同倉庫')
        self.snap(same_name, 'start', {'rare': 0, 'refund': 0, 'minor': 0})
        rows = app.profit_insights.summarize(self.db, 'poe1', 'League', 'C', self.now)['strategies']
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[1]['historical_rate'])

    def test_profit_poll_only_fetches_stash_for_active_due_session(self):
        calls = []
        adapter = SimpleNamespace(
            connected_epoch=lambda: 1, blocked_until=lambda: 0, lock=threading.RLock(),
            counts=lambda *args, **kwargs: (calls.append(args) or {'loot': 2}),
        )
        with patch.object(app, 'STASH', adapter), patch.object(app.time, 'time', side_effect=lambda: self.now):
            app.try_automatic()
            self.assertEqual(calls, [])
            sid = self.start(items='loot | Known Orb', tabs=['aaaaaaaaaa'])
            app.try_automatic()
            self.assertEqual(len(calls), 1)
            profit.transition(self.db, 'poe1', 'League', sid, 'pause', self.now)
            self.now += 3600
            app.try_automatic()
            self.assertEqual(len(calls), 1)
            profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
            app.try_automatic()
            self.assertEqual(len(calls), 2)
            self.assertTrue(profit.detail(self.db, 'poe1', 'League', sid,
                                         profit.preceding(self.db, sid)['id'])['baseline'])
            profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now)
            app.try_automatic()
            self.assertEqual(len(calls), 2)

    def test_paged_history_has_no_duplicates_and_keeps_tail(self):
        sid = self.start()
        self.snap(sid, 'a', {'loot': 1}, {'loot': 1})
        for step in range(1, 5):
            self.tick(5)
            self.snap(sid, str(step), {'loot': step}, {'loot': 1})
        self.tick(15)
        profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now, discard=True)
        before, rows = None, []
        while True:
            page = profit.view(self.db, 'poe1', 'League', before=before, limit=2)
            rows.extend(page['history'])
            before = page['next_history']
            if before is None:
                break
        self.assertEqual(rows, profit.view(self.db, 'poe1', 'League')['history'])
        self.assertEqual(sum(row['seconds'] for row in rows), 35)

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

    def test_public_cache_cleanup_preserves_private_price_and_runs(self):
        when = self.now - 2 * 3600
        self.put_price('loot', CHAOS, 50, when, self.now)
        sid = self.start()
        snap = self.snap(sid, 'start', {'loot': 10})
        price_before = profit.detail(self.db, 'poe1', 'League', sid, snap)['items']['loot']['price']
        with self.db:
            self.db.execute("INSERT INTO runs VALUES(1,'poe1','League',0,'kept',1,1,3,2)")
        self.assertFalse(public_cache.has_legacy(self.db))
        self.assertTrue(public_cache.path_for(app.DB).is_file())
        with self.db:
            public_cache.prune(self.db, self.now + 8 * public_cache.DAY)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM market').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 1)
        self.assertEqual(profit.detail(self.db, 'poe1', 'League', sid, snap)['items']['loot']['price'], price_before)
        self.assertEqual(public_cache.usage(self.db, app.DB, self.now)['days'], 7)
        self.assertEqual(public_cache.usage(self.db, app.DB, self.now)['mib'], 256)

    def test_finish_saves_last_ten_minutes_atomically(self):
        sid = self.start()
        self.snap(sid, 'baseline', {'loot': 10}, {'loot': 100})
        self.tick(1800)
        self.snap(sid, 'first', {'loot': 12}, {'loot': 120}, reviewed=True)
        self.tick(600)
        with self.assertRaisesRegex(ValueError, '未快照'):
            profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now)
        with self.assertRaisesRegex(ValueError, '至少'):
            self.snap(sid, 'last', {}, finish='end')
        self.assertEqual(profit.session_row(self.db, sid, 'poe1', 'League')['state'], 'running')
        last = self.snap(sid, 'last', {'loot': 13}, {'loot': 120}, reviewed=True, finish='end')
        self.assertEqual(self.snap(sid, 'last', {'loot': 13}, finish='end'), last)
        view = profit.view(self.db, 'poe1', 'League')
        self.assertIsNone(view['session'])
        self.assertIsNone(view['pending'])
        self.assertEqual([(r['seconds'], r['valuation']['net']) for r in view['history']],
                         [(600, 120), (1800, 200), (0, None)])

    def test_explicit_discard_preserves_unknown_tail_and_no_baseline(self):
        sid = self.start()
        self.tick(300)
        with self.assertRaisesRegex(ValueError, '尚無期初快照'):
            profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now)
        with self.assertRaisesRegex(ValueError, '尚無本段'):
            self.snap(sid, 'first', {'loot': 1}, finish='end')
        profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now, discard=True)
        sid = self.start()
        self.snap(sid, 'baseline', {'loot': 10}, {'loot': 100})
        self.tick(600)
        live = profit.view(self.db, 'poe1', 'League', include_history=False)['pending']
        self.assertEqual((live['seconds'], live['valuation']), (600, {'state': 'unsnapped', 'net': None}))
        profit.transition(self.db, 'poe1', 'League', sid, 'pause', self.now)
        pause_at = self.now
        self.now += 3600
        profit.transition(self.db, 'poe1', 'League', sid, 'end', self.now, discard=True)
        rows = profit.view(self.db, 'poe1', 'League')['history']
        tails = {r['valuation']['state']: r for r in rows if r['id'] is None}
        self.assertEqual(tails['unbaselined']['seconds'], 300)
        self.assertEqual(tails['discarded']['seconds'], 600)
        self.assertEqual(tails['discarded']['ts'], pause_at)
        self.assertTrue(all(r['valuation']['net'] is None for r in tails.values()))

    def test_pause_boundary_excludes_rest_inventory_increase_and_decrease(self):
        sid = self.start(items='loot\nother')
        prices = {'loot': 100, 'other': 50}
        self.snap(sid, 'start', {'loot': 10, 'other': 10}, prices)
        self.tick(900)
        self.snap(sid, 'pre-break', {'loot': 12, 'other': 10}, prices, reviewed=True, finish='pause')
        self.now += 3600
        rest_inventory = {'loot': 18, 'other': 4}
        with self.assertRaisesRegex(ValueError, '繼續計時'):
            self.snap(sid, 'paused', rest_inventory, prices, reviewed=True)
        profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
        self.assertFalse(profit.view(self.db, 'poe1', 'League')['session']['has_baseline'])
        resumed = self.snap(sid, 'resume', rest_inventory, prices, reviewed=True)
        self.assertEqual(self.summary(sid, resumed)['state'], 'baseline')
        with self.assertRaisesRegex(ValueError, '沒有區間'):
            profit.review(self.db, 'poe1', 'League', sid, resumed, {'reviewed': True})
        self.tick(600)
        finish = self.snap(sid, 'finish', {'loot': 20, 'other': 4}, prices, reviewed=True, finish='end')
        self.assertEqual(self.summary(sid, finish)['net'], 200)
        history = profit.view(self.db, 'poe1', 'League')['history']
        self.assertEqual([(r['seconds'], r['valuation']['net']) for r in history],
                         [(600, 200), (0, None), (900, 200), (0, None)])

    def test_direct_pause_preserves_uncaptured_time_at_next_baseline(self):
        sid = self.start()
        self.snap(sid, 'baseline', {'loot': 10}, {'loot': 100})
        self.tick(480)
        profit.transition(self.db, 'poe1', 'League', sid, 'pause', self.now)
        self.now += 2700
        profit.transition(self.db, 'poe1', 'League', sid, 'resume', self.now)
        with self.assertRaisesRegex(ValueError, '上一筆快照'):
            self.snap(sid, 'stale', {'loot': 5}, expected_phase=0)
        self.snap(sid, 'new baseline', {'loot': 5}, {'loot': 100})
        self.tick(120)
        self.snap(sid, 'finish', {'loot': 7}, {'loot': 100}, reviewed=True, finish='end')
        rows = profit.view(self.db, 'poe1', 'League')['history']
        self.assertEqual([(r['seconds'], r['valuation']['net']) for r in rows],
                         [(120, 200), (480, None), (0, None)])

    def test_version_one_snapshot_and_flow_survive_boundary_migration(self):
        other = app.DB.with_name('version-one.sqlite')
        with sqlite3.connect(other) as c:
            c.row_factory = sqlite3.Row
            c.execute('CREATE TABLE market(realm TEXT,league TEXT,hour INT,item TEXT,quote TEXT,'
                      'units REAL,quote_units REAL,price REAL,PRIMARY KEY(realm,league,hour,item,quote))')
            profit.migrate_initial(c, self.now)
            with c:
                c.execute("""
                    INSERT INTO profit_sessions(id,realm,league,quote,strategy,scope,items,tabs,cadence,
                                                created_at,state,elapsed,clock_at)
                    VALUES(1,'poe1','League','C','test','scope','{"loot": ""}','[]',900,?,'running',60,?)
                """, (self.now - 60, self.now))
                baseline, _ = profit.interval(c, {}, None, {}, self.now, [], False)
                c.execute("INSERT INTO profit_snapshots VALUES(1,1,?,60,'manual','original',1,0,0,?)",
                          (self.now, json.dumps(baseline)))
                item_price = json.dumps({'value': 100, 'source': 'manual', 'legs': [], 'at': self.now})
                c.execute("INSERT INTO profit_items VALUES(1,'loot',5,?)", (item_price,))
                c.execute("INSERT INTO profit_flows VALUES(1,'in','loot',1,'old',?)", (item_price,))
        with patch.object(app, 'DB', other):
            app.init()
            with app.db() as c:
                self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(), [])
                previous = profit.detail(c, 'poe1', 'League', 1, 1)
                self.assertEqual(previous['items']['loot']['units'], 5)
                self.assertEqual(previous['flows'][0]['note'], 'old')
                self.assertFalse(profit.view(c, 'poe1', 'League')['session']['has_baseline'])
                profit.transition(c, 'poe1', 'League', 1, 'resume', self.now + 100)
                snapshot = profit.snapshot(c, 'poe1', 'League', 1, 'new-baseline',
                                           {'values': {'loot': {'quantity': 8}}}, self.now + 100)
                self.assertTrue(profit.detail(c, 'poe1', 'League', 1, snapshot)['baseline'])
                self.assertEqual(profit.preceding(c, 1)['elapsed'], 60)

    def test_pure_price_gain_does_not_create_farming_profit(self):
        sid = self.start()
        self.snap(sid, 'start', {'loot': 10}, {'loot': 100})
        self.tick(30)
        finish = self.snap(sid, 'finish', {'loot': 10}, {'loot': 120}, reviewed=True)
        value = self.summary(sid, finish)
        self.assertEqual([value[k] for k in ('quantity', 'change', 'net')], [0, 200, 0])

    def test_costs_and_transfers_not_double_counted(self):
        sid = self.start(items='C')
        self.snap(sid, 'start', {CHAOS: 10})
        self.tick(30)
        finish = self.snap(sid, 'finish', {CHAOS: 6}, reviewed=True, flows=[
            {'kind': 'inside_cost', 'item': 'C', 'units': 3},
            {'kind': 'out', 'item': 'C', 'units': 1},
            {'kind': 'outside_cost', 'item': 'C', 'units': 2},
            {'kind': 'internal', 'item': 'C', 'units': 5},
        ])
        value = self.summary(sid, finish)
        self.assertEqual([value[k] for k in ('quantity', 'external', 'inside_cost', 'outside_cost', 'net')],
                         [-4, -1, 3, 2, -5])

    def test_zero_missing_and_partial_prices_are_distinct(self):
        sid = self.start(items='C\nother\nunknown')
        self.snap(sid, 'start', {CHAOS: 10, 'other': 5, 'unknown': 0})
        self.tick(30)
        end = self.snap(sid, 'end', {CHAOS: 0, 'other': 6}, reviewed=True)
        details = profit.detail(self.db, 'poe1', 'League', sid, end)
        self.assertEqual(details['items'][CHAOS]['units'], 0)
        self.assertIsNone(details['items']['unknown']['units'])
        value = details['valuation']
        self.assertEqual(value['state'], 'incomplete')
        self.assertEqual(value['quantity'], -10)
        self.assertIsNone(value['net'])
        self.assertEqual((value['comparable'], value['total']), (1, 3))
        self.assertIn('other', value['unpriced'])
        self.tick(30)
        with self.assertRaisesRegex(ValueError, '至少'):
            self.snap(sid, 'bad', {})
        self.assertEqual(len(profit.view(self.db, 'poe1', 'League')['history']), 2)

    def test_new_item_reference_only_for_explicit_zero(self):
        sid = self.start(items='loot\nmissing')
        self.snap(sid, 'start', {'loot': 0, 'missing': 0})
        self.tick(30)
        finish = self.snap(sid, 'end', {'loot': 2, 'missing': 0}, {'loot': 120}, reviewed=True)
        result = self.summary(sid, finish)
        self.assertEqual(result['references']['loot']['reference_at'], self.now)
        self.assertEqual((result['quantity'], result['change'], result['net']), (240, 0, 240))

    def test_csv_accepts_zero_and_blank_and_rejects_duplicates(self):
        sid = self.start(items='C\nD')
        filename = '\ufeffitem,quantity,price\r\nC,0,\r\nD,,123\r\n'
        snap = profit.snapshot(self.db, 'poe1', 'League', sid, 'csv', {'csv': filename}, self.now, 'csv')
        details = profit.detail(self.db, 'poe1', 'League', sid, snap)
        self.assertEqual(details['items'][CHAOS]['units'], 0)
        self.assertIsNone(details['items'][DIVINE]['units'])
        with self.assertRaisesRegex(ValueError, '重複'):
            profit.csv_items(f'item,quantity\nC,1\n{CHAOS},2')

    def test_as_of_bridge_and_reproducible_snapshot(self):
        hour = self.now - 3600
        self.put_price('loot', CHAOS, 999, hour, self.now + 1)
        self.put_price('loot', CHAOS, 400, self.now, self.now)
        self.put_price('loot', CHAOS, 10, hour - 5 * 3600, self.now - 3600)
        self.put_price('loot', CHAOS, 500, hour, self.now, realm='poe2')
        self.put_price('loot', CHAOS, 500, hour, self.now, league='Other')
        self.put_price('loot', DIVINE, 2, hour, self.now)
        self.put_price(DIVINE, CHAOS, 100, hour, self.now)
        sid = self.start()
        snap = self.snap(sid, 'start', {'loot': 3}, {'loot': 1})
        self.tick(30)
        self.put_price('loot', DIVINE, 90, hour, self.now)
        detail = profit.detail(self.db, 'poe1', 'League', sid, snap)
        price = detail['items']['loot']['price']
        self.assertEqual(price['value'], 200)
        self.assertEqual(len(price['legs']), 2)
        self.assertEqual(price['legs'][0]['observed_at'], NOW)
        end = self.snap(sid, 'finish', {'loot': 4}, reviewed=True)
        self.assertEqual(profit.detail(self.db, 'poe1', 'League', sid, end)['items']['loot']['price']['value'], 999)
        self.assertEqual(self.summary(sid, end)['quantity'], 200)

    def test_stale_price_falls_back_only_to_explicit_manual_price(self):
        self.put_price('loot', CHAOS, 200, self.now - 6 * 3600, self.now - 3 * 3600)
        sid = self.start()
        session = profit.session_row(self.db, sid, 'poe1', 'League')
        price = profit.price_at(self.db, session, 'loot', self.now)
        self.assertEqual(price['source'], 'stale_or_no_route')
        self.assertIsNone(price['value'])
        self.assertEqual(profit.price_at(self.db, session, 'loot', self.now, manual=100)['value'], 100)

    def test_manual_trades_and_unclassified_adjustment(self):
        sid = self.start()
        self.snap(sid, 'baseline', {'loot': 10}, {'loot': 100})
        self.tick(5)
        trade = dict(key='sold', quote='C', kind='sale', item='loot', units=2, settlement=250, basis=200, fees=5)
        profit.trade(self.db, 'poe1', 'League', trade, self.now)
        profit.trade(self.db, 'poe1', 'League', trade, self.now)
        profit.trade(self.db, 'poe1', 'League', trade | dict(key='bought', kind='buy'), self.now)
        profit.trade(self.db, 'poe1', 'League', trade | dict(key='swap', kind='exchange'), self.now)
        self.tick(10)
        end = self.snap(sid, 'end', {'loot': 8}, {'loot': 120}, reviewed=True)
        self.assertEqual(self.summary(sid, end)['state'], 'unclassified')
        self.assertIsNone(self.summary(sid, end)['net'])
        trades = profit.view(self.db, 'poe1', 'League')['trades']
        self.assertEqual(len(trades), 3)
        self.assertEqual({r['kind']: r['realized'] for r in trades}, {'sale': 45, 'buy': None, 'exchange': None})

    def test_unknown_outside_cost_prevents_claiming_net(self):
        sid = self.start()
        self.snap(sid, 'baseline', {'loot': 1}, {'loot': 10})
        self.tick(15)
        end = self.snap(sid, 'end', {'loot': 2}, {'loot': 10}, reviewed=True, flows=[
            dict(kind='outside_cost', item='unpriced-ticket', units=1),
        ])
        result = self.summary(sid, end)
        self.assertIn('unpriced-ticket', result['missing'])
        self.assertIsNone(result['net'])

    def test_automatic_failure_creates_no_snapshot(self):
        sid = self.start(tabs=['aaaaaaaaaa'], items='loot | Known Orb')
        adapter = SimpleNamespace(
            connected_epoch=lambda: 1, blocked_until=lambda: self.now + 120, lock=threading.RLock(),
        )

        def offline(*args, **kwargs):
            raise stash_oauth.StashError('一個頁面讀取失敗')

        adapter.counts = offline
        with patch.object(app, 'STASH', adapter), patch.object(app.time, 'time', side_effect=lambda: self.now):
            app.try_automatic()
            self.assertEqual(profit.view(self.db, 'poe1', 'League')['history'], [])
            self.assertEqual(profit.session_row(self.db, sid, 'poe1', 'League')['retry_at'], NOW + 120)
            self.tick(120)
            adapter.counts = lambda *args, **kwargs: {'loot': 0}
            app.try_automatic()
        history = profit.view(self.db, 'poe1', 'League')['history']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['source'], 'auto')
        self.assertTrue(history[0]['complete'])


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.calls = []
        self.next_response = None

        def request(url, *, client_id, fields=None, token=None):
            self.calls.append((url, fields, token))
            if fields:
                return {'access_token': 'test-bearer', 'expires_in': 3600, 'token_type': 'bearer',
                        'scope': 'account:stashes'}, {}
            if isinstance(self.next_response, Exception):
                raise self.next_response
            return self.next_response, {}

        self.adapter = stash_oauth.StashOAuth(request=request, clock=lambda: self.now,
                                               client_id='registered-client')

    def begin(self):
        return parse_qs(urlsplit(self.adapter.begin('poe1')).query)

    def authorize(self):
        args = self.begin()
        self.adapter.callback(args['state'][0], 'authorization-code')
        return args

    def test_pkce_scope_and_state_validation(self):
        args = self.begin()
        with self.assertRaisesRegex(ValueError, 'state'):
            self.adapter.callback('wrong', 'authorization-code')
        self.assertEqual(self.calls, [])
        self.adapter.callback(args['state'][0], 'authorization-code')
        url, fields, token = self.calls[0]
        self.assertEqual(url, stash_oauth.AUTH + '/token')
        self.assertIsNone(token)
        self.assertNotIn('client_secret', fields)
        self.assertEqual(args['scope'], ['account:stashes'])
        self.assertEqual(args['redirect_uri'], [stash_oauth.REDIRECT])
        claimed = base64.urlsafe_b64encode(hashlib.sha256(fields['code_verifier'].encode()).digest()).decode().rstrip('=')
        self.assertEqual(args['code_challenge'], [claimed])
        with self.assertRaisesRegex(ValueError, 'state'):
            self.adapter.callback(args['state'][0], 'replay')
        self.adapter.logout()
        self.assertFalse(self.adapter.status()['connected'])

    def test_unsupported_realm_never_requests_inventory(self):
        with self.assertRaisesRegex(ValueError, 'PoE2'):
            self.adapter.begin('poe2')
        self.authorize()
        with self.assertRaisesRegex(ValueError, 'PoE2'):
            self.adapter.list_tabs('poe2', 'League')
        self.assertEqual(len(self.calls), 1)

    def test_unconfigured_expired_or_broad_scope_remains_disconnected(self):
        with self.assertRaisesRegex(ValueError, '核准'):
            stash_oauth.StashOAuth(request=self.adapter.request).begin('poe1')
        state = self.begin()['state'][0]
        self.now += 300
        with self.assertRaisesRegex(ValueError, '逾時'):
            self.adapter.callback(state, 'expired')
        self.assertEqual(self.calls, [])
        self.adapter.request = lambda *args, **kwargs: (
            dict(access_token='mock', token_type='bearer', scope='account:stashes account:profile',
                 expires_in=3600), {})
        with self.assertRaisesRegex(ValueError, '有效'):
            self.authorize()
        self.assertIsNone(self.adapter.connected_epoch())

    def test_logout_discards_in_flight_read_and_stops_next_page(self):
        self.authorize()
        request_started, finish_request = threading.Event(), threading.Event()
        requests = []

        def reading(url, **kwargs):
            requests.append(url)
            request_started.set()
            if not finish_request.wait(3):
                raise AssertionError('logout did not release the credential lock')
            return {'stash': {'id': 'aaaaaaaaaa', 'items': []}}, {}

        self.adapter.request = reading
        with ThreadPoolExecutor(max_workers=2) as pool:
            future = pool.submit(self.adapter.counts, 'poe1', 'League', ['aaaaaaaaaa', 'bbbbbbbbbb'],
                                 {CHAOS: 'Chaos Orb'})
            try:
                self.assertTrue(request_started.wait(2))
                pool.submit(self.adapter.logout).result(timeout=2)
                self.assertFalse(self.adapter.status()['connected'])
            finally:
                finish_request.set()
            with self.assertRaisesRegex(ValueError, '取消'):
                future.result(timeout=2)
        self.assertEqual(len(requests), 1)

    def test_stash_selected_child_stack_and_confirmed_zero(self):
        self.authorize()
        self.next_response = {'stashes': [
            {'id': 'aaaaaaaaaa', 'name': 'parent', 'children': [{'id': 'bbbbbbbbbb', 'name': 'child'}]},
        ]}
        self.assertEqual(self.adapter.list_tabs('poe1', 'League Name')[0]['id'], 'aaaaaaaaaa/bbbbbbbbbb')
        self.assertTrue(self.calls[-1][0].endswith('/League%20Name'))
        self.next_response = {'stash': {'id': 'aaaaaaaaaa', 'children': [{'id': 'bbbbbbbbbb', 'items': [
            {'id': 'stack', 'baseType': 'Chaos Orb', 'stackSize': 12},
        ]}]}}
        counts = self.adapter.counts('poe1', 'League', ['aaaaaaaaaa/bbbbbbbbbb'],
                                     {CHAOS: 'Chaos Orb', DIVINE: 'Divine Orb'})
        self.assertEqual(counts, {CHAOS: 12, DIVINE: 0})
        self.assertEqual(self.calls[-1][2], 'test-bearer')
        self.next_response = {'stash': {'id': 'aaaaaaaaaa'}}
        with self.assertRaisesRegex(ValueError, '未確認'):
            self.adapter.counts('poe1', 'League', ['aaaaaaaaaa'], {CHAOS: 'Chaos Orb'})

    def test_expired_or_denied_tokens_revoke_local_access(self):
        for code in (401, 403):
            self.authorize()
            self.next_response = urllib.error.HTTPError('https://example.invalid', code, 'Denied', {}, None)
            with self.assertRaisesRegex(ValueError, str(code)):
                self.adapter.list_tabs('poe1', 'League')
            self.assertFalse(self.adapter.status()['connected'])
            count = len(self.calls)
            with self.assertRaisesRegex(ValueError, '先授權'):
                self.adapter.list_tabs('poe1', 'League')
            self.assertEqual(len(self.calls), count)

    def test_rate_limit_waits_without_another_request(self):
        self.authorize()
        self.next_response = urllib.error.HTTPError('https://example.invalid', 429, 'Rate limit',
                                                   {'Retry-After': '7200'}, None)
        with self.assertRaisesRegex(ValueError, '429'):
            self.adapter.list_tabs('poe1', 'League')
        with self.assertRaisesRegex(ValueError, '暫停'):
            self.adapter.list_tabs('poe1', 'League')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.adapter.status()['retry_at'], NOW + 7200)

    def test_rate_limit_headers_at_capacity(self):
        headers = email.message.Message()
        headers['X-Rate-Limit-Rules'] = 'client,ip'
        headers['X-Rate-Limit-Client'] = '10:5:10,20:30:30'
        headers['X-Rate-Limit-Client-State'] = '10:5:0,20:30:0'
        headers['X-Rate-Limit-Ip'] = '9:10:10'
        headers['X-Rate-Limit-Ip-State'] = '8:10:0'
        self.assertEqual(stash_oauth.quota_delay(headers), 30)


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
        handler.path = '/profit/oauth_logout'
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
        with patch.object(app.STASH, 'logout') as logout:
            handler.do_POST()
        logout.assert_called_once()
        self.assertEqual(replies, [200])

    def test_callback_log_omits_authorization_query(self):
        handler, _ = self.handler()
        handler.path = '/oauth/callback?code=private-code&state=private-state'
        handler.command = 'GET'
        messages = []
        handler.log_message = lambda fmt, *args: messages.append(fmt % args)
        handler.log_request(303)
        self.assertEqual(messages, ['GET /oauth/callback 303'])

    def test_cross_site_get_and_callback_subresource_are_rejected(self):
        handler, replies = self.handler()
        handler.headers['Sec-Fetch-Site'] = 'cross-site'
        handler.path = '/profit?realm=poe1'
        handler.do_GET()
        self.assertEqual(replies, [403])
        handler.path = '/oauth/callback?state=fixture&code=fixture'
        handler.headers['Sec-Fetch-Mode'] = 'no-cors'
        handler.headers['Sec-Fetch-Dest'] = 'image'
        with patch.object(app.STASH, 'callback') as callback:
            handler.do_GET()
        callback.assert_not_called()
        self.assertEqual(replies, [403, 403])

    def test_oauth_callback_allows_registered_top_level_return(self):
        handler, replies = self.handler()
        handler.headers['Sec-Fetch-Site'] = 'cross-site'
        handler.headers['Sec-Fetch-Mode'] = 'navigate'
        handler.headers['Sec-Fetch-Dest'] = 'document'
        handler.path = '/oauth/callback?state=fixture&code=fixture&state=duplicate'
        handler.send_local = lambda code, kind, content, location=None: replies.append((code, location))
        with patch.object(app.STASH, 'callback') as callback:
            handler.do_GET()
            callback.assert_not_called()
            handler.path = '/oauth/callback?state=fixture&code=fixture'
            handler.do_GET()
            callback.assert_called_once_with('fixture', 'fixture')
        self.assertEqual(replies, [400, (303, '/#profit')])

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

    def test_private_automatic_snapshot_never_enters_public_network_or_cache(self):
        requests = []
        mock_token, mock_refresh, mock_item_id = 'test-access', 'test-refresh', 'synthetic-private-row'
        strategy = 'synthetic-local-profit'
        public_manifest = {'version': 1, 'realms': {}}

        def recorded_https(_handler, request):
            requests.append(request)
            url = urlsplit(request.full_url)
            if url.netloc == 'www.pathofexile.com' and url.path == '/oauth/token':
                body = dict(access_token=mock_token, refresh_token=mock_refresh, scope='account:stashes',
                            token_type='bearer', expires_in=3600)
            elif url.netloc == 'api.pathofexile.com' and url.path == '/stash/League/aaaaaaaaaa':
                body = dict(stash=dict(id='aaaaaaaaaa', items=[
                    dict(id=mock_item_id, baseType='Synthetic Orb', stackSize=17)]))
            elif url.netloc == 'raw.githubusercontent.com' and url.path.endswith('/market/manifest.json'):
                body = public_manifest
            else:
                self.fail('unexpected outbound destination')
            response = urllib.response.addinfourl(io.BytesIO(json.dumps(body).encode()),
                                                  email.message.Message(), request.full_url, 200)
            response.msg = 'OK'
            return response

        with (tempfile.TemporaryDirectory() as temp,
              patch.object(app, 'DB', Path(temp) / 'private.sqlite3'),
              patch.object(app.time, 'time', return_value=NOW),
              patch.object(urllib.request.HTTPSHandler, 'https_open', recorded_https)):
            app.init()
            adapter = stash_oauth.StashOAuth(client_id='fixture-client', clock=lambda: NOW)
            with patch.object(app, 'STASH', adapter):
                app.try_automatic()
                manual = app.profit_action('start', 'poe2', 'League',
                                           session_form(strategy=strategy))['session_id']
                app.profit_action('snapshot', 'poe2', 'League',
                                  dict(session_id=manual, key='csv', csv='item,quantity,price\nloot,4,1'))
                app.try_automatic()
                self.assertEqual(requests, [])
                app.profit_action('end', 'poe2', 'League', dict(session_id=manual, discard=True))
                consent = parse_qs(urlsplit(app.profit_action('oauth_begin', 'poe1', 'League', {})['url']).query)
                adapter.callback(consent['state'][0], 'synthetic-code')
                app.try_automatic()
                self.assertEqual(len(requests), 1)
                auto = app.profit_action('start', 'poe1', 'League',
                                         session_form(strategy=strategy, items='loot | Synthetic Orb',
                                                      tabs=['aaaaaaaaaa']))['session_id']
                app.try_automatic()
                self.assertEqual(len(requests), 2)
                app.profit_action('oauth_logout', 'poe1', 'League', {})
                app.try_automatic()
                self.assertEqual(len(requests), 2)
                self.assertEqual(app.github_json('fixture/public', 'market/manifest.json'), public_manifest)
                self.assertEqual(len(requests), 3)
            with app.db() as c:
                self.assertEqual(profit.detail(c, 'poe1', 'League', auto,
                                              profit.preceding(c, auto)['id'])['items']['loot']['units'], 17)
                self.assertEqual(profit.detail(c, 'poe2', 'League', manual,
                                              profit.preceding(c, manual)['id'])['items']['loot']['units'], 4)
                self.assertEqual(c.execute('SELECT COUNT(*) FROM public_market.report_objects').fetchone()[0], 0)
                private_dump = '\n'.join(c.iterdump())
                self.assertIn(strategy, private_dump)
                for confidential in (mock_token, mock_refresh, mock_item_id):
                    self.assertNotIn(confidential, private_dump)
        self.assertEqual([req.get_method() for req in requests], ['POST', 'GET', 'GET'])
        self.assertEqual(requests[1].get_header('Authorization'), 'Bearer ' + mock_token)
        self.assertTrue(requests[0].get_header('User-agent').startswith('OAuth fixture-client/'))
        self.assertIsNone(requests[0].get_header('Authorization'))
        self.assertIsNone(requests[2].get_header('Authorization'))
        self.assertIsNone(requests[2].data)
        for request in requests:
            wire = repr((request.full_url, request.data, request.header_items()))
            self.assertNotIn(strategy, wire)
            self.assertNotIn(mock_refresh, wire)
            self.assertNotIn(mock_item_id, wire)


if __name__ == '__main__':
    unittest.main()
