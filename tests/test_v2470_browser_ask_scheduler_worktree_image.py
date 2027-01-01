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
import urllib.parse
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

                # 1b. Boundary: interval_min=0 must be rejected (400), while interval_minutes=5 alias works
                req_zero = urllib.request.Request(
                    f"{base}/api/automations",
                    data=json.dumps({"name": "Sıfır", "schedule_type": "interval_min", "interval_min": 0, "prompt": "x"}).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_z:
                    urllib.request.urlopen(req_zero, timeout=5)
                self.assertEqual(ctx_z.exception.code, 400)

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

    def test_06_multimodal_browser_feedback_loop_and_raw_preview_endpoint(self) -> None:
        from polyoffice.agent_runtime import parse_tool_calls
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DemoPageHandler)
        demo_port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory(prefix="po_mm_fb_") as td:
                server = StudioServer(pathlib.Path(td), port=0, enabled=False)
                server.start(background_discovery=False)
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}
                try:
                    chat_res = server.backend.create_chat({"project": "Workspace", "title": "Visual Loop", "mode": "agent"})
                    cid = (chat_res.get("chat") or chat_res)["id"]
                    seen_reqs: list[TurnRequest] = []
                    orig_exec = server.backend.registry.execute_turn

                    def fake_exec(req: TurnRequest, *a, **kw) -> TurnResult:
                        seen_reqs.append(req)
                        if len(seen_reqs) == 1:
                            return TurnResult(
                                text='<<<TOOL_CALL>>>\n' + json.dumps({
                                    "tool": "browser_verify",
                                    "args": {"url": f"http://127.0.0.1:{demo_port}/", "viewport_width": 800, "viewport_height": 600},
                                }) + '\n<<<END_TOOL_CALL>>>',
                                model="mock-coder",
                                usage={},
                                session_id=None,
                                provider_kind=ProviderKind.MOCK,
                            )
                        return TurnResult(
                            text="Ekran görüntüsü incelendi ve doğrulandı.",
                            model="mock-coder",
                            usage={},
                            session_id=None,
                            provider_kind=ProviderKind.MOCK,
                        )

                    server.backend.registry.execute_turn = fake_exec
                    try:
                        server.backend.run_agent_message(
                            cid,
                            {"project": "Workspace", "content": "Sayfayı aç ve görsel kontrol et", "account_id": "mock-local", "model": "mock-coder", "confirmed": True},
                        )
                        deadline = time.monotonic() + 25.0
                        asst = None
                        while time.monotonic() < deadline:
                            ch = server.backend.get_chat(cid, "Workspace")
                            assts = [m for m in ch["messages"] if m.get("role") == "assistant"]
                            if assts and cid not in server.backend.chat_cancels:
                                asst = assts[-1]
                                break
                            time.sleep(0.1)
                        self.assertIsNotNone(asst)
                        self.assertGreaterEqual(len(seen_reqs), 2)
                        step0 = (asst["meta"].get("agent_steps") or [{}])[0]
                        if not step0.get("ok") and "bulunamadı" in str(step0.get("summary", "")):
                            self.skipTest("No Chrome/Edge installed in this runner")
                        # Turn 2 MUST automatically receive the PNG screenshot in TurnRequest.attachments!
                        self.assertTrue(len(seen_reqs[1].attachments) >= 1, "Turn 2 should carry PNG visual feedback")
                        self.assertEqual(seen_reqs[1].attachments[0]["mime"], "image/png")
                        self.assertTrue(seen_reqs[1].attachments[0]["data_b64"])

                        # /api/files/raw must serve the screenshot safely with nosniff and reject traversal
                        prev_rel = step0.get("preview_path") or step0.get("workspace_path")
                        self.assertTrue(prev_rel)
                        req_raw = urllib.request.Request(
                            f"{base}/api/files/raw?project=Workspace&path={urllib.parse.quote(prev_rel)}",
                            headers=hdrs,
                        )
                        with urllib.request.urlopen(req_raw, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                            self.assertTrue(resp.read(8).startswith(b"\x89PNG"))

                        # Traversal must be blocked (400/403)
                        req_bad = urllib.request.Request(
                            f"{base}/api/files/raw?project=Workspace&path=../../Windows/win.ini",
                            headers=hdrs,
                        )
                        with self.assertRaises(urllib.error.HTTPError) as ctx:
                            urllib.request.urlopen(req_bad, timeout=5)
                        self.assertIn(ctx.exception.code, (400, 403))

                        # SVG preview must carry sandbox CSP
                        gen_dir = server.backend.workspace.root("Workspace") / "generated_images"
                        gen_dir.mkdir(parents=True, exist_ok=True)
                        (gen_dir / "sample.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>', encoding="utf-8")
                        req_svg = urllib.request.Request(
                            f"{base}/api/files/raw?project=Workspace&path=generated_images/sample.svg",
                            headers=hdrs,
                        )
                        with urllib.request.urlopen(req_svg, timeout=5) as resp:
                            self.assertEqual(resp.status, 200)
                            self.assertIn("sandbox", resp.headers.get("Content-Security-Policy", ""))
                    finally:
                        server.backend.registry.execute_turn = orig_exec
                finally:
                    server.stop()
        finally:
            srv.shutdown()
            srv.server_close()

    def test_07_native_json_function_calling_adapters_and_5min_scheduler(self) -> None:
        import io
        from polyoffice.agent_runtime import parse_tool_calls
        from polyoffice.budget_guard import AccountProfile, BillingMode
        from polyoffice.providers.api_adapters import GeminiApiAdapter, OpenAiCompatAdapter

        captured_bodies: list[dict] = []

        class _FakeResp:
            def __init__(self, payload: bytes, ctype: str):
                self._buf = io.BytesIO(payload)
                self.headers = {"Content-Type": ctype}

            def read(self, n=-1):
                return self._buf.read(n)

            def readline(self, n=-1):
                return self._buf.readline(n)

            def close(self):
                return None

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class _FakeOpener:
            def __init__(self, payload: bytes, ctype: str):
                self.payload = payload
                self.ctype = ctype

            def open(self, req, timeout=None):
                captured_bodies.append(json.loads(req.data.decode("utf-8")))
                return _FakeResp(self.payload, self.ctype)

        schemas = [{"type": "function", "function": {"name": "ws_list", "description": "List", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]

        # 1. OpenAI-compat native JSON tool_calls (non-streaming JSON)
        oai_payload = json.dumps({
            "id": "cmpl-1",
            "model": "gpt-compat",
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "tc1",
                        "type": "function",
                        "function": {"name": "ws_list", "arguments": '{"path":"src"}'},
                    }],
                },
            }],
        }).encode("utf-8")
        oai_adapter = OpenAiCompatAdapter(opener=_FakeOpener(oai_payload, "application/json"))
        prof_oai = AccountProfile(
            id="compat-1",
            label="Compat",
            kind=ProviderKind.OPENAI_COMPAT,
            billing_mode=BillingMode.LOCAL_ZERO_COST,
            base_url="http://127.0.0.1:1234/v1",
            default_model="gpt-compat",
        )
        res_oai = oai_adapter.run_turn(
            prof_oai,
            TurnRequest(account_id="compat-1", model="gpt-compat", prompt="List src", metadata={"native_tools_schema": schemas}),
        )
        self.assertIn("tools", captured_bodies[-1])
        calls_oai = parse_tool_calls(res_oai.text)
        self.assertEqual(len(calls_oai), 1)
        self.assertEqual(calls_oai[0]["tool"], "ws_list")
        self.assertEqual(calls_oai[0]["args"], {"path": "src"})

        # 2. Gemini API native functionDeclarations + functionCall SSE
        gem_sse = (
            "data: " + json.dumps({
                "candidates": [{
                    "content": {"parts": [{"functionCall": {"name": "ws_list", "args": {"path": "docs"}}}]},
                    "finishReason": "STOP",
                }]
            }) + "\n\n"
        ).encode("utf-8")
        gem_adapter = GeminiApiAdapter(opener=_FakeOpener(gem_sse, "text/event-stream"))
        prof_gem = AccountProfile(
            id="gem-1",
            label="Gemini",
            kind=ProviderKind.GEMINI_API,
            billing_mode=BillingMode.FREE_TIER,
            default_model="gemini-2.5-flash",
        )
        res_gem = gem_adapter.run_turn(
            prof_gem,
            TurnRequest(account_id="gem-1", model="gemini-2.5-flash", prompt="List docs", metadata={"native_tools_schema": schemas}),
            secret="fake-test-key",
        )
        self.assertIn("tools", captured_bodies[-1])
        self.assertIn("functionDeclarations", captured_bodies[-1]["tools"][0])
        calls_gem = parse_tool_calls(res_gem.text)
        self.assertEqual(len(calls_gem), 1)
        self.assertEqual(calls_gem[0]["tool"], "ws_list")
        self.assertEqual(calls_gem[0]["args"], {"path": "docs"})

        # 3. 5-minute interval scheduler (e.g. GitHub notifications every 5 min)
        with tempfile.TemporaryDirectory(prefix="po_sched5_") as td:
            sch = AutomationScheduler(pathlib.Path(td) / "auto.json", executor=lambda job: {"ok": True, "summary": "ok"})
            job = sch.create_job({
                "name": "GitHub 5 dk Kontrol",
                "schedule_type": "interval_min",
                "interval_min": 5,
                "mode": "agent",
                "prompt": "gh api notifications kontrol et",
            })
            self.assertEqual(job["interval_min"], 5)
            self.assertFalse(job["enabled"])

    def test_08_media_studio_real_ffmpeg_audio_video_frame_and_range_streaming(self) -> None:
        from polyoffice.media_tool import find_media_binaries, run_media_action

        bins = find_media_binaries()
        if not bins["ffmpeg"] or not bins["ffprobe"]:
            self.skipTest("ffmpeg/ffprobe not installed in this runner")

        with tempfile.TemporaryDirectory(prefix="po_media_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            base = server.base_url
            hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}
            try:
                ws = server.backend.workspace.root("Workspace")
                ws.mkdir(parents=True, exist_ok=True)

                # Extreme path traversal & invalid extension rejection
                bad1 = run_media_action(ws, "probe", {"input": "../../Windows/win.ini"})
                self.assertFalse(bad1["ok"])
                bad2 = run_media_action(ws, "trim", {"input": "bad.exe"})
                self.assertFalse(bad2["ok"])

                # 1. Generate real 2s MP4 with video + 440Hz audio
                gen = run_media_action(ws, "generate_demo_av", {"duration_sec": 2.0, "output": "media/clip.mp4"})
                self.assertTrue(gen["ok"], gen)
                self.assertGreater(gen["size_bytes"], 2000)

                # 2. Probe duration, video & audio streams
                pr = run_media_action(ws, "probe", {"input": "media/clip.mp4"})
                self.assertTrue(pr["ok"], pr)
                self.assertGreaterEqual(pr["duration_sec"], 1.5)
                self.assertIsNotNone(pr["video"])
                self.assertIsNotNone(pr["audio"])

                # 3. Clean audio (-14 LUFS) + extract audio WAV + extract PNG frame
                cl = run_media_action(ws, "audio_clean", {"input": "media/clip.mp4", "profile": "acoustic_warm"})
                self.assertTrue(cl["ok"], cl)
                self.assertEqual(cl["target_lufs"], -14.0)

                ea = run_media_action(ws, "extract_audio", {"input": "media/clip.mp4", "format": "wav"})
                self.assertTrue(ea["ok"], ea)
                self.assertEqual(ea["preview_mime"], "audio/wav")

                fr = run_media_action(ws, "extract_frame", {"input": "media/clip.mp4", "at_sec": 0.5})
                self.assertTrue(fr["ok"], fr)
                self.assertEqual(fr["preview_mime"], "image/png")

                # 4. Verify HTTP 206 Partial Content range streaming on /api/files/raw for MP4 & WAV
                req_r = urllib.request.Request(
                    f"{base}/api/files/raw?project=Workspace&path=media/clip.mp4",
                    headers={**hdrs, "Range": "bytes=0-1023"},
                )
                with urllib.request.urlopen(req_r, timeout=5) as resp:
                    self.assertEqual(resp.status, 206)
                    self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                    self.assertIn("bytes 0-1023/", resp.headers.get("Content-Range", ""))
                    self.assertEqual(len(resp.read()), 1024)
            finally:
                server.stop()

    def test_09_connectors_hmac_meta_challenge_draft_approval_and_lan_block(self) -> None:
        import hashlib
        import hmac

        with tempfile.TemporaryDirectory(prefix="po_conn_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            base = server.base_url
            hdrs = {
                "X-PolyOffice-Token": server.backend.token,
                "Origin": base,
                "Content-Type": "application/json",
            }
            try:
                # 1. Create WhatsApp Business Cloud connector (starts OFF + draft_first)
                req_c = urllib.request.Request(
                    f"{base}/api/connectors",
                    data=json.dumps({
                        "name": "WhatsApp Destek",
                        "kind": "whatsapp_cloud",
                        "approval_mode": "draft_first",
                        "project": "Workspace",
                    }).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(req_c, timeout=5) as resp:
                    cr = json.loads(resp.read().decode("utf-8"))
                conn = cr["connector"]
                cid = conn["id"]
                sec = conn["webhook_secret_once"]
                vtok = conn["verify_token_once"]
                self.assertFalse(conn["enabled"])
                self.assertEqual(conn["approval_mode"], "draft_first")

                # 2. Meta GET hub.challenge verification (wrong token -> 403, right token -> 200 challenge)
                with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                    urllib.request.urlopen(f"{base}/api/webhooks/{cid}?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=9911", timeout=5)
                self.assertEqual(ctx_bad.exception.code, 403)

                with urllib.request.urlopen(f"{base}/api/webhooks/{cid}?hub.mode=subscribe&hub.verify_token={vtok}&hub.challenge=9911", timeout=5) as r_ok:
                    self.assertEqual(r_ok.read().decode("utf-8"), "9911")

                # 3. Inbound webhook while connector OFF -> 403
                wa_payload = json.dumps({
                    "entry": [{"changes": [{"value": {"messages": [{"from": "905551112233", "text": {"body": "Fiyat alabilir miyim?"}}]}}]}]
                }).encode("utf-8")
                sig_good = "sha256=" + hmac.new(sec.encode("utf-8"), wa_payload, hashlib.sha256).hexdigest()

                with self.assertRaises(urllib.error.HTTPError) as ctx_off:
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"{base}/api/webhooks/{cid}",
                            data=wa_payload,
                            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig_good},
                            method="POST",
                        ),
                        timeout=5,
                    )
                self.assertEqual(ctx_off.exception.code, 403)

                # 4. Enable connector -> bad HMAC rejected (403) -> good HMAC creates pending draft!
                urllib.request.urlopen(urllib.request.Request(f"{base}/api/connectors/{cid}/toggle", data=b"{}", headers=hdrs, method="POST"), timeout=5).read()

                with self.assertRaises(urllib.error.HTTPError) as ctx_sig:
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"{base}/api/webhooks/{cid}",
                            data=wa_payload,
                            headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
                            method="POST",
                        ),
                        timeout=5,
                    )
                self.assertEqual(ctx_sig.exception.code, 403)

                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"{base}/api/webhooks/{cid}",
                        data=wa_payload,
                        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig_good},
                        method="POST",
                    ),
                    timeout=8,
                ) as r_in:
                    in_res = json.loads(r_in.read().decode("utf-8"))
                self.assertTrue(in_res["ok"])
                draft = in_res["draft"]
                self.assertEqual(draft["status"], "pending_approval")
                self.assertEqual(draft["sender"], "905551112233")

                # 5. Approve draft -> approved_local (never sends without configured token)
                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"{base}/api/connectors/drafts/{draft['id']}/decide",
                        data=json.dumps({"approve": True}).encode("utf-8"),
                        headers=hdrs,
                        method="POST",
                    ),
                    timeout=5,
                ) as r_ap:
                    ap_res = json.loads(r_ap.read().decode("utf-8"))
                self.assertEqual(ap_res["draft"]["status"], "approved_local")

                # 6. LAN mode strictly blocks connector management routes
                from polyoffice.http_handler import _is_lan_route_allowed
                self.assertFalse(_is_lan_route_allowed("POST", "/api/connectors"))
                self.assertFalse(_is_lan_route_allowed("DELETE", f"/api/connectors/{cid}"))
            finally:
                server.stop()

    def test_10_dropin_plugin_system_and_model_fidelity_caps(self) -> None:
        import sys
        from polyoffice.providers.claude_cli import ClaudeCliAdapter
        from polyoffice.studio_realtime import resolve_token_profile

        # 1. Verify full model fidelity caps & Claude xhigh -> max mapping
        p_def = resolve_token_profile("default", prompt="Mimariyi kur", effort="high")
        p_ult = resolve_token_profile("ultra", prompt="Mimariyi kur", effort="xhigh")
        self.assertGreaterEqual(p_def["chat_max_output"], 8192)
        self.assertGreaterEqual(p_def["agent_max_output"], 16384)
        self.assertGreaterEqual(p_ult["chat_max_output"], 16384)
        self.assertGreaterEqual(p_ult["agent_max_output"], 32768)

        argv_cl = ClaudeCliAdapter().build_argv(
            ["claude"],
            TurnRequest(account_id="c1", model="claude-opus-5-5", effort="xhigh", prompt="hi"),
        )
        self.assertIn("--effort", argv_cl)
        self.assertEqual(argv_cl[argv_cl.index("--effort") + 1], "max")

        # 2. Verify ws_read supports 600+ lines in a single turn (up to 800) + drop-in plugin lifecycle
        with tempfile.TemporaryDirectory(prefix="po_plug_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                ws = server.backend.workspace.root("Workspace")
                ws.mkdir(parents=True, exist_ok=True)
                (ws / "big.py").write_text("\n".join(f"x_{i} = {i}" for i in range(1, 701)), encoding="utf-8")
                kw_exec = {"run_id": "r1", "model": "mock-coder", "account_label": "Mock"}
                ok_r, res_r, _ = server.backend.agent_tools.execute(
                    "ws_read", {"path": "big.py", "start_line": 1, "end_line": 650}, project="Workspace", **kw_exec
                )
                self.assertTrue(ok_r)
                self.assertEqual(res_r["end_line"], 650)

                # Drop-in plugin starts DISABLED -> fails safely until enabled -> executes safely when enabled
                pdir = pathlib.Path(td) / "plugins"
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "echo_tool.json").write_text(json.dumps({
                    "id": "echo_tool",
                    "name": "Echo Plugin",
                    "description": "Echoes message safely",
                    "runner": "command_template",
                    "argv": [sys.executable, "-c", "import sys; print('PLUGIN_OK:' + sys.argv[1])", "{{msg}}"],
                }), encoding="utf-8")
                (pdir / "ssrf_tool.json").write_text(json.dumps({
                    "id": "ssrf_tool",
                    "name": "SSRF Test",
                    "runner": "http_json",
                    "url": "http://169.254.169.254/latest/meta-data",
                }), encoding="utf-8")

                ok_off, _, _ = server.backend.agent_tools.execute("plugin_echo_tool", {"msg": "hi"}, project="Workspace", **kw_exec)
                self.assertFalse(ok_off)

                server.backend.plugins.set_enabled("echo_tool", True)
                server.backend.plugins.set_enabled("ssrf_tool", True)

                ok_on, res_on, _ = server.backend.agent_tools.execute("plugin_echo_tool", {"msg": "selam"}, project="Workspace", **kw_exec)
                self.assertTrue(ok_on, res_on)
                self.assertIn("PLUGIN_OK:selam", res_on["stdout"])

                ok_ssrf, _, _ = server.backend.agent_tools.execute("plugin_ssrf_tool", {}, project="Workspace", **kw_exec)
                self.assertFalse(ok_ssrf)
            finally:
                server.stop()

    def test_11_naber_live_tsi_quota_inline_commands_plan_and_prompt_canvas(self) -> None:
        from datetime import datetime, timezone
        from polyoffice.studio_realtime import format_naber_quota_reply, is_naber_quota_command

        self.assertTrue(is_naber_quota_command("naber"))
        self.assertTrue(is_naber_quota_command("Hi!"))
        self.assertFalse(is_naber_quota_command("naber, projeyi kontrol et"))

        now_ts = datetime(2027, 1, 1, 13, 0, tzinfo=timezone.utc).timestamp()  # 16:00 TSİ
        snap_active = {
            "accounts": [{
                "account_id": "agy-1",
                "usage": [
                    {"bucket": "Gemini Models", "window": "Five Hour Limit Remaining", "remaining": "80%", "reset_at": "2027-01-01T16:30:00Z"},
                    {"bucket": "Claude Models", "window": "Five Hour Limit Remaining", "remaining": "100%", "reset_at": ""},
                ],
            }]
        }
        has_r, active, md = format_naber_quota_reply(snap_active, account_id="agy-1", now_ts=now_ts)
        self.assertTrue(has_r)
        self.assertTrue(active)
        self.assertIn("Sayaçlar aktif", md)
        self.assertIn("19:30 TSİ", md)  # 16:30 UTC == 19:30 TSİ
        self.assertIn("3 sa 30 dk", md)
        self.assertIn("Claude Models", md)

        snap_idle = {
            "accounts": [{
                "account_id": "agy-1",
                "usage": [
                    {"bucket": "Gemini Models", "window": "Five Hour Limit Remaining", "remaining": "100%", "reset_at": ""},
                ],
            }]
        }
        has_r2, active2, md2 = format_naber_quota_reply(snap_idle, account_id="agy-1", now_ts=now_ts)
        self.assertTrue(has_r2)
        self.assertFalse(active2)
        self.assertIn("21:00 TSİ", md2)  # 16:00 + 5h = 21:00 TSİ

        # Verify markdown.js renders ```prompt fence directly as editable .po-canvas-card with XSS escaping
        md_js = pathlib.Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui" / "markdown.js"
        node_code = (
            "const fs=require('fs'), vm=require('vm');"
            "const sandbox={window:{}, document:{}};"
            f"vm.runInNewContext(fs.readFileSync({json.dumps(str(md_js))},'utf8'), sandbox);"
            "const html = sandbox.window.PolyOfficeMd.formatRichText('```prompt\\n<script>x</script> Merhaba prompt\\n```\\n\\n```whatsapp\\nYarın 15:00 buluşuyoruz.\\n```\\n\\n```python\\nprint(42)\\n```');"
            "if (!html.includes('po-canvas-card') || !html.includes('WhatsApp Mesajı') || !html.includes('Kod · python') || !html.includes('code-block-wrap')) process.exit(2);"
            "if (html.includes('<script>')) process.exit(3);"
            "console.log('PROMPT_CANVAS_OK');"
        )
        proc = subprocess.run(["node", "-e", node_code], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout} stderr={proc.stderr}")
        self.assertIn("PROMPT_CANVAS_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
