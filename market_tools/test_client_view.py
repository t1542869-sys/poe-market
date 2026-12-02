from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local import app
from market_tools import client_view

NOW = 1_800_000_000
C, D = app.market_data.COINS['C'], app.market_data.COINS['D']
ITEM = 'Metadata/Items/Currency/CurrencyAddModToRare'


class MarketViewTests(unittest.TestCase):
    def test_cached_volume_value_conversion_and_missing_are_distinct(self):
        with tempfile.TemporaryDirectory() as root, patch.object(app,'DB',Path(root)/'data.sqlite3'):
            app.init()

            def ingest(hour, entries, realm='poe2'):
                app.ingest(realm,hour,{'markets': [dict(league='Fixture',market_pair=[a,b],
                    volume_traded={a:x,b:y}) for (a,b,x,y) in entries]})

            ingest(NOW-3*3600, [(ITEM,D,5,10),(D,C,1,200)])
            ingest(NOW-2*3600, [(ITEM,D,0,0)])
            ingest(NOW-3600, [(D,C,1,300)])
            ingest(NOW, [(ITEM,D,8,24),(D,C,2,600)])
            ingest(NOW, [(ITEM,C,2,13)], realm='poe1')
            with closing(app.db()) as db:
                rows = client_view.series(db,'poe2','Fixture',ITEM,C,D,NOW,24)
                six = rows[-5:]
                self.assertEqual([r['state'] for r in six],[
                    'missing','converted','unavailable_path','unreported','converted'])
                self.assertEqual([r['units'] for r in six], [None,5,0,None,8])
                self.assertEqual([r['price'] for r in six], [None,400,None,None,900])
                self.assertTrue(all(r['quote_units'] is None for r in six))
                direct = client_view.series(db,'poe2','Fixture',ITEM,D,None,NOW,24)
                self.assertEqual(direct[-3]['state'],'zero_trades')
                self.assertEqual((direct[-1]['price'],direct[-1]['units'],direct[-1]['quote_units']),(3,8,24))
                report = client_view.report(db,'poe2','Fixture','C')
                current = next(row for row in report['metrics'] if row['item_id']==ITEM)
                self.assertEqual((current['relative_volume'],current['observed_hours']),(3.2,2))
                self.assertEqual(client_view.report(db,'poe1','Fixture','C')['metrics'][0]['quote_units'],13)

    def test_exact_price_changes_across_all_four_windows(self):
        with tempfile.TemporaryDirectory() as root, patch.object(app, 'DB', Path(root)/'data.sqlite3'):
            app.init()
            for lag, price in [(0,16),(1,8),(4,4),(24,2),(168,1)]:
                app.ingest('poe2', NOW-lag*3600, {'markets':[
                    {'league':'Scoped','market_pair':[ITEM,C],'volume_traded':{ITEM:2,C:2*price}},
                ]})
            with closing(app.db()) as db:
                result = client_view.report(db,'poe2','Scoped','C',NOW)['metrics'][0]
            self.assertEqual(result['changes'], {1:100,4:300,24:700,168:1500})
