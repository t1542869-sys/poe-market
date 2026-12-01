"""Stage only generated public data from a release workflow's clean checkout."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from local.market_data import MARKET_LIMIT, validate_markets
from local.safe_http import decompress_limited, read_limited


PATHS = {
    'market': r'market/(?:manifest\.json|(?:poe1|poe2)/[0-9]{1,12}\.json\.gz)',
    'market_index': r'market_index/(?:manifest\.json|(?:poe1|poe2)/(?:index\.json|[0-9]{1,12}\.json\.gz))',
    'analysis': (r'analysis/(?:(?:feedback|health|manifest|signals)\.json|latest/(?:poe1|poe2)/index\.json'
                 r'|events/(?:poe1|poe2)/[a-f0-9]{12}/[a-f0-9]{24}\.json'
                 r'|sources/(?:poe1|poe2)/[a-f0-9]{24}\.json'
                 r'|outcomes/(?:poe1|poe2)/[a-f0-9]{24}-(?:3|6|12|24)\.json|models/[a-f0-9]{20}\.json)'),
}


def check_data(root, relative, group):
    path = root / relative
    if (not path.is_file() or path.resolve() != path or path.stat().st_nlink != 1):
        raise ValueError('發現未核准的發布檔案類型')
    with path.open('rb') as stream:
        content = read_limited(stream, MARKET_LIMIT)
    if path.suffix == '.gz':
        content = decompress_limited(content, MARKET_LIMIT)
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError('無效的公開資料結構')
    if group == 'market':
        if path.name == 'manifest.json':
            if data.get('version') != 1 or set(data.get('realms', {})) != {'poe1', 'poe2'}:
                raise ValueError('無效的官方成交清單')
        elif (set(data) != {'next_change_id', 'markets'}
              or data['next_change_id'] != int(path.name.split('.')[0]) + 3600
              or validate_markets(data['markets']) != data['markets']):
            raise ValueError('無效的官方成交資料')
    elif path.parent.name == 'models':
        if data.get('id') != path.stem or data.get('status') not in {'validated', 'rolled_back'}:
            raise ValueError('無效的公開模型紀錄')
    elif data.get('schema_version') != 1:
        raise ValueError('無效的公開資料版本')


def stage(group, root=Path('.')):
    root = root.resolve()

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root)

    if git('diff', '--cached', '--name-only', '-z'):
        raise ValueError('發布前 Git 暫存區必須為空')
    names = (git('diff', '--name-only', '--no-renames', '-z', 'HEAD', '--')
             + git('ls-files', '--others', '--exclude-standard', '-z'))
    paths = sorted({name.decode('utf-8') for name in names.split(b'\0') if name})
    for path in paths:
        if not re.fullmatch(PATHS[group], path):
            raise ValueError('偵測到不在公開資料白名單內的變更')
        check_data(root, path, group)
    if paths:
        git('add', '--', *paths)
    return len(paths)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('group', choices=PATHS)
    args = parser.parse_args()
    try:
        count = stage(args.group)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        raise SystemExit('公開資料驗證失敗，已停止發布。') from None
    print(f'Approved public files: {count}')
