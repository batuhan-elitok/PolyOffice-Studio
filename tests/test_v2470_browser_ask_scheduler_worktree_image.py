"""v2.47.0 /verify normal + extreme tests: headless CDP browser, ask_question, scheduler, git_worktree, generate_image & JSON repair."""

from __future__ import annotations

import http.server
import json
import os
import pathlib
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from polyoffice.agent_runtime import AgentToolRegistry, _parse_tool_json_object
from polyoffice.browser_tool import run_browser_verify, validate_browser_url
from polyoffice.image_gen_tool import generate_image_asset
from polyoffice.providers.base import ProviderKind, TurnRequest, TurnResult
from polyoffice.scheduler import AutomationScheduler
from polyoffice.web_server import StudioServer

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class _DemoPageHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):
        if self.path == "/missing-404.png":
            self.send_response(404)
            self.end_headers()
            return
        html = """<!doctype html>
<html><head><meta charset="utf-8"><title>PolyOffice Verify Page</title></head>
<body>
  <h1 id="hdr">Initial Title</h1>
  <input id="inp" value="" />
  <button id="go" onclick="document.getElementById('hdr').textContent='Clicked:'+document.getElementById('inp').value; console.error('VERIFY_CONSOLE_ERR');">Go</button>
  <img src="/missing-404.png" alt="broken" />
  <audio id="sfx" muted></audio>
  <div style="width:1600px;height:20px;">wide</div>
</body></html>""".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)


class TestV2470ParityCapabilities(unittest.TestCase):
    def test_01_browser_verify_ssrf_guards_and_real_headless_cdp(self) -> None:
        # Extreme/adversarial SSRF & scheme rejections
        for bad in (
            "",
            "file:///C:/Windows/win.ini",
            "javascript:alert(1)",
            "http://169.254.169.254/latest/meta-data",
            "http://192.168.1.10/admin",
            "http://10.0.0.1/",
            "http://internal.local/",
            "https://" + "a" * 2100 + ".com",
        ):
            ok, reason = validate_browser_url(bad)
            self.assertFalse(ok, f"Should have blocked URL: {bad}")
            self.assertTrue(reason)

        self.assertTrue(validate_browser_url("http://127.0.0.1:8080/")[0])
        self.assertTrue(validate_browser_url("http://localhost:3000/app")[0])

        # Real local HTTP page + real headless Edge/Chrome CDP test
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoPageHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory(prefix="po_cdp_") as td:
                shot = pathlib.Path(td) / "verify.png"
                res = run_browser_verify(
                    f"http://127.0.0.1:{port}/",
                    actions=[
                        {"type": "fill", "selector": "#inp", "value": "OK42"},
                        {"type": "click", "selector": "#go"},
                        {"type": "wait", "ms": 200},
                    ],
                    viewport_width=1024,
                    viewport_height=700,
                    screenshot_path=shot,
                    timeout_sec=25.0,
                )
                if not res.get("ok") and "bulunamadı" in str(res.get("error", "")):
                    self.skipTest("No Chrome/Edge installed in this runner")
                self.assertTrue(res.get("ok"), f"Headless browser verify failed: {res}")
                self.assertEqual(res.get("title"), "PolyOffice Verify Page")
                self.assertIn("Clicked:OK42", res.get("visible_text", ""))
                self.assertGreater(res.get("overflow_x_px", 0), 0)
                self.assertTrue(any("VERIFY_CONSOLE_ERR" in e for e in (res.get("console_errors") or [])))
                self.assertTrue(any(e.get("status") == 404 for e in (res.get("network_errors") or [])))
                self.assertTrue(len(res.get("media_elements") or []) >= 1)
                self.assertTrue(shot.exists())
                png_bytes = shot.read_bytes()
                self.assertGreater(len(png_bytes), 1000)
                self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_02_agent_json_repair_and_generate_image_normal_and_extreme(self) -> None:
        # Smart quotes + trailing comma + markdown fence inside <<<TOOL_CALL>>>
        broken = '```json\n{\u201ctool\u201d: \u201cws_list\u201d, \u201cargs\u201d: {"path": "",},}\n```'
        parsed = _parse_tool_json_object(broken)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["tool"], "ws_list")

        with tempfile.TemporaryDirectory(prefix="po_img_") as td:
            out_dir = pathlib.Path(td)
            # Extreme invalid prompts
            self.assertFalse(generate_image_asset("", out_dir)["ok"])
            self.assertFalse(generate_image_asset("x" * 2500, out_dir)["ok"])
            # Normal + XSS payload escaping in SVG
            res = generate_image_asset(
                "Manager -> Antigravity -> Diff -> Undo",
                out_dir,
                title="<script>alert(1)</script> Mimari",
                style="diagram",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["provider"], "local_svg_studio")
            svg_txt = pathlib.Path(res["path"]).read_text(encoding="utf-8")
            self.assertNotIn("<script>", svg_txt)
            self.assertIn("&lt;script&gt;", svg_txt)
            ET.fromstring(svg_txt)  # Must be strict valid XML

    def test_03_git_worktree_isolated_lifecycle_and_traversal_block(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_wt_") as td:
            server = StudioServer(pathlib.Path(td) / "studio", port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                repo = server.backend.workspace.root("Workspace")
                repo.mkdir(parents=True, exist_ok=True)
                kw = {"cwd": str(repo), "check": True, "capture_output": True, "text": True}
                subprocess.run(["git", "init", "-b", "main"], **kw)
                subprocess.run(["git", "config", "user.name", "Test"], **kw)
                subprocess.run(["git", "config", "user.email", "test@example.com"], **kw)
                (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
                subprocess.run(["git", "add", "app.py"], **kw)
                subprocess.run(["git", "commit", "-m", "init"], **kw)

                tools: AgentToolRegistry = server.backend.agent_tools
                kw_exec = {"run_id": "r1", "model": "mock-coder", "account_label": "Mock"}
                # Extreme invalid branch & traversal checks
                ok_bad1, _, _ = tools.execute("git_worktree", {"action": "create", "branch": "--evil"}, project="Workspace", **kw_exec)
                self.assertFalse(ok_bad1)
                ok_bad2, _, _ = tools.execute("git_worktree", {"action": "create", "branch": "feat/a..b"}, project="Workspace", **kw_exec)
                self.assertFalse(ok_bad2)
                ok_bad3, _, _ = tools.execute("git_worktree", {"action": "remove", "name": "../../Windows"}, project="Workspace", **kw_exec)
                self.assertFalse(ok_bad3)

                # Normal create -> list -> diff -> remove
                ok_c, res_c, _ = tools.execute("git_worktree", {"action": "create", "branch": "feat/iso-exp"}, project="Workspace", **kw_exec)
                self.assertTrue(ok_c, res_c)
                self.assertTrue(pathlib.Path(res_c["worktree_path"]).exists())

                ok_l, res_l, _ = tools.execute("git_worktree", {"action": "list"}, project="Workspace", **kw_exec)
                self.assertTrue(ok_l)
                self.assertIn("feat/iso-exp", res_l["stdout"])

                ok_r, res_r, _ = tools.execute("git_worktree", {"action": "remove", "name": "feat-iso-exp"}, project="Workspace", **kw_exec)
                self.assertTrue(ok_r, res_r)
                self.assertFalse(pathlib.Path(res_c["worktree_path"]).exists())
            finally:
                server.stop()

    def test_04_scheduler_api_normal_extreme_and_ask_question_e2e_resume(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_sched_ask_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            base = server.base_url
            token = server.backend.token
            hdrs = {
                "X-PolyOffice-Token": token,
                "Origin": base,
                "Content-Type": "application/json",
            }
            try:
                # 1. Scheduler extreme invalid inputs -> 400
                for bad_body in (
                    {"name": "", "prompt": "hi", "schedule_type": "interval_min", "interval_min": 60},
                    {"name": "Bad IV", "prompt": "hi", "schedule_type": "interval_min", "interval_min": 1},
                    {"name": "Bad Time", "prompt": "hi", "schedule_type": "daily_hhmm", "hhmm": "29:99"},
                    {"name": "Bad Mode", "prompt": "hi", "schedule_type": "daily_hhmm", "hhmm": "09:00", "mode": "shell"},
                ):
                    req = urllib.request.Request(
                        f"{base}/api/automations",
                        data=json.dumps(bad_body).encode("utf-8"),
                        headers=hdrs,
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req, timeout=5)
                    self.assertEqual(ctx.exception.code, 400)

                # 2. Scheduler normal create (starts disabled) -> toggle -> run_now -> delete
                req_cr = urllib.request.Request(
                    f"{base}/api/automations",
                    data=json.dumps({
                        "name": "Günlük 2. Beyin Kontrolü",
                        "schedule_type": "daily_hhmm",
                        "hhmm": "11:45",
                        "mode": "brain_sync",
                        "prompt": "",
                        "project": "Workspace",
                    }).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(req_cr, timeout=5) as resp:
                    cr = json.loads(resp.read().decode("utf-8"))
                aid = cr["automation"]["id"]
                self.assertFalse(cr["automation"]["enabled"])

                req_tg = urllib.request.Request(f"{base}/api/automations/{aid}/toggle", data=b"{}", headers=hdrs, method="POST")
                with urllib.request.urlopen(req_tg, timeout=5) as resp:
                    tg = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(tg["automation"]["enabled"])

                req_run = urllib.request.Request(f"{base}/api/automations/{aid}/run", data=json.dumps({"async": False}).encode("utf-8"), headers=hdrs, method="POST")
                with urllib.request.urlopen(req_run, timeout=10) as resp:
                    rn = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(rn["result"]["ok"])

                req_del = urllib.request.Request(f"{base}/api/automations/{aid}", headers=hdrs, method="DELETE")
                with urllib.request.urlopen(req_del, timeout=5) as resp:
                    dl = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(dl["deleted"], aid)

                # 3. ask_question full E2E pause -> answer -> resume
                chat_res = server.backend.create_chat({"project": "Workspace", "title": "AskCard E2E", "mode": "agent"})
                chat = chat_res.get("chat") if isinstance(chat_res, dict) and "chat" in chat_res else chat_res
                cid = chat["id"]

                turns = {"n": 0, "prompts": []}
                orig_exec = server.backend.registry.execute_turn

                def fake_exec(req: TurnRequest, *args, **kwargs) -> TurnResult:
                    turns["n"] += 1
                    turns["prompts"].append(req.prompt)
                    if turns["n"] == 1:
                        return TurnResult(
                            text='<<<TOOL_CALL>>>\n{"tool":"ask_question","args":{"questions":[{"question":"Hangi veritabanı?","options":["SQLite","PostgreSQL"],"multi":false}]}}\n<<<END_TOOL_CALL>>>',
                            model="mock-coder",
                            usage={},
                            session_id=None,
                            provider_kind=ProviderKind.MOCK,
                        )
                    return TurnResult(
                        text="Seçimin işlendi: SQLite ile devam edildi.",
                        model="mock-coder",
                        usage={},
                        session_id=None,
                        provider_kind=ProviderKind.MOCK,
                    )

                server.backend.registry.execute_turn = fake_exec
                try:
                    server.backend.run_agent_message(
                        cid,
                        {"project": "Workspace", "content": "Mimariyi kuralım", "account_id": "mock-local", "model": "mock-coder", "confirmed": True},
                    )
                    deadline = time.monotonic() + 5.0
                    paused_msg = None
                    while time.monotonic() < deadline:
                        ch_now = server.backend.get_chat(cid, "Workspace")
                        for m in ch_now["messages"]:
                            if m.get("role") == "assistant" and (m.get("meta") or {}).get("pending_questions"):
                                paused_msg = m
                                break
                        if paused_msg and cid not in server.backend.chat_cancels:
                            break
                        time.sleep(0.05)
                    self.assertIsNotNone(paused_msg, "Agent should pause with pending_questions")
                    self.assertTrue((paused_msg["meta"] or {}).get("agent_paused"))
                    self.assertEqual(paused_msg["meta"]["pending_questions"][0]["options"], ["SQLite", "PostgreSQL"])

                    # Submit user's selection via HTTP /api/chats/<cid>/agent/answer
                    req_ans = urllib.request.Request(
                        f"{base}/api/chats/{cid}/agent/answer",
                        data=json.dumps({
                            "project": "Workspace",
                            "message_id": paused_msg["id"],
                            "answers": [{"question": "Hangi veritabanı?", "answer": "SQLite"}],
                            "confirmed": True,
                        }).encode("utf-8"),
                        headers=hdrs,
                        method="POST",
                    )
                    with urllib.request.urlopen(req_ans, timeout=5) as resp:
                        ans_res = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(ans_res.get("resumed") or ans_res.get("run_id"))

                    deadline2 = time.monotonic() + 5.0
                    final_asst = None
                    while time.monotonic() < deadline2:
                        ch_now = server.backend.get_chat(cid, "Workspace")
                        assts = [m for m in ch_now["messages"] if m.get("role") == "assistant"]
                        if len(assts) >= 2:
                            final_asst = assts[-1]
                            break
                        time.sleep(0.05)
                    self.assertIsNotNone(final_asst)
                    self.assertIn("SQLite", final_asst["content"])
                    self.assertTrue(any("SQLite" in p for p in turns["prompts"][1:]))
                finally:
                    server.backend.registry.execute_turn = orig_exec
            finally:
                server.stop()

    def test_05_ask_card_xss_escape_and_lan_automation_block(self) -> None:
        # Verify ask_card.js escapes HTML/XSS payloads cleanly in Node
        js_path = pathlib.Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui" / "ask_card.js"
        node_code = (
            "const fs=require('fs'), vm=require('vm');"
            "const sandbox={window:{}, document:{}};"
            f"vm.runInNewContext(fs.readFileSync({json.dumps(str(js_path))},'utf8'), sandbox);"
            "const html = sandbox.window.POAskCard.renderCardHtml('m1', [{"
            "  question: '<script>alert(1)</script> Hangi dil?',"
            "  options: ['<b>Python</b>', 'Rust'],"
            "  multi: true"
            "}]);"
            "if (html.includes('<script>') || html.includes('<b>Python</b>')) process.exit(2);"
            "if (!html.includes('&lt;script&gt;') || !html.includes('type=\"checkbox\"')) process.exit(3);"
            "console.log('ASK_CARD_XSS_OK');"
        )
        proc = subprocess.run(["node", "-e", node_code], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout} stderr={proc.stderr}")
        self.assertIn("ASK_CARD_XSS_OK", proc.stdout)

        # Verify LAN mode blocks mutating /api/automations
        from polyoffice.http_handler import _is_lan_route_allowed
        self.assertFalse(_is_lan_route_allowed("POST", "/api/automations"))
        self.assertFalse(_is_lan_route_allowed("DELETE", "/api/automations/abc"))
        self.assertFalse(_is_lan_route_allowed("POST", "/api/automations/abc/run"))


if __name__ == "__main__":
    unittest.main()
