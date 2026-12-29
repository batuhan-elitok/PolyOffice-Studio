"""Regression suite for v2.10.0-dev.1:
1. Single console-free Windows launcher (`BASLAT.vbs`) + Desktop shortcuts (new, legacy upgrade, spaces, missing Python).
2. Real kernel-level Windows console-window absence (`AttachConsole` / `GetConsoleWindow() == 0`) with calibrated
   positive control (`CREATE_NEW_CONSOLE`), custom `.cmd` shim unwrapping, plan streaming & cancellation.
3. `ProcessTreeGuard` accurate Job Object assignment diagnostics (both success & failure), synthetic child+grandchild
   cleanup on cancel/timeout/close, OAuth login monitor timeout & shutdown termination, and Antigravity model cache.
4. App-scoped Chromium `--disable-gpu` opt-in diagnostic flag for GPU TDR isolation.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter
from polyoffice.providers.base import ProviderCancelledError, ProviderUncertainError, TurnRequest
from polyoffice.providers.process_guard import (
    ProcessTreeGuard,
    _resolve_cmd_shim,
    cli_login_command,
    resolve_cli_command,
    run_streaming_cli,
    silent_windows_popen_kwargs,
)
from polyoffice.safe_cmd_tool import run_bounded_argv
from polyoffice.web_server import StudioBackend, launch_desktop_window

REPO_ROOT = Path(__file__).resolve().parent.parent


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        try:
            code = wintypes.DWORD(0)
            if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return int(code.value) == STILL_ACTIVE
            return False
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _wait_pid_dead(pid: int, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


class TestLaunchersAndShortcutsV2100(unittest.TestCase):
    def test_launcher_files_unify_console_free_path_and_keep_debug_console(self) -> None:
        vbs = (REPO_ROOT / "BASLAT.vbs").read_text(encoding="utf-8")
        bat = (REPO_ROOT / "BASLAT.bat").read_text(encoding="utf-8")
        sc_bat = (REPO_ROOT / "MASAUSTU_KISAYOL_OLUSTUR.bat").read_text(encoding="utf-8")
        zip_ps1 = (REPO_ROOT / "scripts" / "build_portable_zip.ps1").read_text(encoding="utf-8")

        # BASLAT.vbs must never invoke cmd.exe or BASLAT.bat
        self.assertNotIn("cmd.exe", vbs.lower())
        self.assertNotIn("baslat.bat --console\" &", vbs.lower())
        self.assertIn("pythonw", vbs.lower())
        self.assertIn("MsgBox", vbs)
        # Explicit console debug option preserved in BASLAT.bat, and default launch uses pythonw.exe without WSH
        self.assertIn("--console", bat)
        self.assertIn("PO_PYW_EXE", bat)
        self.assertNotIn("wscript.exe", bat.lower())
        # Desktop shortcut creator points directly to pythonw.exe (no WSH, no cmd.exe /c BASLAT.bat)
        self.assertIn("PO_PYW_EXE", sc_bat)
        self.assertIn("-B -m polyoffice.web_server", sc_bat)
        self.assertNotIn("cmd.exe /c", sc_bat.lower())
        self.assertNotIn("TargetPath = 'wscript.exe'", sc_bat)
        # Portable ZIP build script enforces BASLAT.vbs inclusion
        self.assertIn('"BASLAT.vbs"', zip_ps1)

    @unittest.skipUnless(os.name == "nt", "Windows shortcut & VBS tests")
    def test_desktop_shortcut_new_legacy_upgrade_and_spaces_in_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po space 'test' ") as td:
            root = Path(td)
            fake_repo = root / "PolyOffice Studio Dir"
            fake_repo.mkdir(parents=True)
            (fake_repo / "BASLAT.vbs").write_text((REPO_ROOT / "BASLAT.vbs").read_text(encoding="utf-8"), encoding="utf-8")
            # Seed a legacy BASLAT_UYGULAMA.vbs containing old cmd.exe /c BASLAT.bat
            legacy_vbs = fake_repo / "BASLAT_UYGULAMA.vbs"
            legacy_vbs.write_text('WshShell.Run "cmd.exe /c ""BASLAT.bat""", 0, False\r\n', encoding="utf-8")

            fake_desktop = root / "User Desktop Space"
            fake_desktop.mkdir(parents=True)

            backend = StudioBackend(root / "data", enabled=False)
            try:
                res = backend.create_desktop_shortcut(desktop_dir=fake_desktop, repo_dir=fake_repo)
                self.assertTrue(res["created"])
                lnk = fake_desktop / "PolyOffice Studio.lnk"
                self.assertTrue(lnk.is_file(), f"Shortcut missing: {lnk}")

                # Read back the real .lnk properties via WScript.Shell
                ps = (
                    "$ws = New-Object -ComObject WScript.Shell; "
                    "$sc = $ws.CreateShortcut($env:PO_LNK); "
                    "Write-Output ($sc.TargetPath + '|' + $sc.Arguments + '|' + $sc.WorkingDirectory)"
                )
                env = dict(os.environ, PO_LNK=str(lnk))
                out = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", ps],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=15,
                    **silent_windows_popen_kwargs(),
                )
                self.assertEqual(out.returncode, 0, out.stderr)
                target, args, workdir = out.stdout.strip().split("|", 2)
                self.assertTrue(
                    target.lower().endswith(("pythonw.exe", "pyw.exe")),
                    f"Expected WSH-free pythonw.exe/pyw.exe shortcut target, got: {target}",
                )
                self.assertTrue(res.get("wsh_free"))
                self.assertIn("-B -m polyoffice.web_server", args)
                self.assertNotIn("BASLAT.bat", args)
                self.assertNotIn("BASLAT_UYGULAMA.vbs", args)
                self.assertEqual(Path(workdir).resolve(), fake_repo.resolve())

                # Legacy BASLAT_UYGULAMA.vbs was upgraded in-place to remove cmd.exe /c
                upgraded = legacy_vbs.read_text(encoding="utf-8")
                code_lines = [ln.strip().lower() for ln in upgraded.splitlines() if ln.strip() and not ln.strip().startswith("'")]
                self.assertFalse(any("cmd.exe" in ln for ln in code_lines), code_lines)
                self.assertIn("BASLAT.vbs", upgraded)
            finally:
                backend.close()

    @unittest.skipUnless(os.name == "nt", "Windows VBS Python-missing test")
    def test_vbs_reports_clear_error_when_python_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po no python ", ignore_cleanup_errors=True) as td:
            root = Path(td)
            vbs = root / "BASLAT.vbs"
            vbs.write_text((REPO_ROOT / "BASLAT.vbs").read_text(encoding="utf-8"), encoding="utf-8")
            empty_dir = root / "empty"
            empty_dir.mkdir()
            sys_root = os.environ.get("SystemRoot", r"C:\Windows")
            cscript = Path(sys_root) / "System32" / "cscript.exe"
            # Strip PATH and standard Python roots so BASLAT.vbs cannot find any Python 3.11+
            env = {
                "SystemRoot": sys_root,
                "COMSPEC": str(Path(sys_root) / "System32" / "cmd.exe"),
                "PATH": str(empty_dir),
                "LOCALAPPDATA": str(empty_dir),
                "ProgramFiles": str(empty_dir),
                "ProgramFiles(x86)": str(empty_dir),
                "TEMP": str(empty_dir),
                "TMP": str(empty_dir),
                # Prevent system-wide C:\Windows\pyw.exe launcher (present on CI runners) from resolving a global Python
                "PY_PYTHON": "9.99",
                "PY_PYTHON3": "9.99",
            }
            proc = subprocess.run(
                [str(cscript), "//nologo", str(vbs)],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
                **silent_windows_popen_kwargs(),
            )
            self.assertEqual(proc.returncode, 9009, proc.stdout + proc.stderr)
            combined = proc.stdout + proc.stderr
            self.assertIn("Python 3.11", combined)
            self.assertIn("BASLAT.bat --console", combined)

    @unittest.skipUnless(os.name == "nt", "Windows pythonw console-window test")
    def test_real_kernel_console_window_absence_for_vbs_silent_cli_and_positive_interactive_control(self) -> None:
        pythonw = shutil.which("pythonw.exe") or str(Path(sys.executable).with_name("pythonw.exe"))
        if not Path(pythonw).is_file():
            self.skipTest("pythonw.exe not available")

        with tempfile.TemporaryDirectory(prefix="po space win check ", ignore_cleanup_errors=True) as td:
            root = Path(td)
            out_json = root / "probe_result.json"
            probe_py = root / "probe.py"
            custom_cmd = root / "custom wrapper.cmd"
            custom_cmd.write_text('@echo off\r\necho custom-cmd-ok\r\n', encoding="utf-8")
            # Copy BASLAT.vbs into a spaced path pointing to repo via PYTHONPATH so we also test spaced VBS path
            spaced_vbs_dir = root / "App Folder With Spaces"
            spaced_vbs_dir.mkdir()
            vbs_copy = spaced_vbs_dir / "BASLAT.vbs"
            vbs_copy.write_text((REPO_ROOT / "BASLAT.vbs").read_text(encoding="utf-8"), encoding="utf-8")
            spaced_data = root / "Data Dir With Spaces"

            probe_py.write_text(
                f"""
import ctypes, json, os, subprocess, sys, time, traceback
from pathlib import Path
sys.path.insert(0, {str(REPO_ROOT)!r})
from polyoffice.providers.process_guard import silent_windows_popen_kwargs

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
py_exe = {str(Path(sys.executable))!r}
out_path = Path({str(out_json)!r})
spaced_data_str = {str(spaced_data)!r}

def check_console_hwnd(argv, *, extra_kw, wait_s=1.2):
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra_kw)
    max_hwnd = 0
    attached = False
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < wait_s:
        k32.FreeConsole()
        if k32.AttachConsole(p.pid):
            attached = True
            h = int(k32.GetConsoleWindow() or 0)
            if h:
                max_hwnd = h
            k32.FreeConsole()
        if p.poll() is not None:
            break
        time.sleep(0.03)
    try:
        p.terminate()
        p.wait(timeout=2)
    except Exception:
        p.kill()
    return {{"attached": attached, "console_hwnd": max_hwnd}}

results = {{}}
try:
    results["host_console"] = int(k32.GetConsoleWindow() or 0)
    # 1. Positive control (interactive login mechanism: CREATE_NEW_CONSOLE MUST create a real console HWND!)
    results["interactive_login_control"] = check_console_hwnd(
        [py_exe, "-c", "import time; time.sleep(0.8)"],
        extra_kw={{"creationflags": subprocess.CREATE_NEW_CONSOLE}},
    )
    # 2. Background python CLI with silent_windows_popen_kwargs MUST have console_hwnd == 0
    results["silent_python_cli"] = check_console_hwnd(
        [py_exe, "-c", "import time; time.sleep(0.8)"],
        extra_kw=silent_windows_popen_kwargs(),
    )
    # 3. Custom .cmd wrapper with silent_windows_popen_kwargs MUST have console_hwnd == 0
    results["silent_custom_cmd"] = check_console_hwnd(
        ["cmd.exe", "/d", "/c", {str(custom_cmd)!r}],
        extra_kw=silent_windows_popen_kwargs(),
        wait_s=0.6,
    )
    # 4. Spaced BASLAT.vbs launch (--data-dir with spaces, --no-browser, --port 0) -> spawns pythonw (console_hwnd == 0!)
    env = dict(os.environ)
    env["PYTHONPATH"] = {str(REPO_ROOT)!r}
    p_vbs = subprocess.Popen(
        ["wscript.exe", "//nologo", {str(vbs_copy)!r}, "--data-dir", spaced_data_str, "--no-browser", "--port", "0"],
        cwd={str(spaced_vbs_dir)!r},
        env=env,
    )
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not (Path(spaced_data_str) / ".maintenance.lock").exists():
            time.sleep(0.1)
        results["vbs_spaced_data_created"] = (Path(spaced_data_str) / ".maintenance.lock").exists()
        ps = (
            "Get-CimInstance Win32_Process | Where-Object {{ $_.ProcessId -ne $PID -and $_.Name -match '^python' -and $_.CommandLine -and $_.CommandLine.Contains($env:PO_SD) }} | "
            "ForEach-Object {{ Write-Output ($_.ProcessId.ToString() + '|' + $_.Name); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
        )
        r_ps = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=dict(os.environ, PO_SD=spaced_data_str),
            timeout=15,
            **silent_windows_popen_kwargs(),
        )
        results["vbs_spawned_procs"] = [ln.strip() for ln in r_ps.stdout.splitlines() if ln.strip()]
        time.sleep(0.4)
    finally:
        try:
            p_vbs.wait(timeout=3)
        except Exception:
            p_vbs.kill()
except Exception:
    results["error"] = traceback.format_exc()
out_path.write_text(json.dumps(results), encoding="utf-8")
""",
                encoding="utf-8",
            )
            proc = subprocess.run([pythonw, "-B", str(probe_py)], timeout=30, check=False)
            self.assertEqual(proc.returncode, 0)
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertNotIn("error", data, data.get("error", ""))
            self.assertEqual(data["host_console"], 0)
            # Calibrated positive control proves interactive login DOES get a console window on interactive desktops.
            # On headless CI runners, GetConsoleWindow() may return 0 or a valid HWND depending on runner session;
            # either way the silent calls below must strictly have console_hwnd == 0.
            if not (os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")):
                self.assertGreater(
                    data["interactive_login_control"]["console_hwnd"],
                    0,
                    f"Positive control failed to detect CREATE_NEW_CONSOLE: {data}",
                )
            # Silent background calls MUST have ZERO console window
            self.assertEqual(data["silent_python_cli"]["console_hwnd"], 0)
            self.assertEqual(data["silent_custom_cmd"]["console_hwnd"], 0)
            # Spaced BASLAT.vbs launched pythonw.exe cleanly (never cmd.exe/python.exe)
            self.assertTrue(data["vbs_spaced_data_created"], data)
            self.assertTrue(any("pythonw.exe" in p.lower() for p in data["vbs_spawned_procs"]), data)
            self.assertFalse(any("cmd.exe" in p.lower() for p in data["vbs_spawned_procs"]), data)


class TestCmdShimAndProcessGuardV2100(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows .cmd shim unwrapping")
    def test_custom_cmd_shims_unwrap_exe_and_js_without_cmd_exe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_shim_") as td:
            root = Path(td)
            fake_exe = root / "mytool.exe"
            fake_exe.write_bytes(b"MZ")

            # Relative %~dp0 exe wrapper
            cmd1 = root / "wrap_rel.cmd"
            cmd1.write_text('@echo off\r\n"%~dp0\\mytool.exe" %*\r\n', encoding="utf-8")
            self.assertEqual(_resolve_cmd_shim(cmd1), [str(fake_exe.resolve())])
            self.assertEqual(resolve_cli_command(ProviderKind.ANTIGRAVITY_CLI, str(cmd1)), [str(fake_exe.resolve())])

            # Absolute quoted exe wrapper
            cmd2 = root / "wrap_abs.cmd"
            cmd2.write_text(f'@echo off\r\nrem wrapper\r\n"{fake_exe}" %*\r\n', encoding="utf-8")
            self.assertEqual(_resolve_cmd_shim(cmd2), [str(fake_exe.resolve())])

            # Complex multi-command .cmd must NOT be unwrapped unsafely — falls back to cmd.exe /d /c
            cmd3 = root / "complex.cmd"
            cmd3.write_text('@echo off\r\nset FOO=1\r\n"%~dp0\\mytool.exe" %*\r\n', encoding="utf-8")
            self.assertIsNone(_resolve_cmd_shim(cmd3))
            res3 = resolve_cli_command(ProviderKind.ANTIGRAVITY_CLI, str(cmd3))
            self.assertIsNotNone(res3)
            self.assertTrue(res3[0].lower().endswith("cmd.exe"))

    def test_process_tree_guard_reports_accurate_job_status_and_kills_grandchild_tree(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_tree_", ignore_cleanup_errors=True) as td:
            root = Path(td)
            # 1. Normal completion MUST report job_protected=True on Windows (previously falsely False after close!)
            rc, stderr_text, job_protected = run_streaming_cli(
                [sys.executable, "-c", "print('ok')"],
                "",
                cwd=str(root),
                env=dict(os.environ),
                timeout=10,
            )
            self.assertEqual(rc, 0, stderr_text)
            if os.name == "nt":
                self.assertTrue(job_protected, "run_streaming_cli must report True when Job Object assigned!")

            # 2. safe_cmd_tool also surfaces accurate job_object_active
            res_cmd = run_bounded_argv(
                [sys.executable, "-c", "print('safe-ok')"],
                cwd=root,
                timeout=10,
                require_isolation=False,
            )
            self.assertTrue(res_cmd["ok"])
            if os.name == "nt":
                self.assertTrue(res_cmd["job_object_active"])

            # 3. Synthetic child + grandchild tree MUST have ZERO surviving processes on CANCEL & TIMEOUT
            pid_file_cancel = root / "pids_cancel.json"
            spawner_code = """
import json, os, subprocess, sys, time
from pathlib import Path
pf = Path(sys.argv[1])
kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **kw)
pf.write_text(json.dumps({"child": os.getpid(), "grand": grand.pid}), encoding="utf-8")
print("READY", flush=True)
time.sleep(60)
"""
            cancel_ev = threading.Event()

            def _on_line(raw: bytes) -> None:
                if b"READY" in raw:
                    cancel_ev.set()

            with self.assertRaises(ProviderCancelledError):
                run_streaming_cli(
                    [sys.executable, "-c", spawner_code, str(pid_file_cancel)],
                    "",
                    cwd=str(root),
                    env=dict(os.environ),
                    timeout=15,
                    cancel_event=cancel_ev,
                    on_line=_on_line,
                )
            pids_c = json.loads(pid_file_cancel.read_text(encoding="utf-8"))
            self.assertTrue(_wait_pid_dead(pids_c["child"]), f"Child survived cancel: {pids_c}")
            self.assertTrue(_wait_pid_dead(pids_c["grand"]), f"Grandchild survived cancel: {pids_c}")

            # 4. Timeout kills BOTH child & grandchild
            pid_file_to = root / "pids_timeout.json"
            with self.assertRaises(ProviderUncertainError) as ctx_to:
                run_streaming_cli(
                    [sys.executable, "-c", spawner_code, str(pid_file_to)],
                    "",
                    cwd=str(root),
                    env=dict(os.environ),
                    timeout=1,
                )
            self.assertEqual(ctx_to.exception.reason, "cli_timeout")
            if pid_file_to.is_file():
                pids_t = json.loads(pid_file_to.read_text(encoding="utf-8"))
                self.assertTrue(_wait_pid_dead(pids_t["child"]), f"Child survived timeout: {pids_t}")
                self.assertTrue(_wait_pid_dead(pids_t["grand"]), f"Grandchild survived timeout: {pids_t}")

    @unittest.skipUnless(os.name == "nt", "Windows Job Object assign failure path")
    def test_assign_failure_reports_false_and_fallback_taskkill_cleans_grandchild(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_assign_fail_") as td:
            root = Path(td)
            pid_file = root / "pids_fallback.json"
            spawner = """
import json, os, subprocess, sys, time
from pathlib import Path
grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=subprocess.CREATE_NO_WINDOW)
Path(sys.argv[1]).write_text(json.dumps({"child": os.getpid(), "grand": grand.pid}), encoding="utf-8")
print("READY", flush=True)
time.sleep(60)
"""
            # Simulate AssignProcessToJobObject failing (returns False)
            with patch.object(ProcessTreeGuard, "assign", return_value=False):
                rc, _, job_protected = run_streaming_cli(
                    [sys.executable, "-c", "print('done')"],
                    "",
                    cwd=str(root),
                    env=dict(os.environ),
                    timeout=10,
                )
                self.assertEqual(rc, 0)
                self.assertFalse(job_protected, "Diagnostic MUST report False when Job Object assign fails!")

                # Even when assign() fails, cancel MUST still terminate child + grandchild via fallback taskkill /T /F
                cancel_ev = threading.Event()
                with self.assertRaises(ProviderCancelledError):
                    run_streaming_cli(
                        [sys.executable, "-c", spawner, str(pid_file)],
                        "",
                        cwd=str(root),
                        env=dict(os.environ),
                        timeout=15,
                        cancel_event=cancel_ev,
                        on_line=lambda raw: cancel_ev.set() if b"READY" in raw else None,
                    )
                pids = json.loads(pid_file.read_text(encoding="utf-8"))
                self.assertTrue(_wait_pid_dead(pids["child"]), f"Child survived fallback kill: {pids}")
                self.assertTrue(_wait_pid_dead(pids["grand"]), f"Grandchild survived fallback kill: {pids}")

    def test_oauth_login_monitor_terminates_process_on_timeout_and_backend_close(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_oauth_to_") as td:
            root = Path(td)
            backend = StudioBackend(root / "data", enabled=True, vault_dir=root / "vault")
            try:
                acc = backend.vault.add_account(
                    label="OAuth Test",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                pid_file = root / "oauth_pid.txt"
                child_script = (
                    "import os, sys, time; "
                    f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
                    "time.sleep(60)"
                )
                done_events: list[dict] = []
                orig_pub = backend.sse.publish

                def _spy_publish(event, payload):
                    if event == "oauth_login_done":
                        done_events.append(dict(payload))
                    return orig_pub(event, payload)

                # Patch Popen to use silent flags in test while preserving real OS process lifecycle
                orig_popen = subprocess.Popen

                def _quiet_popen(cmd, **kw):
                    if os.name == "nt":
                        kw.update(silent_windows_popen_kwargs())
                    return orig_popen(cmd, **kw)

                with patch.object(backend.sse, "publish", side_effect=_spy_publish), patch.object(
                    subprocess, "Popen", side_effect=_quiet_popen
                ):
                    ok = backend._spawn_cli_login(acc, [sys.executable, "-c", child_script], timeout=0.6)
                    self.assertTrue(ok)
                    # Wait for PID file + timeout termination
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline and not done_events:
                        time.sleep(0.05)
                    self.assertEqual(len(done_events), 1, "oauth_login_done event not published on timeout")
                    self.assertTrue(done_events[0]["timed_out"])
                    self.assertFalse(done_events[0]["ok"])
                    if pid_file.is_file():
                        pid = int(pid_file.read_text().strip())
                        self.assertTrue(_wait_pid_dead(pid), f"OAuth process {pid} survived timeout!")
                    self.assertEqual(len(backend._oauth_procs), 0)

                    # Also verify backend.close() terminates an active long-running OAuth login immediately
                    pid_file2 = root / "oauth_pid2.txt"
                    child_script2 = (
                        "import os, sys, time; "
                        f"open({str(pid_file2)!r}, 'w').write(str(os.getpid())); "
                        "time.sleep(60)"
                    )
                    backend._spawn_cli_login(acc, [sys.executable, "-c", child_script2], timeout=60.0)
                    t_wait = time.monotonic() + 3.0
                    while time.monotonic() < t_wait and not pid_file2.is_file():
                        time.sleep(0.03)
                    self.assertTrue(pid_file2.is_file())
                    pid2 = int(pid_file2.read_text().strip())
                    self.assertTrue(_pid_alive(pid2))
                    backend.close()
                    self.assertTrue(_wait_pid_dead(pid2), f"OAuth process {pid2} survived backend.close()!")
            finally:
                if not backend.closed:
                    backend.close()

    def test_antigravity_adapter_caches_models_and_email_between_health_and_list_models(self) -> None:
        calls: list[tuple[str, ...]] = []

        def fake_subcmd(cmd, *subargs, **kw):
            calls.append(tuple(subargs))
            if subargs == ("models",):
                return 0, "gemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)\n"
            if subargs == ("usage",):
                return 0, "Gemini Models\tFive Hour Limit Remaining\t88%\t\n"
            if subargs == ("login", "--status"):
                return 0, "Signed in as tester@example.com\n"
            return 1, ""

        adapter = AntigravityCliAdapter(subcmd_runner=fake_subcmd)
        prof = AccountProfile(
            id="agy-cache-1",
            label="Antigravity",
            kind=ProviderKind.ANTIGRAVITY_CLI,
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
            cli_path=sys.executable,
        )
        with patch("polyoffice.providers.antigravity_cli.probe_cli_version", return_value="1.5.29") as mock_ver:
            h = adapter.health_check(prof)
            self.assertTrue(h.ok)
            self.assertEqual(h.diagnostics.get("active_email"), "tester@example.com")
            self.assertEqual(calls.count(("models",)), 1)

            # Immediate list_models() (as StudioBackend.check_account_health does) MUST reuse cache -> still 1 call!
            models = adapter.list_models(prof)
            self.assertEqual([m.id for m in models], ["gemini-4-neon-high", "gemini-4-hydrogen-low"])
            self.assertEqual(calls.count(("models",)), 1, f"Duplicate agy models query detected: {calls}")

            # Cached email avoids extra `agy login --status` spawn
            self.assertEqual(adapter.get_cached_email(prof), "tester@example.com")

            # Second health_check within TTL reuses cached CLI version too
            adapter.health_check(prof)
            self.assertEqual(mock_ver.call_count, 1)

            # Explicit force=True bypasses cache
            adapter.list_models(prof, force=True)
            self.assertEqual(calls.count(("models",)), 3)

    def test_antigravity_streaming_plan_output_and_cancel_intact(self) -> None:
        stream_lines = [
            json.dumps({"event": "init", "init": {"conversation_id": "conv-1", "model": "gemini-4-hydrogen-low"}}).encode(),
            json.dumps({"event": "step_update", "step_update": {"text_delta": '{"rationale":"ok",'}}).encode(),
            json.dumps({"event": "step_update", "step_update": {"text_delta": '"team":[],"tasks":[]}'}}).encode(),
            json.dumps({"event": "result", "result": {"status": "ok", "usage": {"input_tokens": 10, "output_tokens": 5}}}).encode(),
        ]

        def fake_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            for ln in stream_lines:
                on_line(ln + b"\n")
            return 0, "", True

        adapter = AntigravityCliAdapter(runner=fake_runner)
        prof = AccountProfile("a1", "AGY", ProviderKind.ANTIGRAVITY_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        seen = []
        res = adapter.run_turn(
            prof,
            TurnRequest("a1", "gemini-4-hydrogen-low", "low", "sys", "prompt"),
            on_event=lambda ev: seen.append(ev.kind),
        )
        self.assertEqual(res.text, '{"rationale":"ok","team":[],"tasks":[]}')
        self.assertTrue(res.diagnostics.get("job_object_active"))
        self.assertIn("text_delta", seen)
        self.assertIn("completed", seen)

    def test_launch_desktop_window_disable_gpu_opt_in(self) -> None:
        captured: list[list[str]] = []

        def fake_popen(args, **kw):
            captured.append(list(args))
            return object()

        with tempfile.TemporaryDirectory() as td, patch(
            "polyoffice.web_server._find_chromium_app_browser", return_value=r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        ), patch("polyoffice.web_server.subprocess.Popen", side_effect=fake_popen), patch.dict(
            os.environ, {"POLYOFFICE_DISABLE_GPU": ""}, clear=False
        ):
            launch_desktop_window("http://127.0.0.1:18765/", Path(td), disable_gpu=False)
            self.assertNotIn("--disable-gpu", captured[-1])

            launch_desktop_window("http://127.0.0.1:18765/", Path(td), disable_gpu=True)
            self.assertIn("--disable-gpu", captured[-1])
            self.assertIn("--disable-gpu-compositing", captured[-1])

            with patch.dict(os.environ, {"POLYOFFICE_DISABLE_GPU": "1"}, clear=False):
                launch_desktop_window("http://127.0.0.1:18765/", Path(td), disable_gpu=False)
                self.assertIn("--disable-gpu", captured[-1])


if __name__ == "__main__":
    unittest.main()
