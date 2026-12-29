"""Explicit offline schema upgrades for disposable restored copies only.

Runtime readers accept legacy and current versions. No in-place upgrade is
triggered by opening an existing workspace. Fresh databases use the same index contract. Each database upgrade is transactional;
publication of a pair is handled by backup_bundle, not by this module.
"""
from contextlib import closing
import sqlite3
import time

LEGACY = {'demo.sqlite': 1, 'live-office.sqlite': 0}
CURRENT = {'demo.sqlite': 2, 'live-office.sqlite': 1}
INDEXES = {
    'demo.sqlite': (
        ('po_chat_turn_session_state', 'chat_turn', ('session', 'state')),
        ('po_chat_session_project', 'chat_session', ('project',)),
        ('po_demo_assignment_skill', 'demo_assignment', ('skill',)),
        ('po_ui_observer_project', 'ui_observer', ('project',)),
    ),
    'live-office.sqlite': (
        ('po_live_job_project_state', 'live_job', ('project', 'state')),
        ('po_live_job_account_state', 'live_job', ('account', 'state')),
        ('po_live_event_job', 'live_event', ('job',)),
    ),
}


OBSERVER_SCHEMA = ('CREATE TABLE IF NOT EXISTS ui_observer (id INTEGER PRIMARY KEY, '
                   'project TEXT NOT NULL REFERENCES demo_project(name), question TEXT NOT NULL, answer TEXT NOT NULL)')


def supported(name, version):
    return version in (LEGACY[name], CURRENT[name])


def validate_version(db, name):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if not supported(name, version):
        raise ValueError('Desteklenmeyen SQLite şema sürümü.')
    return version


def initialize_indexes(db, name):
    """Shared schema contract. Only fresh DBs or private restore copies; caller owns transaction."""
    if not db.in_transaction:
        raise RuntimeError('Şema işlemi açık transaction gerektirir.')
    validate_version(db, name)
    if name == 'demo.sqlite':
        db.execute(OBSERVER_SCHEMA)
    for index, table, columns in INDEXES[name]:
        # All identifiers are compile-time constants, never archive data.
        db.execute(f'CREATE INDEX IF NOT EXISTS {index} ON {table}({",".join(columns)})')
        definition = db.execute('SELECT tbl_name FROM sqlite_master WHERE type=? AND name=?', ('index', index)).fetchone()
        actual = tuple((row[2], row[3], row[4]) for row in db.execute(f'PRAGMA index_xinfo({index})') if row[5])
        expected = tuple((column, 0, 'BINARY') for column in columns)
        details = next((row for row in db.execute(f'PRAGMA index_list({table})') if row[1] == index), None)
        if definition is None or tuple(definition) != (table,) or actual != expected or details is None or (details[2], details[3], details[4]) != (0, 'c', 0):
            raise ValueError('Migrasyon indeks tanımı uyuşmuyor.')
    db.execute(f'PRAGMA user_version={CURRENT[name]}')


def upgrade_copy(path, name):
    """Internal helper: call only on a private, validated restore staging copy."""
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA foreign_keys=ON')
        deadline = time.monotonic() + 30
        db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
        db.execute('BEGIN IMMEDIATE')
        try:
            version = validate_version(db, name)
            initialize_indexes(db, name)
            if db.execute('PRAGMA integrity_check(1)').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone() is not None:
                raise ValueError('Migrasyon bütünlük kontrolü başarısız.')
            db.commit()
            return {'from': version, 'to': CURRENT[name]}
        except BaseException:
            db.set_progress_handler(None, 0)
            if db.in_transaction:
                db.rollback()
            raise
