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

    def test_06_verify_regressions_unicode_git_staged_diff_and_highlighter(self) -> None:
        from polyoffice.studio_git_ops import get_git_diff, get_git_status, run_git_action

        # 1. Unborn HEAD unstage + Turkish Unicode filename without octal escaping + staged diff accuracy
        with tempfile.TemporaryDirectory(prefix="po_v248_trgit_") as td:
            ws = pathlib.Path(td)
            subprocess.run(["git", "init", "-q"], cwd=str(ws), check=True)
            subprocess.run(["git", "config", "user.email", "test@polyoffice.local"], cwd=str(ws), check=True)
            subprocess.run(["git", "config", "user.name", "PolyOffice Test"], cwd=str(ws), check=True)

            tr_name = "türkçe_not_şığüöç.txt"
            (ws / tr_name).write_text("merhaba dünya\n", encoding="utf-8")
            st_pre = get_git_status(ws)
            self.assertIn(tr_name, [f["path"] for f in st_pre["files"]])

            # Stage and unstage on unborn HEAD (0 commits) must succeed cleanly
            run_git_action(ws, {"action": "stage", "path": tr_name})
            run_git_action(ws, {"action": "unstage", "path": tr_name})

            # Initial commit, then modify + stage tracked file and verify diff shows real -/+ hunk (not /dev/null)
            (ws / "cfg.py").write_text("VER = '1.0'\n", encoding="utf-8")
            subprocess.run(["git", "add", "cfg.py"], cwd=str(ws), check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(ws), check=True)

            (ws / "cfg.py").write_text("VER = '2.48.0'\n", encoding="utf-8")
            run_git_action(ws, {"action": "stage", "path": "cfg.py"})
            d_staged = get_git_diff(ws, "cfg.py", staged=False)
            self.assertTrue(d_staged["ok"])
            self.assertTrue(d_staged["staged"])
            self.assertIn("-VER = '1.0'", d_staged["diff"])
            self.assertIn("+VER = '2.48.0'", d_staged["diff"])
            self.assertNotIn("--- /dev/null", d_staged["diff"])

            # Worktree creation keeps .polyoffice_worktrees excluded in .git/info/exclude
            run_git_action(ws, {"action": "worktree_create", "branch": "feat/wt-clean"})
            excl = (ws / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn(".polyoffice_worktrees/", excl)
            run_git_action(ws, {"action": "worktree_remove", "name": "feat-wt-clean"})

        # 2. Verify DELETE /api/search is not exposed (was dead duplicate in do_DELETE)
        with tempfile.TemporaryDirectory(prefix="po_v248_del_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": server.base_url}
                st_del, _ = _req(f"{server.base_url}/api/search?q=test", method="DELETE", headers=hdrs)
                self.assertEqual(st_del, 404)
            finally:
                server.stop()

        # 3. Verify prompt_canvas.js syntax highlighter never corrupts URLs (//) or hex (#) inside strings
        import shutil
        if shutil.which("node"):
            js_path = (REPO_ROOT / "polyoffice" / "web_ui" / "prompt_canvas.js").as_posix()
            script = (
                "const fs=require('fs');"
                f"const src=fs.readFileSync({json.dumps(js_path)},'utf8');"
                "const m=src.match(/function escHtml[\\s\\S]*?function detectCodeLang/);"
                "if(!m) process.exit(2);"
                "eval(m[0].replace(/function detectCodeLang$/,''));"
                "const out=highlightCodeHtml('URL = \"https://api.example.com/v1//check\"\\nHEX = \"#ff00aa\"\\n# real comment','python');"
                "if(out.includes('HL1')||out.includes('po-hl-cmt\">//')||out.includes('po-hl-cmt\">#ff00aa')){"
                "  console.error('CORRUPTED:', out); process.exit(1);"
                "}"
                "if(!out.includes('po-hl-str')||!out.includes('po-hl-cmt\"># real comment')){"
                "  console.error('MISSING:', out); process.exit(1);"
                "}"
            )
            r = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)

    def test_07_verify_r2_hardening_binary_git_media_ssrf_and_lang_highlight(self) -> None:
        import shutil
        from polyoffice.media_tool import find_media_binaries, run_media_action
        from polyoffice.plugin_loader import DropInPluginRegistry, _PluginSSRFRedirectHandler
        from polyoffice.studio_git_ops import get_git_diff, get_git_status

        # 1. Unborn HEAD branch name resolved + untracked binary file diff does not dump raw NUL/mojibake
        with tempfile.TemporaryDirectory(prefix="po_v248_r2git_") as td:
            ws = pathlib.Path(td)
            subprocess.run(["git", "init", "-q"], cwd=str(ws), check=True)
            st0 = get_git_status(ws)
            self.assertTrue(bool(st0["branch"]))

            (ws / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd" * 8)
            d_bin = get_git_diff(ws, "preview.png")
            self.assertTrue(d_bin["ok"])
            self.assertNotIn("\x00", d_bin["diff"])
            self.assertNotIn("\ufffd", d_bin["diff"])
            self.assertIn("binary", d_bin["diff"].lower())

        # 2. Media tool: trim rejects end_sec <= start_sec, extract_frame preserves at_sec=0
        bins = find_media_binaries()
        if bins["ffmpeg"]:
            with tempfile.TemporaryDirectory(prefix="po_v248_r2med_") as td:
                ws = pathlib.Path(td)
                r_demo = run_media_action(ws, "generate_demo_av", {"duration_sec": 2, "output": "media/d.mp4"})
                self.assertTrue(r_demo["ok"], r_demo)
                r_bad = run_media_action(ws, "trim", {"input": "media/d.mp4", "start_sec": 1.5, "end_sec": 0.5})
                self.assertFalse(r_bad["ok"])
                r_f0 = run_media_action(ws, "extract_frame", {"input": "media/d.mp4", "at_sec": 0})
                self.assertTrue(r_f0["ok"], r_f0)

        # 3. Plugin loader survives bad timeout_sec JSON + redirect handler blocks SSRF redirect
        with tempfile.TemporaryDirectory(prefix="po_v248_r2plug_") as td:
            reg = DropInPluginRegistry(pathlib.Path(td))
            (pathlib.Path(td) / "plugins").mkdir(parents=True, exist_ok=True)
            (pathlib.Path(td) / "plugins" / "bad_to.json").write_text(
                json.dumps({"id": "bad_to", "name": "BadTO", "runner": "http_json", "url": "https://example.com/ok", "timeout_sec": "oops"}),
                encoding="utf-8",
            )
            found = reg.discover()
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["timeout_sec"], 20)

            redir = _PluginSSRFRedirectHandler(initial_url="https://example.com/hook")
            with self.assertRaises(ValueError):
                redir.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data/")
            with self.assertRaises(ValueError):
                redir.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1:8080/internal")
            with self.assertRaises(ValueError):
                redir.redirect_request(None, None, 302, "Found", {}, "http://10.0.0.1/admin")

        # 4. Language-aware syntax highlighter handles Python //, JS --/#, CSS #hex/var(--x), HTML attr with <!-- -->
        if shutil.which("node"):
            js_path = (REPO_ROOT / "polyoffice" / "web_ui" / "prompt_canvas.js").as_posix()
            script = (
                "const fs=require('fs');"
                f"const src=fs.readFileSync({json.dumps(js_path)},'utf8');"
                "const m=src.match(/function escHtml[\\s\\S]*?function detectCodeLang/);"
                "eval(m[0].replace(/function detectCodeLang$/,''));"
                "const checks=["
                "  ['py //', highlightCodeHtml('x = total // 2 + 1', 'python')],"
                "  ['js --', highlightCodeHtml('for (let i = 10; i > 0; i--) { sum += i; }', 'js')],"
                "  ['js #priv', highlightCodeHtml('class A { #secret = 1; }', 'js')],"
                "  ['css', highlightCodeHtml('body { color: #ff00aa; background: var(--bg-main); }', 'css')],"
                "  ['html attr', highlightCodeHtml('<div title=\"<!-- not cmt -->\">ok</div>', 'html')]"
                "];"
                "for(const [name, out] of checks){"
                "  if(out.includes('po-hl-cmt') || out.includes('HL0')){"
                "    console.error('FAIL', name, out); process.exit(1);"
                "  }"
                "}"
                "if(!highlightCodeHtml('SELECT 1 -- sql cmt', 'sql').includes('po-hl-cmt')) process.exit(2);"
                "if(!highlightCodeHtml('<!-- real --><div>ok</div>', 'html').includes('po-hl-cmt')) process.exit(3);"
            )
            r = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
