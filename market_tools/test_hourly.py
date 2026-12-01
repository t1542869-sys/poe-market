import gzip
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError

from market_tools.hourly import hourly_report, update, HOUR, COINS
from market_tools.ninja import update as estimates

NOW = 1796097600
CARD = 'Metadata/Items/DivinationCards/Test'


def file(root, realm, hour, rows):
    path = root / realm / f'{hour}.json.gz'
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(gzip.compress(json.dumps(dict(next_change_id=hour+HOUR,markets=[
        dict(league='L', market_pair=[item,quote], volume_traded={item:q,quote:v}) for item,quote,q,v in rows
    ])).encode()))


class HourlyTest(unittest.TestCase):
    def test_two_sides_and_no_trades_vs_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            file(root,'poe1',NOW,[(CARD,COINS['C'],20,100), ('odd','other',1,2)])
            file(root,'poe1',NOW-HOUR,[])
            file(root,'poe1',NOW-4*HOUR,[(CARD,COINS['C'],10,20)])
            row, = hourly_report(root,'poe1',NOW)['leagues']['L']['metrics']
            self.assertEqual((row['price'],row['units'],row['quote_units']), (5,20,100))
            self.assertEqual((row['comparison_states'][1],row['comparison_states'][24]),('zero_trades','missing'))
            self.assertEqual(row['changes'][4],150)
            self.assertEqual(row['reason'],'insufficient_samples')
            self.assertIn('odd',hourly_report(root,'poe1',NOW)['leagues']['L']['items'])

    def test_real_archives_cover_every_item_in_two_realms(self):
        root = Path('market')
        for realm in ('poe1','poe2'):
            path = next((root/realm).glob('*.json.gz'))
            hour = int(path.name.split('.')[0])
            raw = json.loads(gzip.decompress(path.read_bytes()))
            report = hourly_report(root,realm,hour)
            for league, entry in report['leagues'].items():
                self.assertEqual(set(entry['items']),{x for m in raw['markets'] if m['league']==league
                                                     for x in m['market_pair']})
            if realm == 'poe1':
                self.assertTrue(any('命運卡' in entry['categories'] for entry in report['leagues'].values()))

    def test_rerun_keeps_same_files_and_advances_each_realm(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)/'market'
            out = Path(d)/'reports'
            for realm in ('poe1','poe2'):
                file(root,realm,NOW,[(CARD,COINS['D'],3,3)])
            (root/'manifest.json').write_text(json.dumps(dict(version=1,realms={r:dict(
                first=NOW,next=NOW+HOUR,status='ok') for r in ('poe1','poe2')})))
            first = update(root,out,NOW+HOUR)
            files = {f:f.stat().st_mtime_ns for f in out.rglob('*.json*')}
            self.assertEqual(update(root,out,NOW+HOUR),first)
            self.assertEqual({f:f.stat().st_mtime_ns for f in files},files)

    def test_estimates_separate_variants_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)/'ninja.json'
            def fetch(path,etag):
                self.assertIn('/poe1/api/economy/stash/current/item/overview',path)
                return {'lines':[dict(id=1,name='A',variant=v,chaosValue=5,listingCount=12)
                                  for v in ('a','b')]},'"fixture"'
            status,val = estimates(out,'poe1','L','UniqueWeapon',NOW,fetch)
            self.assertEqual(status,'ok')
            self.assertEqual({x['variant']['variant'] for x in val['rows']},{'a','b'})
            self.assertTrue(all(x['units_traded'] is None for x in val['rows']))
            self.assertEqual(estimates(out,'poe1','L','UniqueWeapon',NOW+1,lambda *_: self.fail())[0],'deferred')
            def unchanged(_,etag):
                self.assertEqual(etag,'"fixture"')
                raise HTTPError('https://poe.ninja',304,'',{},None)
            self.assertEqual(estimates(out,'poe1','L','UniqueWeapon',NOW+HOUR,unchanged)[0],'unchanged')

    def test_listing_samples_separate_rolls_and_drop_seller_ids(self):
        from market_tools.listings import summarize
        data = dict(realm='poe1', league='L', complete=True, source='official sample', observed_at=NOW,
                    listings=[dict(id=str(i),item_id='x',quote_id='C',price=10+i,corrupted=corrupt,
                                   variant='a',seller_ref='private') for i, corrupt in enumerate((False,True))])
        report = summarize(data)
        self.assertEqual(len(report['rows']),2)
        self.assertNotIn('private',str(report))
        self.assertTrue(all(row['units_traded'] is None for row in report['rows']))

    def test_cross_conversion_keeps_route_and_no_phantom_quantity(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            file(root,'poe1',NOW,[('item',COINS['D'],5,10),(COINS['D'],COINS['C'],10,1000)])
            rows=hourly_report(root,'poe1',NOW)['leagues']['L']['metrics']
            row=next(r for r in rows if r['item_id']=='item' and r['quote']=='C')
            self.assertEqual(row['price'],200)
            self.assertIsNone(row['quote_units'])
            self.assertEqual(row['unit_basis_quote'],COINS['D'])
            self.assertEqual([part['price'] for part in row['exchange_path']],[2,100])

    def test_private_estimate_history_stores_changed_rows_only(self):
        from market_tools.ninja_series import open_series,observe,view
        with open_series(':memory:') as db:
            for i,price in enumerate((10,10,15)):
                row=dict(id='alt',name='name',listingCount=3,chaosValue=price)
                observe(db,'poe1','L','UniqueWeapon',NOW+i*HOUR,lambda *_:({'lines':[row]},'tag'))
            snapshot=view(db,'poe1','L','UniqueWeapon')
            self.assertEqual(snapshot['publication'],'private')
            item=snapshot['rows'][0]['item_key']
            history=view(db,'poe1','L','UniqueWeapon',item)['rows']
            self.assertEqual([row['value']['values']['chaosValue'] for row in history],[15,10])
            self.assertTrue(all(row['value']['units_traded'] is None for row in history))
