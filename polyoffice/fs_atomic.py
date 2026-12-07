"""Publish an already flushed, same-volume staging file without replacing a target."""
import os
from pathlib import Path


def publish_no_overwrite(source, destination):
    """The caller owns and cleans the staging name on success or failure."""
    if os.name == "nt":
        Path(source).rename(destination)
    else:
        os.link(source, destination)


def rename_no_overwrite(source, destination):
    """Same-volume atomic rename, fail closed on unsupported platforms."""
    import sys
    if os.name == 'nt':
        Path(source).rename(destination)
    elif sys.platform.startswith('linux'):
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        try:
            renameat2 = libc.renameat2
        except AttributeError:
            raise OSError('Güvenli taşıma bu sistemde desteklenmiyor.') from None
        renameat2.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
        renameat2.restype = ctypes.c_int
        if renameat2(-100, os.fsencode(source), -100, os.fsencode(destination), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    else:
        raise OSError('Güvenli taşıma bu sistemde desteklenmiyor.')
