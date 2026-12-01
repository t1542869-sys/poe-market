from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from local import app, item_catalog, profit
from local.exilence import Capture

NOW = 1_800_000_000
CHAOS, DIVINE = profit.COINS['C'], profit.COINS['D']


class StashWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        database = patch.object(app, 'DB', Path(root.name) / 'analytics.sqlite3')
        database.start()
        self.addCleanup(database.stop)
        clock = patch.object(app.time, 'time', return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        app.init()

    def start(self, realm, **args):
        form = dict(strategy='Fixture', scope='Tabs', quote='C', cadence=15, items='C') | args
        return app.profit_action('start', realm, 'Fixture', form)['session_id']

    def save(self, realm, sid, key, **fields):
        return app.profit_action('snapshot', realm, 'Fixture',
                                 dict(session_id=sid,key=key,reviewed=True) | fields)['snapshot_id']

    def test_scope_reads_all_identified_items_and_expands_without_inventing_old_zero(self):
        first = Capture('one', NOW*1000, 'fixed-stash-scope', {CHAOS:{'quantity':10}})
        second = Capture('two', (NOW+10)*1000, 'fixed-stash-scope',
                         {CHAOS:{'quantity':12}, DIVINE:{'quantity':1}}, 1)
        adapter = Mock(capture=Mock(side_effect=[first, second]))
        with (patch.object(app, 'EXILENCE', adapter),
              patch.object(app, 'local_item_names', return_value=item_catalog.builtin('poe1'))):
            sid = self.start('poe1', exilence=True, auto_items=True, items='')
            self.clock.return_value = NOW+10
            snapshot = self.save('poe1', sid, 'new')
        for call in adapter.capture.call_args_list:
            self.assertIsNone(call.args[2])
        with closing(app.db()) as db:
            detail = profit.detail(db, 'poe1', 'Fixture', sid, snapshot)
            self.assertEqual(detail['items'][DIVINE]['units'], 1)
            valuation = detail['valuation']
            self.assertEqual((valuation['net'],valuation['known_net'],valuation['comparable'],
                              valuation['total'],valuation['unmapped']), (None,2,1,3,1))
            original = db.execute('SELECT id FROM profit_snapshots WHERE session_id=? ORDER BY id LIMIT 1',(sid,)).fetchone()[0]
            self.assertNotIn(DIVINE, profit.saved_items(db, original))

    def test_manual_edit_import_and_price_keep_realms_and_unknowns_separate(self):
        sid = self.start('poe2', editable=True)
        self.save('poe2', sid, 'baseline', values={CHAOS:{'quantity':10}})
        self.clock.return_value = NOW + 10
        with patch.object(app, 'local_item_names', return_value=item_catalog.builtin('poe2')):
            snap = self.save('poe2', sid, 'csv', csv='item,quantity,price\n混沌石,12,\nDivine Orb,2,90')
        self.clock.return_value = NOW + 20
        removal = self.save('poe2', sid, 'remove', values={CHAOS:{'quantity':14}})
        price = app.profit_action('price','poe2','Fixture',dict(quote='C',items=[CHAOS,DIVINE]))['prices']
        self.assertEqual((price[CHAOS]['value'],price[DIVINE]['value']), (1,None))
        with closing(app.db()) as db:
            valued = profit.detail(db, 'poe2', 'Fixture', sid, snap)
            self.assertEqual(valued['items'][DIVINE]['price']['source'],'manual')
            latest = profit.detail(db, 'poe2', 'Fixture', sid, removal)
            self.assertNotIn(DIVINE,latest['items'])
            self.assertIsNone(latest['valuation']['net'])
            self.assertEqual(latest['valuation']['known_net'],2)

    def test_schema_update_keeps_existing_private_snapshots_byte_for_byte(self):
        sid = self.start('poe2')
        snapshot = self.save('poe2', sid, 'baseline', values={CHAOS:{'quantity':10}})
        with closing(app.db()) as db, db:
            original = tuple(db.execute('SELECT * FROM profit_snapshots WHERE id=?',(snapshot,)).fetchone())
            items = profit.saved_items(db, snapshot)
            db.execute('ALTER TABLE profit_sessions DROP COLUMN item_mode')
            db.execute('PRAGMA user_version=3')
        app.init()
        with closing(app.db()) as db:
            self.assertEqual(profit.session_row(db,sid,'poe2','Fixture')['item_mode'],'fixed')
            self.assertEqual(tuple(db.execute('SELECT * FROM profit_snapshots WHERE id=?',(snapshot,)).fetchone()),original)
            self.assertEqual(profit.saved_items(db, snapshot), items)
