"""Keep local state outside Git and relocate older installations on first launch."""

from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
import filecmp
import os
import shutil
import sqlite3

if __package__:
    from .public_cache import backup_path, path_for
else:
    from public_cache import backup_path, path_for


def private_root(selected=None):
    if selected is None:
        selected = os.environ.get('POE_PRIVATE_ROOT', str(Path.home() / '.poe-analytics'))
    selected = Path(selected).expanduser()
    if selected.is_symlink():
        raise ValueError('私人資料夾不能是符號連結')
    root = selected.resolve()
    metadata = (parent / '.git' for parent in (root, *root.parents))
    if any(path.is_file() or path.is_symlink() or (path / 'HEAD').is_file() for path in metadata):
        raise ValueError('私人資料夾須在 Git 工作樹以外')
    return root


def secure_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('私人資料必須是一般檔案')
    if os.name == 'posix' and path.exists():
        if path.stat().st_uid != os.getuid() or path.stat().st_nlink != 1:
            raise ValueError('私人資料檔須由目前使用者獨占')
        path.chmod(0o600)


def prepare_directory(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == 'posix':
        if root.stat().st_uid != os.getuid():
            raise ValueError('私人資料夾須由目前使用者持有')
        root.chmod(0o700)


def verify_sqlite(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db:
        if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise ValueError('請關閉舊版客戶端，再搬移歷史資料')
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('舊資料庫驗證失敗，已保留原檔')


def relocate_database(legacy, root):
    """Move the old private DB, public cache and mixed backup with recovery on retry."""
    prepare_directory(root)
    target = root / legacy.name
    if target == legacy:
        secure_file(target)
        return target
    pairs = [(legacy, target), (path_for(legacy), path_for(target)), (backup_path(legacy), backup_path(target))]
    for source, dest in pairs:
        for path in (source, dest):
            secure_file(path)
            for suffix in ('-wal', '-shm', '-journal'):
                secure_file(path.with_name(path.name + suffix))
        if source.exists():
            verify_sqlite(source)
            if dest.exists() and not filecmp.cmp(source, dest, shallow=False):
                raise ValueError('新舊資料庫均有紀錄，請先備份兩份檔案再處理')
    for source, dest in pairs:
        if not source.exists():
            continue
        if not dest.exists():
            with NamedTemporaryFile(dir=root, suffix='.sqlite3', delete=False) as stream:
                temporary = Path(stream.name)
            try:
                shutil.copyfile(source, temporary)
                verify_sqlite(temporary)
                with temporary.open('rb') as stream:
                    os.fsync(stream.fileno())
                if dest.exists():
                    raise ValueError('目的資料庫已存在，已保留原檔')
                temporary.replace(dest)
                if os.name == 'posix':
                    directory = os.open(root, os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            finally:
                temporary.unlink(missing_ok=True)
        source.unlink()
    return target
