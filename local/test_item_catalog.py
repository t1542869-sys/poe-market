import gzip
import json
from pathlib import Path
import tempfile
import unittest

from local import item_catalog


SAME = 'Metadata/Items/Fixture/SameName'
OTHER = 'Metadata/Items/Fixture/SameNameOther'
UNICODE = 'Metadata/items/Fixture/Mjölner'


class ItemCatalogTests(unittest.TestCase):
    def test_names_refresh_and_stay_in_the_selected_game(self):
        ident = 'Metadata/Items/Currency/Fixture'
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / 'item-names.json'
            data = dict(source='Synthetic', license='Test fixture', realms={
                'poe2': {ident: dict(en='Fixture Orb', zh='測試石', aliases=['fo'])},
            })
            target.write_text(json.dumps(data))
            self.assertEqual(item_catalog.names('poe2', root)[ident]['zh'], '測試石')
            self.assertNotIn(ident, item_catalog.names('poe1', root))
            previous = item_catalog.source_version('poe2', root)
            data['realms']['poe2'][ident]['en'] = 'Updated Fixture Orb'
            target.write_text(json.dumps(data))
            self.assertNotEqual(item_catalog.source_version('poe2', root), previous)
            self.assertEqual(item_catalog.names('poe2', root)[ident]['en'], 'Updated Fixture Orb')

    def test_requires_source_and_rejects_private_or_duplicate_fields(self):
        with self.assertRaises(ValueError):
            item_catalog.validate({'realms': {}})
        with self.assertRaises(ValueError):
            item_catalog.validate(dict(source='Fixture', license='Test only', realms={'poe1': {
                'Metadata/Items/Currency/Fixture': dict(en='Orb', zh='石', access_token='invalid'),
            }}))
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=item_catalog.unique_fields)

    def test_import_retains_exact_variants_and_both_games(self):
        english = json.dumps({SAME: 'Test Drop', OTHER: 'Test Drop', UNICODE: 'Test Mjölner'})
        traditional = json.dumps({SAME: '測試掉落', OTHER: '測試掉落', UNICODE: '測試之雷\r\n'})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertTrue(item_catalog.install('poe1', root, english, traditional, {SAME, OTHER})['saved'])
            self.assertTrue(item_catalog.install('poe2', root, english, json.dumps({SAME: '另一代名稱'}), {SAME})['saved'])
            poe1, poe2 = (item_catalog.names(game, root) for game in ('poe1','poe2'))
            self.assertEqual(poe1[UNICODE]['zh'], '測試之雷')
            self.assertEqual(poe1[SAME]['zh'], '測試掉落')
            self.assertEqual(poe2[SAME]['zh'], '另一代名稱')
            self.assertNotIn(OTHER,poe2)
            self.assertTrue(item_catalog.matches(poe1,SAME,'ＴＥＳＴ DROP'))
            self.assertTrue(item_catalog.matches(poe1,SAME,'測試掉落'))
            self.assertFalse(item_catalog.matches(poe1,SAME,'SameName'))
            resolve = item_catalog.resolver(poe1, str.strip)
            with self.assertRaisesRegex(ValueError,'歧義'):
                resolve('Test Drop')
            self.assertEqual(resolve(OTHER),OTHER)
            self.assertEqual(resolve('測試之雷'),UNICODE)

    def test_english_in_zh_and_newly_observed_id_block_lossy_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            en = json.dumps({SAME:'Test Drop'})
            item_catalog.install('poe1',root,en,json.dumps({SAME:'測試掉落'}),{SAME})
            saved = (root/'item-localizations-poe1.json').read_bytes()
            result = item_catalog.install('poe1',root,en,en,{SAME, OTHER})
            self.assertEqual((result['saved'],result['bilingual'],result['unresolved']),
                             (False,0,[SAME,OTHER]))
            self.assertEqual((root/'item-localizations-poe1.json').read_bytes(),saved)
            checked = item_catalog.status('poe1',root,{SAME,OTHER})
            self.assertEqual((checked['bilingual'],checked['unresolved']),(1,[OTHER]))

    def test_coverage_uses_exact_observed_ids_for_each_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            market = Path(tmp) / 'market'
            catalogue = Path(tmp) / 'names'
            for realm, extra in [('poe1', OTHER), ('poe2', UNICODE)]:
                path = market / realm
                path.mkdir(parents=True)
                with gzip.open(path / '1800000000.json.gz', 'wt') as stream:
                    json.dump({'markets': [{'market_pair': [SAME, extra]}]}, stream)
            english = json.dumps({SAME:'One item', OTHER:'Other item', UNICODE:'Third item'})
            item_catalog.install('poe1', catalogue, english, json.dumps({SAME:'第一件',OTHER:'第二件'}), {SAME,OTHER})
            item_catalog.install('poe2', catalogue, english, json.dumps({SAME:'另一代'}), {SAME})
            result = item_catalog.coverage(market, catalogue)
            self.assertEqual(result['poe1'], {'observed':2, 'bilingual':2, 'unresolved':{}})
            self.assertEqual((result['poe2']['observed'], result['poe2']['bilingual']), (2,1))
            self.assertEqual(set(result['poe2']['unresolved']), {UNICODE})

    def test_reviewed_corrections_require_exact_id_and_english_name(self):
        ident,(label, zh) = next(iter(item_catalog.POE1_CORRECTIONS.items()))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = json.dumps({ident: label})
            data = item_catalog.install('poe1',root,source,source,{ident})
            self.assertTrue(data['saved'])
            self.assertEqual(item_catalog.names('poe1',root)[ident]['zh'],zh)
            wrong = json.dumps({ident:'Other Tested Name'})
            self.assertFalse(item_catalog.install('poe1',root,wrong,wrong,{ident})['saved'])
            self.assertFalse(item_catalog.install('poe2',root,source,source,{ident})['saved'])
