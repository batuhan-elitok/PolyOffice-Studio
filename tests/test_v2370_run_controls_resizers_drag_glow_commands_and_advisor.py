"""v2.37.0 Verification Suite:
1. Advisor live snapshot includes per-node status, live tool steps, stream tails & elapsed time.
2. Team node runner propagates cancellation (`stopped_reason='cancelled'` / `cancel_event`) as
   `ProviderCancelledError` immediately so stopping a team halts remaining waves cleanly.
3. Shared slash commands accept Turkish diacritics & uppercase (`/Kisa`, `/kısa`, `/jüri`) and
   `bootstrap()['shared_commands']` dynamically merges custom 2nd Brain commands.
4. Frameless window `start_drag` unmaximizes cleanly under cursor (`ratio_x`).
5. Frontend composer run controls, draggable pane resizers, observer `/` autocomplete & stop button,
   and in-place 1s arch telemetry updates (`tickArchLiveTelemetry`) with zero DOM teardown.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import time
import unittest

from polyoffice.desktop_launcher import PyWebViewWindowBridge
from polyoffice.orchestrator import AgentBinding
from polyoffice.providers.base import ProviderCancelledError
from polyoffice.shared_commands import list_shared_commands, parse_chain
from polyoffice.web_server import StudioBackend

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class _FakeWebViewWindow:
    def __init__(self) -> None:
        self.width = 1200
        self.height = 800
        self.x = 0
        self.y = 0
        self.restored = False

    def restore(self) -> None:
        self.restored = True

    def move(self, x: int, y: int) -> None:
        self.x = x
        self.y = y


class TestV2370LiveUxAdvisorCommandsAndControls(unittest.TestCase):
    def test_advisor_snapshot_exposes_live_node_steps_and_stream_tail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            be = StudioBackend(Path(td), enabled=False)
            try:
                boot = be.bootstrap()
                proj = boot["active_project"]
                # Create a synthetic DAG job with a running "Gemini Carbon" node
                agents = [
                    AgentBinding(
                        id="a-mgr",
                        name="Yönetici AI",
                        role="Manager",
                        department="Management",
                        account_id="mock-local",
                        model="gemini-4-neon-high",
                        effort="high",
                        skills=[],
                    ),
                    AgentBinding(
                        id="a-carbon",
                        name="RTL Doğrulama Uzmanı",
                        role="QA",
                        department="Quality",
                        account_id="mock-local",
                        model="gemini-4-carbon-high",
                        effort="high",
                        skills=[],
                    ),
                ]
                tasks = [{"id": "t1", "agent": "a-carbon", "title": "Keccak core RTL", "task": "keccak_f1600_core.v yaz", "depends_on": []}]
                jid = be.orchestrator.create_job(proj, "Kuantum dirençli PQC Verilog çekirdeği", agents, prebuilt_tasks=tasks)
                now = int(time.time()) - 95
                with be.orchestrator.tx():
                    be.orchestrator.db.execute("UPDATE dag_job SET state='running' WHERE id=?", (jid,))
                    be.orchestrator.db.execute(
                        "UPDATE dag_node SET state='running', started_at=?, usage=? WHERE job_id=? AND node_id='t1'",
                        (now, '{"input_tokens": 42000, "output_tokens": 8500}', jid),
                    )
                be.job_cancels[jid] = threading.Event()
                be.job_node_steps[jid] = {
                    "t1": [
                        {
                            "step": 3,
                            "tool": "ws_write",
                            "focus": "keccak_f1600_core.v dosyasını yazıyor",
                            "ok": True,
                            "summary": "248 satır yazıldı",
                            "duration_ms": 142,
                        }
                    ]
                }
                be.stream_buffers[jid] = [
                    {"job_id": jid, "node_id": "t1", "agent_name": "RTL Doğrulama Uzmanı", "kind": "focus", "detail": "Icarus Verilog simülasyonu çalıştırıyor"},
                    {"job_id": jid, "node_id": "t1", "agent_name": "RTL Doğrulama Uzmanı", "kind": "text_delta", "text": "RC ROM modülü doğrulandı, round testine geçiliyor."},
                ]

                snap = be._build_observer_project_snapshot(proj, include_files=False, use_brain=False)
                self.assertIn("Canlı Çalışan İşlemler & Ajan Adımları (Anlık)", snap)
                self.assertIn("gemini-4-carbon-high", snap)
                self.assertIn("durum=running", snap)
                self.assertIn("keccak_f1600_core.v dosyasını yazıyor", snap)
                self.assertIn("Icarus Verilog simülasyonu çalıştırıyor", snap)
                self.assertIn("RC ROM modülü doğrulandı", snap)
            finally:
                be.close()

    def test_turkish_case_slash_commands_and_bootstrap_brain_merge(self) -> None:
        cmds, rest = parse_chain("/Kısa 2 /jüri 5 Mimariyi değerlendir")
        self.assertEqual(cmds, {"kisa": "2", "juri": "5"})
        self.assertEqual(rest, "Mimariyi değerlendir")

        cmds2, rest2 = parse_chain("/Kisa 3 özetle")
        self.assertEqual(cmds2, {"kisa": "3"})
        self.assertEqual(rest2, "özetle")

        with tempfile.TemporaryDirectory() as td:
            be = StudioBackend(Path(td), enabled=False)
            try:
                be.brain.create_note(
                    title="Özel Komutlarım",
                    content="| /hizliozet | Tek paragraf yönetici özeti üret |\n",
                    scope="global",
                    para="areas",
                    tags=["komut", "slash-command"],
                )
                merged = list_shared_commands(be.brain)
                names = {c["cmd"] for c in merged}
                self.assertIn("/kisa", names)
                self.assertIn("/juri", names)
                self.assertIn("/hizliozet", names)
                boot = be.bootstrap()
                boot_cmds = {c["cmd"] for c in boot.get("shared_commands") or []}
                self.assertIn("/kisa", boot_cmds)
                self.assertIn("/hizliozet", boot_cmds)
            finally:
                be.close()

    def test_webview2_start_drag_unmaximizes_under_cursor(self) -> None:
        bridge = PyWebViewWindowBridge()
        win = _FakeWebViewWindow()
        bridge.bind(win)
        st = bridge.start_drag(x=960, y=28, ratio_x=0.5)
        self.assertTrue(win.restored)
        self.assertFalse(st["maximized"])
        self.assertEqual(win.x, 360)  # 960 - 1200 * 0.5
        self.assertEqual(win.y, 6)    # 28 - 22

    def test_team_node_runner_raises_cancelled_when_cancel_event_set(self) -> None:
        ws_src = (
            (REPO_ROOT / "polyoffice" / "web_server.py").read_text(encoding="utf-8")
            + "\n"
            + (REPO_ROOT / "polyoffice" / "studio_brain_ops.py").read_text(encoding="utf-8")
        )
        self.assertIn('if cancel_event.is_set() or res.stopped_reason == "cancelled":', ws_src)
        self.assertIn('raise ProviderCancelledError("Görev kullanıcı tarafından durduruldu.")', ws_src)

    def test_frontend_run_controls_resizers_smooth_glow_and_observer_slash(self) -> None:
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        css = "\n".join((WEB_UI / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        app = (WEB_UI / "app.js").read_text(encoding="utf-8")
        arch = (WEB_UI / "arch_canvas.js").read_text(encoding="utf-8")
        obs = (WEB_UI / "live_observer_view.js").read_text(encoding="utf-8")

        # Composer running spinner + Pause & Finish buttons
        self.assertIn('id="composerRunStatus"', html)
        self.assertIn("activeRunningTeamJobId", app)
        self.assertIn("composerRunStatus", app)

        # Draggable pane resizers
        self.assertIn('id="resizerLeft"', html)
        self.assertIn('id="resizerRight"', html)
        self.assertIn("initPaneResizers", app)
        self.assertIn(".pane-resizer", css)

        # Smooth arch glow: 1s tick updates telemetry in-place, never destroys DOM
        self.assertIn("function tickArchLiveTelemetry()", arch)
        self.assertIn("tickArchLiveTelemetry();", arch)
        self.assertIn("data-telem-node=", arch)
        self.assertIn("animation: archNodeGlow 2.8s ease-in-out infinite;", css)

        # Topbar unmaximize-on-drag
        self.assertIn("action: 'start_drag'", app)

        # Turkish-tolerant & observer slash autocomplete + observer stop button
        self.assertIn("foldTrCmd", app)
        self.assertIn('id="observerSuggestPopover"', html)
        self.assertIn('id="btnObserverStop"', html)
        self.assertIn("btnObserverStop", obs)


if __name__ == "__main__":
    unittest.main()
