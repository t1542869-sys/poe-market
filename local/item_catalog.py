"""Shared labels and exact identity keys. All persistence continues to use GGG IDs."""

import argparse
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from tempfile import NamedTemporaryFile
from urllib.request import Request

if __package__:
    from .market_data import MARKET_LIMIT, REALMS
    from .safe_http import decompress_limited, open_https, read_limited
    from .storage_paths import prepare_directory, private_root, secure_file
else:
    from market_data import MARKET_LIMIT, REALMS
    from safe_http import decompress_limited, open_https, read_limited
    from storage_paths import prepare_directory, private_root, secure_file

ID = re.compile(r'Metadata/(?:Items|items)/[\w.-]+(?:/[\w.-]+)*')
HAN = re.compile(r'[\u3400-\u9fff\U00020000-\U000323af]')
LATIN = re.compile(r'[A-Za-z]')
MAX_NAMES = 12_000
INPUT_LIMIT = 900_000
TRANSLATED = 'ab5c6a714462f1a6428dad7270f7c8822acf3994'
ACKNESS = '6587db723a8c6334953c2b8fd141900a8550427d'
TRANSLATED_URL = f'https://raw.githubusercontent.com/gw1108/PathOfExile_Translated/{TRANSLATED}/dist'
SOURCES = {
    'poe1': {
        'english': (f'{TRANSLATED_URL}/poe1/base_items/en.json',
                    '6ba9d4d3c12796a9902915346f94884ba29cd64b212ec24e7a1c63b3ae105040'),
        'traditional': (f'{TRANSLATED_URL}/poe1/base_items/zh-Hant.json',
                        '6136fd227084baa3bf54c114639ea72c98ca67d8722c7c04b41224c3e30aed9a'),
    },
    'poe2': {
        'english': (f'{TRANSLATED_URL}/poe2/base_items/en.json',
                    'b43435ac17921c1514fe9b0400c9e4ae224a945f58cddd63d1c61acb94650301'),
        'traditional': (f'https://raw.githubusercontent.com/ackness/poe2-zh-cn-stats/{ACKNESS}'
                        '/inputs/locale-0.5.5.8/i18n/zh-TW/base_items.json',
                        '67c3db66b47c39e4148eaa365eec8a0050b6eee2a84032fd579d70f5395025aa'),
    },
}
# This source uses the complete English unique name as its key, independent of the base ID.
POE1_UNIQUE_SOURCE = (f'{TRANSLATED_URL}/poe1/uniques/zh-Hant.json',
                      '1068796154ebcb4bcd949bd62b1518507cb52578c0c59e7e8ee47ef1e797924d')
# Individually verified names for two untranslated slots in the PoE1 source.
# References: https://poedb.tw/tw/Originators_Exalted_Orb and https://poedb.tw/tw/Primordial_Exalted_Orb
POE1_CORRECTIONS = {
    'Metadata/Items/Currency/CurrencyAddModToRareOriginator': ("Originator's Exalted Orb", '開創者的崇高石'),
    'Metadata/Items/Currency/CurrencyStackedExalt': ('Primordial Exalted Orb', '原始崇高石'),
}

LIMIT = 2_000_000
CURRENCY = 'Metadata/Items/Currency/'
# Short, individually verified in-game names and labels retained for offline use and legacy snapshots.
COMMON = {
    'CurrencyRerollRare': ('Chaos Orb', '混沌石'),
    'CurrencyModValues': ('Divine Orb', '神聖石'),
    'CurrencyAddModToRare': ('Exalted Orb', '崇高石'),
    'CurrencyUpgradeToRare': ('Orb of Alchemy', '點金石'),
    'CurrencyUpgradeToMagic': ('Orb of Transmutation', '蛻變石'),
    'CurrencyAddModToMagic': ('Orb of Augmentation', '增幅石'),
}
POE1 = {
    'CurrencyRerollMagic': ('Orb of Alteration', '改造石'),
    'CurrencyUpgradeMagicToRare': ('Regal Orb', '富豪石'),
    'CurrencyRerollSocketNumbers': ("Jeweller's Orb", '工匠石'),
    'CurrencyRerollSocketLinks': ('Orb of Fusing', '鏈結石'),
    'CurrencyRerollSocketColours': ('Chromatic Orb', '幻色石'),
    'CurrencyCorrupt': ('Vaal Orb', '瓦爾寶珠'),
    'CurrencyUpgradeToUnique': ('Orb of Chance', '機會石'),
    'CurrencyGemQuality': ("Gemcutter's Prism", '寶石匠的稜鏡'),
    'CurrencyWeaponQuality': ("Blacksmith's Whetstone", '磨刀石'),
    'CurrencyArmourQuality': ("Armourer's Scrap", '護甲片'),
    'CurrencyFlaskQuality': ("Glassblower's Bauble", '玻璃彈珠'),
}


def builtin(realm):
    names = COMMON | (POE1 if realm == 'poe1' else {})
    return {CURRENCY + ident: dict(en=en, zh=zh)
            for ident, (en, zh) in names.items()}


def valid_id(ident):
    return (type(ident) is str and 0 < len(ident) <= 300 and ID.fullmatch(ident)
            and all(part not in ('.', '..') for part in ident.split('/')))


def bilingual(row):
    return (row and label(row.get('en')) and label(row.get('zh'))
            and LATIN.search(row['en']) and HAN.search(row['zh'])
            and not HAN.search(row['en']))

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
        if type(entries) is not dict or len(entries) > MAX_NAMES:
            raise ValueError('名稱檔道具數超出上限')
        for ident, row in entries.items():
            if (not valid_id(ident) or type(row) is not dict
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


def read_private(path, loader, *args):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('名稱檔須為本機普通檔案')
    if path.is_file():
        stat = path.stat()
        return loader(path, stat.st_mtime_ns, stat.st_size, *args)
    return {}


@lru_cache(maxsize=4)
def read_import(path, mtime, size, realm):
    with path.open('rb') as stream:
        data = json.loads(read_limited(stream, LIMIT), object_pairs_hook=unique_fields)
    if (type(data) is not dict or set(data) != {'realm', 'hashes', 'items'} or data['realm'] != realm
            or type(data['hashes']) is not dict or data['hashes'].keys() != SOURCES[realm].keys()
            or any(not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)
                   for value in data['hashes'].values())):
        raise ValueError('本機雙語名稱檔格式或版本不符')
    validate(dict(source='Local import', license='Personal use', realms={realm: data['items']}))
    if any(not bilingual(row) for row in data['items'].values()):
        raise ValueError('本機雙語名稱檔含缺少語言的資料')
    return data


def import_path(realm, directory, managed):
    label = 'defaults' if managed else 'localizations'
    return directory / f'item-{label}-{realm}.json'


def installed(realm, directory, *, managed=False):
    try:
        return read_private(import_path(realm, directory, managed), read_import, realm)
    except (OSError, ValueError):
        return {}


def source_version(realm, directory):
    versions = []
    for path in (directory / 'item-names.json', import_path(realm, directory, True),
                 import_path(realm, directory, False)):
        try:
            stat = path.stat() if not path.is_symlink() else None
        except OSError:
            stat = None
        versions.append(f'{stat.st_mtime_ns}:{stat.st_size}' if stat else '-')
    return '/'.join(versions)


def names(realm, directory=None):
    entries = builtin(realm)
    if directory is not None:
        entries.update(installed(realm, directory, managed=True).get('items', {}))
        try:
            entries.update(read_private(directory / 'item-names.json', read_catalog).get(realm, {}))
        except (OSError, ValueError):
            # The previous manual format is optional, and never replaces the versioned import.
            pass
        for ident, labels in installed(realm, directory).get('items', {}).items():
            entries[ident] = {**entries.get(ident, {}), **labels}
    return entries


def status(realm, directory, observed):
    entries = names(realm, directory)
    data = installed(realm, directory, managed=True) or installed(realm, directory)
    missing = sorted(ident for ident in observed if not bilingual(entries.get(ident)))
    return dict(observed=len(observed), bilingual=len(observed)-len(missing), unresolved=missing,
                catalogue=sum(bool(bilingual(row)) for row in entries.values()),
                hashes=data.get('hashes', {}),
                sources={language: source[0] for language, source in SOURCES[realm].items()},
                pinned=all(data.get('hashes', {}).get(language) == pin
                           for language, (_, pin) in SOURCES[realm].items()))


def input_labels(text):
    if not isinstance(text, str) or len(text.encode('utf-8')) > INPUT_LIMIT:
        raise ValueError('單一名稱檔超過大小上限')
    labels = json.loads(text.removeprefix('\ufeff'), object_pairs_hook=unique_fields)
    if type(labels) is not dict or not labels or len(labels) > MAX_NAMES:
        raise ValueError('請選擇原始 base_items 語言 JSON 檔')
    if any(not isinstance(value, str) for value in labels.values()):
        raise ValueError('語言檔須為完整 Metadata ID 對應名稱的格式')
    return labels


def install(realm, directory, english, traditional, observed, *, managed=False):
    if realm not in REALMS:
        raise ValueError('請選擇 PoE1 或 PoE2')
    directory = private_root(directory)
    en, zh = input_labels(english), input_labels(traditional)
    entries = {}
    for ident in sorted(en.keys() & zh.keys()):
        if not valid_id(ident):
            continue
        row = dict(en=en[ident].strip(), zh=zh[ident].strip())
        if realm == 'poe1' and row['en'] == row['zh']:
            correction = POE1_CORRECTIONS.get(ident)
            if correction and row['en'] == correction[0]:
                row['zh'] = correction[1]
        if bilingual(row):
            entries[ident] = row

    missing = sorted(observed - entries.keys())
    if missing:
        return dict(saved=False, observed=len(observed), bilingual=len(observed)-len(missing), unresolved=missing)
    if not entries:
        raise ValueError('兩個檔案沒有可用的繁中與英文 ID 配對')

    hashes = {language: hashlib.sha256(text.encode('utf-8')).hexdigest()
              for language, text in (('english', english), ('traditional', traditional))}
    output = json.dumps(dict(realm=realm, hashes=hashes, items=entries),
                        ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(output) > LIMIT:
        raise ValueError('合併名稱檔超出大小上限')
    write_cache(import_path(realm, directory, managed), output)
    return dict(saved=True, **status(realm, directory, observed))


def write_cache(target, output):
    directory = target.parent
    prepare_directory(directory)
    secure_file(target)
    with NamedTemporaryFile(dir=directory, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(output)
            file.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def download_source(url):
    request = Request(url, headers={'User-Agent': 'PoE-Analytics bilingual dictionary',
                                    'Accept': 'application/json'})
    with open_https(request, 'raw.githubusercontent.com', timeout=12) as stream:
        return read_limited(stream, INPUT_LIMIT)


def pinned_source(raw, pin):
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError('名稱來源的 SHA-256 與固定版本不符')
    return raw.decode('utf-8')


@lru_cache(maxsize=2)
def english_source(realm):
    url, pin = SOURCES[realm]['english']
    return input_labels(pinned_source(download_source(url), pin))


def unresolved_details(realm, directory, missing, *, online=True):
    if not missing:
        return []
    entries = names(realm, directory)
    english = None
    if online:
        try:
            english = english_source(realm)
        except (OSError, ValueError):
            pass
    result = []
    for ident in missing:
        en = entries.get(ident, {}).get('en') or (english or {}).get(ident)
        if label(en) and LATIN.search(en) and not HAN.search(en):
            reason = '有英文名稱，缺少可核對的繁中對照'
        else:
            en = None
            reason = ('固定版本沒有此 ID 的可用英文名稱' if english is not None else
                      '無法讀取固定版本英文來源')
        result.append(dict(id=ident, en=en, reason=reason))
    return result


def unique_labels(raw, pin):
    return {en: zh for en, zh in input_labels(pinned_source(raw, pin)).items()
            if bilingual(dict(en=en, zh=zh))}


@lru_cache(maxsize=2)
def read_unique_labels(path, mtime, size):
    with path.open('rb') as stream:
        return unique_labels(read_limited(stream, INPUT_LIMIT), POE1_UNIQUE_SOURCE[1])


def unique_names(realm, directory):
    if realm != 'poe1':
        return {}
    try:
        return read_private(directory / 'listing-uniques-poe1.json', read_unique_labels)
    except (OSError, ValueError):
        return {}


def initialize_unique_names(directory, fetch=download_source):
    if not unique_names('poe1', directory):
        url, pin = POE1_UNIQUE_SOURCE
        raw = fetch(url)
        if not unique_labels(raw, pin):
            raise ValueError('名稱來源缺少雙語傳奇裝備名稱')
        write_cache(directory / 'listing-uniques-poe1.json', raw)


def initialize(realm, directory, observed, fetch=download_source):
    """Use the local catalogue when complete, otherwise install the pinned defaults."""
    directory = private_root(directory)
    current = status(realm, directory, observed)
    if not current['unresolved']:
        return current
    texts = {}
    for language, (url, expected_hash) in SOURCES[realm].items():
        texts[language] = pinned_source(fetch(url), expected_hash)
    return install(realm, directory, texts['english'], texts['traditional'], observed, managed=True)


@lru_cache(maxsize=2)
def bundled_ids(realm):
    return json.loads(Path(__file__).with_name('observed-items.json').read_text(encoding='utf-8'))[realm]


def matches(entries, ident, query):
    row = entries.get(ident, {})
    needle = unicodedata.normalize('NFKC', query.strip()).casefold()
    return any(needle in unicodedata.normalize('NFKC', name).casefold()
               for name in (row.get('en', ''), row.get('zh', '')))


def resolver(entries, item_id):
    def normalize(value):
        return unicodedata.normalize('NFKC', value.strip()).casefold()

    labels = {}
    for ident, row in entries.items():
        if not bilingual(row):
            continue
        for name in (row['en'], row['zh']):
            labels.setdefault(normalize(name), set()).add(ident)

    def resolve(raw):
        ident = item_id(raw)
        if valid_id(ident):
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
        missing = {ident: '缺少已核對的繁中與英文名稱對照' for ident in sorted(observed) if not bilingual(identified.get(ident))}
        result[realm] = dict(observed=len(observed), bilingual=len(observed) - len(missing), unresolved=missing)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--market', type=Path, default=Path('market'))
    parser.add_argument('--catalog-directory', type=Path)
    parser.add_argument('--summary', action='store_true')
    parser.add_argument('--import-realm', choices=REALMS)
    parser.add_argument('--english', type=Path)
    parser.add_argument('--traditional', type=Path)
    parser.add_argument('--ids', action='store_true', help='Export observed IDs without names or prices')
    args = parser.parse_args()
    if args.import_realm:
        if not (args.english and args.traditional and args.catalog_directory):
            parser.error('匯入須指定 --english、--traditional 及 --catalog-directory')
        files = []
        for path in (args.english, args.traditional):
            with path.open('rb') as stream:
                files.append(read_limited(stream, INPUT_LIMIT).decode('utf-8'))
        required = observed_ids(args.market, args.import_realm) | set(bundled_ids(args.import_realm))
        result = install(args.import_realm, args.catalog_directory, *files, required)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(0 if result['saved'] else 1)
    if args.ids:
        print(json.dumps({realm: sorted(observed_ids(args.market, realm)) for realm in REALMS},
                         ensure_ascii=False, separators=(',', ':')))
        raise SystemExit
    report = coverage(args.market, args.catalog_directory)
    if args.summary:
        report = {realm: {key: value for key, value in stats.items() if key != 'unresolved'}
                  for realm, stats in report.items()}
    print(json.dumps(report, ensure_ascii=False, indent=2))
