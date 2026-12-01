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
