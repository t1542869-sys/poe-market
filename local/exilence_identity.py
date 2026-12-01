"""Match beta.4 stackable definitions to a locally installed PoE1 reference."""

import base64
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlsplit

if __package__:
    from . import storage_paths
    from .safe_http import read_limited
else:
    import storage_paths
    from safe_http import read_limited


# This is the same PoE1 BaseItemTypes export pinned by the bilingual source.
SOURCE = 'https://repoe-fork.github.io/base_items.min.json'
SOURCE_SHA = '4519986d3926981576ef584a907c73075e701534ca30869df7d6865a804a29f9'
PROJECTION_SHA = 'bdbf3155a6c4d95aa194c2f87871f762242b9963ad46b1214a63a6607af9cc12'
MAX_REFERENCE = 4 * 1024 * 1024
FILE = 'exilence-identity-reference.json'
FRAMES = {'StackableCurrency': 5, 'MapFragment': 5, 'DivinationCard': 6}
CDN_TOKEN = re.compile(r'[A-Za-z0-9_-]{1,500}')
GGG_HOST = 'web.poecdn.com'


def asset_path(path):
    # Compare the exact base artwork path, never only the filename.
    if (not isinstance(path, str) or not path.startswith('Art/2DItems/')
            or len(path) > 320 or any(part in ('', '.', '..') for part in path.split('/'))
            or any(ord(char) < 32 or char in '\\%?#' for char in path)):
        return None
    return path.removesuffix('.dds').removesuffix('.png')


def snapshot_asset(icon):
    try:
        target = urlsplit(icon)
        if target.scheme != 'https' or target.netloc != GGG_HOST or target.fragment:
            return None
        if target.path.startswith('/image/Art/2DItems/'):
            path = unquote(target.path.removeprefix('/image/'), errors='strict')
            return asset_path(path) if path.endswith('.png') else None
        parts = target.path.split('/')
        if len(parts) != 6 or parts[:3] != ['', 'gen', 'image'] or not CDN_TOKEN.fullmatch(parts[3]):
            return None
        token = parts[3]
        descriptor = json.loads(base64.urlsafe_b64decode(token + '=' * (-len(token) % 4)))
        if (not isinstance(descriptor, list) or len(descriptor) != 3
                or not all(type(value) is int for value in descriptor[:2])
                or not isinstance(descriptor[2], dict)):
            return None
        path = descriptor[2].get('f')
        if not isinstance(path, str):
            return None
        return asset_path(path if path.startswith('Art/') else 'Art/' + path)
    except (ValueError, UnicodeError):
        return None


def project(raw):
    data = json.loads(raw)
    projected = {}
    for ident, item in data.items():
        if not ident.startswith(('Metadata/Items/', 'Metadata/items/')) or not item['name']:
            continue
        path = asset_path(item['visual_identity']['dds_file'])
        # Keep even non-stackable and unreleased same-name rows as blockers.
        stack = item['properties'].get('stack_size')
        frame = FRAMES.get(item['item_class']) if (item['release_state'] == 'released'
                and type(stack) is int and stack > 0) else None
        projected[ident] = [item['name'], path, frame]
    return json.dumps(projected, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


class Reference:
    def __init__(self, data, revision):
        self.revision = revision
        self.by_id = data
        self.by_name = {}
        self.by_asset = {}
        for ident, (name, art, _) in data.items():
            self.by_name.setdefault(name, []).append(ident)
            self.by_asset.setdefault((name, art), []).append(ident)

    def match(self, identity, icon, variant):
        name, type_line, frame, tier, subtype, corrupted = identity
        if not name or name not in self.by_name:
            return None, 'unknown_name'
        if name != type_line or tier or subtype or corrupted or variant:
            return None, 'variant_evidence'
        art = snapshot_asset(icon)
        if art is None:
            return None, 'unknown_art'
        candidates = self.by_asset.get((name, art))
        if not candidates:
            return None, 'art_mismatch'
        if len(candidates) != 1:
            return None, 'ambiguous'
        ident = candidates[0]
        if self.by_id[ident][2] != frame:
            return None, 'unsupported_class'
        return ident, None

    def potential(self, ids):
        eligible = 0
        for ident in ids:
            row = self.by_id.get(ident)
            if row and row[1] and row[2] is not None and len(self.by_asset[tuple(row[:2])]) == 1:
                eligible += 1
        return eligible


def verify_projection(raw):
    if hashlib.sha256(raw).hexdigest() != PROJECTION_SHA:
        raise ValueError('本機 Exilence 身分參照版本或內容不符，請重新匯入')
    return Reference(json.loads(raw), PROJECTION_SHA)


@lru_cache(maxsize=2)
def read_reference(path, mtime, size):
    with path.open('rb') as stream:
        return verify_projection(read_limited(stream, MAX_REFERENCE))


def load(root):
    path = root / FILE
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('Exilence 身分參照須為本機普通檔案')
    if path.is_file():
        stat = path.stat()
        return read_reference(path, stat.st_mtime_ns, stat.st_size)
    return None


def install(root, raw):
    if len(raw) > MAX_REFERENCE or hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError('所選檔案的 SHA-256 與已核對的 PoE1 原始參照版本不符')
    output = project(raw)
    reference = verify_projection(output)
    root = storage_paths.private_root(root)
    storage_paths.prepare_directory(root)
    path = root / FILE
    storage_paths.secure_file(path)
    with NamedTemporaryFile(dir=root, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(output)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return reference
