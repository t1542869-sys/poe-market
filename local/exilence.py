"""Read-only quantity snapshots for the Exilence CE beta.4 local format."""

from collections import Counter, defaultdict
import csv
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

if __package__:
    from .safe_http import read_limited
    from .storage_paths import secure_file
else:
    from safe_http import read_limited
    from storage_paths import secure_file


MAX_COMPRESSED = 8 * 1024 * 1024
MAX_DECODED = 24 * 1024 * 1024
MAX_ROWS = 20_000
MAX_AGE_SECONDS = 480
MAX_TABS = 128
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
TAB = re.compile(r'[a-f0-9]{10}')
MARKET_ID = re.compile(r'Metadata/Items/[A-Za-z0-9_./-]{1,290}')
# SHA-384 over the pinned sqlx migration, including the Windows newline form.
MIGRATION = bytes.fromhex('d43530720c05bd3e011ae4d28528dc127c44791aebc761c23320dde3956652ded2ffa08157f686caa4964a3e1ce935ee')
MIGRATION_CRLF = bytes.fromhex('78f278dca23caa575bd39abd6db68abd3770f3208171329351b650488c3dd56be210c9f9784822903afa166ed6d4b86e')
COLUMNS = {
    '_sqlx_migrations': {'version', 'success', 'checksum'},
    'profiles': {'id', 'account_id', 'league_id', 'stash_tab_ids', 'name'},
    'snapshot_tabs': {'account_id', 'snapshot_id', 'position', 'tab_id', 'name'},
    'snapshots': {'id', 'profile_id', 'account_id', 'created_at', 'body'},
    'item_definitions': {'id', 'encoded'},
}
APP_DATA = 'com.exilence.exilence-ce-ng'
DATABASE = 'exilence-ce-ng.db'
# Canonical IDs verified in the official PoE1 exchange, with beta.4's
# derivation for an ordinary currency whose GGG name is empty.
COMMON_ITEMS = {
    'Metadata/Items/Currency/' + ident: dict(name=name, type_line=name, frame_type=5,
                                            tier=0, variant='', corrupted=False)
    for ident, name in (
        ('CurrencyRerollRare', 'Chaos Orb'), ('CurrencyModValues', 'Divine Orb'),
        ('CurrencyAddModToRare', 'Exalted Orb'), ('CurrencyUpgradeToRare', 'Orb of Alchemy'),
        ('CurrencyRerollMagic', 'Orb of Alteration'), ('CurrencyUpgradeToMagic', 'Orb of Transmutation'),
    )
}


class ExilenceError(ValueError):
    pass


@dataclass(frozen=True)
class Capture:
    id: str
    captured_ms: int
    scope: str
    values: dict
    unmapped: int = 0
    mapping: dict | None = None


def authorize(action, table, column, database, context):
    if context is None:
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and column == 'length':
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and database == 'main' and column in COLUMNS.get(table, ()):
            return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


@contextmanager
def read_connection(path):
    # Keep normal SQLite locking so a new committed WAL snapshot is visible.
    # A read transaction spans the profile, snapshot and referenced definitions.
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.35)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            deadline = time.monotonic() + 2
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            db.set_authorizer(authorize)
            yield db
    except sqlite3.Error as error:
        if getattr(error, 'sqlite_errorcode', None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise ExilenceError('Exilence 資料庫忙碌，請稍後重試') from None
        raise ExilenceError('無法唯讀開啟 Exilence 快照，請確認版本、權限與資料庫狀態') from None


def varint(data, start):
    result = 0
    for offset in range(10):
        if start + offset >= len(data):
            break
        byte = data[start + offset]
        if offset == 9 and byte > 1:
            break
        result |= (byte & 0x7f) << (7 * offset)
        if byte < 128:
            return result, start + offset + 1
    raise ExilenceError('Exilence 快照的整數格式不符')


def fields(data):
    pos, count = 0, 0
    while pos < len(data):
        count += 1
        if count > MAX_ROWS * 3:
            raise ExilenceError('Exilence 快照欄位數超出上限')
        key, pos = varint(data, pos)
        field, wire = divmod(key, 8)
        if not 0 < field < 2**29:
            raise ExilenceError('Exilence 快照欄位編號不符')
        if wire == 0:
            value, pos = varint(data, pos)
        else:
            if wire == 2:
                size, pos = varint(data, pos)
            elif wire in (1, 5):
                size = 8 if wire == 1 else 4
            else:
                raise ExilenceError('Exilence 快照資料型別不符')
            if size > len(data) - pos:
                raise ExilenceError('Exilence 快照欄位不完整')
            value = data[pos:pos + size]
            pos += size
        yield field, wire, value


def wire_text(wire, value):
    if wire != 2 or len(value) > 400:
        raise ExilenceError('Exilence 快照的文字欄位不符')
    try:
        return bytes(value).decode('utf-8')
    except UnicodeError:
        raise ExilenceError('Exilence 快照的文字編碼不符') from None


def packed(data, fixed):
    if fixed:
        if len(data) % 8 or len(data) // 8 > MAX_ROWS:
            raise ExilenceError('Exilence 道具識別欄位不符')
        yield from (value for value, in struct.iter_unpack('<Q', data))
    else:
        pos = count = 0
        while pos < len(data):
            value, pos = varint(data, pos)
            count += 1
            if count > MAX_ROWS:
                raise ExilenceError('Exilence 道具數量列超出上限')
            yield value


def quantities_from_tab(data, scope, selected):
    tab, kind = '', 0
    columns = []
    for field, wire, value in fields(data):
        if field == 1:
            tab = wire_text(wire, value)
        elif field == 2 and wire == 0:
            kind = value
        elif field in (6, 7):
            columns.append((field, wire, value))
    if kind == 2 and not tab:
        return None, ()
    if kind != 1 or not TAB.fullmatch(tab):
        raise ExilenceError('Exilence 快照的倉庫頁類型不符')
    if tab not in scope:
        raise ExilenceError('Exilence 快照的倉庫範圍已變更')
    if tab not in selected:
        return tab, ()
    ids, units = [], []
    for field, wire, value in columns:
        target = ids if field == 6 else units
        if wire == 2:
            target.extend(packed(value, field == 6))
        elif field == 6 and wire == 1:
            target.append(struct.unpack('<Q', value)[0])
        elif field == 7 and wire == 0:
            target.append(value)
        else:
            raise ExilenceError('Exilence 道具數量欄位不符')
        if len(target) > MAX_ROWS:
            raise ExilenceError('Exilence 道具數量列超出上限')
    if len(ids) != len(units) or len(set(ids)) != len(ids) or any(not 0 < n < 2**32 for n in units):
        raise ExilenceError('Exilence 快照的倉庫頁或數量不完整')
    return tab, zip(ids, units)


def decode_body(blob, scope, selected):
    zstandard = compression()
    try:
        frame = zstandard.get_frame_parameters(blob)
        if frame.window_size > MAX_DECODED or (
                frame.content_size != zstandard.CONTENTSIZE_UNKNOWN and frame.content_size > MAX_DECODED):
            raise ExilenceError('Exilence 快照解壓大小超出上限')
        data = zstandard.ZstdDecompressor().decompress(
            blob, max_output_size=MAX_DECODED, allow_extra_data=False)
    except zstandard.ZstdError:
        raise ExilenceError('Exilence 快照壓縮格式不符') from None
    if len(data) > MAX_DECODED:
        raise ExilenceError('Exilence 快照解壓大小超出上限')
    totals, visited, rows = Counter(), set(), 0
    for field, wire, value in fields(memoryview(data)):
        if field != 2:
            continue
        if wire != 2:
            raise ExilenceError('Exilence 倉庫頁的格式不符')
        tab, entries = quantities_from_tab(value, scope, selected)
        if tab is None:
            continue
        if tab in visited:
            raise ExilenceError('Exilence 快照的倉庫範圍已變更')
        visited.add(tab)
        for ident, units in entries:
            rows += 1
            if rows > MAX_ROWS:
                raise ExilenceError('Exilence 道具數量列超出上限')
            signed_id = ident - 2**64 if ident >= 2**63 else ident
            totals[signed_id] += units
    if not selected <= visited:
        raise ExilenceError('Exilence 快照缺少監控範圍內的倉庫頁')
    return totals


def decode_identity(data):
    values = {2: '', 3: '', 4: 0, 5: '', 7: 0, 8: 0, 9: 0, 10: 0, 11: 0,
              12: '', 13: False, 14: False, 15: False, 16: False, 18: False}
    booleans = (13, 14, 15, 16, 18)
    text_fields = (2, 3, 5, 12)
    for field, wire, value in fields(memoryview(data)):
        if field in text_fields:
            values[field] = wire_text(wire, value)
        elif field in values:
            if wire != 0 or not 0 <= value <= 2**32-1 or field in booleans and value not in (0, 1):
                raise ExilenceError('Exilence 道具識別資料不符')
            values[field] = bool(value) if field in booleans else value
    signature = tuple(values[field] for field in (2, 3, 4, 7, 12, 13))
    variant = any(values[field] for field in (8, 9, 10, 11, 14, 15, 16, 18))
    return signature, values[5], variant


def text_identity(key):
    if not isinstance(key, dict) or set(key) != {'name', 'type_line', 'frame_type', 'tier', 'variant', 'corrupted'}:
        raise ExilenceError('Exilence 道具對照需填寫完整識別欄位')
    for name in ('name', 'type_line', 'variant'):
        if type(key[name]) is not str or len(key[name]) > 200 or name == 'name' and not key[name].strip():
            raise ExilenceError('Exilence 道具對照文字無效')
    if (any(type(key[name]) is not int or not 0 <= key[name] <= 255 for name in ('frame_type', 'tier'))
            or type(key['corrupted']) is not bool):
        raise ExilenceError('Exilence 道具對照型別不符')
    return tuple(key[name] for name in ('name', 'type_line', 'frame_type', 'tier', 'variant', 'corrupted'))


def read_identities(db, ids):
    for start in range(0, len(ids), 200):
        batch = ids[start:start + 200]
        parameters = ','.join('?' for _ in batch)
        rows = db.execute(f"""
            SELECT id, CASE WHEN length(encoded) BETWEEN 1 AND 4096 THEN encoded END
            FROM item_definitions WHERE id IN ({parameters})
        """, batch).fetchall()
        if len(rows) != len(batch) or any(not isinstance(data, bytes) for _, data in rows):
            raise ExilenceError('Exilence 快照缺少有效的道具定義')
        for ident, data in rows:
            yield ident, decode_identity(data)


def match_definition(definition, explicit_ids, reference):
    identity, icon, variant = definition
    if len(explicit_ids) > 1:
        return None, 'conflicting_mapping'
    explicit = explicit_ids[0] if explicit_ids else None
    if not reference:
        if variant:
            return None, 'variant_evidence'
        return (explicit, None) if explicit else (None, 'reference_missing')
    inferred, reason = reference.match(identity, icon, variant)
    if inferred:
        return (None, 'conflicting_mapping') if explicit and inferred != explicit else (inferred, None)
    if reason == 'unknown_name' and explicit and explicit not in reference.by_id:
        # An existing local exact mapping may cover definitions outside this export.
        return explicit, None
    return None, reason


def absolute_file(raw):
    if type(raw) is not str or '\0' in raw:
        raise ExilenceError('請指定 Exilence 本機絕對路徑')
    path = Path(raw)
    if not path.is_absolute() or path.as_posix().startswith('//') or path.is_symlink() or not path.is_file():
        raise ExilenceError('請指定 Exilence 本機的普通檔案')
    return path.resolve()


def compression():
    try:
        import zstandard
    except ImportError:
        raise ExilenceError('缺少 Exilence 的 zstandard 依賴，請依使用說明安裝') from None
    return zstandard


def verify_version(db):
    rows = db.execute('SELECT version,success,checksum FROM _sqlx_migrations LIMIT 3').fetchall()
    if rows not in ([(1, 1, MIGRATION)], [(1, 1, MIGRATION_CRLF)]):
        raise ExilenceError('Exilence 資料庫遷移版本與 beta.4 不符')


def tab_set(tabs):
    if (type(tabs) is not list or not 0 < len(tabs) <= MAX_TABS
            or any(type(tab) is not str or not TAB.fullmatch(tab) for tab in tabs)
            or len(set(tabs)) != len(tabs)):
        raise ExilenceError('Exilence 設定檔的倉庫範圍無效')
    return set(tabs)


def stored_tabs(encoded):
    try:
        tabs = json.loads(encoded)
    except (TypeError, ValueError, RecursionError):
        raise ExilenceError('Exilence 設定檔的倉庫欄位不符') from None
    return tab_set(tabs)


def find_database(raw):
    if raw:
        path = absolute_file(raw)
    else:
        roots = [Path.home() / 'Library/Application Support', Path.home() / '.local/share']
        roots += [Path(os.environ[key]) for key in ('APPDATA', 'LOCALAPPDATA', 'XDG_DATA_HOME') if os.environ.get(key)]
        candidates = {root / APP_DATA / DATABASE for root in roots if root.is_absolute()}
        found = {absolute_file(str(candidate)) for candidate in candidates if candidate.is_file()}
        if len(found) != 1:
            raise ExilenceError('請指定已安裝的 Exilence beta.4 本機資料庫路徑')
        path = found.pop()
    if path.name != DATABASE:
        raise ExilenceError('請指定 beta.4 的 exilence-ce-ng.db')
    return path


def discover(path, league):
    with read_connection(path) as db:
        verify_version(db)
        rows = db.execute("""
            SELECT id, CASE WHEN length(name)<=120 THEN name END,
                   CASE WHEN length(stash_tab_ids)<=2048 THEN stash_tab_ids END
            FROM profiles WHERE league_id=? ORDER BY id LIMIT 101
        """, (league,)).fetchall()
        if len(rows)>100:
            raise ExilenceError('此聯盟的 Exilence 設定檔數量超出上限')
        identities = Counter(row[0] for row in rows)
        profiles = []
        for ident, name, raw_tabs in rows:
            if type(ident) is not str or not UUID.fullmatch(ident) or identities[ident] != 1:
                continue
            try:
                tabs = sorted(stored_tabs(raw_tabs))
            except ExilenceError:
                continue
            labels = db.execute("""
                SELECT t.tab_id, CASE WHEN length(t.name)<=120 THEN t.name END FROM snapshot_tabs t
                JOIN snapshots s ON t.account_id=s.account_id AND t.snapshot_id=s.id
                JOIN profiles p ON p.id=s.profile_id AND p.account_id=s.account_id
                WHERE p.id=? AND p.league_id=? AND s.id=(
                    SELECT newer.id FROM snapshots newer WHERE newer.account_id=p.account_id AND newer.profile_id=p.id
                    ORDER BY newer.created_at DESC,newer.id DESC LIMIT 1
                ) ORDER BY t.position LIMIT ?
            """, (ident, league, MAX_TABS+1)).fetchall()
            names = dict(labels)
            profiles.append(dict(id=ident, name=name or f'設定檔 {len(profiles)+1}', tabs=[
                dict(id=tab, name=names.get(tab) or f'倉庫頁 {i}') for i, tab in enumerate(tabs, 1)
            ]))
    return profiles


def setup(root, path, league, profile, tabs, executable=None, existing=None):
    compression()
    path = find_database(path)
    profiles = {row['id']: row for row in discover(path, league)}
    if type(profile) is not str or profile not in profiles:
        raise ExilenceError('請選擇此聯盟的 Exilence 設定檔')
    source_tabs = [tab['id'] for tab in profiles[profile]['tabs']]
    items = COMMON_ITEMS
    if existing is not None and existing.path == path and existing.league == league:
        # Preserve any manually verified exact identities from a previous configuration.
        keys = ('name', 'type_line', 'frame_type', 'tier', 'variant', 'corrupted')
        items = COMMON_ITEMS | {ident: dict(zip(keys, values)) for ident, values in existing.items.items()}
    config = dict(format='v2.0.0-beta.4', acknowledge_upload=True, database=str(path),
                  profile_id=profile, league=league, tabs=tabs, source_tabs=source_tabs, items=items)
    if executable:
        config['executable'] = executable
    adapter = Adapter(config)
    target = root / 'exilence.json'
    secure_file(target)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=root, delete=False) as temporary:
        scratch = Path(temporary.name)
        try:
            json.dump(config, temporary, ensure_ascii=False)
            temporary.close()
            scratch.replace(target)
        finally:
            scratch.unlink(missing_ok=True)
    return adapter


def windows_running(executable, run=subprocess.run):
    root = Path(os.environ.get('SystemRoot', 'C:/Windows'))
    try:
        result = run([str(root / 'System32/tasklist.exe'), '/FI', f'IMAGENAME eq {executable.name}',
                      '/FO', 'CSV', '/NH'], capture_output=True, text=True, errors='replace',
                     timeout=3, check=True)
    except (OSError, subprocess.SubprocessError):
        raise ExilenceError('無法確認 Exilence 是否已執行，請手動開啟或恢復其視窗') from None
    return any(row and row[0].casefold() == executable.name.casefold() for row in csv.reader(result.stdout.splitlines()))


class Adapter:
    def __init__(self, config):
        required = {'format', 'acknowledge_upload', 'database', 'profile_id', 'league', 'tabs', 'items'}
        if (type(config) is not dict or not required <= config.keys() <= required | {'executable', 'source_tabs'}
                or config['format'] != 'v2.0.0-beta.4' or config['acknowledge_upload'] is not True):
            raise ExilenceError('請確認 Exilence 設定版本與第三方上傳同意')
        self.path = absolute_file(config['database'])
        if self.path.name != 'exilence-ce-ng.db':
            raise ExilenceError('請指定 beta.4 的 exilence-ce-ng.db')
        self.profile = config['profile_id']
        self.league = config['league']
        self.tabs = config['tabs']
        if (type(self.profile) is not str or not UUID.fullmatch(self.profile)
                or type(self.league) is not str or not 0 < len(self.league) <= 200
                or type(self.tabs) is not list or not 0 < len(self.tabs) <= MAX_TABS
                or any(type(tab) is not str or not TAB.fullmatch(tab) for tab in self.tabs)
                or len(set(self.tabs)) != len(self.tabs)):
            raise ExilenceError('Exilence 聯盟、設定檔或倉庫範圍不符')
        self.source_tabs = tab_set(config.get('source_tabs', self.tabs))
        if not set(self.tabs) <= self.source_tabs:
            raise ExilenceError('選定的倉庫頁不在設定檔範圍內')
        items = config['items']
        if (type(items) is not dict or not 0 < len(items) <= 200
                or any(type(key) is not str or not MARKET_ID.fullmatch(key) for key in items)):
            raise ExilenceError('Exilence 道具對照需要 GGG 市場 ID')
        self.items = {ident: text_identity(item) for ident, item in items.items()}
        if len(set(self.items.values())) != len(self.items):
            raise ExilenceError('Exilence 道具識別不可對應多個 GGG ID')
        self.executable = absolute_file(config['executable']) if 'executable' in config else None

    def capture(self, realm, league, items, at_ms, extra=None, reference=None, *, legacy_scope=None):
        if realm != 'poe1' or league != self.league:
            raise ExilenceError('Exilence 快照僅供設定的 PoE1 聯盟')
        scoped = set(self.tabs)
        lookup = {**(extra or {}), **self.items} if items is None else self.items
        requested = sorted(lookup) if items is None else items
        by_identity = defaultdict(list)
        for item in requested:
            if item in lookup:
                by_identity[lookup[item]].append(item)
        if not by_identity and not reference:
            raise ExilenceError('此場次沒有已對應 GGG ID 的 Exilence 道具')
        file = self.path.stat(follow_symlinks=False)
        with read_connection(self.path) as db:
            verify_version(db)
            profiles = db.execute(
                'SELECT league_id, CASE WHEN length(stash_tab_ids)<=2048 THEN stash_tab_ids END'
                ' FROM profiles WHERE id=? LIMIT 2', (self.profile,)
            ).fetchall()
            if len(profiles) != 1 or profiles[0][0] != league:
                raise ExilenceError('Exilence 設定檔不唯一或聯盟不符')
            if stored_tabs(profiles[0][1]) != self.source_tabs:
                raise ExilenceError('Exilence 設定檔的倉庫範圍已變更')
            row = db.execute("""
                SELECT s.id, s.created_at, CASE WHEN length(s.body) BETWEEN 1 AND ? THEN s.body END
                FROM profiles p JOIN snapshots s ON s.account_id=p.account_id AND s.profile_id=p.id
                WHERE p.id=? ORDER BY s.created_at DESC,s.id DESC LIMIT 1
            """, (MAX_COMPRESSED, self.profile)).fetchone()
            if not row or not isinstance(row[2], bytes):
                raise ExilenceError('尚無具備完整內容的 Exilence 快照')
            ident, captured_ms, blob = row
            if type(ident) is not str or not UUID.fullmatch(ident) or type(captured_ms) is not int:
                raise ExilenceError('Exilence 快照識別碼或時間無效')
            if not 0 <= at_ms - captured_ms <= MAX_AGE_SECONDS * 1000:
                raise ExilenceError('Exilence 快照過舊或時間不一致，請等下一筆')
            counts = decode_body(blob, self.source_tabs, scoped)
            matched = defaultdict(list)
            reasons = Counter()
            for numeric_id, definition in read_identities(db, list(counts)):
                item, reason = match_definition(definition, by_identity.get(definition[0], []), reference)
                if item is None:
                    reasons[reason] += 1
                else:
                    matched[item].append(counts[numeric_id])
        # One definition per explicitly mapped item. Ambiguous or omitted rows
        # cannot prove a zero (beta.4 prefilters unpriced items).
        values = {item: {'quantity': entries[0]} for item, entries in matched.items() if len(entries) == 1}
        for entries in matched.values():
            if len(entries) > 1:
                reasons['multiple_definitions'] += len(entries)
        if self.path.is_symlink() or not os.path.samestat(file, self.path.stat(follow_symlinks=False)):
            raise ExilenceError('Exilence 來源檔案已被替換，請重新啟動')
        # Retain the original scope fingerprint for stored sessions. Previously
        # inferred name-only aliases are excluded from matching, not the hash.
        scope_lookup = {**legacy_scope, **lookup} if legacy_scope else lookup
        scope_items = sorted(scope_lookup) if items is None else requested
        scope = hashlib.sha256(json.dumps([
            str(self.path), file.st_dev, file.st_ino, self.profile, self.league, sorted(scoped),
            sorted((item, scope_lookup.get(item)) for item in scope_items),
        ], ensure_ascii=False).encode()).hexdigest()
        if self.source_tabs != scoped:
            scope = hashlib.sha256((scope + ','.join(sorted(self.source_tabs))).encode()).hexdigest()
        mapping = (dict(total=len(counts), matched=len(values), reasons=dict(reasons),
                        reference=reference.revision if reference else None) if items is None else None)
        return Capture(ident, captured_ms, scope, values, len(counts) - len(values) if mapping else 0, mapping)

    def preflight(self):
        compression()
        profiles = discover(self.path, self.league)
        if not any(row['id'] == self.profile and {tab['id'] for tab in row['tabs']} == self.source_tabs
                   for row in profiles):
            raise ExilenceError('找不到原本的 Exilence 設定檔或倉庫範圍已變更')

    def launch(self, start=subprocess.Popen):
        if self.executable is None or sys.platform == 'win32' and windows_running(self.executable):
            return None
        env_keys = {'HOME', 'USER', 'LOGNAME', 'PATH', 'LANG', 'LC_ALL', 'DISPLAY', 'WAYLAND_DISPLAY',
                    'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS',
                    'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA'}
        env = {key: value for key, value in os.environ.items() if key.upper() in env_keys}
        return start([str(self.executable)], shell=False, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def load(root):
    path = root / 'exilence.json'
    secure_file(path)
    with path.open('rb') as stream:
        return Adapter(json.loads(read_limited(stream, 120_000)))
