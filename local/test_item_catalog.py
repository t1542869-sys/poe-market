import json
from pathlib import Path
import tempfile
import unittest

from local import item_catalog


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
            data['realms']['poe2'][ident]['en'] = 'Updated Fixture Orb'
            target.write_text(json.dumps(data))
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
