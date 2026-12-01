import unittest

from adoption.catalog import database, ingest, reports

AT = 1796094000
FEATURE = {'id':'rare-example','kind':'rare','slot':'ring','variant':'example',
           'affixes':[{'id':'life','min':50,'max':70,'type':'random'}]}


def sample(**kw):
    return dict(realm='poe1', league='League', patch='v1', mode='trade', cohort='source A',
                source='https://example.org/sample', observed_at=AT, denominator=100,
                features=[dict(FEATURE, count=20)]) | kw


class CatalogTest(unittest.TestCase):
    def test_changes_denominator_and_exact_hours(self):
        with database(':memory:') as db:
            ingest(db, sample(observed_at=AT - 21600, denominator=50, features=[dict(FEATURE, count=5)]))
            ingest(db, sample())
            row, = reports(db, 'poe1', 'League')
            self.assertAlmostEqual(row['changes'][6]['pp'], 10)
            self.assertEqual(row['changes'][6]['denominator'], 50)
            self.assertIsNone(row['changes'][24]['pp'])
            self.assertEqual(row['feature']['affixes'][0]['max'], 70)

    def test_dedup_realm_league_patch_and_public_gate(self):
        with database(':memory:') as db:
            own = sample()
            self.assertTrue(ingest(db, own))
            self.assertFalse(ingest(db, own))
            for changed in [sample(realm='poe2'), sample(league='Other'), sample(patch='v2', observed_at=AT-21600)]:
                ingest(db, changed)
            self.assertEqual(len(reports(db, 'poe2', 'League')), 1)
            self.assertIsNone(reports(db, 'poe1', 'League')[0]['changes'][6]['pp'])
            self.assertEqual(reports(db, 'poe1', 'League', public=True), [])

    def test_player_duplicates_and_identifiers_do_not_persist(self):
        with database(':memory:') as db:
            player = {'sample_id':'private-local-id', 'features':[FEATURE, FEATURE]}
            ingest(db, sample(players=[player, player]))
            row, = reports(db, 'poe1', 'League')
            self.assertEqual((row['sample'], row['denominator']), (1,1))
            self.assertNotIn('private-local-id', str(db.execute('SELECT * FROM adoption').fetchall()))
            with self.assertRaisesRegex(ValueError, '不一致'):
                ingest(db, sample(players=[player, dict(player,features=[])]))

    def test_different_variants_and_unknown_stats_are_separate(self):
        with database(':memory:') as db:
            ingest(db, sample(features=[dict(FEATURE,count=0),dict(FEATURE,variant='corrupted',count=1)]))
            rows = reports(db, 'poe1', 'League')
            self.assertEqual({(r['feature']['variant'],r['sample']) for r in rows},
                             {('example',0),('corrupted',1)})

    def test_authorized_pob_only_extracts_explicit_fields(self):
        xml = '<PathOfBuilding><Build ascendClassName="Trickster"/><Skills><Skill><Gem skillId="TestSkill"/></Skill></Skills></PathOfBuilding>'
        with database(':memory:') as db:
            ingest(db, sample(players=[dict(sample_id='anonymous',pob=xml)]))
            rows = reports(db,'poe1','League')
            self.assertEqual({r['feature']['kind'] for r in rows},{'ascendancy','gem'})

    def test_active_pob_gear_and_availability(self):
        xml = """<PathOfBuilding><Items activeItemSet="2"><Item id="1">Rarity: RARE
Actual ring
Gold Ring
Item Level: 82
Implicits: 1
(implicit) +15% to Fire Resistance
+47 to maximum Life
Adds 4 to 7 Cold Damage
Corrupted
</Item><ItemSet id="1"><Slot name="Ring 1" itemId="0"/></ItemSet>
<ItemSet id="2"><Slot name="Ring 1" itemId="1"/></ItemSet></Items></PathOfBuilding>"""
        with database(':memory:') as db:
            ingest(db, sample(players=[dict(sample_id='anon',pob=xml)],
                              public_aggregation_allowed=True), received=AT+3600)
            self.assertEqual(reports(db,'poe1','League',public=True,as_of=AT),[])
            row, = reports(db,'poe1','League',public=True,as_of=AT+3600)
            self.assertEqual(row['feature']['slot'],'Ring 1')
            self.assertEqual(row['feature']['base'],'Gold Ring')
            self.assertEqual(row['feature']['variant'],'corrupted')
            numbers = [f['observed_numbers'] for f in row['feature']['affixes']]
            self.assertIn([4,7],numbers)
