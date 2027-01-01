"""v2.48.0 comprehensive tests: Git Diff/Branch/Worktree API, Plugins CRUD UI, Media API,
Hybrid Semantic 2nd Brain (RRF), Event-Driven Automations, Update Checker, and Offline Voice."""

from __future__ import annotations

import base64
import json
import pathlib
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice.brain_embeddings import cosine_similarity, rrf_blend, upsert_note_embedding
from polyoffice.media_tool import find_media_binaries
from polyoffice.scheduler import AutomationScheduler
from polyoffice.second_brain import SecondBrain
from polyoffice.updater import check_for_updates, is_newer_version, parse_semver
from polyoffice.voice_transcriber import transcribe_audio_bytes
from polyoffice.web_server import StudioServer

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _req(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw}


class TestV2480FullRoadmapUpgrades(unittest.TestCase):
    def test_01_git_status_diff_stage_commit_branch_worktree_and_guards(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v248_git_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}
                ws = server.backend.workspace.root("Workspace")
                ws.mkdir(parents=True, exist_ok=True)

                # Non-repo returns is_repo=False cleanly
                st0, d0 = _req(f"{base}/api/git/status?project=Workspace", headers=hdrs)
                self.assertEqual(st0, 200)
                self.assertFalse(d0["is_repo"])

                # Initialize a real git repo in workspace
                subprocess.run(["git", "init", "-q"], cwd=str(ws), check=True)
                subprocess.run(["git", "config", "user.email", "test@polyoffice.local"], cwd=str(ws), check=True)
                subprocess.run(["git", "config", "user.name", "PolyOffice Test"], cwd=str(ws), check=True)
                (ws / "hello.py").write_text("print('v1')\n", encoding="utf-8")
                subprocess.run(["git", "add", "hello.py"], cwd=str(ws), check=True)
                subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(ws), check=True)

                # Modify tracked file & create untracked file
                (ws / "hello.py").write_text("print('v2')\n", encoding="utf-8")
                (ws / "new_file.txt").write_text("merhaba\n", encoding="utf-8")

                st1, d1 = _req(f"{base}/api/git/status?project=Workspace", headers=hdrs)
                self.assertEqual(st1, 200)
                self.assertTrue(d1["is_repo"])
                paths = {f["path"] for f in d1["files"]}
                self.assertIn("hello.py", paths)
                self.assertIn("new_file.txt", paths)

                # Diff endpoint returns unified +/- lines
                st_diff, d_diff = _req(f"{base}/api/git/diff?project=Workspace&path=hello.py", headers=hdrs)
                self.assertEqual(st_diff, 200)
                self.assertIn("-print('v1')", d_diff["diff"])
                self.assertIn("+print('v2')", d_diff["diff"])

                # Path traversal & bad branch must fail with 400
                st_bad_p, _ = _req(f"{base}/api/git/diff?project=Workspace&path=../../Windows/win.ini", headers=hdrs)
                self.assertEqual(st_bad_p, 400)
                st_bad_b, _ = _req(
                    f"{base}/api/git/action",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "action": "create_branch", "branch": "--evil"},
                )
                self.assertEqual(st_bad_b, 400)

                # Stage & commit + branch + worktree create/remove
                st_cm, d_cm = _req(
                    f"{base}/api/git/action",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "action": "commit", "message": "feat: update hello", "stage_all": True},
                )
                self.assertEqual(st_cm, 200)
                self.assertEqual(d_cm["status"]["files"], [])

                st_br, d_br = _req(
                    f"{base}/api/git/action",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "action": "create_branch", "branch": "feat/demo-ui"},
                )
                self.assertEqual(st_br, 200)
                self.assertEqual(d_br["status"]["branch"], "feat/demo-ui")

                st_wt, _ = _req(
                    f"{base}/api/git/action",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "action": "worktree_create", "branch": "feat/wt-test"},
                )
                self.assertEqual(st_wt, 200)
                st_wtr, _ = _req(
                    f"{base}/api/git/action",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "action": "worktree_remove", "name": "feat-wt-test"},
                )
                self.assertEqual(st_wtr, 200)
            finally:
                server.stop()

    def test_02_plugins_crud_api_ssrf_and_default_disabled(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v248_plug_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}

                # SSRF cloud metadata URL must be rejected
                st_ssrf, _ = _req(
                    f"{base}/api/plugins",
                    method="POST",
                    headers=hdrs,
                    body={"id": "bad_ssrf", "name": "Bad", "runner": "http_json", "url": "http://169.254.169.254/latest"},
                )
                self.assertEqual(st_ssrf, 400)

                # Valid command_template plugin starts disabled -> toggle on -> delete
                st_cr, d_cr = _req(
                    f"{base}/api/plugins",
                    method="POST",
                    headers=hdrs,
                    body={"id": "demo_echo", "name": "Demo Echo", "runner": "command_template", "argv": ["python", "-c", "print('ok')"]},
                )
                self.assertEqual(st_cr, 200)
                self.assertFalse(d_cr["plugin"]["enabled"])

                st_tg, d_tg = _req(
                    f"{base}/api/plugins/demo_echo/toggle",
                    method="POST",
                    headers=hdrs,
                    body={"enabled": True},
                )
                self.assertEqual(st_tg, 200)
                self.assertTrue(d_tg["plugin"]["enabled"])

                st_del, d_del = _req(f"{base}/api/plugins/demo_echo", method="DELETE", headers=hdrs)
                self.assertEqual(st_del, 200)
                self.assertEqual(d_del["deleted"], "demo_echo")
            finally:
                server.stop()

    def test_03_hybrid_semantic_second_brain_rrf_and_graceful_fallback(self) -> None:
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0, places=4)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0, places=4)
        blended = rrf_blend(["a", "b"], [("c", 0.92), ("a", 0.85)])
        self.assertEqual(blended[0], "a")
        self.assertIn("c", blended)

        with tempfile.TemporaryDirectory(prefix="po_v248_brain_") as td:
            brain = SecondBrain(pathlib.Path(td) / "vault")
            try:
                n1 = brain.create_note(
                    title="Akustik Gitar Mastering Standardı",
                    content="Instagram Reels için -14 LUFS ses seviyesi ve yüksek geçiren filtre kullanılır.",
                    scope="global",
                    para="resources",
                )
                n2 = brain.create_note(
                    title="Python Paketleme Notu",
                    content="Saf stdlib kullan, dış pip bağımlılığı ekleme.",
                    scope="global",
                    para="resources",
                )
                # Store synthetic semantic vectors so synonym query ("müzik ses miksajı") matches n1 semantically
                with brain._lock:
                    upsert_note_embedding(brain.db, n1["slug"], n1["content"], [0.95, 0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0], "test-embed")
                    upsert_note_embedding(brain.db, n2["slug"], n2["content"], [0.0, 0.0, 0.98, 0.02, 0.0, 0.0, 0.0, 0.0], "test-embed")
                    brain.db.commit()

                hits = brain.hybrid_search(
                    "müzik ses miksajı",
                    limit=5,
                    query_vector=[0.96, 0.04, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                )
                self.assertTrue(hits)
                self.assertEqual(hits[0]["slug"], n1["slug"])
            finally:
                brain.close()

    def test_04_event_driven_automations_webhook_and_file_change(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v248_evauto_") as td:
            root = pathlib.Path(td)
            ws = root / "ws"
            ws.mkdir()
            watched = ws / "notes.txt"
            watched.write_text("v1", encoding="utf-8")

            ran: list[str] = []
            sched = AutomationScheduler(
                root / "automations.json",
                lambda job: (ran.append(job["id"]), {"ok": True, "summary": "ok"})[1],
            )
            sched._workspace_resolver = lambda _p: ws

            # Reject path traversal in event_filter
            with self.assertRaises(ValueError):
                sched.create_job({"name": "Bad", "schedule_type": "on_file_change", "event_filter": "../secret", "prompt": "x"})

            # Webhook trigger
            wh = sched.create_job({"name": "PR Trigger", "schedule_type": "on_webhook", "event_filter": "pull_request", "prompt": "Özetle"})
            sched.toggle_job(wh["id"], True)
            self.assertEqual(sched.trigger_event("webhook", {"event": "ping"}, async_run=False), [])
            fired = sched.trigger_event("webhook", {"event": "pull_request", "pr": 9}, async_run=False)
            self.assertEqual(fired, [wh["id"]])

            # File change trigger
            fc = sched.create_job({"name": "File Watch", "schedule_type": "on_file_change", "event_filter": "notes.txt", "prompt": "Kontrol"})
            sched.toggle_job(fc["id"], True)
            # First check seeds baseline mtime -> False
            self.assertFalse(sched.is_due(sched._jobs[fc["id"]]))
            time.sleep(0.05)
            watched.write_text("v2 updated", encoding="utf-8")
            os_ts = watched.stat().st_mtime + 2.0
            import os
            os.utime(watched, (os_ts, os_ts))
            self.assertTrue(sched.is_due(sched._jobs[fc["id"]]))

    def test_05_updater_media_api_voice_fallback_and_packaging_files(self) -> None:
        self.assertEqual(parse_semver("v2.48.0"), (2, 48, 0))
        self.assertTrue(is_newer_version("2.49.0", "2.48.0"))
        self.assertFalse(is_newer_version("2.48.0", "2.48.0"))
        self.assertTrue(is_newer_version("2.48.0", "2.48.0-dev.1"))

        with tempfile.TemporaryDirectory(prefix="po_v248_upd_") as td:
            cache = pathlib.Path(td) / "upd.json"
            off = check_for_updates(cache, offline=True)
            self.assertTrue(off["ok"])
            self.assertTrue(off["offline"])
            self.assertEqual(off["current_version"], __version__)

        # Voice transcriber handles empty & oversized safely
        r_empty = transcribe_audio_bytes(b"")
        self.assertFalse(r_empty["ok"])
        r_big = transcribe_audio_bytes(b"x" * (13 * 1024 * 1024))
        self.assertFalse(r_big["ok"])

        with tempfile.TemporaryDirectory(prefix="po_v248_med_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}
                st_c, d_c = _req(f"{base}/api/media/capabilities", headers=hdrs)
                self.assertEqual(st_c, 200)
                self.assertIn("media", d_c)
                self.assertIn("voice_stt", d_c)

                st_u, d_u = _req(f"{base}/api/update/check?offline=1", headers=hdrs)
                self.assertEqual(st_u, 200)
                self.assertTrue(d_u["offline"])

                st_v, d_v = _req(
                    f"{base}/api/voice/transcribe",
                    method="POST",
                    headers=hdrs,
                    body={"audio_base64": base64.b64encode(b"").decode("ascii")},
                )
                self.assertEqual(st_v, 200)
                self.assertFalse(d_v["ok"])

                if find_media_binaries().get("ffmpeg"):
                    st_m, d_m = _req(
                        f"{base}/api/media/run",
                        method="POST",
                        headers=hdrs,
                        body={"project": "Workspace", "action": "generate_demo_av"},
                    )
                    self.assertEqual(st_m, 200)
                    self.assertTrue(d_m["ok"])
                    self.assertTrue(d_m.get("workspace_path"))
            finally:
                server.stop()

        # Verify cross-platform launcher, Windows installer script & UI script tags
        self.assertTrue((REPO_ROOT / "scripts" / "start_polyoffice.sh").is_file())
        self.assertTrue((REPO_ROOT / "scripts" / "polyoffice_installer.iss").is_file())
        html = (REPO_ROOT / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
        for asset in ("plugins_view.js", "git_panel_view.js", "media_studio_view.js", "voice_recorder.js"):
            self.assertIn(asset, html)
