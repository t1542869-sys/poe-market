import json
from pathlib import Path
import tempfile
import unittest

from analysis.engine import generate, evaluate, evidence_edges, linked, notify, train_candidate, PRIOR, HOUR
from analysis.provider import annotation

NOW = 1796101180


class EngineTest(unittest.TestCase):
    def test_real_archive_contract_and_immutable_events(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            market = Path('market')
            state = json.loads((market/'manifest.json').read_text())
            as_of = max(x.get('last_success_at',0) for x in state['realms'].values()) + 60
            generate(market,out,as_of,'reference',limit=2)
            before = {p:p.read_bytes() for p in out.rglob('*.json')}
            generate(market,out,as_of,'reference',limit=2)
            self.assertEqual({p:p.read_bytes() for p in out.rglob('*.json')},before)
            root = json.loads((out/'manifest.json').read_text())
            self.assertFalse(root['ai_enabled'])
            for realm, index_path in root['indexes'].items():
                index = json.loads((out/index_path.removeprefix('analysis/')).read_text())
                self.assertEqual(index['realm'],realm)
                self.assertTrue(index['events'])
                event = json.loads((out/index['events'][0]['path'].removeprefix('analysis/')).read_text())
                self.assertIsNone(event['hypothesis'])
                if event['quality'] != 'ok':
                    self.assertIsNone(event['priority'])
                self.assertEqual(event['ai']['status'],'disabled')
                self.assertEqual(event['price'],event['units']['quote']/event['units']['item'])
                self.assertTrue(Path(event['source_refs'][0]['raw_path']).is_file())
                refs = json.loads((out/event['source_snapshot'].removeprefix('analysis/')).read_text())
                self.assertIn(event['source_refs'][0],refs['refs'])

    def test_future_source_is_withheld(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)
            generate(Path('market'),out,NOW-8*HOUR,'reference')
            for realm in ('poe1','poe2'):
                index=json.loads((out/'latest'/realm/'index.json').read_text())
                self.assertEqual(index['events'],[])
                self.assertEqual(index['health']['status'],'not_available_as_of')

    def test_graph_filters_unverified_origins_realms_and_time(self):
        event = dict(realm='poe1',league='L',observed_at=NOW,source_url='https://example.org/guide',
                     source_type='authorized_guide',build='B',claims=[dict(id='A',kind='material',
                       role='optional',evidence='source evidence')])
        rows = [event,event | {'realm':'poe2'},event | {'observed_at':NOW+1},
                event | {'source_type':'youtube_original'}]
        graph = linked(evidence_edges(rows,'poe1','L',NOW))
        self.assertEqual(len(graph['by_item']['A']),1)
        self.assertEqual(graph['by_item']['A'],graph['by_build']['B'])

    def test_stops_notices_when_gated_and_dedupes(self):
        config = dict(enabled=True, threshold=1, thresholds={'price_4h':10}, watchlist=['a'])
        event = dict(id='a',health='stale',persistence=5,price_4h=15)
        self.assertEqual(notify(event,config,{},NOW),[])
        event['health'] = 'ok'
        hits = notify(event,config,{},NOW)
        self.assertEqual([h['signal'] for h in hits],['price_4h'])
        self.assertEqual(notify(event,config,{hits[0]['id']:NOW-1},NOW),[])

    def test_evaluation_respects_maturity_context_and_publication(self):
        r = dict(realm='poe1',league='L',item_id='A',quote_id='C',direction='偏強',as_of=NOW,price=10)
        target_at = (NOW//HOUR+2)*HOUR
        key = ('poe1','L','A','C',target_at)
        cross = ('poe2','L','A','C',target_at)
        self.assertEqual(evaluate([r],{cross:dict(price=11,published_at=NOW)},NOW+4*HOUR,3),([],1))
        future = {key:dict(price=11,published_at=NOW+5*HOUR)}
        self.assertEqual(evaluate([r],future,NOW+4*HOUR,3),([],1))
        self.assertEqual(evaluate([r],future,NOW+6*HOUR,3)[0][0][1],'偏強')

    def test_cold_and_no_improvement_keep_prior_and_provider_is_opt_in(self):
        self.assertEqual(train_candidate([],NOW)['weights'],PRIOR)
        labels=[dict(as_of=i*HOUR,matured_at=(i+1)*HOUR,price_feature=.2,volume_feature=.2,target=.2)
                for i in range(160)]
        self.assertEqual(train_candidate(labels,NOW)['status'],'rejected')
        self.assertEqual(annotation({'id':'a'},object())['status'],'disabled')
