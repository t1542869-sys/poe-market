import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from local import item_catalog


SAME = 'Metadata/Items/Fixture/SameName'
OTHER = 'Metadata/Items/Fixture/SameNameOther'
UNICODE = 'Metadata/items/Fixture/Mjölner'


class ItemCatalogTests(unittest.TestCase):
    def test_unmatched_names_keep_verified_english_and_show_unknowns(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(item_catalog, 'english_source',
                return_value={SAME: 'Named item', OTHER: '不是英文'}):
            report = item_catalog.unresolved_details('poe2', Path(temp), [SAME, OTHER, UNICODE])
        self.assertEqual([(row['id'], row['en']) for row in report],
                         [(SAME, 'Named item'), (OTHER, None), (UNICODE, None)])
        self.assertIn('缺少可核對的繁中對照', report[0]['reason'])
        self.assertIn('沒有此 ID', report[2]['reason'])

    def test_listing_unique_names_use_pinned_poE1_source_and_exact_names(self):
        raw = json.dumps({'Same Name': '雙語名稱', 'Untranslated': 'Untranslated'}).encode()
        source = ('pinned_url', hashlib.sha256(raw).hexdigest())
        with tempfile.TemporaryDirectory() as tmp, patch.object(item_catalog, 'POE1_UNIQUE_SOURCE', source):
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                item_catalog.initialize_unique_names(root, lambda _: b'modified')
            self.assertEqual(item_catalog.unique_names('poe1', root), {})
            fetch = Mock(return_value=raw)
            item_catalog.initialize_unique_names(root, fetch)
            item_catalog.initialize_unique_names(root, fetch)
            fetch.assert_called_once_with('pinned_url')
            self.assertEqual(item_catalog.unique_names('poe1', root), {'Same Name': '雙語名稱'})
            self.assertEqual(item_catalog.unique_names('poe2', root), {})

    def test_initialize_verifies_pins_and_keeps_existing_names(self):
        raw = {
            'english': json.dumps({SAME:'First', OTHER:'Second'}).encode(),
            'traditional': json.dumps({SAME:'第一個', OTHER:'第二個'}).encode(),
        }
        sources = {lang: (lang, hashlib.sha256(data).hexdigest()) for lang, data in raw.items()}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(item_catalog.SOURCES, {'poe1':sources}):
            root = Path(tmp)
            item_catalog.install('poe1', root, json.dumps({SAME:'Local First'}),
                                 json.dumps({SAME:'本機第一個'}), {SAME})
            manual = root/'item-localizations-poe1.json'
            original = manual.read_bytes()
            fetch = Mock(side_effect=raw.__getitem__)
            result = item_catalog.initialize('poe1', root, {SAME, OTHER}, fetch)
            self.assertTrue(result['pinned'])
            self.assertEqual(result['unresolved'], [])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(manual.read_bytes(), original)
            self.assertEqual(item_catalog.names('poe1', root)[SAME]['en'], 'Local First')
            self.assertEqual(item_catalog.names('poe1', root)[OTHER]['zh'], '第二個')
            fetch.reset_mock()
            item_catalog.initialize('poe1', root, {SAME, OTHER}, fetch)
            fetch.assert_not_called()

            cache = root/'item-defaults-poe1.json'
            previous = cache.read_bytes()
            result = item_catalog.initialize('poe1', root, {SAME, OTHER, UNICODE}, fetch)
            self.assertEqual(result['unresolved'], [UNICODE])
            self.assertEqual(cache.read_bytes(), previous)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                item_catalog.initialize('poe1', root, {UNICODE}, lambda _: b'not the pinned bytes')
            self.assertEqual(cache.read_bytes(), previous)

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
