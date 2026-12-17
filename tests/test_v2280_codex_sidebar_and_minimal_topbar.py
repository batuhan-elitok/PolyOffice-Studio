"""Tests for v2.28.0: Ultra-minimal topbar, soft 3-dot menu, built-in Global folder & Codex-style folder tree."""
from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from polyoffice.web_server import GLOBAL_PROJECT_NAME, StudioBackend, StudioServer


class TestV2280CodexSidebarAndMinimalTopbar(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.backend = StudioBackend(self.base, enabled=False)

    def tearDown(self):
        self.backend.close()
        self._tmp.cleanup()

    def test_global_folder_auto_defined_while_preserving_default_active_project(self):
        boot = self.backend.bootstrap()
        proj_names = [p["name"] for p in boot["projects"]]
        self.assertIn(GLOBAL_PROJECT_NAME, proj_names)
        self.assertEqual(boot["global_project"], GLOBAL_PROJECT_NAME)
        # Backward compatibility: default active_project still picks first non-Global project (SUBÜ ASIC)
        self.assertEqual(boot["active_project"], "SUBÜ ASIC")
        # project_chats contains every folder
        self.assertIn(GLOBAL_PROJECT_NAME, boot["project_chats"])
        self.assertIn("SUBÜ ASIC", boot["project_chats"])
        self.assertGreaterEqual(len(boot["project_chats"]["SUBÜ ASIC"]), 1)

    def test_create_folder_with_linked_path_and_nested_chats(self):
        repo_dir = self.base / "sample_repo"
        repo_dir.mkdir(parents=True, exist_ok=True)
        (repo_dir / "README.md").write_text("# Sample Repo\n", encoding="utf-8")

        srv = StudioServer(self.base / "srv_data", port=0, enabled=False)
        srv.start()
        try:
            def api(path: str, method: str = "GET", body: dict | None = None) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{srv.port}{path}",
                    method=method,
                    headers={
                        "X-PolyOffice-Token": srv.backend.token,
                        "Content-Type": "application/json",
                    },
                    data=json.dumps(body).encode("utf-8") if body is not None else None,
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            # 1. Create a brand-new folder linked to a PC folder (verifies str/dict fix on /api/projects!)
            created = api(
                "/api/projects",
                method="POST",
                body={"name": "DST Modlama", "linked_path": str(repo_dir)},
            )
            self.assertIn("DST Modlama", [p["name"] for p in created["projects"]])
            self.assertIn("DST Modlama", created["project_links"])
            self.assertIn("DST Modlama", created["project_chats"])

            # 2. Create an everyday chat inside Global + a project chat inside DST Modlama
            g_chat = api(
                "/api/chats",
                method="POST",
                body={"project": GLOBAL_PROJECT_NAME, "title": "Gündelik Plan", "mode": "chat"},
            )["chat"]
            d_chat = api(
                "/api/chats",
                method="POST",
                body={"project": "DST Modlama", "title": "Yeni HUD Fikri", "mode": "agent"},
            )["chat"]

            # 3. GET /api/chats?all=1 returns all folders with their nested chats
            all_res = api("/api/chats?all=1&project=DST%20Modlama")
            p_chats = all_res["project_chats"]
            self.assertIn(GLOBAL_PROJECT_NAME, p_chats)
            self.assertIn("DST Modlama", p_chats)
            self.assertTrue(any(c["id"] == g_chat["id"] and c["title"] == "Gündelik Plan" for c in p_chats[GLOBAL_PROJECT_NAME]))
            self.assertTrue(any(c["id"] == d_chat["id"] and c["title"] == "Yeni HUD Fikri" for c in p_chats["DST Modlama"]))
        finally:
            srv.stop()

    def test_distilled_brain_learning_in_global_folder_saves_as_global_scope(self):
        res = self.backend._apply_distilled_brain_learnings(
            [
                {
                    "title": "Gündelik Çalışma Tercihi",
                    "kind": "preference",
                    "content": "Kullanıcı gündelik sorularda kısa ve maddeli yanıt ister.",
                    "use_when": "Genel sohbetlerde yanıt formatlarken",
                }
            ],
            user_prompt="Gündelik sohbetlerde hep kısa maddeli yaz",
            project=GLOBAL_PROJECT_NAME,
            model="mock-v1",
        )
        self.assertGreaterEqual(res.get("captured", 0) + res.get("updated", 0), 1)
        touched_notes = res.get("notes") or []
        self.assertTrue(touched_notes, "Distilled note in Global folder should be saved")
        saved_note = self.backend.brain.get_note(touched_notes[0]["id"])
        self.assertEqual(saved_note["scope"], "global")
        self.assertEqual(saved_note["project"], "")
        self.assertIn("kısa ve maddeli", saved_note["content"])

    def test_project_chats_respects_allowed_projects_filter(self):
        projects = self.backend.office_actor.call(lambda o: o.projects())
        filtered = self.backend.all_project_chats(projects, active_project="SUBÜ ASIC", allowed_projects={"SUBÜ ASIC"})
        self.assertEqual(list(filtered.keys()), ["SUBÜ ASIC"])
        self.assertNotIn(GLOBAL_PROJECT_NAME, filtered)

    def test_minimal_topbar_and_codex_sidebar_markup(self):
        ui_dir = Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")

        # Top-left: only PolyOffice brand visible; projectSelect & globalStatusPill hidden
        self.assertIn('<span class="brand-name">PolyOffice</span>', html)
        self.assertIn('<select id="projectSelect" class="hidden"', html)
        self.assertIn('<button type="button" id="globalStatusPill" class="hidden"', html)
        self.assertNotIn('class="brand-badge"', html)
        self.assertNotIn('class="project-picker"', html)
        self.assertNotIn('Ara / Komut</span', html)

        # Top-right: magnifier icon button + soft 3-dot menu containing all controls
        self.assertIn('id="btnCmdPalette" class="icon-btn topbar-search-btn"', html)
        self.assertIn('id="btnTopbarMore"', html)
        self.assertIn('id="topbarMoreMenu"', html)
        more_idx = html.index('id="topbarMoreMenu"')
        for cid in (
            'id="btnToggleExplorer"',
            'id="btnToggleObserver"',
            'id="btnLinkProjectFolder"',
            'id="accessModeSelect"',
            'id="btnRemoteAccess"',
            'id="btnThemeCycle"',
            'id="langToggle"',
            'id="btnOpenHelp"',
        ):
            self.assertIn(cid, html[more_idx:], f"{cid} should live inside the soft 3-dot topbar menu")

        # Left sidebar: no Sohbetler/Hafıza/Dosyalar tab strip; Codex folder tree + New Folder button
        self.assertNotIn('id="leftSidebarTabs"', html)
        self.assertIn('id="btnNewProject" class="codex-sb-new-folder"', html)
        self.assertIn('class="chat-list codex-folder-tree"', html)


if __name__ == "__main__":
    unittest.main()
