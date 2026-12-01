import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from stage_public import stage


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
        manifest = self.fixture('analysis/health.json', {'schema_version': 1})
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
        self.fixture('.gitignore', {'unused': True}).write_text('/private.json\n')
        self.git('add', '--', '.gitignore')
        self.git('-c', 'user.name=Test', '-c', 'user.email=unit@example.invalid',
                 'commit', '-qm', 'fixture exclusions')
        with self.assertRaisesRegex(ValueError, '檔案類型'):
            stage('analysis', self.root)
        self.assertFalse(self.git('diff', '--cached', '--name-only'))

    def test_models_and_outcomes_allow_current_output_names(self):
        ident = 'a' * 20
        self.fixture(f'analysis/models/{ident}.json', {'id': ident, 'status': 'validated'})
        self.fixture('analysis/outcomes/poe1/' + 'b' * 24 + '-12.json', {'schema_version': 1})
        self.assertEqual(stage('analysis', self.root), 2)
