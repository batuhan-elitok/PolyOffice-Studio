"""v2.32.0 Verification Suite:
1. Drag-and-Drop Chat Move (`/api/chats/<id>/move`) & Folder Move (`/api/projects/move`)
2. Folder Lifecycle Management (`/api/projects/rename`, `/api/projects/delete`) preserving 2nd Brain & external PC folders
3. Structured Multi-Agent Team Handoff Compression (`polyoffice.team_handoff` + `orchestrator.py`) — >= 50% savings
4. Native WebView2 Runtime Detection & `pywebview` Bridge (`desktop_launcher.py`)
5. Frontend Modular Split (`arch_canvas.js`, `sidebar_tree.js`, `context_menu.js`) & Auto-Grow Textarea
6. Active GitHub Actions CI workflow (`.github/workflows/ci.yml`)
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polyoffice.budget_guard import ExecutionConsent
from polyoffice.desktop_launcher import PyWebViewWindowBridge, detect_webview2_runtime
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.team_handoff import build_compact_upstream_handoffs, compress_handoff_text
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


def _api_post(base_url: str, token: str, path: str, payload: dict) -> tuple[int, dict]:
    req = Request(
        base_url + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"X-PolyOffice-Token": token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class TestV2320Upgrades(unittest.TestCase):
    def test_folder_rename_delete_and_chat_move_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ext_dir = td_path / "real_pc_codebase"
            ext_dir.mkdir()
            sentinel_file = ext_dir / "keep_me.txt"
            sentinel_file.write_text("do not delete user files!", encoding="utf-8")

            srv = StudioServer(td_path / "profile", port=0, enabled=False)
            srv.start(background_discovery=False)
            try:
                tok = srv.backend.token
                # Create Parent -> Child nested folder structure and link real PC folder to Parent
                st, _ = _api_post(srv.base_url, tok, "/api/projects", {"name": "OyunMotoru", "linked_path": str(ext_dir)})
                self.assertEqual(st, 200)
                st, _ = _api_post(srv.base_url, tok, "/api/projects", {"name": "Grafik", "parent": "OyunMotoru"})
                self.assertEqual(st, 200)

                # Add a project-scoped 2nd Brain note + a chat inside OyunMotoru
                srv.backend.brain.create_note(
                    title="OyunMotoru Render Karari",
                    content="Vulkan pipeline kullanilacak.",
                    para="projects",
                    scope="project",
                    project="OyunMotoru",
                )
                ch = srv.backend.memory.create_chat("OyunMotoru", title="Shader Tartismasi", mode="chat")
                srv.backend.memory.add_message(ch["id"], project="OyunMotoru", role="user", content="Merhaba shader")

                # 1. Drag-and-drop move chat from OyunMotoru -> Global
                st, mv = _api_post(
                    srv.base_url,
                    tok,
                    f"/api/chats/{ch['id']}/move",
                    {"from_project": "OyunMotoru", "to_project": "Global"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(mv["chat"]["project"], "Global")
                self.assertEqual(len(mv["chat"]["messages"]), 1)
                self.assertTrue(any(c["id"] == ch["id"] for c in mv["project_chats"]["Global"]))

                # Move it back to OyunMotoru to verify rename migrates chats too
                st, _ = _api_post(
                    srv.base_url,
                    tok,
                    f"/api/chats/{ch['id']}/move",
                    {"from_project": "Global", "to_project": "OyunMotoru"},
                )
                self.assertEqual(st, 200)

                # 2. Rename OyunMotoru -> MotorV2 (must preserve child hierarchy, chats, link & 2nd Brain notes)
                st, ren = _api_post(
                    srv.base_url,
                    tok,
                    "/api/projects/rename",
                    {"old_name": "OyunMotoru", "new_name": "MotorV2"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(ren["project_parents"].get("Grafik"), "MotorV2")
                self.assertEqual(Path(ren["project_links"]["MotorV2"]).resolve(), ext_dir.resolve())
                self.assertTrue(any(c["id"] == ch["id"] for c in ren["project_chats"]["MotorV2"]))
                notes_after = srv.backend.brain.list_notes(project="MotorV2")
                self.assertTrue(any(n["title"] == "OyunMotoru Render Karari" and n["project"] == "MotorV2" for n in notes_after))

                # Global cannot be renamed or deleted
                st_g1, _ = _api_post(srv.base_url, tok, "/api/projects/rename", {"old_name": "Global", "new_name": "Genel"})
                self.assertEqual(st_g1, 400)
                st_g2, _ = _api_post(srv.base_url, tok, "/api/projects/delete", {"name": "Global"})
                self.assertEqual(st_g2, 400)

                # 3. Delete MotorV2: Grafik must be promoted cleanly to root, external PC folder MUST remain untouched!
                st, dele = _api_post(srv.base_url, tok, "/api/projects/delete", {"name": "MotorV2"})
                self.assertEqual(st, 200)
                self.assertNotIn("Grafik", dele["project_parents"])
                self.assertTrue(any(p["name"] == "Grafik" for p in dele["projects"]))
                self.assertFalse(any(p["name"] == "MotorV2" for p in dele["projects"]))
                self.assertTrue(sentinel_file.is_file())
                self.assertEqual(sentinel_file.read_text(encoding="utf-8"), "do not delete user files!")
            finally:
                srv.stop()

    def test_structured_team_handoff_compression_saves_tokens_and_preserves_signal(self):
        verbose_code = "\n".join(
            [
                "def calculate_physics_step(dt, entities):",
                "    # verbose body line",
                *[f"    x_{i} = dt * {i} + 0.001" for i in range(45)],
                "    return entities",
            ]
        )
        raw_answer = (
            "<thinking>uzun ic dusunce metni " + ("bla " * 300) + "</thinking>\n"
            "## Mimari Kararlar\n"
            "- Ana dosya: `polyoffice/team_handoff.py` olusturuldu.\n"
            "- Kritik karar: API gecikmesi 120ms altinda tutulacak.\n"
            "====================================\n"
            + ("Bu aciklama metni tekrarlanan dolgu paragrafidir ve sadece laf kalabaligi uretir. " * 40)
            + "\n<<<FILE: src/engine/physics.py>>>\n"
            + verbose_code
            + "\n<<<END_FILE>>>\n"
            + "```python\n"
            + verbose_code
            + "\n```\n"
        )
        res_saver = compress_handoff_text(raw_answer, kind="worker", token_mode="saver")
        self.assertTrue(res_saver["compressed"])
        self.assertGreater(res_saver["saved_chars"], int(res_saver["raw_chars"] * 0.55))
        self.assertNotIn("<thinking>", res_saver["text"])
        self.assertIn("polyoffice/team_handoff.py", res_saver["text"])
        self.assertIn("src/engine/physics.py", res_saver["text"])
        self.assertIn("calculate_physics_step", res_saver["text"])

        # Verify MultiAgentOrchestrator uses compact handoff packet + reports handoff_compression telemetry
        with tempfile.TemporaryDirectory() as td:
            reg = ProviderRegistry(Path(td) / "accounts.json")
            orch = MultiAgentOrchestrator(Path(td) / "orch.sqlite", reg)
            try:
                team = [
                    AgentBinding("mgr", "Yonetici", "Manager", "mock-local", "mock-pro", "medium"),
                    AgentBinding("dev", "Gelistirici", "Developer", "mock-local", "mock-coder", "medium"),
                    AgentBinding("qa", "Test Uzmani", "QA", "mock-local", "mock-pro", "medium"),
                ]
                jid = orch.create_job(
                    "TestProj",
                    "Motoru yaz ve dogrula",
                    team,
                    prebuilt_tasks=[
                        {"id": "t1", "agent": "dev", "task": "Kodu yaz", "depends_on": []},
                        {"id": "t2", "agent": "qa", "task": "Incele", "depends_on": ["t1"]},
                    ],
                    tool_config={"token_mode": "saver"},
                )
                with orch.tx():
                    orch.db.execute(
                        "UPDATE dag_node SET state='completed', answer=? WHERE job_id=? AND node_id='t1'",
                        (raw_answer, jid),
                    )
                nodes_list = orch.nodes(jid)
                nodes = {n["node_id"]: n for n in nodes_list}
                _, prompt_json = orch._build_context(orch.get_job(jid), nodes["t2"], team, nodes_list)
                packet = json.loads(prompt_json)
                self.assertIn("handoff_compression", packet)
                self.assertGreaterEqual(packet["handoff_compression"]["saved_pct"], 50.0)
                self.assertIn("src/engine/physics.py", packet["upstream"][0]["answer"])
            finally:
                orch.close()

    def test_webview2_detection_and_bridge(self):
        info = detect_webview2_runtime()
        self.assertIn("runtime_installed", info)
        self.assertIn("pywebview_installed", info)
        self.assertIn(info["mode"], ("webview2", "chromium_app"))
        bridge = PyWebViewWindowBridge()
        st = bridge.status()
        self.assertTrue(st["frameless"])
        self.assertEqual(st["shell"], "webview2")

        with tempfile.TemporaryDirectory() as td:
            srv = StudioServer(Path(td) / "profile", port=0, enabled=False)
            try:
                boot = srv.backend.bootstrap()
                self.assertIn("webview2", boot["window"])
            finally:
                srv.stop()

    def test_frontend_modular_split_syntax_and_ci_workflow(self):
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        for mod in ("arch_canvas.js", "sidebar_tree.js", "context_menu.js"):
            p = WEB_UI / mod
            self.assertTrue(p.is_file(), f"Missing extracted JS module: {mod}")
            self.assertIn(f"/assets/{mod}", html)
            chk = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"JS syntax failed for {mod}: {chk.stderr}")

        # Verify app.js was meaningfully slimmed down by extraction
        app_lines = len((WEB_UI / "app.js").read_text(encoding="utf-8").splitlines())
        self.assertLess(app_lines, 11_300)

        # Verify auto-grow textarea wiring + DnD + folder rename/delete hooks exist
        sidebar_js = (WEB_UI / "sidebar_tree.js").read_text(encoding="utf-8")
        self.assertIn("/api/chats/${encodeURIComponent(chatId)}/move", sidebar_js)
        self.assertIn("/api/projects/rename", sidebar_js)
        self.assertIn("/api/projects/delete", sidebar_js)
        arch_js = (WEB_UI / "arch_canvas.js").read_text(encoding="utf-8")
        self.assertIn("toggleSpecialistHandoff", arch_js)
        self.assertNotIn('class="arch-wire-tag-g"', arch_js)
        ctx_js = (WEB_UI / "context_menu.js").read_text(encoding="utf-8")
        self.assertIn("openRenameFolderModal", ctx_js)
        self.assertIn("openDeleteFolderModal", ctx_js)

        # Active GitHub Actions workflow (or synced template) covers JS syntax + unittest + portable ZIP
        ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        if not ci_path.is_file():
            ci_path = REPO_ROOT / "docs" / "ci.workflow.yml"
        self.assertTrue(ci_path.is_file(), "CI workflow file is missing")
        ci_txt = ci_path.read_text(encoding="utf-8")
        self.assertIn("node --check", ci_txt)
        self.assertIn("unittest discover", ci_txt)
        self.assertIn("build_portable_zip.ps1", ci_txt)


if __name__ == "__main__":
    unittest.main()
