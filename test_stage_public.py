import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from analysis.feedback import publish, empty
from analysis.pipeline import cycle
from market_tools.hourly import update
from stage_public import check_data, stage


HEALTH = dict(schema_version=1, checked_at=1, pending=0, mature_labels=0, active_models=[])
ITEM = 'Metadata/Items/Currency/Synthetic'
COIN = 'Metadata/Items/Currency/CurrencyModValues'


class PublicStagingTest(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.git('init', '-q')
        self.git('-c', 'user.name=Test', '-c', 'user.email=unit@example.invalid',
                 'commit', '-q', '--allow-empty', '-m', 'fixture')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root)

    def fixture(self, path, body):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(body))
        return target

    def test_only_public_allowlist_is_staged(self):
        manifest = self.fixture('analysis/health.json', HEALTH)
        private = self.fixture('local/private-data.json', {'source': 'synthetic private'})
        with self.assertRaisesRegex(ValueError, '白名單'):
            stage('analysis', self.root)
        self.assertFalse(self.git('diff', '--cached', '--name-only'))
        private.unlink()
        self.assertEqual(stage('analysis', self.root), 1)
        self.assertEqual(self.git('diff', '--cached', '--name-only').decode().strip(),
                         str(manifest.relative_to(self.root)))

    def test_staging_refuses_symlinks_and_preexisting_staged_data(self):
        private = self.fixture('private.json', {'schema_version': 1})
        out = self.root / 'analysis'
        out.mkdir()
        try:
            (out / 'health.json').symlink_to(private)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.git('add', '--', 'private.json')
        with self.assertRaisesRegex(ValueError, '暫存區'):
            stage('analysis', self.root)
        self.git('rm', '-q', '--cached', '--', 'private.json')
        (self.root / '.gitignore').write_text('/private.json\n')
        self.git('add', '--', '.gitignore')
        self.git('-c', 'user.name=Test', '-c', 'user.email=unit@example.invalid',
                 'commit', '-qm', 'fixture exclusions')
        with self.assertRaisesRegex(ValueError, '檔案類型'):
            stage('analysis', self.root)
        self.assertFalse(self.git('diff', '--cached', '--name-only'))

    def test_models_and_outcomes_allow_current_output_names(self):
        model = publish(empty(), json.dumps(['poe1', 'Synthetic', COIN, 'p', 12]),
                        dict(status='validated', weights={'price': .5, 'volume': .5},
                             fallback={'price': .5, 'volume': .5}, activated_at=1, samples=30,
                             prior_id=None, holdout=10, pivot=1, holdout_loss=.1,
                             baseline_loss=.2, flat_loss=.3))
        self.fixture(f"analysis/models/{model['id']}.json", model)
        ident = 'b' * 24
        self.fixture('analysis/outcomes/poe1/' + ident + '-12.json',
                     dict(schema_version=1, id=ident + ':12', forecast_id=ident, horizon_hours=12, as_of=1,
                          evaluated_at=2, status='unknown', price=None, source=None, percent_change=None))
        self.assertEqual(stage('analysis', self.root), 2)

    def test_existing_producers_and_nested_field_rejection(self):
        boundary = 1_800_000_000
        def market_at(end):
            for realm in ('poe1', 'poe2'):
                for hour in range(boundary - 24 * 3600, end, 3600):
                    target = self.root / 'market' / realm / f'{hour}.json.gz'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    market = dict(league='Synthetic', market_pair=[ITEM, COIN],
                                  volume_traded={ITEM: 55, COIN: 100 + (hour - boundary) // 3600})
                    target.write_bytes(gzip.compress(json.dumps(
                        dict(next_change_id=hour + 3600, markets=[market])).encode()))
            self.fixture('market/manifest.json', dict(version=1, realms={
                realm: dict(first=boundary - 24 * 3600, next=end, checked_at=end + 1,
                            status='ok', latest_hour=end - 3600, last_success_at=end + 1,
                            last_hour_status='trades') for realm in ('poe1','poe2')}))

        market_at(boundary)
        out = self.root / 'analysis'
        evidence = dict(realm='poe1', league='Synthetic', observed_at=boundary - 3600,
                        available_at=boundary + 1, source_type='authorized_guide',
                        source_url='https://example.invalid/guide', public_aggregation_allowed=True,
                        build='Synthetic', claims=[dict(id=ITEM, kind='material', role='required',
                                                       relation='crafts', evidence='fixture')])
        cycle(self.root / 'market', out, boundary + 2, 'a' * 40, [evidence])
        market_at(boundary + 4 * 3600)
        cycle(self.root / 'market', out, boundary + 4 * 3600 + 2, 'a' * 40, [evidence])
        update(self.root / 'market', self.root / 'market_index', boundary + 4 * 3600 + 2)

        for group in ('market', 'market_index', 'analysis'):
            for target in (self.root / group).rglob('*'):
                if target.is_file():
                    check_data(self.root, target.relative_to(self.root).as_posix(), group)

        event = next((out / 'events' / 'poe1').glob('*/*.json'))
        data = json.loads(event.read_text())
        data['support'][0]['private_snapshot'] = 'SYNTHETIC PRIVATE'
        event.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, '欄位或型別'):
            check_data(self.root, event.relative_to(self.root).as_posix(), 'analysis')

        index = self.root / 'market_index' / 'poe1' / 'index.json'
        data = json.loads(index.read_text())
        data['latest']['coverage']['Synthetic']['private_notes'] = 1
        index.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, '欄位或型別'):
            check_data(self.root, index.relative_to(self.root).as_posix(), 'market_index')

    def test_stage_rejects_wrong_types_duplicate_keys_and_non_finite_values(self):
        body = json.dumps(HEALTH)
        variants = [
            body.replace('"pending": 0', '"pending": true'),
            body.replace('"pending": 0', '"pending": NaN'),
            body.replace('"pending": 0', '"pending": 0, "pending": 1'),
            body.replace('"pending": 0', '"pending": {"private_snapshot": "SYNTHETIC PRIVATE"}'),
            body[:-1] + ', "private_snapshot": "SYNTHETIC PRIVATE"}',
        ]
        path = self.fixture('analysis/health.json', HEALTH)
        for raw in variants:
            with self.subTest(raw=raw):
                path.write_text(raw)
                with self.assertRaises(ValueError):
                    stage('analysis', self.root)
                self.assertFalse(self.git('diff', '--cached', '--name-only'))

    def test_hourly_publication_keeps_raw_revision_and_deduplicates_research_slot(self):
        hour = 1_800_000_000
        for realm in ('poe1', 'poe2'):
            archive = self.root / f'market/{realm}/{hour}.json.gz'
            archive.parent.mkdir(parents=True)
            archive.write_bytes(gzip.compress(json.dumps(dict(next_change_id=hour + 3600, markets=[
                dict(league='Synthetic', market_pair=[ITEM, COIN], volume_traded={ITEM: 10, COIN: 20})
            ])).encode()))
        self.fixture('market/manifest.json', dict(version=1, realms={
            realm: dict(first=hour, next=hour + 3600, latest_hour=hour, checked_at=hour + 3601,
                        last_success_at=hour + 3601, status='ok', last_hour_status='trades')
            for realm in ('poe1', 'poe2')
        }))
        self.assertEqual(stage('market', self.root), 3)
        self.git('-c', 'user.name=Test', '-c', 'user.email=unit@example.invalid', 'commit', '-qm', 'sources')
        source = self.git('rev-parse', 'HEAD').decode().strip()
        now = hour + 3700
        output = self.root / 'analysis'
        update(self.root / 'market', self.root / 'market_index', now)
        cycle(self.root / 'market', output, now, source)
        index = json.loads((output / 'latest/poe1/index.json').read_text())
        body = json.loads((self.root / index['events'][0]['path']).read_text())
        ref = body['source_refs'][0]
        self.assertEqual(ref['source_commit'], source)
        self.assertEqual(self.git('show', source + ':' + ref['raw_path']),
                         (self.root / ref['raw_path']).read_bytes())

        (output / 'private.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '白名單'):
            stage('derived', self.root)
        self.assertFalse(self.git('diff', '--cached', '--name-only'))
        (output / 'private.json').unlink()
        self.assertGreater(stage('derived', self.root), 5)
        self.git('-c', 'user.name=Test', '-c', 'user.email=unit@example.invalid', 'commit', '-qm', 'reports')
        result = subprocess.check_output([
            sys.executable, '-m', 'analysis.pipeline', '--if-due', '--market', str(self.root / 'market'),
            '--out', str(output), '--source-commit', source, '--as-of', str(now + 3600),
        ], cwd=Path(__file__).resolve().parent, text=True)
        self.assertIn('Research slot already published', result)
        self.assertFalse(self.git('status', '--porcelain'))
