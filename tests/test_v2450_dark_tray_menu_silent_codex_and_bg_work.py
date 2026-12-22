"""v2.45.0-dev.1 — Custom Dark Tray Menu, Zero-MCP Silent Codex Probes, Background-Safe Close & Modular web_server."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from polyoffice import __version__
from polyoffice import codex_probe, selfdev
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.cli_runtime import CONFIG as CODEX_SAFE_CONFIG
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter, WarmAntigravitySessionPool
from polyoffice.providers.codex_cli import CodexCliAdapter
from polyoffice.providers.gemini_cli import GeminiCliAdapter
from polyoffice.studio_realtime import run_live_quota_refresh
from polyoffice.web_server import StudioBackend, StudioServer
from polyoffice.windows_tray import (
    DesktopTrayHost,
    WindowsSystemTray,
    _DarkTrayPopupMenu,
    build_tray_menu_items,
    default_icon_path,
)


class _DummySession:
    def __init__(self, name: str) -> None:
        self.name = name
        self.closed = False

    def is_usable(self) -> bool:
        return not self.closed

    def close(self) -> None:
        self.closed = True


class TestV2450TraySilentCodexAndBgWork(unittest.TestCase):
    def test_tray_tooltip_clean_and_custom_dark_menu_model(self):
        tray = WindowsSystemTray()
        self.assertEqual(tray.tooltip, "PolyOffice Studio")
        self.assertNotIn("Açmak için tıkla", tray.tooltip)

        idle_menu = build_tray_menu_items({"close_to_tray": True, "start_with_windows": False}, {"active_count": 0})
        self.assertEqual(idle_menu["title"], "PolyOffice Studio")
        self.assertFalse(idle_menu["busy"])
        self.assertIn("hazır", idle_menu["subtitle"].lower())
        labels = [it.get("label") for it in idle_menu["items"] if it.get("label")]
        self.assertEqual(
            labels,
            ["PolyOffice'i Aç", "Kapatınca Tepsiye Küçült", "Windows ile Başlat", "Çıkış (Tamamen Kapat)"],
        )

        busy_menu = build_tray_menu_items({"close_to_tray": True, "start_with_windows": True}, {"active_count": 2})
        self.assertTrue(busy_menu["busy"])
        self.assertIn("2 aktif görev", busy_menu["subtitle"])

        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.windll.kernel32
            k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            k32.GetModuleHandleW.restype = wintypes.HINSTANCE
            hinst = k32.GetModuleHandleW(None)
            popup = _DarkTrayPopupMenu(hinstance=hinst, hicon=0, on_command=lambda _c: None)
            try:
                # Repeated consecutive opens MUST never break cached Win32 struct bindings or render hollow
                for n in (1, 2, 3):
                    hwnd = popup.show(
                        300,
                        300,
                        settings={"close_to_tray": True, "start_with_windows": n == 3},
                        active_work={"active_count": n - 1},
                    )
                    self.assertGreater(hwnd, 0)
            finally:
                popup.cleanup_class()

    def test_codex_probe_and_safe_config_disable_external_mcp_and_notify(self):
        self.assertIn("mcp_servers={}", CODEX_SAFE_CONFIG)
        self.assertIn("notify=[]", CODEX_SAFE_CONFIG)

        captured: list[list[str]] = []

        @contextmanager
        def _fake_stdio(args, cwd, env, client_type, **kw):
            captured.append(list(args))
            yield object()

        with patch.object(codex_probe, "stdio_server", _fake_stdio):
            with tempfile.TemporaryDirectory(prefix="po_v245_cp_") as td:
                with codex_probe.server("codex.exe", td, None):
                    pass

        self.assertEqual(len(captured), 1)
        argv = captured[0]
        self.assertIn("mcp_servers={}", argv)
        self.assertIn("features.plugins=false", argv)
        self.assertIn("features.apps=false", argv)
        self.assertIn("notify=[]", argv)

    def test_quota_refresh_deduplicates_identical_cli_profiles_and_skips_gemini_spawn(self):
        gem_called = []
        gem = GeminiCliAdapter(subcmd_runner=lambda *a, **kw: (gem_called.append(a) or (0, "")))
        acc_g = AccountProfile(id="gem-1", kind=ProviderKind.GEMINI_CLI, label="Gemini", billing_mode=BillingMode.SUBSCRIPTION_CLI)
        self.assertEqual(gem.refresh_usage_only(acc_g), [])
        self.assertEqual(gem_called, [])

        # Two enabled Antigravity accounts sharing the same profile_dir -> probe runs ONCE
        agy_calls = []

        class _FakeAgy:
            def refresh_usage_only(self, acc):
                agy_calls.append(acc.id)
                return [{"bucket": "Gemini", "window": "5h", "remaining": "91%", "reset_at": ""}]

        class _FakeReg:
            _adapters = {ProviderKind.ANTIGRAVITY_CLI: _FakeAgy(), ProviderKind.GEMINI_CLI: gem}

        class _FakeSSE:
            def publish(self, *a, **kw):
                pass

        class _FakeBackend:
            enabled = True
            _lock = threading.RLock()
            _quota_refresh_inflight = False
            _last_quota_refresh_ts = 0.0
            health_cache: dict = {}
            registry = _FakeReg()
            sse = _FakeSSE()
            budget = None

            def _network_mode(self):
                return "default"

            def all_accounts(self):
                return [
                    AccountProfile(id="agy-a", kind=ProviderKind.ANTIGRAVITY_CLI, label="A", billing_mode=BillingMode.SUBSCRIPTION_CLI),
                    AccountProfile(id="agy-b", kind=ProviderKind.ANTIGRAVITY_CLI, label="B", billing_mode=BillingMode.SUBSCRIPTION_CLI),
                    acc_g,
                ]

            def serialize_account(self, acc):
                return {
                    "id": acc.id,
                    "label": acc.label,
                    "bound_email": "",
                    "kind": acc.kind.value,
                    "is_paid_api": False,
                    "today": {},
                    "max_daily_calls": 0,
                    "max_daily_usd": 0.0,
                }

        bk = _FakeBackend()
        snap = run_live_quota_refresh(bk, {}, force=True, publish=False)
        self.assertEqual(len(agy_calls), 1)
        self.assertEqual(len(bk.health_cache["agy-a"]["usage"]), 1)
        self.assertEqual(len(bk.health_cache["agy-b"]["usage"]), 1)
        self.assertGreaterEqual(len(snap["accounts"]), 2)

    def test_idle_only_warm_session_cleanup_never_interrupts_active_background_work(self):
        pool = WarmAntigravitySessionPool(max_sessions=3)
        s_busy = _DummySession("busy")
        s_idle = _DummySession("idle")
        a1, _ = pool.acquire("k-busy", ("acc", "m"), lambda: s_busy)
        a2, _ = pool.acquire("k-idle", ("acc", "m"), lambda: s_idle)
        pool.release("k-idle", a2)

        pool.close_all(only_idle=True)
        self.assertTrue(s_idle.closed)
        self.assertFalse(s_busy.closed)  # active background turn MUST remain alive!
        pool.close_all(only_idle=False)
        self.assertTrue(s_busy.closed)

        # Codex warm pool parity
        codex_ad = CodexCliAdapter()
        cs_busy = _DummySession("c-busy")
        cs_idle = _DummySession("c-idle")
        codex_ad._warm_entries["busy"] = {"sig": ("a", "m"), "session": cs_busy, "in_use": True, "last_used": 0.0}
        codex_ad._warm_entries["idle"] = {"sig": ("a", "m"), "session": cs_idle, "in_use": False, "last_used": 0.0}
        codex_ad.close_warm_sessions(only_idle=True)
        self.assertTrue(cs_idle.closed)
        self.assertFalse(cs_busy.closed)
        codex_ad.close_warm_sessions(only_idle=False)
        self.assertTrue(cs_busy.closed)

    def test_backend_active_work_summary_and_tray_host_preserves_running_jobs(self):
        with tempfile.TemporaryDirectory(prefix="po_v245_srv_") as td:
            srv = StudioServer(Path(td), port=0, enabled=False)
            try:
                self.assertEqual(srv.backend.active_work_summary()["active_count"], 0)
                srv.backend.chat_cancels["c-1"] = threading.Event()
                srv.backend.job_cancels["j-1"] = threading.Event()
                summary = srv.backend.active_work_summary()
                self.assertEqual(summary["active_count"], 2)
                self.assertEqual(summary["chats"], 1)
                self.assertEqual(summary["jobs"], 1)

                host = DesktopTrayHost(srv, Path(td), start_hidden=True)
                self.assertEqual(host._active_work_summary()["active_count"], 2)
                host._trimmed_idle = False
                host._trim_idle_resources()
                # Must defer working-set trim while background work is still running!
                self.assertFalse(host._trimmed_idle)

                srv.backend.chat_cancels.clear()
                srv.backend.job_cancels.clear()
                host._trim_idle_resources()
                self.assertTrue(host._trimmed_idle)
            finally:
                srv.stop()

    def test_web_server_modularization_trust_root_and_architecture_docs(self):
        repo = Path(__file__).resolve().parents[1]
        ws_lines = len((repo / "polyoffice" / "web_server.py").read_text(encoding="utf-8").splitlines())
        self.assertLess(ws_lines, 5000, f"web_server.py expected < 5000 lines after modular split, got {ws_lines}")
        self.assertTrue((repo / "polyoffice" / "studio_brain_ops.py").is_file())
        self.assertIn("studio_brain_ops.py", selfdev.TRUST_ROOT)
        self.assertTrue(hasattr(StudioBackend, "brain_list"))
        self.assertTrue(hasattr(StudioBackend, "list_skills"))
        self.assertTrue(hasattr(StudioBackend, "active_work_summary"))
        arch = (repo / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertIn("v2.45.0", arch)
        for mod in ("windows_tray.py", "studio_brain_ops.py", "brain_mcp_server.py", "remote_access.py"):
            self.assertIn(mod, arch)
        self.assertEqual(__version__, "2.45.0-dev.1")
        self.assertTrue(default_icon_path().is_file())


if __name__ == "__main__":
    unittest.main()
