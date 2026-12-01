"""Publish the official market phases from a disposable Actions checkout."""

import os
from pathlib import Path
import subprocess
import time

from analysis.pipeline import scheduled_cycle
from collector import collect
from market_tools.hourly import update
from stage_public import stage


PROTECTED_INPUTS = ('market', 'market_index', 'analysis', 'collector.py', 'market_tools',
                    'stage_public.py', 'public_contract.py', 'cloud_publish.py',
                    'local/market_data.py', 'local/safe_http.py', '.github/workflows/market.yml')


class Publisher:
    def __init__(self, root):
        self.root = root.resolve()

    def git(self, *args, check=True):
        return subprocess.run(['git', *args], cwd=self.root, check=check, text=True,
                              stdout=subprocess.PIPE)

    def revision(self, ref='HEAD'):
        return self.git('rev-parse', ref).stdout.strip()

    def unchanged(self, before, after):
        return self.git('diff', '--quiet', before, after, '--', *PROTECTED_INPUTS, check=False).returncode == 0

    def ancestor(self, before, after):
        return self.git('merge-base', '--is-ancestor', before, after, check=False).returncode == 0

    def phase(self, group, message):
        if not stage(group, self.root):
            return self.revision()
        self.git('commit', '-m', message)
        for attempt in range(3):
            candidate = self.revision()
            if self.git('push', 'origin', 'HEAD:refs/heads/main', check=False).returncode == 0:
                return candidate
            if attempt == 2:
                break
            parent = self.revision('HEAD^')
            self.git('fetch', 'origin', 'refs/heads/main')
            latest = self.revision('FETCH_HEAD')
            if latest == parent:
                # A transient push failure can also occur without a concurrent update.
                continue
            published = self.ancestor(candidate, latest)
            if not self.ancestor(parent, latest) or not self.unchanged(candidate if published else parent, latest):
                raise RuntimeError('main 已更新公開資料或管線，下一次從已發布游標恢復')
            self.git('checkout', '--detach', latest)
            if published:
                return candidate
            # Reattach already generated files without fetching GGG or running research again.
            self.git('cherry-pick', '--no-commit', candidate)
            self.git('reset', '--mixed', 'HEAD')
            if not stage(group, self.root):
                return latest
            self.git('commit', '-m', message)
        raise RuntimeError('無法快轉發布至 main，請使用手動入口或等待下一次排程')


def run(publisher, now, execution):
    root = publisher.root
    market = root / 'market'
    errors = collect(now=now, root=market, execution=execution)
    source = publisher.phase('market', 'Update public market history')
    update(market, root / 'market_index', now)
    publisher.phase('market_index', 'Publish official exchange index')
    if scheduled_cycle(market, root / 'analysis', now, source):
        publisher.phase('analysis', 'Publish PoE supply and demand research')
    return bool(errors)


if __name__ == '__main__':
    event, run_id = os.environ['GITHUB_EVENT_NAME'], os.environ['GITHUB_RUN_ID']
    raise SystemExit(run(Publisher(Path.cwd()), int(time.time()), (event, run_id)))
