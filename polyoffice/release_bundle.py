"""Offline paired source/data recovery bundles; never executes, installs or promotes.

Hashes bind bytes and operator selection, not provenance, test isolation, or
release authorization. Use only with private operator-controlled directories.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile
import sqlite3

from . import backup_bundle as backup, selfdev
from .data_guard import reject_credentials
from .fs_atomic import publish_no_overwrite, rename_no_overwrite

FORMAT = 'polyoffice-release-pair-v1'
MANIFEST = 'RELEASE_PAIR.json'
RECOVERY = 'RECOVERY_READY.json'
MAX_DATA = backup.MAX_TOTAL + backup.MAX_MANIFEST + 2 * 1024 * 1024
MAX_LOG = 256 * 1024
MAX_REPORT = 64 * 1024
MAX_PAIR = selfdev.MAX_ARCHIVE + MAX_DATA + MAX_LOG + MAX_REPORT + 8192
DIGEST = re.compile(r'[0-9a-f]{64}\Z')


def _digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _json(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=selfdev.unique_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Geçersiz JSON sabiti.')))


def _record(raw):
    return {'size': len(raw), 'sha256': selfdev.sha(raw)}


def source_tree(raw):
    """Source ZIP or inert selfdev preview. An embedded review is only a claim."""
    items = selfdev.members(raw)
    roots = {p.split('/')[0] for p in items}
    if len(roots) != 1 or not all('/' in p for p in items):
        raise ValueError('Tek kaynak kökü gerekli.')
    root = next(iter(roots))
    if not root.startswith('PolyOffice_'):
        raise ValueError('PolyOffice kaynak kökü gerekli.')
    files = {p.split('/', 1)[1]: content for p, content in items.items()}
    review_raw = files.pop(selfdev.REVIEW, None)
    if not {'polyoffice/__init__.py', 'tests/__init__.py', 'README.md'} <= files.keys():
        raise ValueError('Kaynak paketi eksik.')
    for path in files:
        selfdev.source_path(path)
    hashes = {path: selfdev.sha(content) for path, content in sorted(files.items())}
    kind = 'source_archive'
    if review_raw is not None:
        review = _json(review_raw)
        if not isinstance(review, dict):
            raise ValueError('Aday incelemesi geçersiz.')
        review_hash = review.pop('review_sha256', None)
        if (review_hash != selfdev.sha(selfdev.canonical(review)) or
                review.get('format') != 'polyoffice-selfdev-preview-v1' or
                review.get('files') != hashes or review.get('release_approved') is not False or
                review.get('installation') != 'not_performed' or review.get('runtime_tests') != 'not_run' or
                review.get('qa_evidence') != 'manifest_claim_only'):
            raise ValueError('Aday incelemesi içerikle uyuşmuyor.')
        kind = 'selfdev_preview_claim'
    return {'kind': kind, 'archive_sha256': selfdev.sha(raw),
            'tree_sha256': selfdev.sha(selfdev.canonical(hashes)), 'files': hashes}


def compare_sources(before, after):
    left, right = source_tree(before), source_tree(after)
    a, b = left['files'], right['files']
    changes = []
    for path in sorted(a.keys() | b.keys()):
        if a.get(path) != b.get(path):
            changes.append({'path': path, 'before': a.get(path), 'after': b.get(path),
                            'kind': 'added' if path not in a else 'removed' if path not in b else 'modified',
                            'runtime_or_launcher': path.casefold().startswith('polyoffice/') or '/' not in path})
    return {'before_tree_sha256': left['tree_sha256'], 'after_tree_sha256': right['tree_sha256'],
            'changes': changes, 'authorization': 'none'}


def _claim(source, claim, log):
    if claim is None and log is None:
        return None
    keys = {'source_sha256', 'tree_sha256', 'log_sha256', 'passed', 'failed', 'skipped'}
    if (not isinstance(claim, dict) or set(claim) != keys or not isinstance(log, bytes) or
            not 0 < len(log) <= MAX_LOG):
        raise ValueError('Test iddiası ve sınırlı günlük birlikte gerekli.')
    reject_credentials(log.decode('utf-8'))
    if (claim['source_sha256'] != source['archive_sha256'] or
            claim['tree_sha256'] != source['tree_sha256'] or claim['log_sha256'] != selfdev.sha(log)):
        raise ValueError('Test iddiası kaynak/günlük özetiyle uyuşmuyor.')
    if any(type(claim[k]) is not int or not 0 <= claim[k] <= 1000000 for k in ('passed', 'failed', 'skipped')):
        raise ValueError('Test sayıları geçersiz.')
    return dict(claim)


def _manifest(source_raw, data_raw, claim=None, log=None):
    source = source_tree(source_raw)
    claim = _claim(source, claim, log)
    result = {'format': FORMAT, 'source': {k: v for k, v in source.items() if k != 'files'},
              'members': {'source.zip': _record(source_raw), 'data.zip': _record(data_raw)},
              'test_claim': claim, 'test_evidence': 'unverified_external_claim' if claim is not None else 'not_run',
              'isolation_verified': False, 'release_approved': False, 'installation': 'not_performed'}
    if log is not None:
        result['members']['test-log.txt'] = _record(log)
    result['pair_sha256'] = selfdev.sha(selfdev.canonical(result))
    return result


def _write(path, raw):
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _validate_data(raw, parent):
    # Reuse the real restore validator on a private disposable directory. Never
    # open a candidate's Python files. No migration is done: rollback pins data.
    with tempfile.TemporaryDirectory(prefix='.polyoffice-pair-check-', dir=parent) as tmp:
        path = Path(tmp) / 'data.zip'
        _write(path, raw)
        backup.restore_backup(path, Path(tmp) / 'data', upgrade=False)


def create_pair(source_path, data_path, destination, *, confirmed=False, claim=None, log=None):
    if confirmed is not True:
        raise ValueError('Açık kullanıcı onayı gerekli.')
    out = backup._new_path(destination)
    if out.suffix.lower() != '.zip':
        raise ValueError('Paket hedefi ZIP olmalı.')
    identity = backup._identity(backup._checked(out.parent, True))
    source = backup._read(Path(source_path).absolute(), selfdev.MAX_ARCHIVE)
    data = backup._read(Path(data_path).absolute(), MAX_DATA)
    report = _manifest(source, data, claim, log)
    _validate_data(data, out.parent)
    fd, name = tempfile.mkstemp(prefix='.polyoffice-pair-', suffix='.tmp', dir=out.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            # Store already-compressed ZIPs, and require the same format when reading.
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_STORED) as z:
                z.writestr('source.zip', source)
                z.writestr('data.zip', data)
                if log is not None:
                    z.writestr('test-log.txt', log)
                z.writestr(MANIFEST, selfdev.canonical(report))
            stream.flush()
            os.fsync(stream.fileno())
        if _read_pair(tmp)[0] != report:
            raise ValueError('Paket yeniden doğrulanamadı.')
        backup._verify_directory(out.parent, identity)
        publish_no_overwrite(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return report


def _read_pair(path):
    limits = {'source.zip': selfdev.MAX_ARCHIVE, 'data.zip': MAX_DATA,
              'test-log.txt': MAX_LOG, MANIFEST: MAX_REPORT}
    with backup._open_checked(Path(path).absolute(), MAX_PAIR) as (stream, _):
        with zipfile.ZipFile(stream) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            required = {'source.zip', 'data.zip', MANIFEST}
            if len(infos) != len(names) or names not in (required, required | {'test-log.txt'}):
                raise ValueError('Paket üye listesi geçersiz.')
            raw = {}
            for info in infos:
                if (info.orig_filename != info.filename or info.is_dir() or info.flag_bits & 1 or
                        stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG) or
                        info.external_attr & 0x400 or info.compress_type != zipfile.ZIP_STORED or
                        info.compress_size != info.file_size or info.file_size > limits[info.filename]):
                    raise ValueError('Güvensiz paket üyesi.')
                raw[info.filename] = backup._bounded_member(z, info, limits[info.filename])
    report = _json(raw[MANIFEST])
    if not isinstance(report, dict):
        raise ValueError('Paket manifesti geçersiz.')
    expected = _manifest(raw['source.zip'], raw['data.zip'], report.get('test_claim'), raw.get('test-log.txt'))
    # Exact canonical comparison distinguishes booleans/numbers and rejects extra fields.
    if selfdev.canonical(expected) != selfdev.canonical(report):
        raise ValueError('Paket manifesti içerikle uyuşmuyor.')
    return expected, raw


class InspectionWorkDirError(ValueError):
    """The chosen scratch directory failed the existing directory policy."""


def inspect_pair(path, *, work_dir=None):
    """Revalidate source and actual SQLite backup, not only the outer hashes."""
    report, raw = _read_pair(path)
    try:
        scratch = backup._directory(work_dir if work_dir is not None else tempfile.gettempdir())
    except (OSError, ValueError) as exc:
        raise InspectionWorkDirError('Doğrulanmış yerel çalışma klasörü seçin (--work-dir). Bağlantılı dizinler kabul edilmez.') from exc
    _validate_data(raw['data.zip'], scratch)
    return report


def _verify_restored(archive, root):
    dirs, files = backup._load(archive)
    if {p.name for p in root.iterdir()} != {*backup.DATABASES, 'workspaces'}:
        raise ValueError('Kurtarma veri kökünde beklenmeyen girdi.')
    actual_dirs, inventory = backup._inventory(root)
    if set(actual_dirs) != set(dirs) or set(inventory) != set(files) - set(backup.DATABASES):
        raise ValueError('Kurtarılan veri ağacı uyuşmuyor.')
    for name, raw in files.items():
        if backup._read(root / name, backup.MAX_FILE) != raw:
            raise ValueError('Kurtarılan veri özeti uyuşmuyor.')


def recover_pair(path, destination, *, expected_pair, confirmed=False):
    """Validate in a private staging directory, then publish without replacement.

    An abrupt process death may leave staging files, never a partial final target.
    No previous data or current-release pointer is touched.
    """
    if confirmed is not True or not _digest(expected_pair):
        raise ValueError('Açık onay ve incelenmiş paket SHA-256 gerekli.')
    report, raw = _read_pair(path)
    if report['pair_sha256'] != expected_pair:
        raise ValueError('İncelenen paket değişti.')
    dest = backup._new_path(destination)
    parent_identity = backup._identity(backup._checked(dest.parent, True))
    with tempfile.TemporaryDirectory(prefix='.polyoffice-recover-stage-', dir=dest.parent) as tmp:
        stage = Path(tmp) / 'payload'
        stage.mkdir()
        identity = backup._identity(backup._checked(stage, True))
        def verify():
            backup._verify_directory(dest.parent, parent_identity)
            backup._verify_directory(stage, identity)
        for name in report['members']:
            verify()
            _write(stage / name, raw[name])
        verify()
        backup.restore_backup(stage / 'data.zip', stage / 'data', upgrade=False)
        verify()
        # Recheck the actual restored bytes before publishing the whole tree.
        for name, record in report['members'].items():
            limit = {'source.zip': selfdev.MAX_ARCHIVE, 'data.zip': MAX_DATA, 'test-log.txt': MAX_LOG}[name]
            if _record(backup._read(stage / name, limit)) != record:
                raise ValueError('Kurtarma girdisi değişti.')
        _verify_restored(stage / 'data.zip', stage / 'data')
        verify()
        marker = {'status': 'RECOVERED_COPY_ONLY', 'pair_sha256': expected_pair,
                  'active_release_changed': False, 'installation': 'not_performed', 'release_approved': False}
        _write(stage / RECOVERY, selfdev.canonical(marker))
        verify()
        rename_no_overwrite(stage, dest)
    return marker


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    compare = sub.add_parser('compare')
    compare.add_argument('before'); compare.add_argument('after')
    source = sub.add_parser('source'); source.add_argument('archive')
    create = sub.add_parser('create')
    create.add_argument('source'); create.add_argument('data'); create.add_argument('output')
    create.add_argument('--confirmed', action='store_true'); create.add_argument('--claim'); create.add_argument('--log')
    inspect = sub.add_parser('inspect'); inspect.add_argument('archive'); inspect.add_argument('--work-dir')
    recover = sub.add_parser('recover')
    recover.add_argument('archive'); recover.add_argument('destination'); recover.add_argument('--expected-pair', required=True)
    recover.add_argument('--confirmed', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.action == 'compare':
            result = compare_sources(selfdev.input_bytes(args.before), selfdev.input_bytes(args.after))
        elif args.action == 'source':
            result = source_tree(selfdev.input_bytes(args.archive))
        elif args.action == 'create':
            claim = _json(backup._read(Path(args.claim).absolute(), MAX_REPORT)) if args.claim else None
            log = backup._read(Path(args.log).absolute(), MAX_LOG) if args.log else None
            result = create_pair(args.source, args.data, args.output, confirmed=args.confirmed, claim=claim, log=log)
        elif args.action == 'inspect':
            result = inspect_pair(args.archive, work_dir=args.work_dir)
        else:
            result = recover_pair(args.archive, args.destination, expected_pair=args.expected_pair, confirmed=args.confirmed)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except InspectionWorkDirError as exc:
        print(json.dumps({'status': 'BLOCKED', 'detail': str(exc)}, ensure_ascii=True))
        return 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile, sqlite3.Error, RecursionError):
        print(json.dumps({'status': 'BLOCKED', 'detail': 'Paket, hedef, onay veya bütünlük kontrolü başarısız. Aktif sürüm değiştirilmedi.'}, ensure_ascii=True))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
