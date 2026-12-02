import gzip
import json
from pathlib import Path
import tempfile
import unittest

from analysis.engine import C,D,HOUR,PRIOR
from analysis.feedback import DAY,empty,evaluate_daily,key,read_state
from analysis.knowledge import explain, permitted
from analysis.pipeline import cycle, load_approved, scheduled_cycle
from public_contract import check

NOW=1796101200


def fixture(market, boundary, hours=30):
    start=boundary-hours*HOUR
    for realm in ('poe1','poe2'):
        dest=market/realm
        dest.mkdir(parents=True,exist_ok=True)
        for i,h in enumerate(range(start,boundary,HOUR)):
            data=dict(next_change_id=h+HOUR,markets=[
                dict(league='L',market_pair=['raw/item',C],volume_traded={'raw/item':50,C:50+i*8}),
                dict(league='L',market_pair=['raw/item',D],volume_traded={'raw/item':25,D:125+i*4}),
            ])
            (dest/f'{h}.json.gz').write_bytes(gzip.compress(json.dumps(data).encode(),mtime=0))
    (market/'manifest.json').write_text(json.dumps(dict(version=1,realms={realm:dict(
        first=start,next=boundary,status='ok',latest_hour=boundary-HOUR,last_success_at=boundary+60)
        for realm in ('poe1','poe2')})))


class FeedbackTest(unittest.TestCase):
    def test_scheduled_research_uses_poe1_and_leaves_poe2_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            market, out = root/'market', root/'analysis'
            boundary = NOW//HOUR*HOUR
            fixture(market, boundary)
            (market/'poe2'/f'{boundary-HOUR}.json.gz').unlink()
            legacy = out/'latest/poe2/index.json'
            legacy.parent.mkdir(parents=True)
            legacy.write_text('prior PoE2 archive')
            self.assertTrue(scheduled_cycle(market, out, boundary+120, 'fixture'))
            self.assertTrue((out/'latest/poe1/index.json').is_file())
            self.assertEqual(legacy.read_text(), 'prior PoE2 archive')
            self.assertFalse((out/'events/poe2').exists())
            for file, field in [('manifest.json', 'indexes'), ('signals.json', 'signals')]:
                payload = json.loads((out/file).read_text())
                self.assertEqual(set(payload[field]), {'poe1'})
                check('analysis/'+file, payload)

    def test_promote_then_rollback_after_new_outcomes(self):
        state=empty()
        scope=key(dict(realm='poe1',league='L',quote_id=C,patch='patch'))
        state['labels'][scope]=[dict(id=str(i),as_of=NOW-6*DAY+i*2*HOUR,
            matured_at=NOW-6*DAY+(i*2+4)*HOUR,target=.3,features={'price':.8,'volume':-.8},
            model_id=None) for i in range(48)]
        model,=evaluate_daily(state,NOW,min_samples=5)
        self.assertEqual(model['status'],'validated')
        self.assertGreater(model['weights']['price'],PRIOR['price'])
        self.assertLessEqual(model['weights']['price']-PRIOR['price'],.101)
        self.assertEqual(evaluate_daily(state,NOW+60,min_samples=5),[])
        state['labels'][scope].extend(dict(id='new'+str(i),as_of=NOW+(i+1)*HOUR,
            matured_at=NOW+(i+4)*HOUR,target=0,features={'price':.8,'volume':-.8},model_id=model['id'])
            for i in range(10))
        rolled,=evaluate_daily(state,NOW+DAY,min_samples=5)
        self.assertEqual(rolled['status'],'rolled_back')
        self.assertEqual(rolled['weights'],PRIOR)

    def test_pipeline_registers_keeps_and_settles_same_source_outcomes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            market,out=root/'market',root/'analysis'
            boundary=NOW//HOUR*HOUR
            evidence=dict(realm='poe1',league='L',patch='p',observed_at=boundary-HOUR,
                available_at=boundary+60,source_type='authorized_guide',source_url='https://example.org/rules',
                build='built',public_aggregation_allowed=True,
                claims=[dict(id='raw/item',kind='material',role='required',relation='crafts',evidence='manual')])
            fixture(market,boundary)
            cycle(market,out,boundary+120,'example',[evidence],min_samples=3)
            before=read_state(out/'feedback.json')
            self.assertTrue(before['pending'])
            nodes=json.loads((out/'latest/poe1/index.json').read_text())['events']
            records=[json.loads((out/node['path'].removeprefix('analysis/')).read_text()) for node in nodes]
            self.assertTrue(any(r['hypothesis']['kind']=='製作' for r in records))
            self.assertTrue({C,D}.issubset({r['quote_id'] for r in records}))
            cycle(market,out,boundary+180,'example',[evidence])
            self.assertEqual(before['pending'],read_state(out/'feedback.json')['pending'])
            fixture(market,boundary+4*HOUR,34)
            cycle(market,out,boundary+4*HOUR+120,'example',[evidence])
            after=read_state(out/'feedback.json')
            settled=[json.loads(p.read_text()) for p in (out/'outcomes').glob('*/*.json')]
            self.assertTrue(settled)
            self.assertTrue(all(row['status']=='settled' and row['horizon_hours']==3 for row in settled))
            self.assertTrue(after['labels'])

    def test_source_contract_rejects_future_private_and_video_rows(self):
        row=dict(realm='poe1',league='L',observed_at=NOW-60,available_at=NOW,
                 source_type='authorized_guide',source_url='https://example.org/rules',
                 public_aggregation_allowed=True)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'rows.json').write_text(json.dumps(dict(schema_version=1,rows=[
                row,dict(row,available_at=NOW+1),dict(row,public_aggregation_allowed=False),
                dict(row,source_type='listing_estimate'),dict(row,source_type='youtube_original')])))
            self.assertEqual(load_approved(root,NOW),[row])
        self.assertFalse(permitted(dict(row,source_type='listing_estimate'),NOW))
        self.assertIsNone(explain([row],'poe1','L','unknown','偏強','ok')['hypothesis'])

    def test_each_horizon_uses_only_its_own_available_weights(self):
        from analysis.engine import forecast_range
        pair=('L','raw/item',C)
        context=dict(realm='poe1',league='L',quote_id=C)
        model=dict(id='six',activated_at=NOW,weights={'price':.75,'volume':.25},status='validated')
        state={key(context,6):model,key(context,12):dict(model,id='future',activated_at=NOW+10)}
        results=forecast_range(state,'poe1',pair,None,NOW,{'price':1,'volume':-1},{'price_4h':5})
        self.assertEqual(results['3']['direction'],'盤整')
        self.assertEqual(results['6']['direction'],'偏強')
        self.assertEqual(results['6']['weight_id'],'six')
        self.assertIsNone(results['12']['weight_id'])
