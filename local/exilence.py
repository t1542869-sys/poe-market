"""Read-only quantity snapshots for the Exilence CE beta.4 local format."""

from collections import Counter, defaultdict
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
MAX_AGE_SECONDS = 360
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
TAB = re.compile(r'[a-f0-9]{10}')
MARKET_ID = re.compile(r'Metadata/Items/[A-Za-z0-9_./-]{1,290}')
# SHA-384 over the pinned sqlx migration, including the Windows newline form.
MIGRATION = bytes.fromhex('d43530720c05bd3e011ae4d28528dc127c44791aebc761c23320dde3956652ded2ffa08157f686caa4964a3e1ce935ee')
MIGRATION_CRLF = bytes.fromhex('78f278dca23caa575bd39abd6db68abd3770f3208171329351b650488c3dd56be210c9f9784822903afa166ed6d4b86e')
COLUMNS = {
    '_sqlx_migrations': {'version', 'success', 'checksum'},
    'profiles': {'id', 'account_id', 'league_id', 'stash_tab_ids'},
    'snapshots': {'id', 'profile_id', 'account_id', 'created_at', 'body'},
    'item_definitions': {'id', 'encoded'},
}


class ExilenceError(ValueError):
    pass


@dataclass(frozen=True)
class Capture:
    id: str
    captured_ms: int
    scope: str
    values: dict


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
    except sqlite3.Error:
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


def quantities_from_tab(data, scope):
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


def decode_body(blob, scope):
    try:
        import zstandard
    except ImportError:
        raise ExilenceError('請先安裝本機的 Exilence 可選 zstandard 依賴') from None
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
        tab, entries = quantities_from_tab(value, scope)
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
    if visited != scope:
        raise ExilenceError('Exilence 快照缺少監控範圍內的倉庫頁')
    return totals


def decode_identity(data):
    values = {2: '', 3: '', 4: 0, 7: 0, 12: '', 13: False}
    for field, wire, value in fields(memoryview(data)):
        if field in (2, 3, 12):
            values[field] = wire_text(wire, value)
        elif field in (4, 7, 13):
            if wire != 0 or not 0 <= value <= 2**32-1 or field == 13 and value not in (0, 1):
                raise ExilenceError('Exilence 道具識別資料不符')
            values[field] = bool(value) if field == 13 else value
    return tuple(values.values())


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


def absolute_file(raw):
    if type(raw) is not str or '\0' in raw:
        raise ExilenceError('請指定 Exilence 本機絕對路徑')
    path = Path(raw)
    if not path.is_absolute() or path.as_posix().startswith('//') or path.is_symlink() or not path.is_file():
        raise ExilenceError('請指定 Exilence 本機的普通檔案')
    return path.resolve()


class Adapter:
    def __init__(self, config):
        required = {'format', 'acknowledge_upload', 'database', 'profile_id', 'league', 'tabs', 'items'}
        if (type(config) is not dict or not required <= config.keys() <= required | {'executable'}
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
                or type(self.tabs) is not list or not 0 < len(self.tabs) <= 32
                or any(type(tab) is not str or not TAB.fullmatch(tab) for tab in self.tabs)
                or len(set(self.tabs)) != len(self.tabs)):
            raise ExilenceError('Exilence 聯盟、設定檔或倉庫範圍不符')
        items = config['items']
        if (type(items) is not dict or not 0 < len(items) <= 200
                or any(type(key) is not str or not MARKET_ID.fullmatch(key) for key in items)):
            raise ExilenceError('Exilence 道具對照需要 GGG 市場 ID')
        self.items = {ident: text_identity(item) for ident, item in items.items()}
        if len(set(self.items.values())) != len(self.items):
            raise ExilenceError('Exilence 道具識別不可對應多個 GGG ID')
        self.executable = absolute_file(config['executable']) if 'executable' in config else None

    def capture(self, realm, league, items, at_ms):
        if realm != 'poe1' or league != self.league:
            raise ExilenceError('Exilence 快照僅供設定的 PoE1 聯盟')
        scoped = set(self.tabs)
        configured = {self.items[item]: item for item in items if item in self.items}
        if not configured:
            raise ExilenceError('此場次沒有已對應 GGG ID 的 Exilence 道具')
        file = self.path.stat(follow_symlinks=False)
        with read_connection(self.path) as db:
            versions = db.execute('SELECT version,success,checksum FROM _sqlx_migrations LIMIT 3').fetchall()
            if versions not in ([(1, 1, MIGRATION)], [(1, 1, MIGRATION_CRLF)]):
                raise ExilenceError('Exilence 資料庫遷移版本與 beta.4 不符')
            profiles = db.execute(
                'SELECT league_id, CASE WHEN length(stash_tab_ids)<=2048 THEN stash_tab_ids END'
                ' FROM profiles WHERE id=? LIMIT 2', (self.profile,)
            ).fetchall()
            if len(profiles) != 1 or profiles[0][0] != league:
                raise ExilenceError('Exilence 設定檔不唯一或聯盟不符')
            try:
                tabs = json.loads(profiles[0][1])
            except (TypeError, ValueError, RecursionError):
                raise ExilenceError('Exilence 設定檔的倉庫欄位不符') from None
            if (type(tabs) is not list or any(type(tab) is not str for tab in tabs)
                    or sorted(tabs) != sorted(scoped)):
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
            counts = decode_body(blob, scoped)
            matched = defaultdict(list)
            for numeric_id, identity in read_identities(db, list(counts)):
                if identity in configured:
                    matched[configured[identity]].append(counts[numeric_id])
        # One definition per explicitly mapped item. Ambiguous or omitted rows
        # cannot prove a zero (beta.4 prefilters unpriced items).
        values = {item: {'quantity': entries[0]} for item, entries in matched.items() if len(entries) == 1}
        if self.path.is_symlink() or not os.path.samestat(file, self.path.stat(follow_symlinks=False)):
            raise ExilenceError('Exilence 來源檔案已被替換，請重新啟動')
        scope = hashlib.sha256(json.dumps([
            str(self.path), file.st_dev, file.st_ino, self.profile, self.league, sorted(scoped),
            sorted((item, self.items.get(item)) for item in items),
        ], ensure_ascii=False).encode()).hexdigest()
        return Capture(ident, captured_ms, scope, values)

    def launch(self, start=subprocess.Popen):
        if self.executable is None:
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
