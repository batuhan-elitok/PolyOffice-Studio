"""v2.43.0-dev.1 — Persistent Multi-Turn agy Stream-JSON Session, Windows System Tray & Startup."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polyoffice.agent_runtime import AgentToolRegistry, UniversalAgentRunner
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter, AntigravityStreamSession
from polyoffice.providers.base import ProviderCancelledError, TurnRequest
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioServer
from polyoffice.windows_tray import (
    DesktopSettingsStore,
    DesktopTrayHost,
    WindowsSystemTray,
    build_startup_command,
    get_start_with_windows,
    remove_instance_meta,
    set_start_with_windows,
    trim_process_working_set,
    try_wake_existing_instance,
    write_instance_meta,
)
from polyoffice.workspace import Workspace

_MOCK_STREAM_WORKER = r"""
import json, os, sys, time
pid = os.getpid()
turn = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    turn += 1
    msg = json.loads(line)
    txt = str((msg.get("message") or {}).get("content") or "")
    if turn == 1:
        print(json.dumps({"event": "init", "init": {"conversation_id": f"conv-{pid}", "model": "gemini-4-neon-medium"}}), flush=True)
    if "SLEEP_FOREVER" in txt:
        time.sleep(30)
        continue
    if "USE_TOOL_ONCE" in txt and turn == 1:
        ans = '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"demo.txt","start_line":1,"end_line":5}}\n<<<END_TOOL_CALL>>>'
    else:
        ans = f"PID={pid} TURN={turn} OK"
    print(json.dumps({"event": "step_update", "step_update": {"text_delta": ans}}), flush=True)
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "conversation_id": f"conv-{pid}", "response": ans, "usage": {"input_tokens": 100 * turn, "output_tokens": 20 * turn, "total_tokens": 120 * turn}}}), flush=True)
"""


class TestV2430PersistentStreamTrayAndStartup(unittest.TestCase):
    def test_persistent_agy_stream_session_reuses_single_pid_and_cancels_cleanly(self):
        argv = [sys.executable, "-u", "-c", _MOCK_STREAM_WORKER]
        sess = AntigravityStreamSession(argv, resolved_model="gemini-4-neon-medium")
        try:
            r1 = sess.send_turn(TurnRequest(account_id="agy-1", model="gemini-4-neon-medium", effort="medium", prompt="Hello 1"))
            r2 = sess.send_turn(TurnRequest(account_id="agy-1", model="gemini-4-neon-medium", effort="medium", prompt="Hello 2"))
            r3 = sess.send_turn(TurnRequest(account_id="agy-1", model="gemini-4-neon-medium", effort="medium", prompt="Hello 3"))
            self.assertIn("TURN=1 OK", r1.text)
            self.assertIn("TURN=2 OK", r2.text)
            self.assertIn("TURN=3 OK", r3.text)
            # Exact same OS process PID across all 3 turns!
            pid1 = r1.text.split()[0]
            self.assertEqual(pid1, r2.text.split()[0])
            self.assertEqual(pid1, r3.text.split()[0])
            self.assertTrue(r1.diagnostics.get("persistent_session"))
            self.assertEqual(r3.diagnostics.get("turn_index"), 3)
            self.assertTrue(r1.session_id.startswith("conv-"))
            self.assertEqual(r1.session_id, r2.session_id)

            # Cancel mid-turn must abort cleanly within <1s and tear down process
            cancel_ev = threading.Event()
            threading.Timer(0.15, cancel_ev.set).start()
            t0 = time.monotonic()
            with self.assertRaises(ProviderCancelledError):
                sess.send_turn(
                    TurnRequest(account_id="agy-1", model="gemini-4-neon-medium", effort="medium", prompt="SLEEP_FOREVER"),
                    cancel_event=cancel_ev,
                )
            self.assertLess(time.monotonic() - t0, 2.5)
            self.assertFalse(sess.is_usable())
        finally:
            sess.close()

    def test_agent_runner_uses_persistent_agy_session_for_multi_step_loop(self):
        with tempfile.TemporaryDirectory(prefix="po_v243_ag_") as td:
            base = Path(td)
            ws = Workspace(base / "ws", lambda _p: True)
            root = ws.root("Demo")
            root.mkdir(parents=True, exist_ok=True)
            (root / "demo.txt").write_text("hello persistent stream\n", encoding="utf-8")
            pc_fs = PCFilesystemGuard(base / "afs")
            brain = SecondBrain(base / "brain")
            try:
                tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
                acc = AccountProfile(
                    id="agy-stream",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    label="Antigravity Stream",
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                created_sessions: list[AntigravityStreamSession] = []

                def factory(_argv, resolved_model, workdir):
                    s = AntigravityStreamSession([sys.executable, "-u", "-c", _MOCK_STREAM_WORKER], resolved_model=resolved_model, workdir=workdir)
                    created_sessions.append(s)
                    return s

                adapter = AntigravityCliAdapter(session_factory=factory)
                adapter._command = lambda _p: [sys.executable]  # bypass real agy lookup in unit test

                class _Reg:
                    def adapter_for(self, kind):
                        return adapter

                    def execute_turn(self, req, consent, *, job_id="", step_id="", on_event=None, cancel_event=None, **kw):
                        return adapter.run_turn(acc, req, on_event=on_event, cancel_event=cancel_event)

                runner = UniversalAgentRunner(_Reg(), tools)
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"agy-stream"}),
                    allow_paid_api=False,
                    allow_native_cli_tools=False,
                    max_calls=8,
                    expires_at=time.time() + 300,
                    confirmed_by_user=True,
                )
                res = runner.run(
                    account=acc,
                    model="gemini-4-neon-medium",
                    effort="medium",
                    project="Demo",
                    user_prompt="USE_TOOL_ONCE demo.txt oku",
                    consent=consent,
                    max_steps=4,
                    use_brain=False,
                )
                self.assertEqual(res.stopped_reason, "completed")
                self.assertEqual(len(res.steps), 1)
                self.assertIn("TURN=2 OK", res.text)
                self.assertEqual(len(created_sessions), 1)
                # Session MUST be closed cleanly when Agent run finishes (zero leaked processes!)
                self.assertFalse(created_sessions[0].is_usable())
            finally:
                pc_fs.close()
                brain.close()

    def test_windows_startup_registry_isolated_and_desktop_settings_api(self):
        test_subkey = r"Software\PolyOfficeTestRun_v243"
        with tempfile.TemporaryDirectory(prefix="po_v243_desk_") as td:
            base = Path(td)
            cmd = build_startup_command()
            self.assertIn("--tray", cmd)
            if os.name == "nt":
                import winreg

                try:
                    self.assertFalse(get_start_with_windows(registry_subkey=test_subkey))
                    store = DesktopSettingsStore(base / "desktop_settings.json", registry_subkey=test_subkey)
                    init_st = store.load()
                    self.assertTrue(init_st["close_to_tray"])
                    self.assertFalse(init_st["start_with_windows"])

                    up1 = store.update({"start_with_windows": True, "close_to_tray": True})
                    self.assertTrue(up1["start_with_windows"])
                    self.assertTrue(get_start_with_windows(registry_subkey=test_subkey))

                    up2 = store.update({"start_with_windows": False, "close_to_tray": False})
                    self.assertFalse(up2["start_with_windows"])
                    self.assertFalse(up2["close_to_tray"])
                    self.assertFalse(get_start_with_windows(registry_subkey=test_subkey))
                finally:
                    set_start_with_windows(False, registry_subkey=test_subkey)
                    try:
                        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_subkey)
                    except OSError:
                        pass

            # Native Windows Tray start/stop + working-set trim sanity
            trim_process_working_set()
            if os.name == "nt":
                tray = WindowsSystemTray(tooltip="PolyOffice Test Tray")
                started = tray.start(timeout=2.5)
                try:
                    # On interactive Windows desktops (not headless CI runner), Shell_NotifyIconW succeeds cleanly
                    if not os.environ.get("GITHUB_ACTIONS"):
                        self.assertTrue(started, "WindowsSystemTray.start() must succeed on Windows desktop")
                        self.assertTrue(tray.active)
                finally:
                    tray.stop()
                self.assertFalse(tray.active)

    def test_desktop_settings_wake_and_quit_http_endpoints(self):
        with tempfile.TemporaryDirectory(prefix="po_v243_srv_") as td:
            base = Path(td)
            srv = StudioServer(base / "data", port=0, enabled=False, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                # Isolate registry key so HTTP test never touches real Windows Startup!
                b.desktop_settings = DesktopSettingsStore(
                    base / "data" / "desktop_settings.json",
                    registry_subkey=r"Software\PolyOfficeTestRun_v243_http",
                )
                woke = []

                class _FakeHost:
                    _tray = None

                    def show_window(self):
                        woke.append("shown")
                        return {"ok": True, "action": "focused"}

                    def request_quit(self):
                        woke.append("quit")
                        b.closed = True
                        return {"ok": True, "quitting": True}

                b.desktop_host = _FakeHost()
                hdr = {"X-PolyOffice-Token": b.token, "Content-Type": "application/json"}

                # 1. GET & POST /api/desktop/settings
                with urlopen(Request(srv.base_url + "/api/desktop/settings", headers=hdr), timeout=5) as r:
                    st0 = json.loads(r.read().decode("utf-8"))
                self.assertIn("close_to_tray", st0)
                with urlopen(
                    Request(
                        srv.base_url + "/api/desktop/settings",
                        data=json.dumps({"close_to_tray": False}).encode("utf-8"),
                        headers=hdr,
                        method="POST",
                    ),
                    timeout=5,
                ) as r:
                    st1 = json.loads(r.read().decode("utf-8"))
                self.assertFalse(st1["close_to_tray"])

                # 2. Single-instance loopback wake via tray_instance.json
                write_instance_meta(base / "data", srv.port, b.wake_token)
                self.assertTrue(try_wake_existing_instance(base / "data"))
                self.assertEqual(woke, ["shown"])
                remove_instance_meta(base / "data")

                # 3. Wrong wake token must be rejected (401)
                with self.assertRaises(HTTPError) as herr:
                    urlopen(
                        Request(
                            srv.base_url + "/api/desktop/show",
                            data=b"{}",
                            headers={"Content-Type": "application/json", "X-PolyOffice-Wake": "wrong-token"},
                            method="POST",
                        ),
                        timeout=5,
                    )
                self.assertEqual(herr.exception.code, 401)

                # 4. POST /api/desktop/quit triggers host.request_quit
                with urlopen(
                    Request(srv.base_url + "/api/desktop/quit", data=b"{}", headers=hdr, method="POST"),
                    timeout=5,
                ) as r:
                    qres = json.loads(r.read().decode("utf-8"))
                self.assertTrue(qres.get("quitting"))
                time.sleep(0.1)
                self.assertIn("quit", woke)
            finally:
                srv.stop()

    def test_line_budgets_and_ui_controls_present(self):
        root = Path(__file__).resolve().parents[1]
        ws_lines = len((root / "polyoffice" / "web_server.py").read_text(encoding="utf-8").splitlines())
        app_lines = len((root / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8").splitlines())
        html = (root / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
        self.assertLess(ws_lines, 6000)
        self.assertLess(app_lines, 8200)
        self.assertIn("btnToggleCloseToTray", html)
        self.assertIn("btnToggleStartWithWindows", html)
        self.assertIn("btnDesktopQuit", html)


if __name__ == "__main__":
    unittest.main()
