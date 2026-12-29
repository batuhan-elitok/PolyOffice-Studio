"""Per-Windows-user DPAPI vault. Only ciphertext is ever written to disk."""
import ctypes
import json
import os
import tempfile
import time
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from .workspace import _check, _check_ancestors


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protect(data, *, decrypt=False):
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI required")
    raw = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(raw, ctypes.c_void_p))
    result = Blob()
    crypto = ctypes.windll.crypt32
    call = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    try:
        if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError("Windows DPAPI operation failed")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(raw, 0, ctypes.sizeof(raw))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


LOCK_TIMEOUT = 30.0
LOCK_INTERVAL = 0.05
MAX_VAULT_BYTES = 8 * 1024 * 1024


def _normal_file(path):
    info = _check(path)
    if info is not None and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise OSError("account_vault_unsafe_path")
    return info


def _acquire_lock(lock, msvcrt):
    import errno
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                raise TimeoutError("account_vault_busy") from None
            time.sleep(min(LOCK_INTERVAL, remaining))


class Vault:
    def __init__(self, root: Path):
        self.root = Path(root).absolute()

    @contextmanager
    def locked(self):
        if os.name != "nt":
            raise RuntimeError("Windows DPAPI required")
        import msvcrt
        _check_ancestors(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        if not stat.S_ISDIR(_check(self.root).st_mode):
            raise OSError("account_vault_unsafe_path")
        path = self.root / "accounts.dpapi"
        lock_path = self.root / "accounts.lock"
        _normal_file(lock_path)
        with lock_path.open("a+b") as lock:
            locked_file = os.fstat(lock.fileno())
            visible = _normal_file(lock_path)
            if visible is None or (locked_file.st_dev, locked_file.st_ino) != (visible.st_dev, visible.st_ino):
                raise OSError("account_vault_unsafe_path")
            _acquire_lock(lock, msvcrt)
            try:
                info = _normal_file(path)
                if info is None:
                    state = {"host": "urn:uuid:" + str(uuid4()), "active": None, "accounts": {}}
                else:
                    with path.open("rb") as stream:
                        raw = stream.read(MAX_VAULT_BYTES+1)
                    if len(raw)>MAX_VAULT_BYTES:
                        raise OSError("account_vault_size")
                    state = json.loads(protect(raw, decrypt=True))
                    if (not isinstance(state, dict) or not isinstance(state.get("host"), str) or
                            not isinstance(state.get("accounts"), dict) or "active" not in state):
                        raise ValueError("account_vault_invalid")
                before = json.dumps(state)
                yield state
                after = json.dumps(state)
                if not path.exists() or before != after:
                    sealed = protect(after.encode())
                    with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as tmp:
                        tmp_path = Path(tmp.name)
                        try:
                            tmp.write(sealed)
                            tmp.flush()
                            os.fsync(tmp.fileno())
                        except BaseException:
                            tmp.close()
                            tmp_path.unlink(missing_ok=True)
                            raise
                    try:
                        _normal_file(path)
                        os.replace(tmp_path, path)
                    finally:
                        tmp_path.unlink(missing_ok=True)
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
