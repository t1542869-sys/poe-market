import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

import zstandard

from local import app, exilence, exilence_identity, item_catalog, profit


NOW = 1_800_000_000
LEAGUE = 'Fixture'
PROFILE = '11111111-1111-7111-8111-111111111111'
TAB, OTHER_TAB = 'aaaaaaaaaa', 'bbbbbbbbbb'
ITEM = 'Metadata/Items/Currency/CurrencyFixture'
MISSING = 'Metadata/Items/Currency/CurrencyNotObserved'
DEFINITION = 2**64 - 7
IDENTITY = dict(name='Fixture Orb', type_line='Fixture Orb', frame_type=5,
                tier=0, variant='', corrupted=False)


def var(value):
    data = bytearray()
    while value > 127:
        data.append((value & 127) | 128)
        value >>= 7
    return bytes(data + bytes([value]))


def length(field, data):
    return var(field * 8 + 2) + var(len(data)) + data


def tab(key, units, ident=DEFINITION):
    return length(2, length(1, key.encode()) + b'\x10\x01'
                  + length(6, struct.pack('<Q', ident)) + length(7, var(units)))


def identity():
    return length(2, b'Fixture Orb') + length(3, b'Fixture Orb') + b'\x20\x05'


def item_definition(name, art, frame, *, same_type=True, generated=False):
    asset = 'https://web.poecdn.com/image/' + art + '.png'
    if generated:
        token = base64.urlsafe_b64encode(json.dumps([25, 14, {'f': art.removeprefix('Art/')}]).encode())
        asset = 'https://web.poecdn.com/gen/image/' + token.decode().rstrip('=') + '/278c673716/item.png'
    return (length(2, name.encode()) + length(3, (name if same_type else 'Different').encode())
            + var(4*8) + var(frame) + length(5, asset.encode()))


def stash_tab(key, **counts):
    identifiers = [int(ident.removeprefix('id')) for ident in counts]
    return length(2, length(1, key.encode()) + b'\x10\x01'
                  + length(6, struct.pack('<'+'Q'*len(identifiers), *identifiers))
                  + length(7, b''.join(var(units) for units in counts.values())))


class ExilenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'exilence-ce-ng.db'
        self.writer = sqlite3.connect(self.source)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE _sqlx_migrations(version,success,checksum);
            CREATE TABLE profiles(account_id,id,league_id,stash_tab_ids,name,PRIMARY KEY(account_id,id));
            CREATE TABLE snapshots(account_id,id,profile_id,created_at,body,PRIMARY KEY(account_id,id));
            CREATE TABLE snapshot_tabs(account_id,snapshot_id,position,tab_id,name);
            CREATE TABLE item_definitions(id INTEGER PRIMARY KEY,encoded);
            CREATE TABLE login(session_token,ggg_access_token);
            INSERT INTO login VALUES('synthetic-session-token','synthetic-ggg-token');
        """)
        with self.writer:
            self.writer.execute('INSERT INTO _sqlx_migrations VALUES(1,1,?)', (exilence.MIGRATION,))
            self.writer.execute('INSERT INTO profiles VALUES(?,?,?,?,?)',
                                ('fixture-account', PROFILE, LEAGUE, json.dumps([TAB, OTHER_TAB]), 'Fixture profile'))
            self.writer.execute('INSERT INTO item_definitions VALUES(-7,?)', (identity(),))
        self.config = dict(format='v2.0.0-beta.4', acknowledge_upload=True, database=str(self.source),
                           profile_id=PROFILE, league=LEAGUE, tabs=[TAB, OTHER_TAB], items={
                               ITEM: IDENTITY, MISSING: dict(IDENTITY, name='Never Seen'),
                           })
        self.adapter = exilence.Adapter(self.config)
        connect = app.db

        def track_connection():
            connection = connect()
            self.addCleanup(connection.close)
            return connection

        patcher = patch.object(app, 'db', side_effect=track_connection)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, n, ts, a=4, b=6, *, body=None, account='fixture-account'):
        ident = f'22222222-2222-7222-8222-{n:012x}'
        if body is None:
            prices = length(3, struct.pack('<Q', DEFINITION)) + length(4, struct.pack('<d', 999.0))
            # A character definition outside the selected stash scope is never loaded.
            character = b'\x10\x02' + length(6, struct.pack('<Q', 9000)) + length(7, var(999))
            body = tab(TAB, a) + tab(OTHER_TAB, b) + prices + length(2, character)
        blob = zstandard.ZstdCompressor(write_content_size=False).compress(body)
        with self.writer:
            self.writer.execute('INSERT INTO snapshots VALUES(?,?,?,?,?)', (account, ident, PROFILE, ts, blob))
        return ident

    def capture(self, ts=NOW, items=(ITEM, MISSING)):
        return self.adapter.capture('poe1', LEAGUE, items, ts * 1000)

    def test_wal_and_authorizer_preserve_database_and_deny_private_fields(self):
        latest = self.put(1, NOW * 1000 - 300_001)
        self.put(2, NOW * 1000 - 100, account='unrelated-account')
        wal = self.source.with_name(self.source.name + '-wal')
        before = self.source.read_bytes(), wal.read_bytes()
        result = self.capture()
        self.assertEqual((result.id, result.captured_ms, result.values),
                         (latest, NOW * 1000 - 300_001, {ITEM: {'quantity': 10}}))
        with exilence.read_connection(self.source) as db:
            for stmt in ('SELECT session_token FROM login', 'SELECT ggg_access_token FROM login',
                         "UPDATE profiles SET league_id='other'", 'ATTACH DATABASE ":memory:" AS extra',
                         'PRAGMA query_only=OFF', 'SELECT load_extension("disabled")'):
                with self.subTest(stmt=stmt), self.assertRaises(sqlite3.DatabaseError):
                    db.execute(stmt)
        self.assertEqual((self.source.read_bytes(), wal.read_bytes()), before)

    def test_reference_install_fails_closed_for_other_bytes(self):
        name, art = 'Fixture Orb', 'Art/2DItems/Currency/Fixture'
        raw = json.dumps({ITEM: dict(name=name, item_class='StackableCurrency', release_state='released',
                                     properties={'stack_size': 10}, visual_identity={'dds_file': art+'.dds'})}).encode()
        projected = exilence_identity.project(raw)
        with (patch.object(exilence_identity, 'SOURCE_SHA', hashlib.sha256(raw).hexdigest()),
              patch.object(exilence_identity, 'PROJECTION_SHA', hashlib.sha256(projected).hexdigest())):
            self.assertEqual(exilence_identity.install(self.root, raw).potential({ITEM}), 1)
            saved = self.root / exilence_identity.FILE
            self.assertEqual(saved.read_bytes(), projected)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                exilence_identity.install(self.root, raw+b' ')
            self.assertEqual(exilence_identity.load(self.root).by_id[ITEM], [name, art, 5])
            saved.write_bytes(projected+b' ')
            with self.assertRaisesRegex(ValueError, '內容不符'):
                exilence_identity.load(self.root)

    def test_same_name_needs_distinct_verified_artwork(self):
        label = 'Fixture Fragment'
        first, second, blocked = (f'Metadata/Items/MapFragments/Fixture{i}' for i in range(3))
        art = 'Art/2DItems/Maps/Fixture'
        r = exilence_identity.Reference({first:[label,art+'1',5], second:[label,art+'2',5]}, 'fixture')
        reference = exilence_identity.Reference(r.by_id | {blocked:[label,art+'2',None]}, 'fixture')
        matches = lambda ref, data: exilence.match_definition(exilence.decode_identity(data), [], ref)
        self.assertEqual(matches(r,item_definition(label,art+'1',5)), (first,None))
        self.assertEqual(matches(r,item_definition(label,art+'2',5,generated=True)), (second,None))
        self.assertEqual(matches(reference,item_definition(label,art+'2',5)), (None,'ambiguous'))
        self.assertEqual(matches(r,item_definition(label,art+'3',5)), (None,'art_mismatch'))
        self.assertEqual(matches(r,item_definition(label,art+'1',6)), (None,'unsupported_class'))
        self.assertEqual(matches(r,item_definition(label,art+'1',5,same_type=False)), (None,'variant_evidence'))
        self.assertEqual(matches(r,item_definition(label,art+'1',5)+b'\x48\x01'), (None,'variant_evidence'))
        self.assertIsNone(exilence_identity.snapshot_asset('https://web.poecdn.com@example.com/image/'+art+'.png'))
        self.assertEqual(exilence.match_definition(exilence.decode_identity(item_definition(label,art+'1',5)),
                                                 [second],r),(None,'conflicting_mapping'))

    def test_verified_new_drop_is_counted_on_next_comparable_snapshot(self):
        essence = 'Metadata/Items/Currency/CurrencyEssenceGreed1'
        fragment = 'Metadata/Items/MapFragments/CurrencyMavenKey'
        card = 'Metadata/Items/DivinationCards/DivinationCardADabOfInk'
        blocked = 'Metadata/Items/MapFragments/CurrencyShaperFragment1'
        rows = {
            essence:['Whispering Essence of Greed','Art/2DItems/Currency/Essence/Greed1',5],
            fragment:["The Maven's Writ",'Art/2DItems/Currency/Atlas/MavenKey',5],
            card:['A Dab of Ink','Art/2DItems/Divination/InventoryIcon',6],
            blocked:['Fragment of the Phoenix','Art/2DItems/Maps/AtlasMaps/FragmentPhoenix',5],
        }
        archive = exilence_identity.Reference(rows | {
            'Metadata/Items/MapFragments/ShaperFragment1': [*rows[blocked][:2],None],
        }, 'fixture-reference')
        with self.writer:
            for key, row in enumerate(rows.values(), 1):
                self.writer.execute('INSERT INTO item_definitions VALUES(?,?)',
                                    (key, item_definition(*row, generated=key==2)))
        self.put(1, NOW*1000, body=stash_tab(TAB,id1=10)+stash_tab(OTHER_TAB))
        database = self.root/'analytics.sqlite3'
        with (patch.object(app,'EXILENCE',self.adapter), patch.object(app,'DB',database),
              patch.object(app.exilence_identity,'load',return_value=archive),
              patch.object(app,'local_item_names',return_value=item_catalog.builtin('poe1')),
              patch.object(app.time,'time',return_value=NOW) as clock):
            app.init()
            with app.db() as db:
                for item, value in ((essence,5),(fragment,20),(card,2)):
                    db.execute('INSERT INTO market VALUES(?,?,?,?,?,?,?,?,?,?)',
                               ('poe1',LEAGUE,NOW-3600,item,profit.COINS['C'],1,value,value,NOW,'GGG fixture'))
            preview = app.profit_action('exilence_mapping','poe1',LEAGUE,{})
            self.assertEqual((preview['matched'],preview['total']),(1,1))
            sid = app.profit_action('start','poe1',LEAGUE,dict(exilence=True,auto_items=True,
                    strategy='Fixture',scope='Selected pages',quote='C',cadence=15))['session_id']
            for n, qty in ((2,2),(3,3)):
                ts = NOW + 10*(n-1)
                self.put(n,ts*1000,body=stash_tab(TAB,id1=9+n,id2=qty,id3=1,id4=4)+stash_tab(OTHER_TAB))
                clock.return_value=ts
                snapshot = app.profit_action('snapshot','poe1',LEAGUE,
                                dict(session_id=sid,key=str(n),reviewed=True))['snapshot_id']
                with app.db() as db:
                    detail=profit.detail(db,'poe1',LEAGUE,sid,snapshot)
                    baseline=db.execute('SELECT id FROM profit_snapshots WHERE session_id=? ORDER BY id LIMIT 1',(sid,)).fetchone()[0]
                    self.assertNotIn(fragment,profit.saved_items(db,baseline))
                self.assertNotIn(blocked,detail['items'])
                self.assertEqual(detail['items'][fragment]['units'],qty)
                result=detail['valuation']
                self.assertEqual(result['known_net'],5 if n==2 else 25)
                self.assertIsNone(result['net'])
                self.assertEqual(result['exilence_mapping'],dict(total=4,matched=3,
                                 reasons={'ambiguous':1},reference='fixture-reference'))
            app.profit_action('review','poe1',LEAGUE,dict(session_id=sid,snapshot_id=snapshot,reviewed=True))
            with app.db() as db:
                self.assertEqual(profit.detail(db,'poe1',LEAGUE,sid,snapshot)['valuation']['exilence_mapping'],
                                 result['exilence_mapping'])
            self.put(4, (NOW+30)*1000, body=stash_tab(TAB,id1=12)+stash_tab(OTHER_TAB))
            clock.return_value = NOW+30
            with patch.object(app.exilence_identity,'load',return_value=None):
                with self.assertRaisesRegex(ValueError,'身分參照已變更'):
                    app.profit_action('snapshot','poe1',LEAGUE,dict(session_id=sid,key='4'))
            with app.db() as db:
                self.assertEqual(profit.preceding(db,sid)['id'],snapshot)

    def test_scope_version_clock_and_ambiguity(self):
        self.put(1, (NOW - 479) * 1000)
        self.assertEqual(self.capture().values, {ITEM: {'quantity': 10}})
        self.put(2, (NOW - 481) * 1000)
        with self.assertRaisesRegex(exilence.ExilenceError, '過舊'):
            self.capture(NOW + 2)
        self.put(3, (NOW + 1) * 1000)
        with self.assertRaisesRegex(exilence.ExilenceError, '時間不一致'):
            self.capture()
        with self.assertRaisesRegex(exilence.ExilenceError, 'PoE1'):
            self.adapter.capture('poe2', LEAGUE, [ITEM], NOW * 1000)
        self.put(4, (NOW + 2) * 1000, body=tab(TAB, 1) + tab(OTHER_TAB, 1, 9))
        with self.writer:
            self.writer.execute('INSERT INTO item_definitions VALUES(9,?)', (identity(),))
        self.assertEqual(self.capture(NOW + 3).values, {})
        with self.writer:
            self.writer.execute('UPDATE profiles SET stash_tab_ids=?', (json.dumps([{'private': 'x'}]),))
        with self.assertRaisesRegex(exilence.ExilenceError, '範圍'):
            self.capture(NOW + 3)
        with self.writer:
            self.writer.execute('UPDATE _sqlx_migrations SET checksum=?', (b'future',))
        with self.assertRaisesRegex(exilence.ExilenceError, '遷移'):
            self.capture(NOW + 3)

    def test_malformed_and_oversized_body_fail_closed(self):
        self.put(1, NOW * 1000, body=b'\x12\x23')
        with self.assertRaisesRegex(exilence.ExilenceError, '不完整'):
            self.capture()
        self.put(2, (NOW + 1) * 1000, body=tab(TAB, 2))
        with self.assertRaisesRegex(exilence.ExilenceError, '範圍'):
            self.capture(NOW + 1)
        self.put(3, (NOW + 2) * 1000)
        with patch.object(exilence, 'MAX_DECODED', 16), self.assertRaisesRegex(exilence.ExilenceError, '上限'):
            self.capture(NOW + 2)

    def test_explicit_launch_does_not_inherit_secrets_or_use_shell(self):
        runner = Mock()
        self.assertIsNone(self.adapter.launch(runner))
        runner.assert_not_called()
        fake = self.root / 'fixture-executable'
        fake.touch()
        with self.assertRaisesRegex(exilence.ExilenceError, '同意'):
            exilence.Adapter(dict(self.config, acknowledge_upload=False))
        adapter = exilence.Adapter(dict(self.config, executable=str(fake)))
        with (patch.dict(exilence.os.environ, {'PRIVATE_TOKEN': 'synthetic', 'PATH': '/fixture'}, clear=True),
              patch.object(exilence, 'windows_running', return_value=False)):
            adapter.launch(runner)
        self.assertEqual(runner.call_args.args, ([str(fake.resolve())],))
        self.assertEqual(runner.call_args.kwargs['env'], {'PATH': '/fixture'})
        self.assertFalse(runner.call_args.kwargs['shell'])

    def test_setup_selects_named_scope_saves_only_local_settings_and_preflights(self):
        snapshot = self.put(1, NOW * 1000)
        with self.writer:
            self.writer.execute('INSERT INTO snapshot_tabs VALUES(?,?,?,?,?)',
                                ('fixture-account', snapshot, 0, OTHER_TAB, '<Fixture TAB>'))
        found = exilence.discover(self.source, LEAGUE)
        self.assertEqual(found[0]['name'], 'Fixture profile')
        self.assertEqual(found[0]['tabs'][1]['name'], '<Fixture TAB>')
        self.assertEqual(exilence.discover(self.source, 'Other'), [])
        adapter = exilence.setup(self.root, str(self.source), LEAGUE, PROFILE, [OTHER_TAB], existing=self.adapter)
        adapter.preflight()
        self.assertEqual(exilence.load(self.root).tabs, [OTHER_TAB])
        self.assertEqual(adapter.capture('poe1', LEAGUE, [ITEM], NOW * 1000).values, {ITEM: {'quantity': 6}})
        self.assertEqual(adapter.items[profit.COINS['C']], ('Chaos Orb', 'Chaos Orb', 5, 0, '', False))
        self.assertNotIn('synthetic-session-token', (self.root / 'exilence.json').read_text())
        with patch.dict(exilence.os.environ, {}, clear=True), patch.object(Path, 'home', return_value=self.root):
            with self.assertRaisesRegex(exilence.ExilenceError, '指定'):
                exilence.find_database('')

    def test_windows_process_lookup_reuses_running_exilence(self):
        path = self.root / 'exilence-ce-ng.exe'
        path.touch()
        runner = Mock(return_value=Mock(stdout='"Exilence-ce-ng.exe","1337","Console","1","42 K"\n'))
        self.assertTrue(exilence.windows_running(path, runner))
        adapter = exilence.Adapter(dict(self.config, executable=str(path)))
        start = Mock()
        with (patch.object(exilence.sys, 'platform', 'win32'),
              patch.object(exilence, 'windows_running', return_value=True)):
            self.assertIsNone(adapter.launch(start))
        start.assert_not_called()

    def test_locked_source_does_not_modify_source(self):
        self.writer.execute('PRAGMA journal_mode=DELETE')
        self.writer.execute('BEGIN EXCLUSIVE')
        with self.assertRaisesRegex(exilence.ExilenceError, '忙碌|唯讀'):
            self.adapter.preflight()
        self.writer.rollback()
        self.adapter.preflight()

    def test_profit_boundary_dedup_and_ggg_revaluation_remain_local(self):
        local = self.root / 'analytics.sqlite3'
        self.put(1, (NOW - 130) * 1000)
        form = dict(strategy='Fixture', scope='Synthetic tabs', items=ITEM, quote='C', cadence=15, exilence=True)
        with (patch.object(app, 'DB', local), patch.object(app, 'EXILENCE', self.adapter),
              patch.object(app.time, 'time') as clock, patch('socket.create_connection') as connect,
              patch('urllib.request.urlopen') as urlopen):
            clock.return_value = NOW - 120
            app.init()
            with app.db() as db:
                for price, hour, observed in ((100, NOW-7200, NOW-3599), (120, NOW-3600, NOW+1)):
                    db.execute('INSERT INTO market VALUES(?,?,?,?,?,?,?,?,?,?)',
                               ('poe1', LEAGUE, hour, ITEM, profit.COINS['C'], 1, price, price, observed, 'GGG fixture'))
            sid = app.profit_action('start', 'poe1', LEAGUE, form)['session_id']
            with self.assertRaisesRegex(ValueError, '已使用'):
                app.profit_action('snapshot', 'poe1', LEAGUE, dict(session_id=sid, key='repeat'))
            with app.db() as db:
                for now in range(NOW - 110, NOW + 181, 10):
                    with profit.write(db):
                        profit.advance(db, now)
            clock.return_value = NOW + 180
            self.put(2, (NOW + 150) * 1000, a=5, b=7)
            sid2 = app.profit_action('snapshot', 'poe1', LEAGUE,
                                     dict(session_id=sid, key='pause', finish='pause', reviewed=True, maps=2,
                                          values={ITEM: {'quantity': 1, 'price': 99_999}}))['snapshot_id']
            with self.assertRaisesRegex(ValueError, '暫停後'):
                app.profit_action('resume', 'poe1', LEAGUE, dict(session_id=sid))
            clock.return_value = NOW + 480
            self.put(3, (NOW + 450) * 1000, a=5, b=7)
            app.profit_action('resume', 'poe1', LEAGUE, dict(session_id=sid))
            with app.db() as db:
                detail = profit.detail(db, 'poe1', LEAGUE, sid, sid2)
                latest = profit.preceding(db, sid)
                self.assertEqual((detail['captured_ms'], detail['operated_at']), ((NOW + 150)*1000, NOW + 180))
                self.assertEqual(tuple(detail['valuation'][k] for k in ('quantity', 'change', 'net')), (200, 240, 200))
                self.assertEqual((latest['source'], latest['phase'], latest['elapsed']), ('exilence', 1, 300))
                self.assertEqual(json.loads(latest['valuation'])['state'], 'baseline')
                self.assertIsNone(profit.automatic_candidate(db, NOW + 480))
                stats = app.profit_insights.summarize(db, 'poe1', LEAGUE, 'C', NOW + 480)['strategies'][0]
                self.assertEqual((stats['historical_rate'], stats['current_rate']), (2400, 2880))
            connect.assert_not_called()
            urlopen.assert_not_called()
        self.assertNotIn(b'synthetic-ggg-token', local.read_bytes())
        self.assertNotIn(b'fixture-account', local.read_bytes())

    def test_partial_interval_marks_coverage_and_never_books_complete_net(self):
        local = self.root / 'analytics.sqlite3'
        self.put(1, NOW * 1000)
        form = dict(strategy='Fixture', scope='Selected tabs', items=ITEM+'\n'+MISSING,
                    quote='C', cadence=15, exilence=True)
        with (patch.object(app, 'DB', local), patch.object(app, 'EXILENCE', self.adapter),
              patch.object(app.time, 'time') as clock):
            clock.return_value = NOW
            app.init()
            with app.db() as db:
                db.execute('INSERT INTO market VALUES(?,?,?,?,?,?,?,?,?,?)',
                           ('poe1', LEAGUE, NOW-3600, ITEM, profit.COINS['C'], 1, 100, 100, NOW, 'GGG fixture'))
            sid = app.profit_action('start', 'poe1', LEAGUE, form)['session_id']
            self.put(2, (NOW+10)*1000, a=6, b=6)
            clock.return_value = NOW+10
            with app.db() as db, profit.write(db):
                profit.advance(db, NOW+10)
            saved = app.profit_action('snapshot', 'poe1', LEAGUE, dict(
                session_id=sid, key='partial', reviewed=True, flows=[
                    dict(kind='inside_cost', item=ITEM, units=1),
                    dict(kind='outside_cost', item='C', units=30),
                ],
            ))['snapshot_id']
            with app.db() as db:
                value = profit.detail(db, 'poe1', LEAGUE, sid, saved)['valuation']
                self.assertEqual((value['state'], value['net'], value['comparable'], value['total']),
                                 ('incomplete', None, 1, 2))
                self.assertEqual((value['known_net'], value['inside_cost'], value['outside_cost']), (170, 100, 30))
            clock.return_value = NOW+20
            with self.assertRaisesRegex(ValueError, '已使用'):
                app.profit_action('snapshot', 'poe1', LEAGUE, dict(session_id=sid, key='again', finish='end'))
            app.profit_action('end', 'poe1', LEAGUE, dict(session_id=sid, discard=True))
            app.init()
            with app.db() as db:
                report = profit.view(db, 'poe1', LEAGUE)
                self.assertTrue(any(row['valuation']['state'] == 'discarded' and row['seconds'] == 10
                                    for row in report['history']))
                self.assertEqual(profit.detail(db, 'poe1', LEAGUE, sid, saved)['valuation']['known_net'], 170)
                self.assertTrue(any(row['id'] == saved and row['valuation'].get('known_net') == 170
                                    for row in report['history']))


if __name__ == '__main__':
    unittest.main()
