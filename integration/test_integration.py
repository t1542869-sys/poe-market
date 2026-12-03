import gzip
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from analysis.test_feedback import fixture
from integration import dashboard, reader, worker
from local import app, public_cache
from market_tools.hourly import update
from market_tools.ninja_series import open_series,observe

NOW=1796101200


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.private=self.root/'private'
        self.public=self.root/'public'
        self.market=self.public/'market'
        self.env=patch.dict('os.environ',POE_PRIVATE_ROOT=str(self.private),POE_REPORT_FIXTURE_ROOT=str(self.public))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.dbpatch=patch.object(app,'DB',self.root/'client.sqlite3')
        self.dbpatch.start()
        self.addCleanup(self.dbpatch.stop)
        app.init()

    def test_combined_sources_and_private_scheduling(self):
        self.private.mkdir()
        (self.private/'settings.json').write_text(json.dumps(dict(private_research=True)))
        boundary=NOW//3600*3600
        fixture(self.market,boundary)
        update(self.market,self.public/'market_index',boundary+120)
        import_data=dict(realm='poe1',league='L',patch='p',mode='trade',cohort='local approved',
                         source='https://example.org/dataset',observed_at=boundary-3600,denominator=100,
                         features=[dict(kind='rare',id='raw/item',count=20)],
                         public_aggregation_allowed=True)
        guide=dict(id='proof',realm='poe1',league='L',patch='p',observed_at=boundary-3600,build='Test',
                   source_url='https://example.org/guide',evidence='approved',
                   claims=[dict(id='raw/item',kind='material',role='required',relation='crafts',evidence='proof')],
                   public_aggregation_allowed=True)
        with patch('time.time',return_value=boundary+90):
            dashboard.import_local('adoption','poe1','L',import_data)
            dashboard.import_local('radar','poe1','L',guide)
        now=boundary+120
        run=worker.run(self.private,self.market,'sample',now)
        self.assertEqual(run['research'],'ok')
        self.assertEqual(run['radar'],'not_configured')
        second=worker.run(self.private,self.market,'sample',now+5)
        self.assertEqual(second,run)
        with app.db() as db:
            data=dashboard.load(db,'market','poe1','L',{},now=now)
            self.assertEqual(data['observed_at'],boundary-3600)
            self.assertTrue(data['rows'])
            research=dashboard.load(db,'research','poe1','L',{},now=now)
            target=research['index']['events'][0]['path']
            detail=dashboard.load(db,'research','poe1','L',{'event':target},now=now)['event']
            self.assertTrue(detail['hypotheses'])
            self.assertTrue(any(x['source_type']=='player_adoption' for x in detail['support']))
            self.assertEqual(detail['ai']['status'],'disabled')
            summary = dashboard.load(db,'research','poe1','L',{'summary':'1'},now=now)
            self.assertTrue(summary['events'])
            self.assertEqual(summary['adoption'][0]['rate'], 0.2)
            self.assertNotIn('health', summary)
            outcomes = dashboard.load(db,'research','poe1','L',{'event':target,'outcomes':'1'},now=now)
            self.assertEqual({row['status'] for row in outcomes['outcomes']}, {'not_due'})
            model_results = self.private / 'analysis' / 'outcomes' / 'poe1'
            model_results.mkdir(parents=True)
            (model_results / (detail['id'] + '-3.json')).write_text(json.dumps(dict(
                schema_version=1, forecast_id=detail['id'], status='settled',
                percent_change=-2.5, evaluated_at=now + 3*3600)))
            outcomes = dashboard.load(db,'research','poe1','L',{'event':target,'outcomes':'1'},now=now+3*3600)
            self.assertEqual(outcomes['outcomes'][0]['change'], -2.5)
            self.assertEqual(dashboard.load(db,'adoption','poe1','L',{},now=now)['rows'][0]['sample'],20)
            self.assertEqual(dashboard.load(db,'radar','poe1','L',{},now=now)['guides'][0]['id'],'proof')
            self.assertEqual(dashboard.load(db,'estimates','poe1','L',{},now=now)['status'],'not_configured')
            with self.assertRaises(ValueError):
                dashboard.load(db,'research','poe2','L',{'event':target},now=now)

    def test_watch_and_health_reuse_scoped_cache(self):
        boundary = NOW // 3600 * 3600
        fixture(self.market, boundary, hours=10)
        update(self.market, self.public/'market_index', boundary+120)
        with app.db() as db:
            params = {'watch':'["raw/item","missing"]', 'only_watch':'1'}
            data = dashboard.load(db, 'market', 'poe1', 'L', params, now=boundary+120)
            self.assertEqual([row['item_id'] for row in data['watch_rows']], ['raw/item'])
            self.assertEqual(data['rows'], data['watch_rows'])
            summary = dashboard.load(db, 'market', 'poe1', 'L', {'summary':'1', 'watch':'["raw/item"]'},
                                     now=boundary+120)
            self.assertEqual(summary['watch_rows'], data['watch_rows'])
            self.assertTrue(all(row['state']=='trades' and row['changes']['4'] is not None
                                for row in summary['movers']))
            self.assertNotIn('items', summary)
            filtered = dashboard.load(db, 'market', 'poe1', 'L', {'trade_state':'converted'}, now=boundary+120)
            self.assertTrue(all(row['state']=='converted' for row in filtered['rows']))
            with self.assertRaises(ValueError):
                dashboard.load(db, 'market', 'poe1', 'L', {'watch':'[{}]'}, now=boundary+120)
            with patch.object(dashboard, 'fetcher', side_effect=AssertionError('health fetched upstream')):
                health = dashboard.load(db, 'health', 'poe1', 'L', {}, now=boundary+120)['rows']
                other = dashboard.load(db, 'health', 'poe2', 'L', {}, now=boundary+120)['rows']
            self.assertEqual(health[0]['observed_at'], boundary-3600)
            self.assertEqual(other[0]['status'], 'not_read')

    def test_public_cache_etag_reuse_offline_and_eviction(self):
        with app.db() as db:
            path='analysis/latest/poe1/index.json'
            payload=json.dumps(dict(schema_version=1,events=[],realm='poe1')).encode()
            responses=[]
            def f(repo,path,tag):
                responses.append(tag)
                if tag:
                    raise HTTPError(path,304,'not modified',{},None)
                return payload,'tag1'
            self.assertEqual(reader.report(db,reader.LICENSED_REPO,path,f,NOW)[1],'ok')
            self.assertEqual(reader.report(db,reader.LICENSED_REPO,path,f,NOW+1)[1],'cached')
            self.assertEqual(reader.report(db,reader.LICENSED_REPO,path,f,NOW+1000)[1],'cached')
            self.assertEqual(responses,[None,'tag1'])
            data,status,at=reader.report(db,reader.LICENSED_REPO,path,
                                         lambda *_:(_ for _ in ()).throw(OSError('offline')),NOW+2000)
            self.assertEqual(status,'stale')
            self.assertEqual(data['events'],[])
            self.assertEqual(at,NOW+1000)
            with self.assertRaisesRegex(ValueError,'位置'):
                reader.report(db,reader.LICENSED_REPO,'../private.sqlite3',f,NOW)
            with db:
                public_cache.prune(db,NOW+8*86400)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM public_market.report_objects').fetchone()[0],0)

    def test_guide_cost_only_uses_exact_same_league_listings(self):
        from market_tools.ninja_series import observe, open_series

        self.private.mkdir()
        now = NOW
        variant = dict(variant='A', corrupted=None, links=None, gemLevel=None, gemQuality=None)
        guide = dict(id='build-cost', realm='poe1', league='L', patch='p', observed_at=now-7200,
                     build='Fixture', source_url='https://example.org/guide', evidence='approved',
                     claims=[dict(id='id', kind='unique', role='required', evidence='fixture', variant=variant, slot='Ring 1'),
                             dict(id='id', kind='unique', role='required', evidence='fixture', variant=variant, slot='Ring 2'),
                             dict(id='other', kind='rare', role='required', evidence='fixture')])
        with patch('time.time', return_value=now-3600):
            dashboard.import_local('radar','poe1','L',guide)

        with app.db() as db:
            absent = dashboard.load(db,'radar','poe1','L',{'guide':'build-cost'},now=now)
            self.assertIsNone(absent['subtotal'])
            self.assertEqual({row['state'] for row in absent['rows']}, {'no_local_listings'})

        def payload(price):
            return lambda *_: ({'lines':[{'id':'id', 'name':'Only A', 'chaosValue':price, 'variant':'A'}]}, 'tag')

        with open_series(self.private/'economy.sqlite3') as quotes:
            observe(quotes,'poe1','L','UniqueWeapon',now-7200,fetch=payload(8))
            observe(quotes,'poe1','Other','UniqueWeapon',now-3600,fetch=payload(999))
            observe(quotes,'poe1','L','UniqueArmour',now+3600,fetch=payload(100))
        with app.db() as db:
            estimate = dashboard.load(db,'radar','poe1','L',{'guide':'build-cost'},now=now)
            self.assertEqual((estimate['coverage'],estimate['total'],estimate['subtotal']),(2,3,16))
            self.assertEqual(estimate['source_type'],'listing_estimate')
            self.assertEqual(estimate['rows'][0]['name'], 'Only A')
            self.assertEqual([row['state'] for row in estimate['rows']],
                             ['priced','priced','rare_profile_unavailable'])
            query = {'item':'id','source':'listing_estimate','variant':json.dumps(variant)}
            listing = dashboard.load(db,'price','poe1','L',query,now=now)
            self.assertEqual((listing['price'],listing['quality']),(8,'listing_estimate'))
            for key, value in [('item_level','82'), ('affixes','[{"id":"test","tier":1}]'), ('kind','rare')]:
                unknown = dashboard.load(db,'price','poe1','L',dict(query, **{key:value}),now=now)
                self.assertIsNone(unknown['price'])
                self.assertEqual(unknown['quality'],'rare_profile_unavailable')
            self.assertIsNone(estimate['rows'][2]['price'])
            with self.assertRaises(ValueError):
                dashboard.load(db,'radar','poe1','Other',{'guide':'build-cost'},now=now)

    def test_listing_labels_preserve_source_ids_variants_and_realm(self):
        self.private.mkdir()
        lines = [dict(id=101, name='Same Name', variant='A', baseType='Leather Belt', chaosValue=8),
                 dict(id=102, name='Same Name', variant='B', baseType='Leather Belt', chaosValue=15),
                 dict(id=103, name='Unverified Same Name', baseType='Leather Belt')]
        with open_series(self.private/'economy.sqlite3') as store:
            observe(store, 'poe1', 'L', 'UniqueAccessory', NOW, lambda *_: ({'lines': lines}, 'one'))
            observe(store, 'poe2', 'L', 'UniqueAccessories', NOW,
                    lambda *_: ({'lines': [dict(lines[0], itemId='Same Name Leather Belt')]}, 'two'))
        with app.db() as db, patch.object(dashboard.item_catalog, 'unique_names',
                side_effect=lambda realm, _: {'Same Name': '測試名稱'} if realm == 'poe1' else {}):
            first = dashboard.load(db, 'estimates', 'poe1', 'L', {}, now=NOW)['rows']
            second = dashboard.load(db, 'estimates', 'poe2', 'L', {}, now=NOW)['rows']
            self.assertEqual(dashboard.load(db, 'estimates', 'poe1', 'Other', {}, now=NOW)['rows'], [])
            self.assertEqual([(row['id'], row['name_zh']) for row in first],
                             [(101, '測試名稱'), (102, '測試名稱'), (103, None)])
            self.assertEqual((second[0]['id'], second[0]['name_zh']), ('Same Name Leather Belt', None))
            self.assertEqual(first[0]['base_type'], 'Leather Belt')
            self.assertNotEqual(first[0]['item_key'], first[1]['item_key'])
            history = dashboard.load(db, 'estimates', 'poe1', 'L',
                                     dict(league_id='L', category='UniqueAccessory', item_key=first[1]['item_key']),
                                     now=NOW)['rows']
            self.assertEqual(history[0]['value']['values']['chaosValue'], 15)

    def test_overview_uses_local_four_hour_metric_keys(self):
        boundary = NOW
        quote = app.market_data.COINS['C']
        for offset, amount in [(4,1), (0,3)]:
            app.ingest('poe1',boundary-offset*3600,{'markets':[
                {'league':'L','market_pair':['fixture',quote],'volume_traded':{'fixture':1,quote:amount}}
            ]})
        with app.db() as db:
            result = dashboard.load(db,'market','poe1','L',{'summary':'1'},now=NOW+3600)
            self.assertEqual(result['movers'][0]['changes'][4],200)

    def test_price_query_direct_market_and_as_of_isolation(self):
        now = NOW + 3600
        coin = app.market_data.COINS['C']
        item = 'Metadata/Items/Fixture/Material'
        app.ingest('poe1', NOW, {'markets': [
            {'league':'L','market_pair':[item, coin],'volume_traded':{item:3,coin:15}},
        ]})
        app.ingest('poe1', NOW+3600, {'markets': [
            {'league':'L','market_pair':[item, coin],'volume_traded':{item:3,coin:90}},
        ]})
        with app.db() as db:
            data = dashboard.load(db,'price','poe1','L',{'item':item},now=now)
            self.assertEqual((data['price'],data['observed_at'],data['quality']),(5,NOW,'direct'))
            self.assertIsNone(dashboard.load(db,'price','poe1','Other',{'item':item},now=now)['price'])
            self.assertIsNone(dashboard.load(db,'price','poe2','L',{'item':item},now=now)['price'])
            with self.assertRaises(ValueError):
                dashboard.load(db,'price','poe1','L',{'item':item,'as_of':str(now+1)},now=now)

    def test_listing_price_uses_retained_variant_observation_at_cutoff(self):
        self.private.mkdir()
        hour = app.market_data.HOUR
        variant = dict(variant='A', corrupted=None, links=None, gemLevel=None, gemQuality=None)
        alternate = dict(variant, variant='B')

        def line(name, price):
            return dict(id='one', name='Fixture', variant=name, chaosValue=price)

        def snapshot(store, league, t, lines, realm='poe1'):
            category = 'UniqueWeapon' if realm == 'poe1' else 'UniqueWeapons'
            return observe(store, realm, league, category, t,
                           fetch=lambda *_: ({'lines': lines}, str(t)))

        with open_series(self.private/'economy.sqlite3') as store:
            snapshot(store, 'L', NOW, [line('A', 8), line('B', 4)])
            snapshot(store, 'L', NOW+hour, [line('A', 12), line('B', 4)])
            repeated = snapshot(store, 'L', NOW+2*hour, [line('A', 12), line('B', 4)])
            self.assertEqual((repeated['observed_at'], repeated['changed']), (NOW+2*hour, 0))
            snapshot(store, 'L', NOW+3*hour, [line('B', 4)])
            snapshot(store, 'Other', NOW, [line('A', 999)])
            snapshot(store, 'L', NOW, [line('A', 9999)], realm='poe2')

        with app.db() as db:
            def quote(cutoff, identity=variant, league='L', realm='poe1'):
                return dashboard.load(db, 'price', realm, league, {
                    'item':'one', 'source':'listing_estimate', 'variant':json.dumps(identity),
                    'as_of':str(cutoff),
                }, now=NOW+4*hour)

            for cutoff, price, observed in [
                (NOW-1, None, None),
                (NOW, 8, NOW),
                (NOW+hour-1, 8, NOW),
                (NOW+hour, 12, NOW+hour),
                (NOW+2*hour, 12, NOW+hour),
                (NOW+3*hour-1, 12, NOW+hour),
                (NOW+3*hour, None, None),
                (NOW+4*hour, None, None),
            ]:
                with self.subTest(cutoff=cutoff):
                    result = quote(cutoff)
                    self.assertEqual((result['price'], result['observed_at']), (price, observed))
                    self.assertEqual(result['quality'], 'no_exact_listing' if price is None else 'listing_estimate')
            self.assertEqual((quote(NOW+4*hour, alternate)['price'],
                              quote(NOW+4*hour, alternate)['observed_at']), (4, NOW))
            self.assertEqual(quote(NOW, league='Other')['price'], 999)
            self.assertEqual(quote(NOW, realm='poe2')['price'], 9999)
            self.assertIsNone(quote(NOW, league='Unknown')['price'])

    def test_market_price_distinguishes_incomplete_and_confirmed_zero_volume(self):
        coin = app.market_data.COINS['C']
        cases = {
            'missing-item-side': (None, 7, 'incomplete_volume'),
            'missing-quote-side': (3, None, 'incomplete_volume'),
            'zero-and-missing': (0, None, 'incomplete_volume'),
            'both-missing': (None, None, 'incomplete_volume'),
            'one-sided-zero': (3, 0, 'incomplete_volume'),
            'zero-with-positive-quote': (0, 7, 'incomplete_volume'),
            'both-zero': (0, 0, 'zero_trades'),
        }
        app.ingest('poe1', NOW, {'markets': []})
        later = NOW + 24*3600
        app.ingest('poe1', later, {'markets': [
            {'league':'L', 'market_pair':['one-sided-zero', coin], 'volume_traded':{'one-sided-zero':2, coin:6}},
        ]})
        with app.db() as db:
            db.executemany("""
                INSERT INTO public_market.market(realm,league,hour,item,quote,units,quote_units)
                VALUES ('poe1','L',?,?,?,?,?)
            """, [(NOW, item, coin, units, amount) for item, (units, amount, _) in cases.items()])
            for item, (units, amount, state) in cases.items():
                with self.subTest(item=item):
                    result = dashboard.load(db, 'price', 'poe1', 'L', {'item':item}, now=NOW+3600)
                    self.assertEqual((result['quality'], result['price']), (state, None))
                    self.assertEqual((result['units'], result['quote_units']), (units, amount))
            missing = dashboard.load(db, 'price', 'poe1', 'L', {'item':'unreported'}, now=NOW+3600)
            self.assertEqual(missing['quality'], 'unreported')
            current = dashboard.load(db, 'price', 'poe1', 'L', {'item':'one-sided-zero'}, now=later+3600)
            self.assertEqual((current['quality'], current['price'], current['change24']), ('direct', 3, None))

    def test_private_estimates_never_enter_public_cache(self):
        self.private.mkdir()
        with open_series(self.private/'economy.sqlite3') as store:
            observe(store,'poe1','ninja','UniqueWeapon',NOW,lambda *_:({'lines':[
                dict(id='one',name='Private series',listingCount=10,chaosValue=5)]},'tag'))
        with app.db() as db:
            self.assertEqual(dashboard.load(db,'estimates','poe1','L',{},now=NOW)['rows'], [])
            estimates=dashboard.load(db,'estimates','poe1','ninja',{},now=NOW)
            self.assertEqual(estimates['rows'][0]['values']['chaosValue'],5)
            self.assertIsNone(estimates['rows'][0]['units_traded'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM public_market.report_objects').fetchone()[0],0)
