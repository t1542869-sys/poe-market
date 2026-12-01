import tempfile, unittest, urllib.error
from pathlib import Path
from unittest.mock import patch
import app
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
            app.save('cloud_repo','test/repo'); manifest={'version':1,'realms':{'poe2':{'first':h,'next':h+3600,'status':'ok'}}}
            with patch.object(app.time, 'time', return_value=h+3600), patch.object(app,'github_json',side_effect=[manifest,{**payload(10,100),'next_change_id':h+3600}]):app.sync_cloud('poe2')
            self.assertEqual(app.data('poe2','Test','b','a')['market'][0]['price'],10)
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

if __name__=='__main__':unittest.main()
