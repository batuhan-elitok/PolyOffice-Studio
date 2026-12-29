"""Tests for v2.29.0: Unified live arch canvas, nested sub-folders, context-aware menus & frameless shell."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from polyoffice.desktop_launcher import DesktopWindowController
from polyoffice.web_server import GLOBAL_PROJECT_NAME, StudioBackend, StudioServer


class TestV2290Upgrades(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.backend = StudioBackend(self.base, enabled=False)

    def tearDown(self):
        self.backend.close()
        self._tmp.cleanup()

    def test_nested_subfolders_hierarchy_cycle_guard_and_move(self):
        srv = StudioServer(self.base / "srv_nest", port=0, enabled=False)
        srv.start()
        try:
            def api(path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{srv.port}{path}",
                    method=method,
                    headers={
                        "X-PolyOffice-Token": srv.backend.token,
                        "Content-Type": "application/json",
                    },
                    data=json.dumps(body).encode("utf-8") if body is not None else None,
                )
                try:
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as err:
                    return err.code, json.loads(err.read().decode("utf-8"))

            # 1. Create subfolder inside Workspace, then a grandchild inside it!
            st1, r1 = api("/api/projects", "POST", {"name": "Donanım", "parent": "Workspace"})
            self.assertEqual(st1, 200)
            self.assertEqual(r1["project_parents"].get("Donanım"), "Workspace")

            st2, r2 = api("/api/projects", "POST", {"name": "RTL", "parent": "Donanım"})
            self.assertEqual(st2, 200)
            self.assertEqual(r2["project_parents"].get("RTL"), "Donanım")

            # 2. Prevent cyclic move (Workspace cannot be moved under its own descendant RTL)
            st_cyc, _ = api("/api/projects/move", "POST", {"project": "Workspace", "parent": "RTL"})
            self.assertEqual(st_cyc, 400)

            # 3. Prevent Global from being nested under another folder
            st_glob, _ = api("/api/projects/move", "POST", {"project": GLOBAL_PROJECT_NAME, "parent": "Workspace"})
            self.assertEqual(st_glob, 400)

            # 4. Move RTL cleanly back to root
            st_mv, r_mv = api("/api/projects/move", "POST", {"project": "RTL", "parent": ""})
            self.assertEqual(st_mv, 200)
            self.assertNotIn("RTL", r_mv["project_parents"])
            self.assertEqual(r_mv["project_parents"].get("Donanım"), "Workspace")

            # 5. Bootstrap includes project_parents & window status
            st_b, boot = api("/api/bootstrap")
            self.assertEqual(st_b, 200)
            self.assertEqual(boot["project_parents"].get("Donanım"), "Workspace")
            self.assertIn("window", boot)
            self.assertFalse(boot["window"]["frameless"])

            # 6. Non-existent parent rejected cleanly before creating orphan folder
            st_bad, _ = api("/api/projects", "POST", {"name": "OrphanProj", "parent": "DoesNotExist"})
            self.assertEqual(st_bad, 400)
            proj_names = [p["name"] for p in srv.backend.office_actor.call(lambda o: o.projects())]
            self.assertNotIn("OrphanProj", proj_names)
        finally:
            srv.stop()

    def test_frameless_window_controller_opt_out_and_safe_defaults(self):
        ctrl = DesktopWindowController(proc=None)
        self.assertEqual(ctrl.status(), {"frameless": False, "maximized": False})
        self.assertFalse(ctrl.attach_async())
        self.assertEqual(ctrl.handle_action("minimize")["ok"], False)
        with patch.dict(os.environ, {"POLYOFFICE_NATIVE_FRAME": "1"}, clear=False):
            ctrl2 = DesktopWindowController(proc=object())
            self.assertFalse(ctrl2.attach_async())

    def test_ui_markup_unified_canvas_clean_chat_header_and_window_controls(self):
        ui_dir = Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        manifest = json.loads((ui_dir / "manifest.json").read_text(encoding="utf-8"))

        # Manifest supports window-controls-overlay
        self.assertIn("window-controls-overlay", manifest.get("display_override", []))

        # Frameless custom window controls exist in topbar
        self.assertIn('id="windowControls"', html)
        self.assertIn('id="btnWinMin"', html)
        self.assertIn('id="btnWinMax"', html)
        self.assertIn('id="btnWinClose"', html)

        # Chat header right pills (Karşılaştır, 2. Beyin, Durum) removed from .chat-ws-header
        self.assertNotIn('class="chat-ws-head-right"', html)
        self.assertNotIn('id="btnToggleHeaderMeta"', html)
        self.assertNotIn('id="btnOpenBrainQuick"', html)
        # Compare models moved cleanly inside the 3-dot topbar menu
        self.assertIn('id="btnCompareModels"', html)
        self.assertGreater(html.index('id="btnCompareModels"'), html.index('id="topbarMoreMenu"'))

        # Unified Architecture Canvas: no Akış Grafiği / Kart Editörü split!
        self.assertNotIn('id="archViewToggle"', html)
        self.assertNotIn('id="archCardsView"', html)
        self.assertIn('id="archFlowCanvas"', html)
        self.assertIn('id="btnArchRunQuick"', html)

        # Crisp SVG upload & microphone buttons (no blurry system emojis) + no textarea resize grip
        attach_slice = html[html.index('id="btnAttachFile"'):html.index('id="btnAttachFile"') + 500]
        voice_slice = html[html.index('id="btnVoiceInput"'):html.index('id="btnVoiceInput"') + 500]
        self.assertIn("<svg", attach_slice)
        self.assertNotIn("📎", attach_slice)
        self.assertIn("<svg", voice_slice)
        self.assertNotIn("🎙", voice_slice)
        css = "\n".join((ui_dir / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        self.assertIn("resize: none !important;", css)


if __name__ == "__main__":
    unittest.main()
