"""Authorized, local player adoption imports and same-cohort comparisons."""
import argparse
import base64
import collections
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import xml.etree.ElementTree as ET
import zlib
from urllib.parse import urlsplit
from adoption.pob_equipment import equipped

REALMS = ('poe1', 'poe2')
FEATURES = ('skill', 'ascendancy', 'mechanic', 'build', 'unique', 'rare', 'gem', 'material')
HOUR = 3600


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def word(value, key):
    if not isinstance(value, str) or not value.strip() or len(value) > 300:
        raise ValueError(f'缺少或無效欄位 {key}')
    return value.strip()


def feature(row):
    kind = row['kind']
    if kind not in FEATURES:
        raise ValueError('未支援的分類')
    item = {k: word(row[k], k) for k in ('id',)}
    item['kind'] = kind
    for key in ('slot', 'base', 'variant', 'role', 'material'):
        if row.get(key) is not None:
            item[key] = word(row[key], key)
    if item.get('role') not in (None, 'required', 'optional', 'unknown'):
        raise ValueError('需求角色無效')
    affixes = []
    for affix in row.get('affixes', ()):
        aid = word(affix['id'], 'affix')
        low, high = affix.get('min'), affix.get('max')
        if ((low is None) != (high is None) or low is not None
                and (type(low) not in (int, float) or type(high) not in (int, float)
                     or not -1e9 <= low <= high <= 1e9)):
            raise ValueError('詞綴數值區間無效')
        value_type = affix.get('type', 'unknown')
        if value_type not in ('fixed', 'random', 'unknown'):
            raise ValueError('詞綴型別無效')
        feature = dict(id=aid,min=low,max=high,type=value_type)
        numbers = affix.get('observed_numbers')
        if numbers is not None:
            if not isinstance(numbers,list) or any(type(v) not in (int,float) or not -1e9<=v<=1e9 for v in numbers):
                raise ValueError('詞綴觀測值無效')
            feature['observed_numbers'] = numbers
        affixes.append(feature)
    if affixes:
        item['affixes'] = sorted(affixes, key=canonical)
    return canonical(item)


def normalize(data):
    keys = {k: word(data[k], k) for k in ('realm', 'league', 'mode', 'patch', 'cohort', 'source')}
    url = urlsplit(keys['source'])
    if keys['realm'] not in REALMS or url.scheme != 'https' or not url.hostname or url.username:
        raise ValueError('遊戲或 HTTPS 來源無效')
    at = data['observed_at']
    if type(at) is not int or at <= 0:
        raise ValueError('觀測時間須為 UTC 秒')
    if 'players' in data:
        players = {}
        for row in data['players']:
            key = word(row['sample_id'], 'sample_id')
            features = row.get('features', [])
            if 'pob' in row:
                features = [*features, *pob_features(row['pob'])]
            values = {feature(f) for f in features}
            if key in players and players[key] != values:
                raise ValueError('重複樣本內容不一致')
            players[key] = values
        count = collections.Counter(f for features in players.values() for f in features)
        total = len(players)
    else:
        total = data['denominator']
        count = {}
        for row in data['features']:
            key = feature(row)
            if key in count:
                raise ValueError('重複分類')
            count[key] = row['count']
    if type(total) is not int or total <= 0 or any(type(n) is not int or not 0 <= n <= total for n in count.values()):
        raise ValueError('無效分母或樣本數')
    # Sample IDs are used in memory only.
    return keys, at, total, dict(count), data.get('public_aggregation_allowed') is True


def pob_features(raw):
    """Derive only fields explicitly present in an authorized PoB export."""
    if len(raw) > 1_000_000:
        raise ValueError('PoB 樣本超出限制')
    text = raw.strip()
    if text.startswith('<'):
        body = text.encode()
    else:
        packed = base64.b64decode(text + '=' * (-len(text) % 4), altchars=b'-_', validate=True)
        decoder = zlib.decompressobj()
        body = decoder.decompress(packed, 2_000_001)
        if not decoder.eof:
            raise ValueError('PoB 匯出內容超出限制或不完整')
    if len(body) > 2_000_000 or b'<!' in body:
        raise ValueError('PoB 樣本含不支援的 XML 宣告')
    root = ET.fromstring(body)
    if root.tag not in ('PathOfBuilding','PathOfBuilding2'):
        raise ValueError('PoB 匯出格式未知')
    values = []
    build = root.find('Build')
    if build is not None and build.get('ascendClassName') not in (None, '', 'None'):
        values.append(dict(kind='ascendancy', id=build.get('ascendClassName')))
    for group in root.findall('./Skills/Skill'):
        if group.get('enabled','true') != 'true':
            continue
        for gem in group.findall('Gem'):
            skill = gem.get('skillId') or gem.get('nameSpec')
            if skill and gem.get('enabled','true') == 'true':
                values.append(dict(kind='gem',id=skill))
    return values + equipped(root)


def database(path):
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE IF NOT EXISTS adoption(
        cohort TEXT, observed INTEGER, denominator INTEGER, features TEXT,
        digest TEXT, permitted INTEGER, available INTEGER, PRIMARY KEY(cohort,observed))""")
    if 'available' not in {row[1] for row in con.execute('PRAGMA table_info(adoption)')}:
        con.execute('ALTER TABLE adoption ADD COLUMN available INTEGER')
        con.execute('UPDATE adoption SET available=?',(int(time.time()),))
        con.commit()
    return con


def ingest(db, payload, received=None):
    keys, at, total, counts, permit = normalize(payload)
    digest = hashlib.sha256(canonical([total, counts, permit]).encode()).hexdigest()
    cohort = canonical(keys)
    with db:
        existing = db.execute('SELECT digest FROM adoption WHERE cohort=? AND observed=?', (cohort, at)).fetchone()
        if existing:
            if existing[0] != digest:
                raise ValueError('同觀測時間已有不同內容，請以另一次觀測匯入')
            return False
        db.execute('INSERT INTO adoption VALUES(?,?,?,?,?,?,?)',
                   (cohort, at, total, canonical(counts), digest, permit,
                    max(at,int(time.time()) if received is None else received)))
    return True


def reports(db, realm, league, limit=300, public=False, as_of=None):
    result = []
    cutoff = 2**63-1 if as_of is None else as_of
    for cohort, at, total, raw, digest, permit, available in db.execute("""
        SELECT a.* FROM adoption a
        WHERE json_extract(a.cohort,'$.realm')=? AND json_extract(a.cohort,'$.league')=?
          AND a.available<=? AND (NOT ? OR a.permitted) AND a.observed=(
            SELECT MAX(b.observed) FROM adoption b WHERE b.cohort=a.cohort AND b.available<=? AND (NOT ? OR b.permitted))
        ORDER BY a.observed DESC
    """, (realm, league, cutoff, public, cutoff, public)):
        group = json.loads(cohort)
        references = {}
        for lag in (6, 24, 168):
            old = db.execute("""
                SELECT denominator,features,digest FROM adoption WHERE cohort=? AND observed=? AND available<=? AND (NOT ? OR permitted)
            """, (cohort, at - lag * HOUR, cutoff, public)).fetchone()
            references[lag] = (old[0], json.loads(old[1]), old[2]) if old else None
        for key, n in sorted(json.loads(raw).items(), key=lambda pair: (-pair[1], pair[0])):
            changes = {}
            for lag, ref in references.items():
                known = ref is not None and key in ref[1]
                changes[lag] = dict(pp=100 * (n / total - ref[1][key] / ref[0]) if known else None,
                                    denominator=ref[0] if ref else None, reference=ref[2] if ref else None)
            result.append(dict(**group, observed_at=at, available_at=available,
                               public_aggregation_allowed=bool(permit), source_type='player_adoption',
                               feature=json.loads(key), sample=n, denominator=total, rate=n / total,
                               low_sample=total < 30, changes=changes, snapshot_id=digest))
            if len(result) >= limit:
                return result
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--db', type=Path, required=True)
    sub = p.add_subparsers(dest='command', required=True)
    insert = sub.add_parser('import')
    insert.add_argument('sample', type=Path)
    report = sub.add_parser('report')
    report.add_argument('realm', choices=REALMS)
    report.add_argument('league')
    report.add_argument('--public', action='store_true')
    args = p.parse_args()
    with database(args.db) as db:
        if args.command == 'import':
            print('已匯入' if ingest(db, json.loads(args.sample.read_text(encoding='utf-8-sig'))) else '已匯入相同觀測')
        else:
            print(canonical(dict(schema_version=1, rows=reports(db, args.realm, args.league, public=args.public))))


if __name__ == '__main__':
    main()
