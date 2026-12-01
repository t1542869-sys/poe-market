"""Stage only generated public data from a release workflow's clean checkout."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from local.market_data import MARKET_LIMIT
from public_contract import check
from local.safe_http import decompress_limited, read_limited


PATHS = {
    'market': r'market/(?:manifest\.json|(?:poe1|poe2)/[0-9]{1,12}\.json\.gz)',
    'market_index': r'market_index/(?:manifest\.json|(?:poe1|poe2)/(?:index\.json|[0-9]{1,12}\.json\.gz))',
    'analysis': (r'analysis/(?:(?:feedback|health|manifest|signals)\.json|latest/(?:poe1|poe2)/index\.json'
                 r'|events/(?:poe1|poe2)/[a-f0-9]{12}/[a-f0-9]{24}\.json'
                 r'|sources/(?:poe1|poe2)/[a-f0-9]{24}\.json'
                 r'|outcomes/(?:poe1|poe2)/[a-f0-9]{24}-(?:3|6|12|24)\.json|models/[a-f0-9]{20}\.json)'),
}


def unique_object(pairs):
    candidate = dict(pairs)
    if len(candidate) != len(pairs):
        raise ValueError('公開資料欄位重複')
    return candidate


def reject_constant(_):
    raise ValueError('公開資料含非有限數值')


def check_data(root, relative, group):
    path = root / relative
    if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1):
        raise ValueError('發現未核准的發布檔案類型')
    with path.open('rb') as stream:
        content = read_limited(stream, MARKET_LIMIT)
    if path.suffix == '.gz':
        content = decompress_limited(content, MARKET_LIMIT)
    data = json.loads(content, object_pairs_hook=unique_object, parse_constant=reject_constant)
    if type(data) is not dict:
        raise ValueError('無效的公開資料結構')
    check(relative, data)


def stage(group, root=Path('.')):
    root = root.resolve()
    groups = ('market_index', 'analysis') if group == 'derived' else (group,)

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root)

    if git('diff', '--cached', '--name-only', '-z'):
        raise ValueError('發布前 Git 暫存區必須為空')
    names = (git('diff', '--name-only', '--no-renames', '-z', 'HEAD', '--')
             + git('ls-files', '--others', '--exclude-standard', '-z'))
    paths = sorted({name.decode('utf-8') for name in names.split(b'\0') if name})
    for path in paths:
        if not any(re.fullmatch(PATHS[family], path) for family in groups):
            raise ValueError('偵測到不在公開資料白名單內的變更')
        check_data(root, path, path.split('/', 1)[0])
    if paths:
        git('add', '--', *paths)
    return len(paths)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('group', choices=(*PATHS, 'derived'))
    args = parser.parse_args()
    try:
        count = stage(args.group)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.CalledProcessError):
        raise SystemExit('公開資料驗證失敗，已停止發布。') from None
    print(f'Approved public files: {count}')
