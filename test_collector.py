import contextlib, io, unittest,tempfile,json,gzip,urllib.error
from pathlib import Path
from collector import collect
NOW=1800000000//3600*3600

def payload(h,realm='poe1'):
    return {'next_change_id':h+3600,'markets':[{'league':realm,'market_pair':['a','b'],'volume_traded':{'a':10,'b':200},'lowest_ratio':{'a':10,'b':1}}]}

class TestCollector(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def run_collect(self,f,**kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return collect(f,now=NOW,root=self.root,pause=lambda _:None,**kw)
    def state(self):return json.loads((self.root/'manifest.json').read_text())['realms']
    def test_both_realms_idempotence(self):
        calls=[]
        def f(r,h):calls.append((r,h));return payload(h,r)
        self.assertEqual(self.run_collect(f),[]);self.assertEqual(len(calls),4)
        self.assertEqual(self.run_collect(f),[]);self.assertEqual(len(calls),4)
        for r in ('poe1','poe2'):
            self.assertEqual(self.state()[r]['next'],NOW)
            p=json.loads(gzip.decompress((self.root/r/f'{NOW-3600}.json.gz').read_bytes()))
            self.assertEqual(p['markets'][0]['league'],r)
            self.assertIn('lowest_ratio',p['markets'][0])
    def test_gap_does_not_advance(self):
        self.assertEqual(len(self.run_collect(lambda r,h:{**payload(h,r),'next_change_id':h+7200})),2)
        self.assertEqual(self.state()['poe1']['next'],NOW-7200)
        self.assertEqual(self.state()['poe1']['status'],'missing')
    def test_api_failure_resume(self):
        def f(r,h):
            if r=='poe1' and h==NOW-3600:raise OSError('offline')
            return payload(h,r)
        self.assertEqual(len(self.run_collect(f)),1)
        self.assertEqual(self.state()['poe1']['next'],NOW-3600)
        self.assertEqual(self.state()['poe2']['next'],NOW)
        calls=[]
        self.run_collect(lambda r,h:(calls.append((r,h)) or payload(h,r)))
        self.assertEqual(calls,[('poe1',NOW-3600)])
    def test_throttle_stops_requests(self):
        calls=[]
        def f(r,h):
            calls.append(r);raise urllib.error.HTTPError('https://example.invalid',429,'rate limit',{'Retry-After': '7200'},None)
        self.assertTrue(self.run_collect(f))
        self.assertEqual(self.state()['poe1']['status'], 'blocked')
        self.assertEqual(self.state()['poe2']['status'], 'deferred')
        self.assertEqual(json.loads((self.root/'manifest.json').read_text())['retry_at'], NOW+7200)
        self.assertTrue(self.run_collect(f))
        self.assertEqual(calls, ['poe1'])
        self.assertEqual(self.state()['poe2']['next'],NOW-7200)
    def test_waiting_and_empty_hour(self):
        self.assertTrue(self.run_collect(lambda r,h:{'next_change_id':h,'markets':[]}))
        self.assertEqual(self.state()['poe1']['status'],'waiting')
        self.run_collect(lambda r,h:{'next_change_id':h+3600,'markets':[]})
        self.assertEqual(self.state()['poe1']['next'],NOW)
    def test_manual_run_does_not_replace_scheduled_provenance(self):
        fetch = lambda realm,hour: payload(hour,realm)
        self.assertEqual(self.run_collect(fetch,execution=('schedule','123')),[])
        manifest=self.root/'manifest.json'
        scheduled=json.loads(manifest.read_text())['last_scheduled_execution']
        self.assertEqual(scheduled['run_id'],'123')
        self.assertEqual(self.run_collect(fetch,execution=('workflow_dispatch','456')),[])
        updated=json.loads(manifest.read_text())
        self.assertEqual(updated['last_scheduled_execution'],scheduled)
        self.assertEqual(updated['last_execution']['event'],'workflow_dispatch')

    def test_waiting_realm_retries_only_the_missing_hour(self):
        hour = NOW - 3600
        def waiting(realm, point):
            if realm == 'poe1' and point == hour:
                return {'next_change_id': point, 'markets': []}
            return payload(point, realm)

        self.assertEqual(self.run_collect(waiting), [])
        self.assertEqual(self.state()['poe1']['status'], 'waiting')
        self.assertEqual(self.state()['poe1']['pending_hour'], hour)
        self.assertFalse((self.root / 'poe1' / f'{hour}.json.gz').exists())
        self.assertEqual(self.state()['poe2']['next'], NOW)
        calls = []
        def available(realm, point):
            calls.append((realm, point))
            return payload(point, realm)

        self.assertEqual(self.run_collect(available), [])
        self.assertEqual(calls, [('poe1', hour)])
        self.assertEqual(self.state()['poe1']['next'], NOW)
        self.assertEqual(self.state()['poe1']['status'], 'ok')

    def test_stock_only_market_is_saved_without_a_price(self):
        def fetch(realm, hour):
            data = payload(hour, realm)
            data['markets'][0].update(volume_traded={'a': 0, 'b': 0},
                                      lowest_stock={'a': 19, 'b': 0},
                                      highest_ratio={'a': 7, 'b': 1})
            return data

        self.assertEqual(self.run_collect(fetch), [])
        manifest = self.state()['poe2']
        self.assertEqual(manifest['last_hour_status'], 'zero_trades')
        self.assertEqual(manifest['last_success_at'], NOW)
        with gzip.open(self.root/'poe2'/f'{NOW-3600}.json.gz', 'rt') as file:
            self.assertEqual(json.load(file), fetch('poe2', NOW-3600))

    def test_duplicate_pair_cannot_overwrite_an_hour(self):
        def fetch(realm, hour):
            data = payload(hour, realm)
            row = data['markets'][0]
            data['markets'].append(dict(row, market_pair=['b', 'a']))
            return data

        self.assertTrue(self.run_collect(fetch))
        self.assertEqual(self.state()['poe1']['next'], NOW-7200)

    def test_crash_recovery(self):
        folder=self.root/'poe1';folder.mkdir()
        h=NOW-7200;(folder/f'{h}.json.gz').write_bytes(gzip.compress(json.dumps(payload(h)).encode()))
        calls=[];self.run_collect(lambda r,h:(calls.append((r,h)) or payload(h,r)))
        self.assertNotIn(('poe1',h),calls);self.assertEqual(self.state()['poe1']['next'],NOW)
    def test_invalid_volume(self):
        def f(r,h):
            p=payload(h,r);p['markets'][0]['volume_traded']['a']=-1;return p
        self.assertEqual(len(self.run_collect(f)),2);self.assertEqual(self.state()['poe1']['next'],NOW-7200)
if __name__=='__main__':unittest.main()
