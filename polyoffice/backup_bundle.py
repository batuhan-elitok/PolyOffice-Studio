"""Offline, side-by-side data backup/restore; never starts an application or provider.

Operator must close all PolyOffice instances and external editors first. Change
checks catch ordinary accidental concurrent writes, not hostile local races or
an atomic snapshot across independent databases. Archives are NOT encrypted or
signed. Workspaces and database history may contain sensitive user data.
"""
import argparse
from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
import zlib

from .workspace import components
from .fs_atomic import publish_no_overwrite
from .live_lock import dispatch_lock
from .migrations import LEGACY, validate_version, upgrade_copy

DATABASES = {
    'demo.sqlite': (LEGACY['demo.sqlite'], {
        'demo_project': {'name', 'autonomy'}, 'agent_profile': {'id', 'project', 'name'},
        'demo_employee': {'id', 'session', 'archived'}, 'chat_session': {'id', 'provider', 'account', 'agent'},
        'chat_turn': {'id', 'session', 'state'}, 'chat_pause': {'provider', 'account'},
    }),
    'live-office.sqlite': (LEGACY['live-office.sqlite'], {
        'live_job': {'id', 'project', 'account', 'agents', 'state'},
        'live_step': {'job', 'ordinal', 'agent', 'state'},
        'live_claim': {'job', 'ordinal'}, 'live_event': {'job', 'kind'},
    }),
}
MANIFEST = 'BACKUP_MANIFEST.json'
FORMAT = 'polyoffice-offline-data-v1'
MAX_ENTRIES = 4096
MAX_FILE = 64 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_MANIFEST = 2 * 1024 * 1024


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _checked(path, directory=False):
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) or
            (not directory and info.st_nlink != 1)):
        raise ValueError('Bağlantı, hardlink veya özel dosya reddedildi.')
    return info


def _directory(path, *, create=False):
    path = Path(path).absolute()
    if os.name == 'nt' and (
            len(path.drive) != 2 or path.drive[1] != ':' or
            any(':' in part or part.endswith((' ', '.')) for part in path.parts[1:])):
        raise ValueError('Yalnızca normal yerel Windows yolları desteklenir.')
    if ".." in path.parts:
        raise ValueError("Üst klasör geçişi reddedildi.")
    # Reject links in the entire existing parent chain, not just the leaf.
    for part in reversed((path, *path.parents)):
        try:
            _checked(part, True)
        except FileNotFoundError:
            if not create or part == part.parent:
                raise
            part.mkdir(exist_ok=True)
            _checked(part, True)
    return path


def _new_path(path):
    path = Path(path).absolute()
    _directory(path.parent)
    _portable_parts(path.name)
    try:
        path.lstat()
    except FileNotFoundError:
        return path
    raise FileExistsError('Var olan hedef üzerine yazılmaz.')


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _identity(info):
    return info.st_dev, info.st_ino


def _verify_directory(path, expected):
    _directory(path)
    if _identity(_checked(path, True)) != expected:
        raise ValueError('İşlem sırasında üst klasör değişti.')


@contextmanager
def _open_checked(path, limit):
    _directory(path.parent)
    before = _checked(path)
    if before.st_size > limit:
        raise ValueError('Dosya boyutu sınırı aşıldı.')
    signature = _signature(before)
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        # Windows fstat and lstat can expose different ctime semantics.
        if opened.st_nlink != 1 or _signature(opened)[:4] != signature[:4]:
            raise ValueError('Dosya açılmadan önce değişti.')
        yield stream, before.st_size
        current = os.fstat(stream.fileno())
        if (current.st_nlink != 1 or _signature(current) != _signature(opened) or
                _signature(_checked(path)) != signature):
            raise ValueError('Dosya okuma sırasında değişti.')


def _read(path, limit=MAX_FILE):
    with _open_checked(path, limit) as (stream, size):
        raw = stream.read(limit + 1)
        if len(raw) != size:
            raise ValueError('Dosya okuma sırasında değişti.')
        return raw


def _portable_parts(name):
    parts = components(name)
    for part in parts:
        stem = part.split('.', 1)[0].rstrip(' ').upper()
        if stem in {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} or (
                stem[:3] in {'COM', 'LPT'} and stem[3:] in set('123456789¹²³')):
            raise ValueError('Windows aygıt adı reddedildi.')
    return parts


def _allowed(name, directory=False):
    parts = _portable_parts(name)
    if name in DATABASES and not directory:
        return
    if parts[0] != 'workspaces' or (len(parts) == 1 and not directory):
        raise ValueError('Yedek kapsamı dışında üye.')


def _inventory(root):
    dirs, files = [], {}
    def visit(path):
        _checked(path, True)
        name = path.relative_to(root).as_posix()
        _allowed(name, True)
        dirs.append(name)
        if len(dirs) + len(files) > MAX_ENTRIES:
            raise ValueError('Üye sınırı aşıldı.')
        for child in sorted(path.iterdir()):
            info = child.lstat()
            if stat.S_ISDIR(info.st_mode):
                visit(child)
            else:
                name = child.relative_to(root).as_posix()
                _allowed(name)
                files[name] = _signature(_checked(child))
                if len(dirs) + len(files) > MAX_ENTRIES:
                    raise ValueError('Üye sınırı aşıldı.')
    visit(root / 'workspaces')
    return sorted(dirs), files


def _check_sidecars(path):
    for suffix in ('-wal', '-shm', '-journal'):
        sidecar = path.with_name(path.name + suffix)
        try:
            _checked(sidecar)
        except FileNotFoundError:
            pass


def _db_open(path, *, immutable=False):
    _directory(path.parent)
    if _checked(path).st_size > MAX_FILE:
        raise ValueError('SQLite boyutu sınırı aşıldı.')
    _check_sidecars(path)
    uri = path.as_uri() + ('?mode=ro&immutable=1' if immutable else '?mode=ro')
    return sqlite3.connect(uri, uri=True, timeout=2)


def _check_db(db, name):
    _, tables = DATABASES[name]
    db.execute('PRAGMA trusted_schema=OFF')
    deadline = time.monotonic() + 30
    db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
    try:
        validate_version(db, name)
        actual = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, columns in tables.items():
            if table not in actual or not columns.issubset(
                    row[1] for row in db.execute(f'PRAGMA table_info({table})')):
                raise ValueError('SQLite PolyOffice temel şeması eksik.')
        if (db.execute('PRAGMA integrity_check(1)').fetchall() != [('ok',)] or
                db.execute('PRAGMA foreign_key_check').fetchone() is not None):
            raise ValueError('SQLite bütünlük kontrolü başarısız.')
        table = 'chat_turn' if name == 'demo.sqlite' else 'live_job'
        if db.execute(f"SELECT 1 FROM {table} WHERE state IN ('running','dispatching') LIMIT 1").fetchone():
            raise ValueError('Çalışan görev var; önce güvenli biçimde durdur.')
        if name == 'live-office.sqlite' and db.execute('SELECT 1 FROM live_claim LIMIT 1').fetchone():
            raise ValueError('Açık canlı işlem kaydı var; önce güvenli biçimde durdur.')
    finally:
        db.set_progress_handler(None, 0)


def _snapshot(db, target, name):
    deadline = time.monotonic() + 30
    def progress(status, remaining, total):
        if time.monotonic() > deadline or total * page_size > MAX_FILE:
            raise ValueError('SQLite yedek boyutu veya süre sınırı aşıldı.')
    page_size = db.execute('PRAGMA page_size').fetchone()[0]
    with closing(sqlite3.connect(target)) as copy:
        db.backup(copy, pages=128, progress=progress, sleep=.05)
        if copy.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise ValueError('Bağımsız SQLite kopyası oluşturulamadı.')
        _check_db(copy, name)
    return _read(target)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Yinelenen manifest anahtarı.')
        result[key] = value
    return result


def _layout(dirs, files):
    if 'workspaces' not in dirs or not set(DATABASES).issubset(files):
        raise ValueError('İki veritabanı ve çalışma alanı zorunlu.')
    all_names = [*dirs, *files]
    directory_names = set(dirs)
    if len(all_names) > MAX_ENTRIES or len({n.casefold() for n in all_names}) != len(all_names):
        raise ValueError('Çakışan veya fazla sayıda yedek üyesi.')
    for name in dirs:
        _allowed(name, True)
    for name in files:
        _allowed(name)
    for name in all_names:
        if '/' in name and name.rsplit('/', 1)[0] not in directory_names:
            raise ValueError('Eksik veya çakışan üst klasör.')


@contextmanager
def maintenance_lock(data_dir):
    """Cooperating desktop/maintenance entry points only; not an OS sandbox."""
    root = _directory(data_dir)
    lock = root / '.maintenance.lock'
    try:
        _checked(lock)
    except FileNotFoundError:
        pass
    directory_identity = _identity(_checked(root, True))

    def validate_handle(stream):
        _verify_directory(root, directory_identity)
        opened = os.fstat(stream.fileno())
        visible = _checked(lock)
        if opened.st_nlink != 1 or not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(visible):
            raise ValueError('Bakım kilidi açılış sırasında değişti.')

    with dispatch_lock(lock, validate_handle=validate_handle) as acquired:
        if not acquired:
            raise ValueError('Veri dizini kullanımda; önce PolyOffice uygulamasını kapat.')
        yield


def create_backup(data_dir, archive, *, closed=False):
    if closed is not True:
        raise ValueError('Önce tüm uygulama ve editörleri kapat; --closed gerekli.')
    with maintenance_lock(data_dir):
        return _create_backup(data_dir, archive, closed=True)


def _create_backup(data_dir, archive, *, closed=False):
    if closed is not True:
        raise ValueError('Önce tüm uygulama ve editörleri kapat; --closed gerekli.')
    root, archive = _directory(data_dir), _new_path(archive)
    archive_parent = _identity(_checked(archive.parent, True))
    if archive.is_relative_to(root):
        raise ValueError('Yedek kaynak veri klasörünün dışında olmalı.')
    dirs, inventory = _inventory(root)
    files = {}
    total = 0
    def add(name, raw):
        nonlocal total
        total += len(raw)
        if total > MAX_TOTAL:
            raise ValueError('Toplam yedek boyutu sınırı aşıldı.')
        files[name] = raw
    with ExitStack() as stack, tempfile.TemporaryDirectory(prefix='.polyoffice-snapshot-', dir=archive.parent) as tmp:
        db_signatures = {name: _signature(_checked(root / name)) for name in DATABASES}
        dbs = {name: stack.enter_context(closing(_db_open(root / name))) for name in DATABASES}
        versions = {name: db.execute('PRAGMA data_version').fetchone()[0] for name, db in dbs.items()}
        for name, db in dbs.items():
            _check_db(db, name)
            add(name, _snapshot(db, Path(tmp) / name, name))
        for name in inventory:
            add(name, _read(root / name))
        for name in DATABASES:
            _check_sidecars(root / name)
        if (_inventory(root) != (dirs, inventory) or any(_signature(_checked(root / name)) != signature for name, signature in db_signatures.items()) or any(db.execute('PRAGMA data_version').fetchone()[0] != versions[name] for name, db in dbs.items())):
            raise ValueError('Yedek sırasında kaynak değişti; tekrar güvenli biçimde dene.')
    _layout(dirs, files)
    manifest = {'format': FORMAT, 'directories': dirs,
                'files': {name: {'size': len(raw), 'sha256': _sha(raw)} for name, raw in files.items()}}
    encoded = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode('utf-8')
    if len(encoded) > MAX_MANIFEST:
        raise ValueError('Manifest boyutu sınırı aşıldı.')
    with tempfile.TemporaryDirectory(prefix='.polyoffice-backup-', dir=archive.parent) as tmp:
        staged = Path(tmp) / 'bundle.zip'
        with staged.open('xb') as stream:
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr(MANIFEST, encoded)
                for name, raw in sorted(files.items()):
                    z.writestr(name, raw)
            stream.flush()
            os.fsync(stream.fileno())
        _verify_directory(archive.parent, archive_parent)
        publish_no_overwrite(staged,archive)
    return {'files': len(files), 'directories': len(dirs), 'bytes': total}


def _bounded_member(z, info, limit):
    if not 0 <= info.file_size <= limit:
        raise ValueError('ZIP üyesi boyutu aşıldı.')
    try:
        with z.open(info) as stream:
            raw = stream.read(limit + 1)
    except (zlib.error, zipfile.BadZipFile, EOFError):
        raise ValueError('Bozuk ZIP üyesi.') from None
    if len(raw) != info.file_size or len(raw) > limit:
        raise ValueError('ZIP üyesi gerçek boyutu uyuşmuyor.')
    return raw


def _load(archive):
    archive = Path(archive).absolute()
    limit = MAX_TOTAL + MAX_MANIFEST + 2 * 1024 * 1024
    with _open_checked(archive, limit) as (stream, _), zipfile.ZipFile(stream) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES + 1:
            raise ValueError('Fazla ZIP üyesi.')
        names = set()
        total = 0
        for i in infos:
            if (i.orig_filename != i.filename or i.is_dir() or i.flag_bits & 1 or
                    stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG) or i.external_attr & 0x400 or
                    i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or i.filename.casefold() in names):
                raise ValueError('Güvensiz veya yinelenen ZIP üyesi.')
            names.add(i.filename.casefold())
            limit = MAX_MANIFEST if i.filename == MANIFEST else MAX_FILE
            if i.file_size > limit:
                raise ValueError('ZIP üyesi boyutu aşıldı.')
            if i.filename != MANIFEST:
                _allowed(i.filename)
                total += i.file_size
        if total > MAX_TOTAL:
            raise ValueError('Açılmış arşiv boyutu sınırı aşıldı.')
        manifest = json.loads(_bounded_member(z, z.getinfo(MANIFEST), MAX_MANIFEST), object_pairs_hook=_unique)
        if (not isinstance(manifest, dict) or set(manifest) != {'format', 'directories', 'files'} or manifest['format'] != FORMAT or
                not isinstance(manifest['directories'], list) or not all(isinstance(x, str) for x in manifest['directories']) or not isinstance(manifest['files'], dict)):
            raise ValueError('Manifest biçimi geçersiz.')
        dirs, records = manifest['directories'], manifest['files']
        _layout(dirs, records)
        if {i.filename for i in infos} != {MANIFEST, *records}:
            raise ValueError('Manifest ve ZIP üyeleri uyuşmuyor.')
        files = {}
        actual_total = 0
        for name, record in records.items():
            raw = _bounded_member(z, z.getinfo(name), min(MAX_FILE, MAX_TOTAL-actual_total))
            actual_total += len(raw)
            if (not isinstance(record, dict) or set(record) != {'size', 'sha256'} or type(record['size']) is not int or
                    record['size'] != len(raw) or record['sha256'] != _sha(raw)):
                raise ValueError('Manifest SHA-256 veya boyut uyuşmazlığı.')
            files[name] = raw
    return dirs, files


def _write_tree(root, dirs, files):
    for name in sorted(dirs, key=lambda n: (n.count('/'), n)):
        (root / name).mkdir()
    for name, raw in files.items():
        with (root / name).open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())


def restore_backup(archive, destination, *, upgrade=False):
    if type(upgrade) is not bool:
        raise ValueError("Geçersiz migrasyon seçimi.")
    destination = _new_path(destination)
    destination_parent = _identity(_checked(destination.parent, True))
    dirs, files = _load(archive)
    with tempfile.TemporaryDirectory(prefix='.polyoffice-restore-', dir=destination.parent) as tmp:
        staged = Path(tmp) / 'payload'
        staged.mkdir()
        _write_tree(staged, dirs, files)
        for name in DATABASES:
            with closing(_db_open(staged / name, immutable=True)) as db:
                _check_db(db, name)
        changes = {}
        if upgrade:
            for name in DATABASES:
                changes[name] = upgrade_copy(staged / name, name)
                with closing(_db_open(staged / name, immutable=True)) as db:
                    _check_db(db, name)
                files[name] = _read(staged / name)
            if sum(map(len, files.values())) > MAX_TOTAL:
                raise ValueError('Migrasyon sonrası veri boyutu sınırı aşıldı.')
        _verify_directory(destination.parent, destination_parent)
        if os.name == 'nt':
            staged.rename(destination)
        else:
            # POSIX rename can overwrite an empty directory. Use exclusive creation.
            destination.mkdir()
            original = _checked(destination, True)
            try:
                _write_tree(destination, dirs, files)
            except BaseException:
                current = _checked(destination, True)
                if (current.st_dev, current.st_ino) == (original.st_dev, original.st_ino):
                    shutil.rmtree(destination)
                raise
    result = {'files': len(files), 'directories': len(dirs), 'bytes': sum(map(len, files.values()))}
    if upgrade:
        result['migration'] = changes
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('create')
    create.add_argument('data_dir', type=Path)
    create.add_argument('archive', type=Path)
    create.add_argument('--closed', action='store_true', help='Uygulama ve editörler kapalı.')
    restore = sub.add_parser('restore')
    restore.add_argument('archive', type=Path)
    restore.add_argument('destination', type=Path)
    restore.add_argument('--upgrade', action='store_true', help='Yeni kopyada şemayı yükselt.')
    args = parser.parse_args(argv)
    try:
        result = (create_backup(args.data_dir, args.archive, closed=args.closed) if args.command == 'create'
                  else restore_backup(args.archive, args.destination, upgrade=args.upgrade))
    except (OSError, ValueError, KeyError, sqlite3.Error, zipfile.BadZipFile, RuntimeError, RecursionError):
        # Do not print paths, data, or raw archive contents to logs.
        print(json.dumps({'status': 'BLOCKED', 'detail': 'Yedek/geri yükleme doğrulanamadı; hedef ve kapalı uygulama koşulunu kontrol et.'}, ensure_ascii=False))
        return 1
    print(json.dumps({'status': 'PASS', **result}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
