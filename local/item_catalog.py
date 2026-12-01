"""Shared labels and exact identity keys. All persistence continues to use GGG IDs."""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

if __package__:
    from .market_data import MARKET_LIMIT, REALMS
    from .safe_http import decompress_limited, read_limited
else:
    from market_data import MARKET_LIMIT, REALMS
    from safe_http import decompress_limited, read_limited

ID = re.compile(r'Metadata/Items/[A-Za-z0-9_./-]{1,285}')
LIMIT = 2_000_000
CURRENCY = 'Metadata/Items/Currency/'
# Short, individually verified in-game names and conventional search aliases.
COMMON = {
    'CurrencyRerollRare': ('Chaos Orb', '混沌石', ['C', 'chaos', '混沌']),
    'CurrencyModValues': ('Divine Orb', '神聖石', ['D', 'div', '神聖']),
    'CurrencyAddModToRare': ('Exalted Orb', '崇高石', ['ex', 'exalt', '崇高']),
    'CurrencyUpgradeToRare': ('Orb of Alchemy', '點金石', ['alch', '點金']),
    'CurrencyUpgradeToMagic': ('Orb of Transmutation', '蛻變石', ['transmute']),
    'CurrencyAddModToMagic': ('Orb of Augmentation', '增幅石', ['aug']),
}
POE1 = {
    'CurrencyRerollMagic': ('Orb of Alteration', '改造石', ['alt']),
    'CurrencyUpgradeMagicToRare': ('Regal Orb', '富豪石', ['regal']),
    'CurrencyRerollSocketNumbers': ("Jeweller's Orb", '工匠石', ['jeweller']),
    'CurrencyRerollSocketLinks': ('Orb of Fusing', '鏈結石', ['fuse']),
    'CurrencyRerollSocketColours': ('Chromatic Orb', '幻色石', ['chrome']),
    'CurrencyCorrupt': ('Vaal Orb', '瓦爾寶珠', ['vaal']),
    'CurrencyUpgradeToUnique': ('Orb of Chance', '機會石', ['chance']),
    'CurrencyGemQuality': ("Gemcutter's Prism", '寶石匠的稜鏡', ['gcp']),
    'CurrencyWeaponQuality': ("Blacksmith's Whetstone", '磨刀石', ['whetstone']),
    'CurrencyArmourQuality': ("Armourer's Scrap", '護甲片', ['scrap']),
    'CurrencyFlaskQuality': ("Glassblower's Bauble", '玻璃彈珠', ['bauble']),
}


def builtin(realm):
    names = COMMON | (POE1 if realm == 'poe1' else {})
    return {CURRENCY + ident: dict(en=en, zh=zh, aliases=aliases)
            for ident, (en, zh, aliases) in names.items()}


def label(value, limit=120):
    return type(value) is str and 0 < len(value.strip()) <= limit and not any(ord(c) < 32 for c in value)


def unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('名稱檔含重複欄位')
    return data


def validate(document):
    if (type(document) is not dict or set(document) != {'source', 'license', 'realms'}
            or not label(document['source'], 400) or not label(document['license'], 400)
            or type(document['realms']) is not dict or not document['realms'].keys() <= set(REALMS)):
        raise ValueError('名稱檔須註明資料來源、使用授權及遊戲版本')
    for entries in document['realms'].values():
        if type(entries) is not dict or len(entries) > 6000:
            raise ValueError('名稱檔道具數超出上限')
        for ident, row in entries.items():
            if (not ID.fullmatch(ident) or type(row) is not dict
                    or not {'en', 'zh'} <= row.keys() <= {'en', 'zh', 'aliases', 'identity'}
                    or not label(row['en']) or not label(row['zh'])):
                raise ValueError('名稱檔須使用完整 GGG ID 與中英文名稱')
            aliases = row.get('aliases', [])
            if type(aliases) is not list or len(aliases) > 12 or not all(label(alias, 60) for alias in aliases):
                raise ValueError('名稱檔的搜尋簡稱無效')
            if 'identity' in row:
                identity = row['identity']
                if (type(identity) is not dict
                        or set(identity) != {'name', 'type_line', 'frame_type', 'tier', 'variant', 'corrupted'}
                        or not label(identity['name']) or type(identity['type_line']) is not str
                        or type(identity['variant']) is not str
                        or any(type(identity[key]) is not int or not 0 <= identity[key] <= 255
                               for key in ('frame_type', 'tier'))
                        or type(identity['corrupted']) is not bool):
                    raise ValueError('名稱檔含無效的精準快照識別欄位')
    return document['realms']


@lru_cache(maxsize=2)
def read_catalog(path, mtime, size):
    with path.open('rb') as stream:
        return validate(json.loads(read_limited(stream, LIMIT), object_pairs_hook=unique_fields))


def names(realm, directory=None):
    entries = builtin(realm)
    if directory is not None:
        path = directory / 'item-names.json'
        if path.is_symlink():
            raise ValueError('名稱檔須為本機普通檔案')
        if path.exists():
            if not path.is_file():
                raise ValueError('名稱檔須為本機普通檔案')
            stat = path.stat()
            entries.update(read_catalog(path, stat.st_mtime_ns, stat.st_size).get(realm, {}))
    return entries


@lru_cache(maxsize=2)
def bundled_ids(realm):
    return json.loads(Path(__file__).with_name('observed-items.json').read_text(encoding='utf-8'))[realm]


def matches(entries, ident, query):
    row = entries.get(ident, {})
    needle = unicodedata.normalize('NFKC', query.strip()).casefold()
    return any(needle in unicodedata.normalize('NFKC', name).casefold()
               for name in (ident, row.get('en', ''), row.get('zh', ''), *row.get('aliases', [])))


def resolver(entries, item_id):
    def normalize(value):
        return unicodedata.normalize('NFKC', value.strip()).casefold()

    labels = {}
    for ident, row in entries.items():
        for name in (row['en'], row['zh'], *row.get('aliases', [])):
            labels.setdefault(normalize(name), set()).add(ident)

    def resolve(raw):
        ident = item_id(raw)
        if ID.fullmatch(ident):
            return ident
        matches = labels.get(normalize(raw), ())
        if len(matches) != 1:
            raise ValueError('CSV 道具名稱未識別或有歧義，請在道具清單選擇')
        return next(iter(matches))

    return resolve


def observed_ids(market, realm):
    observed = set()
    for path in sorted((market / realm).glob('*.json.gz')):
        with path.open('rb') as stream:
            body = json.loads(decompress_limited(read_limited(stream, MARKET_LIMIT), MARKET_LIMIT))
        for row in body['markets']:
            observed.update(row['market_pair'])
    return observed


def coverage(market, directory=None):
    result = {}
    for realm in REALMS:
        observed = observed_ids(market, realm)
        identified = names(realm, directory)
        missing = {ident: '缺少已核對的繁中與英文名稱對照' for ident in sorted(observed - identified.keys())}
        result[realm] = dict(observed=len(observed), bilingual=len(observed) - len(missing), unresolved=missing)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--market', type=Path, default=Path('market'))
    parser.add_argument('--catalog-directory', type=Path)
    parser.add_argument('--summary', action='store_true')
    parser.add_argument('--ids', action='store_true', help='Export observed IDs without names or prices')
    args = parser.parse_args()
    if args.ids:
        print(json.dumps({realm: sorted(observed_ids(args.market, realm)) for realm in REALMS},
                         ensure_ascii=False, separators=(',', ':')))
        raise SystemExit
    report = coverage(args.market, args.catalog_directory)
    if args.summary:
        report = {realm: {key: value for key, value in stats.items() if key != 'unresolved'}
                  for realm, stats in report.items()}
    print(json.dumps(report, ensure_ascii=False, indent=2))
