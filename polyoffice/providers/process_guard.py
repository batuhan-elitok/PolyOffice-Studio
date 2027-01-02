"""Windows Job Object process-tree guard and safe CLI discovery/execution.

Ensures child CLI processes (codex, gemini, claude) never survive cancellation,
timeout, or parent crash, and resolves CLI binaries safely without shell
interpolation of prompts.
"""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time

from ..budget_guard import ProviderKind
from ..cli_runtime import windows_native as codex_windows_native
from .base import ProviderCancelledError, ProviderUncertainError

MAX_STDERR_CAPTURE = 65536
MAX_STDOUT_BYTES = 8 * 1024 * 1024
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_CLASS = 9


if os.name == "nt":
    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]


class ProcessTreeGuard:
    """Binds a child process to a Windows Job Object (or POSIX process group)."""

    def __init__(self):
        self._job_handle = None
        self._job_created = False
        self._assigned = False
        self._assign_error = 0
        self._k32 = None
        if os.name == "nt":
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.CreateJobObjectW.restype = wintypes.HANDLE
                k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
                k32.SetInformationJobObject.restype = wintypes.BOOL
                k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
                k32.AssignProcessToJobObject.restype = wintypes.BOOL
                k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
                k32.TerminateJobObject.restype = wintypes.BOOL
                k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
                k32.CloseHandle.restype = wintypes.BOOL
                k32.CloseHandle.argtypes = [wintypes.HANDLE]
                self._k32 = k32
                handle = k32.CreateJobObjectW(None, None)
                if handle:
                    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    ok = k32.SetInformationJobObject(
                        handle,
                        JOB_OBJECT_EXTENDED_LIMIT_CLASS,
                        ctypes.byref(info),
                        ctypes.sizeof(info),
                    )
                    if ok:
                        self._job_handle = handle
                        self._job_created = True
                    else:
                        self._assign_error = ctypes.get_last_error()
                        k32.CloseHandle(handle)
                else:
                    self._assign_error = ctypes.get_last_error()
            except (AttributeError, OSError):
                self._job_handle = None

    @property
    def active_job_object(self) -> bool:
        return self._job_handle is not None

    @property
    def assigned(self) -> bool:
        return self._assigned

    @property
    def assign_error(self) -> int:
        return self._assign_error

    @property
    def job_protected(self) -> bool:
        """True iff a Windows Job Object was created AND the child process was successfully assigned to it."""
        return bool(self._job_created and self._assigned)

    def assign(self, proc: subprocess.Popen) -> bool:
        if os.name != "nt" or not self._job_handle:
            self._assigned = False
            return False
        try:
            k32 = self._k32 or ctypes.WinDLL("kernel32", use_last_error=True)
            k32.AssignProcessToJobObject.restype = wintypes.BOOL
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            ctypes.set_last_error(0)
            ok = bool(k32.AssignProcessToJobObject(self._job_handle, wintypes.HANDLE(int(proc._handle))))
            if ok:
                self._assigned = True
                self._assign_error = 0
            else:
                self._assigned = False
                self._assign_error = ctypes.get_last_error()
            return ok
        except (AttributeError, OSError, ValueError):
            self._assigned = False
            return False

    def terminate(self, proc: subprocess.Popen | None = None) -> None:
        if os.name == "nt" and self._job_handle and self._assigned:
            try:
                k32 = self._k32 or ctypes.WinDLL("kernel32", use_last_error=True)
                k32.TerminateJobObject(self._job_handle, 1)
            except (AttributeError, OSError):
                pass
        elif os.name == "nt" and proc is not None and proc.poll() is None:
            # Fallback tree kill when Job Object assignment was unavailable (never flashes a console)
            try:
                tk = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                if tk.is_file():
                    subprocess.run(
                        [str(tk), "/PID", str(int(proc.pid)), "/T", "/F"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                        **silent_windows_popen_kwargs(),
                    )
            except (OSError, subprocess.TimeoutExpired, ValueError):
                pass
        if proc is not None and proc.poll() is None:
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def close(self) -> None:
        if os.name == "nt" and self._job_handle:
            try:
                k32 = self._k32 or ctypes.WinDLL("kernel32", use_last_error=True)
                k32.CloseHandle(self._job_handle)
            except (AttributeError, OSError):
                pass
            self._job_handle = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _npm_roots(hint_path: str | None = None) -> list[Path]:
    roots: list[Path] = []
    if hint_path:
        roots.append(Path(hint_path).parent)
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "npm")
    if os.environ.get("NPM_CONFIG_PREFIX"):
        roots.append(Path(os.environ["NPM_CONFIG_PREFIX"]))
    seen = set()
    unique = []
    for r in roots:
        key = str(r).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def _resolve_node_entrypoint(package_rel: tuple[str, ...], hint_path: str | None = None) -> list[str] | None:
    node = shutil.which("node.exe" if os.name == "nt" else "node")
    if not node:
        return None
    for root in _npm_roots(hint_path):
        candidate = root.joinpath("node_modules", *package_rel)
        if candidate.is_file():
            return [str(Path(node).resolve()), str(candidate.resolve())]
    return None


def _resolve_cmd_shim(shim_path: Path) -> list[str] | None:
    """Safely unwrap simple Windows .cmd shims to launch node.exe or native .exe directly without cmd.exe."""
    try:
        text = shim_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    # 1. npm / Node.js shims: "%dp0%\...\entry.js" or "%~dp0\...\entry.mjs/.cjs"
    match = re.search(r'"(?:%~dp0|%dp0%)(?:\\)?([^"]+\.(?:m|c)?js)"', text, re.I)
    if match:
        target = (shim_path.parent / match.group(1)).resolve()
        node = shutil.which("node.exe" if os.name == "nt" else "node")
        if node and target.is_file():
            return [str(Path(node).resolve()), str(target)]
    # 2. Simple pass-through native .exe launcher (.cmd containing only boilerplate + single "<exe>" %*)
    exec_lines = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        low = ln.lower()
        if low.startswith(("@echo", "echo off", "rem ", "::", "setlocal", "endlocal", "chcp ")):
            continue
        exec_lines.append(ln)
    if len(exec_lines) == 1:
        line = exec_lines[0]
        m_rel = re.fullmatch(r'(?:call\s+)?"(?:%~dp0|%dp0%)(?:\\)?([^"]+\.exe)"(?:\s+%\*)?', line, re.I)
        if m_rel:
            target = (shim_path.parent / m_rel.group(1)).resolve()
            if target.is_file():
                return [str(target)]
        m_abs = re.fullmatch(r'(?:call\s+)?"([A-Za-z]:\\[^"]+\.exe)"(?:\s+%\*)?', line, re.I)
        if m_abs:
            target = Path(m_abs.group(1)).resolve()
            if target.is_file():
                return [str(target)]
    return None


_CODEX_BEST_CACHE_LOCK = threading.Lock()
_CODEX_BEST_CACHE: dict[tuple[str, ...], tuple[float, str]] = {}
_CODEX_BEST_TTL_SEC = 60.0


def _parse_semver_tuple(text: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?", str(text or ""))
    if not m:
        return ()
    return tuple(int(g) for g in m.groups() if g is not None)


def _discover_codex_desktop_binaries() -> list[str]:
    """Locate newer codex.exe bundled with OpenAI Codex Desktop app on Windows."""
    if os.name != "nt":
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            if p.is_file() and p.name.lower() == "codex.exe":
                resolved = str(p.resolve())
                key = resolved.lower()
                if key not in seen:
                    seen.add(key)
                    found.append(resolved)
        except OSError:
            pass

    # 1. Explicit CODEX_CLI_PATH recorded by Codex Desktop in ~/.codex/config.toml
    try:
        cfg_path = Path.home() / ".codex" / "config.toml"
        if cfg_path.is_file():
            raw = cfg_path.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r"CODEX_CLI_PATH\s*=\s*['\"]([^'\"\r\n]+codex\.exe)['\"]", raw, re.I):
                cand = m.group(1).replace("\\\\", "\\")
                _add(Path(cand))
    except OSError:
        pass

    # 2. WindowsApps OpenAI.Codex_* packages (handles auto-updates to newer Desktop versions)
    try:
        winapps = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WindowsApps"
        if winapps.is_dir():
            for pkg in sorted(winapps.glob("OpenAI.Codex_*"), reverse=True):
                _add(pkg / "app" / "resources" / "codex.exe")
                _add(pkg / "resources" / "codex.exe")
    except OSError:
        pass
    return found


def _pick_newest_codex_binary(candidates: list[str]) -> str | None:
    """Pick the highest-semver codex binary when both npm and Codex Desktop CLIs are installed."""
    unique: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if not c:
            continue
        key = c.lower() if os.name == "nt" else c
        if key not in seen:
            seen.add(key)
            unique.append(c)
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]

    cache_key = tuple(unique)
    now = time.monotonic()
    with _CODEX_BEST_CACHE_LOCK:
        cached = _CODEX_BEST_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _CODEX_BEST_TTL_SEC and Path(cached[1]).is_file():
            return cached[1]

    best_path = unique[0]
    best_ver: tuple[int, ...] = ()
    for idx, exe in enumerate(unique):
        ver = _parse_semver_tuple(probe_cli_version([exe], timeout=5.0))
        if ver > best_ver or (idx == 0 and not best_ver):
            best_ver = ver
            best_path = exe

    with _CODEX_BEST_CACHE_LOCK:
        _CODEX_BEST_CACHE[cache_key] = (now, best_path)
    return best_path


def resolve_cli_command(kind: ProviderKind, override_path: str = "") -> list[str] | None:
    """Return an argv prefix (no shell=True) for the requested official CLI."""
    if override_path:
        p = Path(override_path).expanduser()
        if p.is_file():
            suffix = p.suffix.lower()
            if os.name == "nt" and suffix == ".cmd":
                resolved = _resolve_cmd_shim(p)
                if resolved:
                    return resolved
                cmd_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
                return [str(cmd_exe), "/d", "/c", str(p.resolve())]
            if suffix in (".js", ".mjs", ".cjs"):
                node = shutil.which("node.exe" if os.name == "nt" else "node")
                if node:
                    return [str(Path(node).resolve()), str(p.resolve())]
            return [str(p.resolve())]
        return None

    if kind is ProviderKind.ANTIGRAVITY_CLI:
        direct = shutil.which("agy.exe" if os.name == "nt" else "agy")
        if direct and (os.name != "nt" or Path(direct).suffix.lower() == ".exe"):
            return [str(Path(direct).resolve())]
        if os.name == "nt":
            for candidate in (
                Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
                Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
                Path.home() / ".local" / "bin" / "agy.exe",
            ):
                if candidate.is_file():
                    return [str(candidate.resolve())]
            shim = shutil.which("agy.cmd") or shutil.which("agy.ps1")
            if shim and shim.lower().endswith(".cmd"):
                resolved = _resolve_cmd_shim(Path(shim))
                if resolved:
                    return resolved
                cmd_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
                return [str(cmd_exe), "/d", "/c", str(Path(shim).resolve())]
        return None

    if kind is ProviderKind.CODEX_CLI:
        candidates: list[str] = []
        direct = shutil.which("codex.exe" if os.name == "nt" else "codex")
        if direct and (os.name != "nt" or Path(direct).suffix.lower() == ".exe"):
            candidates.append(str(Path(direct).resolve()))
        if os.name == "nt":
            shim = shutil.which("codex.cmd") or shutil.which("codex.ps1")
            import platform
            arch = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
            found = codex_windows_native(_npm_roots(shim), arch)
            if found:
                candidates.append(found)
            candidates.extend(_discover_codex_desktop_binaries())
        best = _pick_newest_codex_binary(candidates)
        if best:
            return [best]
        return None

    if kind is ProviderKind.GEMINI_CLI:
        direct = shutil.which("gemini.exe" if os.name == "nt" else "gemini")
        if direct and (os.name != "nt" or Path(direct).suffix.lower() == ".exe"):
            return [str(Path(direct).resolve())]
        if os.name == "nt":
            shim = shutil.which("gemini.cmd") or shutil.which("gemini.ps1")
            if shim and shim.lower().endswith(".cmd"):
                resolved = _resolve_cmd_shim(Path(shim))
                if resolved:
                    return resolved
            for rel in (
                ("@google", "gemini-cli", "dist", "index.js"),
                ("@google", "gemini-cli", "bundle", "gemini.js"),
            ):
                resolved = _resolve_node_entrypoint(rel, shim)
                if resolved:
                    return resolved
            if shim and shim.lower().endswith(".cmd"):
                cmd_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
                return [str(cmd_exe), "/d", "/c", str(Path(shim).resolve())]
        return None

    if kind is ProviderKind.CLAUDE_CLI:
        direct = shutil.which("claude.exe" if os.name == "nt" else "claude")
        if direct and (os.name != "nt" or Path(direct).suffix.lower() == ".exe"):
            return [str(Path(direct).resolve())]
        if os.name == "nt":
            for candidate in (
                Path.home() / ".local" / "bin" / "claude.exe",
                Path.home() / ".claude" / "local" / "claude.exe",
            ):
                if candidate.is_file():
                    return [str(candidate.resolve())]
            shim = shutil.which("claude.cmd") or shutil.which("claude.ps1")
            if shim and shim.lower().endswith(".cmd"):
                resolved = _resolve_cmd_shim(Path(shim))
                if resolved:
                    return resolved
            for rel in (
                ("@anthropic-ai", "claude-code", "cli.js"),
                ("@anthropic-ai", "claude-code", "dist", "cli.js"),
            ):
                resolved = _resolve_node_entrypoint(rel, shim)
                if resolved:
                    return resolved
            if shim and shim.lower().endswith(".cmd"):
                cmd_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cmd.exe"
                return [str(cmd_exe), "/d", "/c", str(Path(shim).resolve())]
        return None

    return None


def silent_windows_popen_kwargs() -> dict:
    """Return Windows subprocess kwargs that suppress EVERY console/CMD flash (CREATE_NO_WINDOW + SW_HIDE)."""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


_SILENT_GUARD_INSTALLED = False


def install_windows_silent_popen_guard() -> bool:
    """Install a process-wide idempotent Windows Popen guard so non-interactive subprocesses NEVER flash CMD.

    Explicitly preserves callers that request `CREATE_NEW_CONSOLE` (interactive CLI OAuth login)
    or a visible `startupinfo.wShowWindow != 0` (standalone desktop app window).
    """
    global _SILENT_GUARD_INSTALLED
    if os.name != "nt" or _SILENT_GUARD_INSTALLED:
        return False
    orig_init = subprocess.Popen.__init__
    if getattr(orig_init, "_po_silent_guard", False):
        _SILENT_GUARD_INSTALLED = True
        return False
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    new_con = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
    show_flag = getattr(subprocess, "STARTF_USESHOWWINDOW", 1)

    def _guarded_popen_init(self, args, *a, **kw):
        cf = int(kw.get("creationflags", 0) or 0)
        si = kw.get("startupinfo")
        explicit_visible = bool(si is not None and (getattr(si, "dwFlags", 0) & show_flag) and getattr(si, "wShowWindow", 0) != 0)
        if not (cf & new_con) and not explicit_visible:
            kw["creationflags"] = cf | no_win
            if si is None:
                si_new = subprocess.STARTUPINFO()
                si_new.dwFlags |= show_flag
                si_new.wShowWindow = 0
                kw["startupinfo"] = si_new
        return orig_init(self, args, *a, **kw)

    _guarded_popen_init._po_silent_guard = True  # type: ignore[attr-defined]
    subprocess.Popen.__init__ = _guarded_popen_init  # type: ignore[assignment]
    _SILENT_GUARD_INSTALLED = True
    return True


def probe_cli_version(cmd_prefix: list[str], *, timeout: float = 8.0) -> str:
    try:
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "timeout": timeout,
            "check": False,
            **silent_windows_popen_kwargs(),
        }
        proc = subprocess.run([*cmd_prefix, "--version"], **kwargs)
        text = (proc.stdout or proc.stderr or b"").decode("utf-8", "replace").strip()
        first = text.splitlines()[0] if text else ""
        return first[:120]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def probe_ollama_loopback(port: int = 11434, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


INSTALL_HINTS = {
    ProviderKind.ANTIGRAVITY_CLI: "irm https://antigravity.google/cli/install.ps1 | iex",
    ProviderKind.CODEX_CLI: "npm install -g @openai/codex",
    ProviderKind.GEMINI_CLI: "npm install -g @google/gemini-cli",
    ProviderKind.CLAUDE_CLI: "npm install -g @anthropic-ai/claude-code",
    ProviderKind.OLLAMA_LOCAL: "https://ollama.com/download",
}


def detect_local_providers() -> dict[ProviderKind, dict]:
    """Read-only discovery of installed official CLIs and local Ollama service."""
    found: dict[ProviderKind, dict] = {}
    for kind in (
        ProviderKind.ANTIGRAVITY_CLI,
        ProviderKind.CODEX_CLI,
        ProviderKind.GEMINI_CLI,
        ProviderKind.CLAUDE_CLI,
    ):
        cmd = resolve_cli_command(kind)
        if cmd:
            ver = probe_cli_version(cmd)
            found[kind] = {
                "installed": True,
                "command": cmd,
                "display_path": cmd[-1],
                "version": ver,
                "install_hint": INSTALL_HINTS[kind],
            }
        else:
            found[kind] = {
                "installed": False,
                "command": None,
                "display_path": "",
                "version": "",
                "install_hint": INSTALL_HINTS[kind],
            }
    ollama_up = probe_ollama_loopback(11434)
    found[ProviderKind.OLLAMA_LOCAL] = {
        "installed": ollama_up or bool(shutil.which("ollama.exe" if os.name == "nt" else "ollama")),
        "running": ollama_up,
        "display_path": "http://127.0.0.1:11434",
        "version": "loopback-ready" if ollama_up else "",
        "install_hint": INSTALL_HINTS[ProviderKind.OLLAMA_LOCAL],
    }
    return found


def profile_env_for_account(profile) -> dict[str, str]:
    """Return isolated CLI config-dir environment overrides for multi-account OAuth sessions."""
    pdir = str(getattr(profile, "profile_dir", "") or "").strip()
    if not pdir:
        return {}
    p = Path(pdir).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    kind = getattr(profile, "kind", None)
    if kind is ProviderKind.CODEX_CLI:
        return {"CODEX_HOME": str(p)}
    if kind is ProviderKind.GEMINI_CLI:
        return {"GEMINI_CLI_HOME": str(p)}
    if kind is ProviderKind.CLAUDE_CLI:
        return {"CLAUDE_CONFIG_DIR": str(p)}
    if kind is ProviderKind.ANTIGRAVITY_CLI:
        return {"XDG_CONFIG_HOME": str(p)}
    return {}


def cli_login_command(kind: ProviderKind, override_path: str = "") -> list[str] | None:
    """Return official interactive browser-OAuth login command for a CLI provider."""
    cmd = resolve_cli_command(kind, override_path)
    if not cmd:
        return None
    if kind is ProviderKind.CODEX_CLI:
        return [*cmd, "login"]
    if kind is ProviderKind.CLAUDE_CLI:
        return [*cmd, "auth", "login"]
    if kind is ProviderKind.GEMINI_CLI:
        return [*cmd]
    if kind is ProviderKind.ANTIGRAVITY_CLI:
        return [*cmd]
    return None


def sanitized_cli_env(extra: dict[str, str] | None = None, *, strip_api_keys: bool = True) -> dict[str, str]:
    """Build child environment keeping OS & CLI auth locations while blocking accidental paid API keys."""
    env = dict(os.environ)
    if strip_api_keys:
        for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "CLAUDE_API_KEY"):
            env.pop(key, None)
    if extra:
        env.update(extra)
    return env


@contextmanager
def cli_sandbox_cwd(kind: ProviderKind, explicit_workdir: str | None = None):
    """Yield a deterministic empty sandbox directory as CLI CWD so provider system prompts
    keep an identical prefix across turns (enabling ~80-85% server-side prompt caching on
    resumed conversations instead of busting cache with a random temp path every turn).
    """
    if explicit_workdir:
        yield explicit_workdir
        return
    uid_tag = f"-{os.getuid()}" if hasattr(os, "getuid") else ""
    base = Path(tempfile.gettempdir()) / f"polyoffice-cli-cwd{uid_tag}"
    target = base / kind.value
    try:
        if base.is_symlink() or target.is_symlink():
            raise OSError("symlink rejected")
        target.mkdir(parents=True, exist_ok=True)
        if not target.is_dir() or target.is_symlink():
            raise OSError("unsafe cli sandbox dir")
        yield str(target.resolve())
        return
    except OSError:
        with tempfile.TemporaryDirectory(prefix=f"polyoffice-{kind.value}-") as tmpdir:
            yield tmpdir


def run_streaming_cli(
    argv: list[str],
    stdin_text: str,
    *,
    cwd: str,
    env: dict[str, str],
    timeout: int = 180,
    cancel_event=None,
    on_line=None,
    done_signal: threading.Event | None = None,
    done_grace_seconds: float = 3.0,
    idle_timeout: int | None = None,
) -> tuple[int, str, bool]:
    """Run a CLI subprocess inside ProcessTreeGuard, streaming stdout line-by-line."""
    if cancel_event is not None and cancel_event.is_set():
        raise ProviderCancelledError("İşlem başlatılmadan iptal edildi.", reason="cancelled_before_start")

    kwargs: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": cwd,
        "env": env,
        "bufsize": 0,
    }
    if os.name == "nt":
        kwargs.update(silent_windows_popen_kwargs())
    else:
        kwargs["start_new_session"] = True

    timed_out = False
    idle_timed_out = False
    done_grace_exited = False
    cancelled = False
    job_protected = False
    stderr_chunks: list[bytes] = []
    stderr_bytes = 0
    last_activity = [time.monotonic()]
    done_seen_at = [0.0]

    with ProcessTreeGuard() as guard:
        try:
            proc = subprocess.Popen(argv, **kwargs)
        except OSError as exc:
            raise ProviderUncertainError(
                f"CLI süreci başlatılamadı ({type(exc).__name__}).",
                reason="cli_spawn_failed",
            ) from None

        job_assigned = guard.assign(proc)
        job_protected = bool(guard.active_job_object and job_assigned)
        done_event = threading.Event()

        def write_stdin():
            try:
                if proc.stdin:
                    proc.stdin.write(stdin_text.encode("utf-8"))
                    proc.stdin.flush()
            except OSError:
                pass
            finally:
                try:
                    if proc.stdin:
                        proc.stdin.close()
                except OSError:
                    pass

        def read_stderr():
            nonlocal stderr_bytes
            try:
                while proc.stderr:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        break
                    last_activity[0] = time.monotonic()
                    if stderr_bytes < MAX_STDERR_CAPTURE:
                        take = chunk[: MAX_STDERR_CAPTURE - stderr_bytes]
                        stderr_chunks.append(take)
                        stderr_bytes += len(take)
            except OSError:
                pass

        def watchdog():
            nonlocal timed_out, idle_timed_out, done_grace_exited, cancelled
            deadline = time.monotonic() + timeout
            eff_idle = float(idle_timeout) if (idle_timeout is not None and idle_timeout > 0) else 0.0
            grace = max(0.5, float(done_grace_seconds or 3.0))
            while not done_event.wait(0.05):
                now_m = time.monotonic()
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    guard.terminate(proc)
                    return
                if done_signal is not None and done_signal.is_set():
                    if done_seen_at[0] <= 0.0:
                        done_seen_at[0] = now_m
                    elif (now_m - done_seen_at[0]) >= grace:
                        done_grace_exited = True
                        guard.terminate(proc)
                        return
                if eff_idle > 0.0 and (now_m - last_activity[0]) >= eff_idle:
                    idle_timed_out = True
                    guard.terminate(proc)
                    return
                if now_m >= deadline:
                    timed_out = True
                    guard.terminate(proc)
                    return

        t_in = threading.Thread(target=write_stdin, daemon=True)
        t_err = threading.Thread(target=read_stderr, daemon=True)
        t_watch = threading.Thread(target=watchdog, daemon=True)
        t_in.start()
        t_err.start()
        t_watch.start()

        total_stdout = 0
        try:
            assert proc.stdout is not None
            while True:
                raw_line = proc.stdout.readline(256 * 1024)
                if not raw_line:
                    break
                last_activity[0] = time.monotonic()
                total_stdout += len(raw_line)
                if total_stdout > MAX_STDOUT_BYTES:
                    guard.terminate(proc)
                    raise ProviderUncertainError("CLI çıktı sınırı aşıldı.", reason="cli_output_limit")
                if on_line is not None:
                    on_line(raw_line)
            returncode = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            guard.terminate(proc)
            returncode = -1
        finally:
            done_event.set()
            t_watch.join(timeout=1.0)
            t_in.join(timeout=1.0)
            t_err.join(timeout=1.0)
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass

    stderr_text = b"".join(stderr_chunks).decode("utf-8", "replace")
    if cancelled:
        raise ProviderCancelledError("CLI turu kullanıcı tarafından durduruldu.", reason="user_cancelled")
    if done_grace_exited:
        # Final result event already arrived cleanly; child lingered holding stdout open -> treat as rc=0!
        return 0, stderr_text, job_protected
    if idle_timed_out:
        raise ProviderUncertainError(
            f"CLI süreci {idle_timeout} sn boyunca hiç çıktı vermediği için durduruldu (sessiz takılma koruması).",
            reason="cli_idle_timeout",
        )
    if timed_out:
        raise ProviderUncertainError("CLI turu zaman aşımına uğradı; otomatik tekrar yok.", reason="cli_timeout")
    return returncode, stderr_text, job_protected
