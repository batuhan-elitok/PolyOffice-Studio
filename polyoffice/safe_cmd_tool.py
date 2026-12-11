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


def probe_cmd_isolation() -> dict:
    """Report whether OS-level command worker isolation is available on this host."""
    if os.name != "nt":
        return {
            "available": False,
            "backend": "unavailable",
            "reason": "Windows MXC süreç yalıtımı yalnızca Windows makinelerde desteklenir.",
            "executable": "",
        }
    exe = _resolve_mxc_executable()
    if exe is None:
        return {
            "available": False,
            "backend": "unavailable",
            "reason": "Windows MXC yalıtım sürücüsü (codex sandbox) bulunamadı; komut çalıştırma güvenlik gereği kapalı tutulur.",
            "executable": "",
        }
    return {
        "available": True,
        "backend": "windows_mxc",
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
        env = sanitized_cli_env(strip_api_keys=True)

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
    re.compile(r"providers-vault\.sqlite|vault\.key", re.I),
)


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
) -> dict:
    """Run an unrestricted developer command (desktop Full Dev Mode ONLY) inside ProcessTreeGuard."""
    argv = validate_developer_command(command)
    res = run_bounded_argv(
        argv,
        cwd=cwd,
        timeout=max(2, min(MAX_DEV_CMD_TIMEOUT, int(timeout or 60))),
        cancel_event=cancel_event,
        require_isolation=False,
        allow_network=True,
        max_timeout=MAX_DEV_CMD_TIMEOUT,
    )
    res["isolation_backend"] = "full_dev_process_guard"
    return res
