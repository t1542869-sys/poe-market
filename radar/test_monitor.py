from datetime import datetime, timezone
import unittest
from radar.monitor import connect, discover, snapshots, guide, DEFAULT_CHANNELS, LimitError, TTL, compare_guide

NOW = 1796100000
CID = DEFAULT_CHANNELS[0]['id']
VID = 'abc123ABCDE'


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class RadarTest(unittest.TestCase):
    def test_six_hours_dedup_scope_and_raw_views(self):
        counts = []
        def fetch(endpoint, params, now):
            counts.append(endpoint)
            if endpoint == 'channels':
                return {'items':[{'id':CID, 'contentDetails':{'relatedPlaylists':{'uploads':'official'}}}]}
            if endpoint == 'playlistItems':
                return {'items':[{'contentDetails':{'videoPublishedAt':iso(now-60),'videoId':VID}}]*2}
            self.assertEqual(params['id'], VID)
            return {'items':[{'id':VID,'snippet':{'channelId':CID,'publishedAt':iso(now-60),'title':'PoE 2 Build'},
                              'statistics':{'viewCount':'345'}}]}
        with connect(':memory:') as db:
            self.assertEqual(discover(db, DEFAULT_CHANNELS, NOW, fetch), 'ok')
            self.assertEqual(discover(db, DEFAULT_CHANNELS, NOW+10, fetch), 'deferred')
            self.assertEqual(counts, ['channels','playlistItems','videos'])
            self.assertEqual(snapshots(db,NOW,'poe1'), [])
            row, = snapshots(db,NOW,'poe2')
            self.assertEqual((row['original_views'],row['derived_metrics']), (345,'disabled'))
            self.assertEqual(snapshots(db,NOW+TTL,'poe2'), [])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM videos').fetchone()[0], 0)

    def test_error_cools_down_without_more_requests(self):
        with connect(':memory:') as db:
            def blocked(*_):
                raise LimitError(429,NOW+14400)
            self.assertEqual(discover(db,DEFAULT_CHANNELS,NOW,blocked),'limited')
            self.assertEqual(discover(db,DEFAULT_CHANNELS,NOW+20,lambda *_: self.fail()),'deferred')

    def test_guide_gate_and_affixes(self):
        data = dict(id='case',realm='poe1',league='L',patch='p',observed_at=NOW,
                    source_url='https://example.org/guide', evidence='作者明列核心詞綴',build='test',
                    claims=[dict(id='ring',kind='rare',role='required',affixes=['life'],evidence='詞綴證據')])
        with connect(':memory:') as db:
            self.assertEqual(guide(db,data)['claims'][0]['affixes'],['life'])
            guide(db,data)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM guides WHERE permitted').fetchone()[0],0)
            with self.assertRaises(ValueError):
                guide(db,data|{'source_url':'https://youtu.be/forbidden'})


    def test_guide_comparison_keeps_listing_and_trade_separate(self):
        observed = NOW // 3600 * 3600
        event = dict(realm='poe1',league='L',observed_at=observed,claims=[dict(id='A')])
        data = [dict(realm='poe1',league='L',item_id='A',quote_id='C',hour=observed-3600,price=10,
                     source_type='exchange_trade',units=28),
                dict(realm='poe1',league='L',item_id='A',quote_id='C',hour=observed+3600,price=12,
                     source_type='listing_estimate',listing_count=4)]
        rows = compare_guide(event,data)
        self.assertEqual({r['quantity_field'] for r in rows},{'units','listing_count'})
        self.assertIsNone(rows[0]['windows'][0]['after'])
        self.assertIsNone(rows[1]['windows'][0]['before'])

    def test_private_schedule_no_key_expiry_and_shared_guide_contract(self):
        import tempfile
        from pathlib import Path
        from radar.schedule import tick
        from radar.monitor import guides_as_of
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(tick(root,{'enabled':True},NOW)['status'],'not_configured')
            with connect(root/'radar.sqlite3') as db:
                db.execute("INSERT INTO videos VALUES('old','channel','sample','poe1',?,?,12)",(NOW-TTL,NOW-TTL))
                guide(db,dict(id='lawful',realm='poe1',league='L',patch='p',observed_at=NOW,
                              source_url='https://example.org/data',evidence='test',build='B',claims=[],
                              public_aggregation_allowed=True),received=NOW+10)
                self.assertEqual(guides_as_of(db,'poe1','L',NOW),[])
                self.assertEqual(guides_as_of(db,'poe1','L',NOW+10)[0]['available_at'],NOW+10)
            tick(root,{},NOW)
            with connect(root/'radar.sqlite3') as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM videos').fetchone()[0],0)
