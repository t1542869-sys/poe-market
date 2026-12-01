import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import cloud_publish


class CloudPublishTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.repo, self.remote, self.other = (root / name for name in ('job', 'origin', 'other'))
        self.git(root, 'init', '--bare', '--initial-branch=main', str(self.remote))
        self.git(root, 'clone', str(self.remote), str(self.repo))
        self.git(self.repo, 'commit', '--allow-empty', '-m', 'Initial main')
        self.git(self.repo, 'push', 'origin', 'HEAD:main')
        self.git(root, 'clone', str(self.remote), str(self.other))
        self.publisher = cloud_publish.Publisher(self.repo)
        self.publisher.git('config', 'user.name', 'CI Test')
        self.publisher.git('config', 'user.email', 'ci@example.invalid')
        (self.repo / 'market').mkdir()
        self.manifest = self.repo / 'market/manifest.json'
        self.manifest.write_text(json.dumps(dict(version=1, realms={
            realm: dict(first=1800000000, next=1800000000, status='waiting', checked_at=1800003700)
            for realm in ('poe1', 'poe2')
        })))

    def git(self, cwd, *args):
        return subprocess.run(
            ['git', '-c', 'user.name=CI Test', '-c', 'user.email=ci@example.invalid', *args], cwd=cwd,
            capture_output=True, text=True, check=True,
        ).stdout.strip()

    def advance_remote(self, file, data):
        path = self.other / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        self.git(self.other, 'add', file)
        self.git(self.other, 'commit', '-m', 'Concurrent main update')
        self.git(self.other, 'push', 'origin', 'HEAD:main')
        return self.git(self.other, 'rev-parse', 'HEAD')

    def test_retry_reparents_validated_files_without_recollecting(self):
        remote = self.advance_remote('README.md', 'Keep separate update')
        with patch.object(cloud_publish, 'collect', return_value=[]) as collect, patch.object(
            cloud_publish, 'update',
        ) as update, patch.object(cloud_publish, 'scheduled_cycle', return_value=False) as research:
            self.assertFalse(cloud_publish.run(self.publisher, 1800003700, ('schedule', '123')))
        collect.assert_called_once()
        update.assert_called_once()
        source = self.git(self.remote, 'rev-parse', 'HEAD')
        self.assertEqual(research.call_args.args[-1], source)
        self.assertEqual(self.git(self.remote, 'rev-parse', 'HEAD^'), remote)
        self.assertEqual(self.git(self.remote, 'show', 'HEAD:market/manifest.json'), self.manifest.read_text())

    def test_concurrent_data_change_is_not_overwritten(self):
        remote = self.advance_remote('market/manifest.json', 'New remote cursor')
        with self.assertRaisesRegex(RuntimeError, 'main'):
            self.publisher.phase('market', 'Market')
        self.assertEqual(self.git(self.remote, 'rev-parse', 'HEAD'), remote)

    def test_raw_checkpoint_survives_derived_failure(self):
        with patch.object(cloud_publish, 'collect', return_value=[]), patch.object(
            cloud_publish, 'update', side_effect=ValueError('Synthetic index failure'),
        ), self.assertRaisesRegex(ValueError, 'index failure'):
            cloud_publish.run(self.publisher, 1800003700, ('schedule', '123'))
        self.assertEqual(self.git(self.remote, 'show', 'HEAD:market/manifest.json'), self.manifest.read_text())

    def test_scheduled_stale_slot_still_settles_without_marking_research_complete(self):
        with patch('analysis.pipeline.settle') as settle, patch('analysis.pipeline.generate') as generate:
            self.manifest.write_text('{"version":1,"realms":{"poe1":{"next":0},"poe2":{"next":0}}}')
            self.assertTrue(cloud_publish.scheduled_cycle(self.manifest.parent, self.repo / 'analysis', 1800003700, 'a'))
        settle.assert_called_once()
        generate.assert_not_called()
        self.assertNotIn('last_slot', (self.repo / 'analysis/feedback.json').read_text())
