"""Safe, Allowlisted Command/Test Runner & Read-Only Git Tools for Universal Agent.

Security invariants:
- NEVER uses `shell=True`. Commands are tokenized cleanly and rejected if shell metacharacters appear.
- Strict allowlist of verification/test/lint/build/read-only-git commands; blocks destructive, shell-wrapper,
  arbitrary code-eval (`python -c`, `node -e`), and network exfil commands permanently.
- Working directory (`cwd`) MUST reside strictly inside the active project workspace or an allowlisted PC folder.
- Runs inside `ProcessTreeGuard` (Windows Job Object kill-on-timeout/cancel) with sanitized env (zero API keys)
  and scrubs stdout/stderr via `reject_credentials` before returning to any model.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from .providers.process_guard import ProcessTreeGuard, sanitized_cli_env, silent_windows_popen_kwargs
from .data_guard import reject_credentials

_SILENT_PY_SITE_LOCK = threading.Lock()
_SILENT_PY_SITE_DIR: str = ""
_SILENT_PY_SITECUSTOMIZE = """\
import os, subprocess
if os.name == "nt" and os.environ.get("POLYOFFICE_SILENT_SUBPROCESS") == "1":
    _orig_popen_init = subprocess.Popen.__init__
    _NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    _NEW_CON = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    def _po_silent_popen_init(self, args, *a, **kw):
        cf = int(kw.get("creationflags", 0) or 0)
        if not (cf & _NEW_CON):
            kw["creationflags"] = cf | _NO_WIN
        if kw.get("startupinfo") is None:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            kw["startupinfo"] = si
        return _orig_popen_init(self, args, *a, **kw)
    subprocess.Popen.__init__ = _po_silent_popen_init
"""


def _ensure_silent_python_site_dir() -> str:
    """Create a tiny cached `sitecustomize.py` dir so nested Python subprocesses never flash Windows Terminal/CMD."""
    global _SILENT_PY_SITE_DIR
    if os.name != "nt":
        return ""
    with _SILENT_PY_SITE_LOCK:
        if _SILENT_PY_SITE_DIR and (Path(_SILENT_PY_SITE_DIR) / "sitecustomize.py").is_file():
            return _SILENT_PY_SITE_DIR
        try:
            d = Path(tempfile.gettempdir()) / "polyoffice_silent_py"
            d.mkdir(parents=True, exist_ok=True)
            sc = d / "sitecustomize.py"
            if not sc.is_file() or sc.read_text(encoding="utf-8", errors="ignore") != _SILENT_PY_SITECUSTOMIZE:
                sc.write_text(_SILENT_PY_SITECUSTOMIZE, encoding="utf-8")
            _SILENT_PY_SITE_DIR = str(d)
            return _SILENT_PY_SITE_DIR
        except OSError:
            return ""


def _inject_silent_windows_py_env(env: dict[str, str]) -> dict[str, str]:
    """Ensure nested `subprocess.run/Popen` inside Agent Python commands stay 100% console-free on Windows."""
    if os.name != "nt":
        return env
    site_dir = _ensure_silent_python_site_dir()
    if not site_dir:
        return env
    env["POLYOFFICE_SILENT_SUBPROCESS"] = "1"
    cur_pp = env.get("PYTHONPATH", "")
    parts = [p for p in cur_pp.split(os.pathsep) if p] if cur_pp else []
    if site_dir not in parts:
        env["PYTHONPATH"] = os.pathsep.join([site_dir, *parts]) if parts else site_dir
    return env


MAX_CMD_TIMEOUT = 45
DEFAULT_CMD_TIMEOUT = 25
MAX_CMD_OUTPUT_BYTES = 24_000
MAX_GIT_DIFF_BYTES = 16_000

_SHELL_META_RE = re.compile(r"[;&|`><\r\n]|\$\(")

# Permanently forbidden executables regardless of arguments
_FORBIDDEN_EXES = frozenset({
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "bash", "sh", "zsh", "fish", "wsl", "wsl.exe",
    "rm", "del", "erase", "rmdir", "rd", "format", "diskpart", "reg", "reg.exe",
    "sc", "net", "netsh", "curl", "wget", "iwr", "certutil", "bitsadmin",
    "ssh", "scp", "sftp", "ftp", "icacls", "takeown", "shutdown", "taskkill",
    "wscript", "cscript", "mshta", "rundll32", "msiexec",
})

_SAFE_GIT_SUBCMDS = frozenset({"status", "diff", "log", "branch", "show", "rev-parse", "ls-files"})
_SAFE_PY_MODULES = frozenset({"unittest", "pytest", "py_compile", "compileall", "mypy", "ruff", "flake8", "black", "isort"})
_SAFE_NPM_SCRIPTS = frozenset({"test", "lint", "build", "typecheck", "check", "format:check"})
_SAFE_DOTNET_SUBCMDS = frozenset({"build", "test", "--version", "--info"})
_SAFE_CARGO_SUBCMDS = frozenset({"check", "test", "clippy", "--version"})
_SAFE_GO_SUBCMDS = frozenset({"test", "vet", "build", "version"})


def _norm_exe_name(raw: str) -> str:
    name = Path(raw).name.lower()
    if name.endswith((".exe", ".cmd", ".bat")):
        name = name.rsplit(".", 1)[0]
    return name


def validate_safe_command(command: str | list[str]) -> list[str]:
    """Validate and tokenize a verification/test/build command against the strict allowlist.

    Returns resolved argv ready for `subprocess.Popen(..., shell=False)`.
    Raises `ValueError` / `PermissionError` if disallowed.
    """
    if isinstance(command, list):
        raw_tokens = [str(x) for x in command if str(x).strip()]
        joined_check = " ".join(raw_tokens)
    else:
        raw_str = str(command or "").strip()
        if not raw_str:
            raise ValueError("Çalıştırılacak komut boş olamaz.")
        if _SHELL_META_RE.search(raw_str):
            raise PermissionError("Güvenlik engeli: Kabuk zincirleme veya yönlendirme karakterleri (|, &&, ;, >, <, `) kullanılamaz.")
        joined_check = raw_str
        try:
            raw_tokens = shlex.split(raw_str, posix=(os.name != "nt"))
        except ValueError as exc:
            raise ValueError(f"Komut sözdizimi ayrıştırılamadı: {exc}") from None
        # Strip surrounding quotes left by Windows-mode shlex.split
        raw_tokens = [t.strip('"').strip("'") if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t for t in raw_tokens]

    if not raw_tokens:
        raise ValueError("Çalıştırılacak komut boş olamaz.")
    if len(raw_tokens) > 40:
        raise ValueError("Komut argüman sayısı çok fazla (maks 40).")
    if _SHELL_META_RE.search(joined_check):
        raise PermissionError("Güvenlik engeli: Yasaklı kabuk karakteri tespit edildi.")

    exe_raw = raw_tokens[0]
    exe = _norm_exe_name(exe_raw)
    args = raw_tokens[1:]

    if exe in _FORBIDDEN_EXES:
        raise PermissionError(f"Güvenlik engeli: '{exe}' kabuk veya sistem komutu Agent tarafından çalıştırılamaz.")

    # 1. Python verification / test commands (NEVER arbitrary `-c` execution!)
    if exe in ("python", "python3", "py"):
        idx = 0
        if exe == "py" and idx < len(args) and re.fullmatch(r"-3(\.\d+)?", args[idx]):
            idx += 1
        while idx < len(args) and args[idx] in ("-B", "-u", "-W", "default", "ignore", "-v"):
            idx += 1
        if idx < len(args) and args[idx] in ("--version", "-V"):
            pass
        elif idx + 1 < len(args) and args[idx] == "-m" and args[idx + 1] in _SAFE_PY_MODULES:
            # Block `-c` or unsafe write-in-place flags on black/isort
            if args[idx + 1] in ("black", "isort") and "--check" not in args[idx + 2 :]:
                raise PermissionError(f"Güvenlik engeli: '{args[idx + 1]}' yalnızca `--check` bayrağıyla çalıştırılabilir.")
        else:
            raise PermissionError(
                "Güvenlik engeli: Python yalnızca test/doğrulama modülleriyle (`-m unittest`, `-m pytest`, `-m py_compile`, `-m mypy`, `-m ruff`) çalıştırılabilir; `-c` veya rastgele betik çalıştırma kapalıdır."
            )
        resolved = shutil.which(exe_raw) or (shutil.which("python") if exe in ("python", "python3") else shutil.which("py"))
        if not resolved:
            raise FileNotFoundError(f"'{exe_raw}' sistemde bulunamadı.")
        return [resolved, *args]

    # 2. Standalone Python linters / test runners
    if exe in ("pytest", "ruff", "flake8", "mypy"):
        if exe == "ruff" and args and args[0] not in ("check", "--version"):
            raise PermissionError("Güvenlik engeli: `ruff` yalnızca `ruff check` ile çalıştırılabilir.")
        resolved = shutil.which(exe_raw) or shutil.which(exe)
        if not resolved:
            raise FileNotFoundError(f"'{exe}' sistemde bulunamadı.")
        return [resolved, *args]

    # 3. Node.js syntax check / built-in test runner (NO `-e` / `-p` arbitrary eval!)
    if exe == "node":
        if not args or args[0] not in ("--check", "-c", "--test", "--version", "-v"):
            raise PermissionError("Güvenlik engeli: `node` yalnızca `--check`, `--test` veya `--version` ile çalıştırılabilir.")
        if any(a in ("-e", "--eval", "-p", "--print", "-r", "--require") for a in args):
            raise PermissionError("Güvenlik engeli: `node` ile rastgele kod yürütme (`-e`/`--eval`) kapalıdır.")
        resolved = shutil.which("node.exe" if os.name == "nt" else "node")
        if not resolved:
            raise FileNotFoundError("Node.js (`node`) sistemde bulunamadı.")
        return [resolved, *args]

    # 4. npm safe test / lint / build scripts
    if exe == "npm":
        ok_npm = (
            (len(args) >= 1 and args[0] in ("test", "--version", "-v"))
            or (len(args) >= 2 and args[0] == "run" and args[1] in _SAFE_NPM_SCRIPTS)
        )
        if not ok_npm:
            raise PermissionError("Güvenlik engeli: `npm` yalnızca `npm test` veya `npm run test|lint|build|typecheck` ile çalıştırılabilir (paket kurulumu kapalı).")
        resolved = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not resolved:
            raise FileNotFoundError("`npm` sistemde bulunamadı.")
        return [resolved, *args]

    # 5. Read-only Git inspection commands
    if exe == "git":
        if not args or args[0] not in _SAFE_GIT_SUBCMDS:
            raise PermissionError(
                f"Güvenlik engeli: `git` yalnızca salt-okunur alt komutlarla ({', '.join(sorted(_SAFE_GIT_SUBCMDS))}) çalıştırılabilir."
            )
        if any(a == "-c" or a.startswith("--exec") or a.startswith("--upload-pack") for a in args):
            raise PermissionError("Güvenlik engeli: Git yürütme/config geçersiz kılma bayrakları yasaktır.")
        if args[0] == "branch" and any(a in ("-d", "-D", "-m", "-M", "-c", "-C", "--delete") for a in args[1:]):
            raise PermissionError("Güvenlik engeli: `git branch` yalnızca listeleme için kullanılabilir.")
        resolved = shutil.which("git.exe" if os.name == "nt" else "git")
        if not resolved:
            raise FileNotFoundError("`git` sistemde bulunamadı.")
        return [resolved, *args]

    # 6. dotnet / cargo / go build & test verification
    if exe == "dotnet":
        if not args or args[0] not in _SAFE_DOTNET_SUBCMDS:
            raise PermissionError("Güvenlik engeli: `dotnet` yalnızca `build`, `test` veya `--version` ile çalıştırılabilir.")
        resolved = shutil.which("dotnet")
        if not resolved:
            raise FileNotFoundError("`dotnet` sistemde bulunamadı.")
        return [resolved, *args]

    if exe == "cargo":
        if not args or args[0] not in _SAFE_CARGO_SUBCMDS:
            raise PermissionError("Güvenlik engeli: `cargo` yalnızca `check`, `test` veya `clippy` ile çalıştırılabilir.")
        resolved = shutil.which("cargo")
        if not resolved:
            raise FileNotFoundError("`cargo` sistemde bulunamadı.")
        return [resolved, *args]

    if exe == "go":
        if not args or args[0] not in _SAFE_GO_SUBCMDS:
            raise PermissionError("Güvenlik engeli: `go` yalnızca `test`, `vet`, `build` veya `version` ile çalıştırılabilir.")
        resolved = shutil.which("go")
        if not resolved:
            raise FileNotFoundError("`go` sistemde bulunamadı.")
        return [resolved, *args]

    raise PermissionError(
        f"Güvenlik engeli: '{exe_raw}' izinli doğrulama/test komutları listesinde değil. "
        "İzinliler: python -m unittest/pytest/py_compile, pytest, node --check/--test, npm test/run build|lint, git status/diff/log, dotnet/cargo/go test|build."
    )


def _scrub_output(raw: str) -> str:
    text = (raw or "").replace("\r\n", "\n")
    enc = text.encode("utf-8", errors="replace")
    if len(enc) > MAX_CMD_OUTPUT_BYTES:
        text = enc[:MAX_CMD_OUTPUT_BYTES].decode("utf-8", errors="ignore") + "\n…(çıktı 24 KB sınırında kırpıldı)"
    try:
        reject_credentials(text)
        return text
    except ValueError:
        return "[Güvenlik: Komut çıktısında hassas anahtar/kimlik bilgisi deseni tespit edildiği için gizlendi]"


_CMD_SANDBOX_PROFILE = "polyoffice-cmd"


def _resolve_mxc_executable() -> Path | None:
    """Locate the Windows MXC sandbox driver (`codex.exe`) if present on this machine."""
    if os.name != "nt":
        return None
    try:
        from .cli_runtime import executable

        exe = Path(executable())
        return exe if exe.is_file() else None
    except Exception:
        return None


def probe_windows_restricted_token() -> bool:
    """Return True if native Win32 CreateRestrictedToken privilege stripping is available."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        import ctypes.wintypes as wt

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wt.HANDLE
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
        advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        advapi32.OpenProcessToken.restype = wt.BOOL
        advapi32.CreateRestrictedToken.argtypes = [
            wt.HANDLE, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD,
            ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.HANDLE),
        ]
        advapi32.CreateRestrictedToken.restype = wt.BOOL

        h_tok = wt.HANDLE()
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0002 | 0x0008 | 0x0001 | 0x0080, ctypes.byref(h_tok)):
            return False
        try:
            h_restr = wt.HANDLE()
            ok = bool(advapi32.CreateRestrictedToken(h_tok, 0x1, 0, None, 0, None, 0, None, ctypes.byref(h_restr)))
            if ok and h_restr.value:
                kernel32.CloseHandle(h_restr)
            return ok
        finally:
            kernel32.CloseHandle(h_tok)
    except Exception:
        return False


def _run_windows_restricted_token_argv(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int,
    cancel_event: threading.Event | None = None,
) -> dict | None:
    """Execute `argv` on Windows using a native Win32 Restricted Token (DISABLE_MAX_PRIVILEGE)
    + CREATE_NO_WINDOW + ProcessTreeGuard Job Object.

    Returns a standard command result dict, or `None` if Win32 token/process creation cannot start.
    """
    if os.name != "nt":
        return None
    import ctypes
    import ctypes.wintypes as wt
    import msvcrt

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.GetCurrentProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.SetHandleInformation.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD]
    kernel32.SetHandleInformation.restype = wt.BOOL
    kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel32.WaitForSingleObject.restype = wt.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel32.GetExitCodeProcess.restype = wt.BOOL
    kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
    kernel32.TerminateProcess.restype = wt.BOOL
    kernel32.ResumeThread.argtypes = [wt.HANDLE]
    kernel32.ResumeThread.restype = wt.DWORD
    kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wt.BOOL

    advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    advapi32.OpenProcessToken.restype = wt.BOOL
    advapi32.CreateRestrictedToken.argtypes = [
        wt.HANDLE, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD,
        ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.HANDLE),
    ]
    advapi32.CreateRestrictedToken.restype = wt.BOOL

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR),
            ("lpTitle", wt.LPWSTR), ("dwX", wt.DWORD), ("dwY", wt.DWORD),
            ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD), ("dwXCountChars", wt.DWORD),
            ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD), ("dwFlags", wt.DWORD),
            ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD), ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
        ]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
            ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD),
        ]

    advapi32.CreateProcessAsUserW.argtypes = [
        wt.HANDLE, wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wt.BOOL, wt.DWORD, ctypes.c_void_p, wt.LPCWSTR,
        ctypes.POINTER(_STARTUPINFOW), ctypes.POINTER(_PROCESS_INFORMATION),
    ]
    advapi32.CreateProcessAsUserW.restype = wt.BOOL

    t0 = time.monotonic()
    h_tok = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0002 | 0x0008 | 0x0001 | 0x0080, ctypes.byref(h_tok)):
        return None
    h_restr = wt.HANDLE()
    try:
        if not advapi32.CreateRestrictedToken(h_tok, 0x1, 0, None, 0, None, 0, None, ctypes.byref(h_restr)):
            return None
    finally:
        kernel32.CloseHandle(h_tok)

    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    nul_fd = os.open(os.devnull, os.O_RDONLY)
    try:
        h_in = msvcrt.get_osfhandle(nul_fd)
        h_out_w = msvcrt.get_osfhandle(out_w)
        h_err_w = msvcrt.get_osfhandle(err_w)
        # Only child-side endpoints are inheritable
        HANDLE_FLAG_INHERIT = 0x00000001
        kernel32.SetHandleInformation(h_in, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
        kernel32.SetHandleInformation(h_out_w, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
        kernel32.SetHandleInformation(h_err_w, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)

        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(_STARTUPINFOW)
        si.dwFlags = 0x00000100 | 0x00000001  # STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        si.hStdInput = h_in
        si.hStdOutput = h_out_w
        si.hStdError = h_err_w

        # Build Unicode environment block (KEY=VAL\0...\0\0)
        env_items = [f"{k}={v}" for k, v in env.items() if "=" not in str(k) and "\x00" not in str(k) and "\x00" not in str(v)]
        env_block = ctypes.create_unicode_buffer("\x00".join(env_items) + "\x00\x00")
        cmd_buf = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        pi = _PROCESS_INFORMATION()

        # CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED
        flags = 0x08000000 | 0x00000400 | 0x00000004
        with ProcessTreeGuard() as guard:
            ok = bool(
                advapi32.CreateProcessAsUserW(
                    h_restr,
                    None,
                    cmd_buf,
                    None,
                    None,
                    True,
                    flags,
                    ctypes.byref(env_block),
                    str(cwd),
                    ctypes.byref(si),
                    ctypes.byref(pi),
                )
            )
            if not ok:
                return None

            # Close parent copies of child write pipes immediately so reader EOF works cleanly
            os.close(out_w); out_w = -1
            os.close(err_w); err_w = -1
            os.close(nul_fd); nul_fd = -1

            job_assigned = False
            if getattr(guard, "_job_handle", None):
                job_assigned = bool(kernel32.AssignProcessToJobObject(guard._job_handle, pi.hProcess))
            kernel32.ResumeThread(pi.hThread)
            kernel32.CloseHandle(pi.hThread)

            stdout_chunks: list[bytes] = []
            stderr_chunks: list[bytes] = []
            timed_out = False
            cancelled = False
            done = threading.Event()

            def _read_fd(fd: int, sink: list[bytes]):
                total = 0
                try:
                    while True:
                        chunk = os.read(fd, 4096)
                        if not chunk:
                            break
                        if total < MAX_CMD_OUTPUT_BYTES * 2:
                            sink.append(chunk)
                            total += len(chunk)
                except OSError:
                    pass

            def _watch_proc():
                nonlocal timed_out, cancelled
                deadline = time.monotonic() + timeout
                while not done.wait(0.05):
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        kernel32.TerminateProcess(pi.hProcess, 1)
                        return
                    if time.monotonic() >= deadline:
                        timed_out = True
                        kernel32.TerminateProcess(pi.hProcess, 1)
                        return

            t_out = threading.Thread(target=_read_fd, args=(out_r, stdout_chunks), daemon=True)
            t_err = threading.Thread(target=_read_fd, args=(err_r, stderr_chunks), daemon=True)
            t_watch = threading.Thread(target=_watch_proc, daemon=True)
            t_out.start()
            t_err.start()
            t_watch.start()
            try:
                wait_res = kernel32.WaitForSingleObject(pi.hProcess, int((timeout + 3) * 1000))
                if wait_res == 0x00000102:  # WAIT_TIMEOUT
                    timed_out = True
                    kernel32.TerminateProcess(pi.hProcess, 1)
                    kernel32.WaitForSingleObject(pi.hProcess, 2000)
                ec = wt.DWORD(0xFFFFFFFF)
                kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(ec))
                rc = int(ec.value) if ec.value < 0x80000000 else -1
            finally:
                done.set()
                t_watch.join(timeout=1.0)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)
                kernel32.CloseHandle(pi.hProcess)

        out_txt = _scrub_output(b"".join(stdout_chunks).decode("utf-8", errors="replace"))
        err_txt = _scrub_output(b"".join(stderr_chunks).decode("utf-8", errors="replace"))
        if timed_out:
            err_txt = (err_txt + f"\n[Komut {timeout}s zaman aşımına uğradı ve sonlandırıldı]").strip()
        elif cancelled:
            err_txt = (err_txt + "\n[Komut kullanıcı tarafından iptal edildi]").strip()
        return {
            "ok": (rc == 0) and not timed_out and not cancelled,
            "returncode": int(rc),
            "timed_out": timed_out,
            "cancelled": cancelled,
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "cwd": str(cwd),
            "stdout": out_txt,
            "stderr": err_txt,
            "isolated": False,
            "privilege_stripped": True,
            "isolation_backend": "windows_restricted_token",
            "job_object_active": bool(guard.active_job_object and job_assigned),
        }
    finally:
        kernel32.CloseHandle(h_restr)
        for fd in (out_r, out_w, err_r, err_w, nul_fd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass


def probe_cmd_isolation() -> dict:
    """Report whether OS-level command worker isolation is available on this host."""
    restr_ok = probe_windows_restricted_token()
    if os.name != "nt":
        return {
            "available": False,
            "backend": "unavailable",
            "restricted_token_available": False,
            "reason": "Windows MXC süreç yalıtımı yalnızca Windows makinelerde desteklenir.",
            "executable": "",
        }
    exe = _resolve_mxc_executable()
    if exe is None:
        return {
            "available": False,
            "backend": "unavailable",
            "restricted_token_available": restr_ok,
            "reason": (
                "Windows MXC yalıtım sürücüsü (codex sandbox) bulunamadı; tam OS dosya+ağ yalıtımı kapalı tutulur "
                "(yerel Win32 kısıtlı token koruması Geliştirici modunda etkin)."
                if restr_ok
                else "Windows MXC yalıtım sürücüsü (codex sandbox) bulunamadı; komut çalıştırma güvenlik gereği kapalı tutulur."
            ),
            "executable": "",
        }
    return {
        "available": True,
        "backend": "windows_mxc",
        "restricted_token_available": restr_ok,
        "reason": "Windows MXC dosya sistemi ve ağ yalıtımı hazır.",
        "executable": str(exe),
    }


def _collect_runtime_read_paths(mxc_exe: Path, argv: list[str]) -> list[Path]:
    raw_dirs: list[Path] = [mxc_exe.parent]
    if argv:
        try:
            exe_path = Path(argv[0]).resolve()
            raw_dirs.append(exe_path.parent)
            if _norm_exe_name(str(exe_path)) in ("python", "python3", "py", "pytest"):
                raw_dirs.append(Path(sys.base_prefix).resolve())
                raw_dirs.append(Path(sys.prefix).resolve())
                # If running from Scripts/ inside a venv or Python install, include parent root too
                if exe_path.parent.name.lower() in ("scripts", "bin"):
                    raw_dirs.append(exe_path.parent.parent)
        except OSError:
            pass
    seen: set[str] = set()
    out: list[Path] = []
    for d in raw_dirs:
        try:
            rp = d.resolve()
        except OSError:
            continue
        if not rp.is_dir():
            continue
        key = str(rp).casefold()
        if key not in seen:
            seen.add(key)
            out.append(rp)
    return out


def _build_mxc_cmd_config(home: Path, runtime_paths: list[Path], *, allow_network: bool = False) -> str:
    runtime = "\n".join(f'{json.dumps(str(p))} = "read"' for p in runtime_paths)
    config = home / "config.toml"
    net_val = "true" if allow_network else "false"
    return (
        f'default_permissions = "{_CMD_SANDBOX_PROFILE}"\n'
        "[windows]\n"
        'sandbox = "mxc"\n'
        "[analytics]\n"
        "enabled = false\n"
        f"[permissions.{_CMD_SANDBOX_PROFILE}.filesystem]\n"
        '":root" = "deny"\n'
        '":minimal" = "read"\n'
        f"{runtime}\n"
        f'{json.dumps(str(home))} = "write"\n'
        f'{json.dumps(str(home / "temp"))} = "write"\n'
        f'{json.dumps(str(home / "database"))} = "write"\n'
        f'{json.dumps(str(config))} = "read"\n'
        f'[permissions.{_CMD_SANDBOX_PROFILE}.filesystem.":workspace_roots"]\n'
        '"." = "write"\n'
        f"[permissions.{_CMD_SANDBOX_PROFILE}.network]\n"
        f"enabled = {net_val}\n"
    )


def _isolated_mxc_env(home: Path, argv: list[str]) -> dict[str, str]:
    system = os.environ.get("SystemRoot")
    if not system:
        raise OSError("SystemRoot ortam değişkeni okunamadı.")
    path_parts = [str(Path(system) / "System32")]
    if argv:
        try:
            pdir = str(Path(argv[0]).resolve().parent)
            if pdir and pdir not in path_parts:
                path_parts.insert(0, pdir)
        except OSError:
            pass
    env = {
        "SystemRoot": system,
        "SystemDrive": Path(system).drive,
        "WINDIR": system,
        "PATH": os.pathsep.join(path_parts),
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    for name in ("CODEX_HOME", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        env[name] = str(home)
    env["TEMP"] = env["TMP"] = str(home / "temp")
    env["CODEX_SQLITE_HOME"] = str(home / "database")
    env["SQLITE_TMPDIR"] = env["TEMP"]
    return env


def run_bounded_argv(
    argv: list[str],
    *,
    cwd: Path,
    timeout: int = DEFAULT_CMD_TIMEOUT,
    cancel_event: threading.Event | None = None,
    require_isolation: bool = True,
    allow_network: bool = False,
    max_timeout: int = MAX_CMD_TIMEOUT,
) -> dict:
    """Execute pre-validated argv inside ProcessTreeGuard (+ Windows MXC OS sandbox when isolated)."""
    eff_timeout = max(2, min(int(max_timeout or MAX_CMD_TIMEOUT), int(timeout or DEFAULT_CMD_TIMEOUT)))
    t0 = time.monotonic()
    iso_home: Path | None = None
    exec_argv = list(argv)
    isolated = False
    iso_backend = "process_guard_only"

    if require_isolation:
        mxc_exe = _resolve_mxc_executable()
        if mxc_exe is None:
            return {
                "ok": False,
                "returncode": -1,
                "timed_out": False,
                "cancelled": False,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "cwd": str(cwd),
                "stdout": "",
                "stderr": "",
                "isolated": False,
                "isolation_backend": "unavailable",
                "error": (
                    "OS süreç yalıtımı (Windows MXC) bu makinede bulunamadığı için komut çalıştırılmadı. "
                    "Agent dosya araçları çalışmaya devam eder."
                ),
            }
        try:
            iso_home = Path(tempfile.mkdtemp(prefix="po-cmd-iso-"))
            (iso_home / "temp").mkdir(parents=True, exist_ok=True)
            (iso_home / "database").mkdir(parents=True, exist_ok=True)
            rt_paths = _collect_runtime_read_paths(mxc_exe, argv)
            (iso_home / "config.toml").write_text(
                _build_mxc_cmd_config(iso_home, rt_paths, allow_network=allow_network),
                encoding="utf-8",
            )
            env = _isolated_mxc_env(iso_home, argv)
            exec_argv = [
                str(mxc_exe),
                "sandbox",
                "--include-managed-config",
                "-C",
                str(cwd.resolve()),
                "-P",
                _CMD_SANDBOX_PROFILE,
                "--",
                *argv,
            ]
            isolated = True
            iso_backend = "windows_mxc"
        except Exception as exc:
            if iso_home is not None:
                shutil.rmtree(iso_home, ignore_errors=True)
            return {
                "ok": False,
                "returncode": -1,
                "timed_out": False,
                "cancelled": False,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "cwd": str(cwd),
                "stdout": "",
                "stderr": "",
                "isolated": False,
                "isolation_backend": "failed_init",
                "error": f"OS süreç yalıtımı başlatılamadı ({exc}). Agent dosya araçları çalışmaya devam eder.",
            }
    else:
        env = _inject_silent_windows_py_env(sanitized_cli_env(strip_api_keys=True))

    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": str(cwd),
        "env": env,
    }
    if os.name == "nt":
        kwargs.update(silent_windows_popen_kwargs())
    else:
        kwargs["start_new_session"] = True

    timed_out = False
    cancelled = False
    job_protected = False
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []

    try:
        with ProcessTreeGuard() as guard:
            try:
                proc = subprocess.Popen(exec_argv, **kwargs)
            except OSError as exc:
                return {
                    "ok": False,
                    "returncode": -1,
                    "timed_out": False,
                    "cancelled": False,
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                    "cwd": str(cwd),
                    "stdout": "",
                    "stderr": "",
                    "isolated": False,
                    "isolation_backend": "failed_start" if require_isolation else iso_backend,
                    "job_object_active": False,
                    "error": f"Yalıtılmış işçi başlatılamadı ({exc}). Agent dosya araçları çalışmaya devam eder.",
                }
            job_assigned = guard.assign(proc)
            job_protected = bool(guard.active_job_object and job_assigned)
            done = threading.Event()

            def _read(stream, sink: list[bytes]):
                total = 0
                try:
                    while stream:
                        chunk = stream.read(4096)
                        if not chunk:
                            break
                        if total < MAX_CMD_OUTPUT_BYTES * 2:
                            sink.append(chunk)
                            total += len(chunk)
                except OSError:
                    pass

            def _watch():
                nonlocal timed_out, cancelled
                deadline = time.monotonic() + eff_timeout
                while not done.wait(0.05):
                    if cancel_event is not None and cancel_event.is_set():
                        cancelled = True
                        guard.terminate(proc)
                        return
                    if time.monotonic() >= deadline:
                        timed_out = True
                        guard.terminate(proc)
                        return

            t_out = threading.Thread(target=_read, args=(proc.stdout, stdout_chunks), daemon=True)
            t_err = threading.Thread(target=_read, args=(proc.stderr, stderr_chunks), daemon=True)
            t_watch = threading.Thread(target=_watch, daemon=True)
            t_out.start()
            t_err.start()
            t_watch.start()
            try:
                rc = proc.wait(timeout=eff_timeout + 3)
            except subprocess.TimeoutExpired:
                timed_out = True
                guard.terminate(proc)
                rc = -1
            finally:
                done.set()
                t_watch.join(timeout=1.0)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)
                for s in (proc.stdout, proc.stderr):
                    try:
                        if s:
                            s.close()
                    except OSError:
                        pass
    finally:
        if iso_home is not None:
            shutil.rmtree(iso_home, ignore_errors=True)

    duration_ms = int((time.monotonic() - t0) * 1000)
    out_txt = _scrub_output(b"".join(stdout_chunks).decode("utf-8", errors="replace"))
    err_txt = _scrub_output(b"".join(stderr_chunks).decode("utf-8", errors="replace"))
    return {
        "ok": (rc == 0) and not timed_out and not cancelled,
        "returncode": rc,
        "timed_out": timed_out,
        "cancelled": cancelled,
        "duration_ms": duration_ms,
        "cwd": str(cwd),
        "stdout": out_txt,
        "stderr": err_txt,
        "isolated": isolated,
        "isolation_backend": iso_backend,
        "job_object_active": job_protected,
    }


def run_git_readonly(cwd: Path, subcommand: str, extra_args: list[str] | None = None, *, timeout: int = 12) -> dict:
    """Run a strictly read-only git inspection subcommand inside an allowed directory."""
    if subcommand not in _SAFE_GIT_SUBCMDS:
        raise PermissionError(f"Salt-okunur olmayan git komutu engellendi: {subcommand}")
    argv = validate_safe_command(["git", subcommand, *(extra_args or [])])
    res = run_bounded_argv(argv, cwd=cwd, timeout=timeout, require_isolation=False)
    if res["stdout"] and len(res["stdout"].encode("utf-8")) > MAX_GIT_DIFF_BYTES:
        res["stdout"] = res["stdout"].encode("utf-8")[:MAX_GIT_DIFF_BYTES].decode("utf-8", errors="ignore") + "\n…(git çıktısı kırpıldı)"
    return res


MAX_DEV_CMD_TIMEOUT = 120

_CATASTROPHIC_DEV_CMD_PATTERNS = (
    re.compile(r"(?:^|[\s;&|`(])(format(?:\.com)?|diskpart(?:\.exe)?|bcdedit(?:\.exe)?|sdelete(?:\.exe)?)\b", re.I),
    re.compile(r"(?:^|[\s;&|`(])(shutdown(?:\.exe)?|restart-computer|stop-computer)\b", re.I),
    re.compile(r"\bcipher(?:\.exe)?\s+/w\b", re.I),
    re.compile(r"\breg(?:\.exe)?\s+(?:delete|add)\s+hklm\b", re.I),
    re.compile(r"\brm\s+-[^\s]*r[^\s]*f[^\s]*\s+/(?:\s|$|\*)", re.I),
    re.compile(r"\b(?:rd|rmdir)\s+/s\s+/q\s+[a-z]:\\(?:windows|program files|\s|$)", re.I),
    re.compile(r"\bdel\s+/[fq]\s+/[sq]\s+[a-z]:\\(?:windows|program files)", re.I),
    re.compile(r"\bremove-item\b[^\r\n]*-recurse[^\r\n]*[a-z]:\\(?:windows|program files|\s|$)", re.I),
    re.compile(r"providers-vault\.sqlite|vault\.key|providers\.dpapi|accounts\.dpapi|lan_key\.pem|lan_cert\.pem", re.I),
    re.compile(r"(?:^|[\s'\"\\/])\.ssh(?:[\\/]|$)|AppData[\\/]Local[\\/]PolyOffice", re.I),
    re.compile(r"(?:^|\s)-(?:e|ec|enc|enco|encod|encode|encoded|encodedcommand)\s+[A-Za-z0-9+/=]{12,}", re.I),
    re.compile(r"FromBase64String\s*\(", re.I),
)


def _try_direct_windows_dev_argv(raw_str: str) -> list[str] | None:
    """Bypass slow PowerShell 5.1 startup & quote-mangling for direct python/node/git commands.

    On Windows, passing `python -c "..."` or `python -c '...'` through `powershell.exe -Command`
    adds ~900ms startup latency AND strips inner quotes / expands `$vars`, breaking multi-line
    inline Python snippets. Running direct executables with `shell=False` is ~10x faster and
    100% faithful to the model's exact code string.
    """
    s = raw_str.strip()
    if not s:
        return None

    # 1. Direct `python [-B] [-u] -c "..."` or `'...'` (single- or multi-line)
    m_pyc = re.match(
        r"^(?:python3?(?:\.exe)?|py(?:\.exe)?(?:\s+-3(?:\.\d+)?)?)"
        r"((?:\s+(?:-B|-u|-I|-s|-S|-O))*)\s+-c\s+(?P<q>['\"])(?P<body>[\s\S]*)(?P=q)\s*$",
        s,
        re.I,
    )
    if m_pyc:
        quote = m_pyc.group("q")
        body = m_pyc.group("body")
        # Ensure there is no unescaped closing quote followed by shell chaining (e.g. `python -c "x" && echo y`)
        has_unescaped_inner_same_q = False
        if quote == '"':
            i = 0
            while i < len(body):
                ch = body[i]
                if ch == "\\" and i + 1 < len(body):
                    i += 2
                    continue
                if ch == '"':
                    has_unescaped_inner_same_q = True
                    break
                i += 1
            if not has_unescaped_inner_same_q:
                code = body.replace('\\"', '"').replace("\\\\", "\\")
                flags = [f for f in m_pyc.group(1).split() if f]
                if "-B" not in flags:
                    flags.insert(0, "-B")
                return [sys.executable, *flags, "-c", code]
        else:
            if "'" not in body:
                flags = [f for f in m_pyc.group(1).split() if f]
                if "-B" not in flags:
                    flags.insert(0, "-B")
                return [sys.executable, *flags, "-c", body]

    # 2. Direct single-line `python -m ...`, `pytest ...`, `node ...`, `git ...` with zero shell metachars
    if "\n" not in s and not re.search(r"[|&;><`$]", s):
        try:
            toks = shlex.split(s, posix=False)
        except ValueError:
            return None
        if not toks:
            return None
        toks = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in ('"', "'") else t for t in toks]
        exe_low = _norm_exe_name(toks[0])
        if exe_low in ("python", "python3", "py"):
            return [sys.executable, *toks[1:]]
        if exe_low in ("node", "git", "pytest", "ruff", "mypy", "flake8"):
            resolved = shutil.which(toks[0]) or shutil.which(f"{exe_low}.exe")
            if resolved:
                return [resolved, *toks[1:]]
    return None


def validate_developer_command(command: str | list[str]) -> list[str]:
    """Validate a desktop Full Dev Mode command (blocks catastrophic OS/vault destruction)."""
    if isinstance(command, list):
        tokens = [str(x) for x in command if str(x).strip()]
        if not tokens:
            raise ValueError("Çalıştırılacak komut boş olamaz.")
        joined = " ".join(tokens)
        for pat in _CATASTROPHIC_DEV_CMD_PATTERNS:
            if pat.search(joined):
                raise PermissionError("Güvenlik engeli: Yıkıcı işletim sistemi veya kasa komutu Tam Yetki modunda bile engellidir.")
        return tokens

    raw_str = str(command or "").strip()
    if not raw_str:
        raise ValueError("Çalıştırılacak komut boş olamaz.")
    if len(raw_str) > 4000:
        raise ValueError("Komut uzunluğu çok fazla (maks 4000 karakter).")
    for pat in _CATASTROPHIC_DEV_CMD_PATTERNS:
        if pat.search(raw_str):
            raise PermissionError("Güvenlik engeli: Yıkıcı işletim sistemi veya kasa komutu Tam Yetki modunda bile engellidir.")

    if os.name == "nt":
        direct = _try_direct_windows_dev_argv(raw_str)
        if direct is not None:
            return direct
        ps_exe = shutil.which("powershell.exe") or shutil.which("powershell") or "powershell.exe"
        return [ps_exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", raw_str]
    sh_exe = shutil.which("bash") or "/bin/sh"
    return [sh_exe, "-c", raw_str]


def run_developer_command(
    command: str | list[str],
    *,
    cwd: Path,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
    use_restricted_token: bool = True,
) -> dict:
    """Run a developer command (desktop Full Dev Mode ONLY) inside ProcessTreeGuard.

    On Windows, strips elevated privileges via Win32 `CreateRestrictedToken(DISABLE_MAX_PRIVILEGE)`
    whenever available so even Full Dev Mode runs least-privileged.
    """
    argv = validate_developer_command(command)
    eff_t = max(2, min(MAX_DEV_CMD_TIMEOUT, int(timeout or 60)))
    if os.name == "nt" and use_restricted_token:
        env = _inject_silent_windows_py_env(sanitized_cli_env(strip_api_keys=True))
        restr_res = _run_windows_restricted_token_argv(
            argv,
            cwd=cwd,
            env=env,
            timeout=eff_t,
            cancel_event=cancel_event,
        )
        if restr_res is not None:
            restr_res["isolation_backend"] = "full_dev_restricted_token"
            return restr_res
    res = run_bounded_argv(
        argv,
        cwd=cwd,
        timeout=eff_t,
        cancel_event=cancel_event,
        require_isolation=False,
        allow_network=True,
        max_timeout=MAX_DEV_CMD_TIMEOUT,
    )
    res["isolation_backend"] = "full_dev_process_guard"
    return res
