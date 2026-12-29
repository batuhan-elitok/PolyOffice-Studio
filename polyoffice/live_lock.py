"""Cross-process ownership of a live DB dispatch. OS releases on process death.

Keep the lock file permanently; deleting it would allow two owners. Cooperating
processes on a local filesystem only; not a sandbox or protection from malware.
"""
import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def dispatch_lock(path, *, validate_handle=None):
    with Path(path).open('a+b') as fd:
        if validate_handle is not None:
            validate_handle(fd)
        fd.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(fd.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:
                yield False
                return
            try:
                if validate_handle is not None:
                    validate_handle(fd)
                yield True
            finally:
                fd.seek(0)
                msvcrt.locking(fd.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:
                fcntl.flock(fd.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                if validate_handle is not None:
                    validate_handle(fd)
                yield True
            finally:
                fcntl.flock(fd.fileno(),fcntl.LOCK_UN)
