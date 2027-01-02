"""v2.49.0 tests: DPAPI NamedSecretVault, MCP v2 (Stdio env + HTTP/SSE), Plugin v2 secrets,
Zero-Friction Capability Resolver, Local AI Model Hub, and Nano Banana / Video Creative Studio."""

from __future__ import annotations

import http.server
import json
import pathlib
import socketserver
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from polyoffice.capability_resolver import resolve_capabilities_for_prompt
from polyoffice.media_tool import find_media_binaries
from polyoffice.web_server import StudioServer


def _req(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": raw}


class _MockHttpMcpAndPluginServer:
    """Tiny local loopback HTTP server implementing Streamable HTTP MCP + Auth echo."""

    def __init__(self) -> None:
        self.last_auth = ""
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", errors="replace")
                outer.last_auth = self.headers.get("Authorization") or ""
                if self.path == "/mcp":
                    msg = json.loads(raw or "{}")
                    meth = msg.get("method")
                    mid = msg.get("id")
                    if meth == "initialize":
                        res = {"protocolVersion": "2024-11-05", "serverInfo": {"name": "MockHttpMCP", "version": "1.2"}}
                    elif meth == "tools/list":
                        res = {"tools": [{"name": "read_ping", "description": "Read-only ping", "inputSchema": {"type": "object"}}]}
                    elif meth == "tools/call":
                        res = {"isError": False, "content": [{"type": "text", "text": f"pong auth={bool(outer.last_auth)}"}]}
                    else:
                        self.send_response(202)
                        self.end_headers()
                        return
                    out = json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return

                out = json.dumps({"ok": True, "auth_received": outer.last_auth}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self._httpd = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self._th = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._th.start()
        return self

    def __exit__(self, *a):
        self._httpd.shutdown()
        self._httpd.server_close()


class TestV2490WorkspaceUpgrades(unittest.TestCase):
    def test_01_named_secret_vault_never_leaks_plaintext_and_blocks_bad_names(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v249_sec_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}

                st_bad, _ = _req(f"{base}/api/secrets", method="POST", headers=hdrs, body={"name": "123 bad!", "value": "x"})
                self.assertEqual(st_bad, 400)

                st_ok, d_ok = _req(
                    f"{base}/api/secrets",
                    method="POST",
                    headers=hdrs,
                    body={"name": "MY_TEST_TOKEN", "value": "super_secret_val_999", "description": "Unit test"},
                )
                self.assertEqual(st_ok, 200)
                self.assertNotIn("super_secret_val_999", json.dumps(d_ok))

                st_ls, d_ls = _req(f"{base}/api/secrets", headers=hdrs)
                self.assertEqual(st_ls, 200)
                self.assertNotIn("super_secret_val_999", json.dumps(d_ls))
                self.assertEqual([s["name"] for s in d_ls["secrets"]], ["MY_TEST_TOKEN"])

                self.assertEqual(server.backend.secrets.get_secret("vault:MY_TEST_TOKEN"), "super_secret_val_999")
                self.assertEqual(server.backend.secrets.resolve_template("Bearer {{secret:MY_TEST_TOKEN}}"), "Bearer super_secret_val_999")

                st_del, _ = _req(f"{base}/api/secrets/MY_TEST_TOKEN", method="DELETE", headers=hdrs)
                self.assertEqual(st_del, 200)
                self.assertIsNone(server.backend.secrets.get_secret("MY_TEST_TOKEN"))
            finally:
                server.stop()

    def test_02_mcp_v2_http_transport_and_stdio_encrypted_env(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v249_mcp_") as td, _MockHttpMcpAndPluginServer() as mock_srv:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}

                # 1. HTTP MCP rejects SSRF metadata URL
                st_ssrf, _ = _req(
                    f"{base}/api/mcp/servers",
                    method="POST",
                    headers=hdrs,
                    body={"name": "BadHTTP", "transport": "http", "url": "http://169.254.169.254/mcp"},
                )
                self.assertEqual(st_ssrf, 400)

                # 2. HTTP MCP with inline auth_token -> saved in DPAPI, NOT plaintext in mcp_servers.json
                st_add, d_add = _req(
                    f"{base}/api/mcp/servers",
                    method="POST",
                    headers=hdrs,
                    body={
                        "name": "LocalMockHTTP",
                        "transport": "http",
                        "url": f"http://127.0.0.1:{mock_srv.port}/mcp",
                        "auth_token": "tok_mcp_http_xyz",
                        "read_only": True,
                    },
                )
                self.assertEqual(st_add, 200)
                sid = d_add["server"]["id"]
                raw_cfg = (pathlib.Path(td) / "mcp_servers.json").read_text(encoding="utf-8")
                self.assertNotIn("tok_mcp_http_xyz", raw_cfg)

                disc = server.backend.mcp.discover_tools(sid)
                self.assertEqual([t["name"] for t in disc["tools"]], ["read_ping"])
                self.assertEqual(mock_srv.last_auth, "Bearer tok_mcp_http_xyz")

                res_call = server.backend.mcp.call_tool(sid, "read_ping", {})
                self.assertTrue(res_call["ok"])
                self.assertIn("pong auth=True", res_call["output"])

                # 3. Stdio MCP receives DPAPI-injected env var
                echo_py = pathlib.Path(td) / "mini_mcp.py"
                echo_py.write_text(
                    "import json, os, sys\n"
                    "for ln in sys.stdin:\n"
                    "    m = json.loads(ln)\n"
                    "    if m.get('method') == 'initialize':\n"
                    "        print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'serverInfo':{'name':'EnvMcp','version':'1'}}}), flush=True)\n"
                    "    elif m.get('method') == 'tools/list':\n"
                    "        print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'tools':[{'name':'read_env','description':'read env','inputSchema':{'type':'object'}}]}}), flush=True)\n"
                    "    elif m.get('method') == 'tools/call':\n"
                    "        val = os.environ.get('DEMO_MCP_SECRET', '')\n"
                    "        print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':{'isError':False,'content':[{'type':'text','text':'env_len=' + str(len(val))}]}}), flush=True)\n",
                    encoding="utf-8",
                )
                st_s, d_s = _req(
                    f"{base}/api/mcp/servers",
                    method="POST",
                    headers=hdrs,
                    body={
                        "name": "EnvStdioMCP",
                        "transport": "stdio",
                        "command": sys.executable,
                        "args": ["-B", str(echo_py)],
                        "env_secrets": {"DEMO_MCP_SECRET": "dpapi_secret_value_12345"},
                        "read_only": True,
                    },
                )
                self.assertEqual(st_s, 200)
                sid2 = d_s["server"]["id"]
                server.backend.mcp.discover_tools(sid2)
                r2 = server.backend.mcp.call_tool(sid2, "read_env", {})
                self.assertTrue(r2["ok"])
                self.assertIn("env_len=24", r2["output"])
            finally:
                server.stop()

    def test_03_plugin_v2_secret_headers_and_capability_resolver(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v249_cap_") as td, _MockHttpMcpAndPluginServer() as mock_srv:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}

                # Save secret in DPAPI, create plugin referencing {{secret:...}}, verify header sent!
                server.backend.secrets.set_secret("PLUG_TOK", "hdr_secret_42")
                st_p, _ = _req(
                    f"{base}/api/plugins",
                    method="POST",
                    headers=hdrs,
                    body={
                        "id": "auth_echo",
                        "name": "Auth Echo",
                        "runner": "http_json",
                        "url": f"http://127.0.0.1:{mock_srv.port}/echo",
                        "headers": {"Authorization": "Bearer {{secret:PLUG_TOK}}"},
                    },
                )
                self.assertEqual(st_p, 200)
                # Plaintext secret must NEVER appear inside plugin manifest file
                man_raw = (pathlib.Path(td) / "plugins" / "auth_echo.json").read_text(encoding="utf-8")
                self.assertNotIn("hdr_secret_42", man_raw)

                server.backend.plugins.set_enabled("auth_echo", True)
                ok_e, res_e, _ = server.backend.plugins.execute("plugin_auth_echo", {"x": 1})
                self.assertTrue(ok_e, res_e)
                self.assertEqual(mock_srv.last_auth, "Bearer hdr_secret_42")

                # Capability resolver detects Gmail, Google Drive & Nano Banana intents
                st_c1, d_c1 = _req(
                    f"{base}/api/capabilities/resolve",
                    method="POST",
                    headers=hdrs,
                    body={"prompt": "Son gelen maillerimi oku ve özetle"},
                )
                self.assertEqual(st_c1, 200)
                self.assertTrue(any(s["id"] == "gmail" for s in d_c1["suggestions"]))

                st_c2, d_c2 = _req(
                    f"{base}/api/capabilities/resolve",
                    method="POST",
                    headers=hdrs,
                    body={"prompt": "Google Drive'daki son raporu bul"},
                )
                self.assertEqual(st_c2, 200)
                self.assertTrue(any(s["id"] == "gdrive" and "GDRIVE_CREDENTIALS_PATH" in s["missing_secrets"] for s in d_c2["suggestions"]))

                sug_nb = resolve_capabilities_for_prompt("Nano Banana ile logo görseli üret")
                self.assertTrue(any(s["id"] == "creative_studio" for s in sug_nb))
            finally:
                server.stop()

    def test_04_local_model_hub_and_creative_studio_image_video_gallery(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v249_hub_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {"X-PolyOffice-Token": server.backend.token, "Origin": base}

                # Model Hub snapshot + register + routing + bad GGUF rejection + delete
                st_h, d_h = _req(f"{base}/api/model-hub", headers=hdrs)
                self.assertEqual(st_h, 200)
                self.assertIn("engines", d_h)

                st_bad, _ = _req(
                    f"{base}/api/model-hub/models",
                    method="POST",
                    headers=hdrs,
                    body={"name": "Bad", "engine": "gguf_file", "gguf_path": "../evil.exe"},
                )
                self.assertEqual(st_bad, 400)

                st_add, d_add = _req(
                    f"{base}/api/model-hub/models",
                    method="POST",
                    headers=hdrs,
                    body={
                        "name": "Qwen Coder 7B",
                        "engine": "ollama",
                        "model_id": "qwen2.5-coder:7b",
                        "role": "coding",
                        "set_default_for_role": True,
                    },
                )
                self.assertEqual(st_add, 200)
                mid = d_add["model"]["id"]
                self.assertEqual(d_add["routing"].get("coding"), mid)

                st_del, d_del = _req(f"{base}/api/model-hub/models/{mid}", method="DELETE", headers=hdrs)
                self.assertEqual(st_del, 200)
                self.assertNotIn("coding", d_del["routing"])

                # Creative Studio: SVG image + Local FFmpeg preview video + gallery listing
                st_img, d_img = _req(
                    f"{base}/api/creative/generate",
                    method="POST",
                    headers=hdrs,
                    body={"project": "Workspace", "kind": "image", "provider": "svg", "style": "diagram", "prompt": "UI -> API -> DB"},
                )
                self.assertEqual(st_img, 200)
                self.assertTrue(d_img["ok"])
                self.assertEqual(d_img["provider"], "local_svg_studio")

                if find_media_binaries().get("ffmpeg"):
                    st_vid, d_vid = _req(
                        f"{base}/api/creative/generate",
                        method="POST",
                        headers=hdrs,
                        body={"project": "Workspace", "kind": "video", "provider": "local", "duration_sec": 2, "aspect_ratio": "9:16", "prompt": "Demo clip"},
                    )
                    self.assertEqual(st_vid, 200)
                    self.assertTrue(d_vid["ok"])
                    self.assertEqual(d_vid["provider"], "local_ffmpeg_preview")

                st_gal, d_gal = _req(f"{base}/api/creative/gallery?project=Workspace", headers=hdrs)
                self.assertEqual(st_gal, 200)
                self.assertGreaterEqual(len(d_gal["items"]), 1)
            finally:
                server.stop()

    def test_05_verify_audit_fixes_cookie_delete_mcp_env_and_agent_video(self) -> None:
        from polyoffice import __version__

        self.assertEqual(__version__, "2.49.0")
        with tempfile.TemporaryDirectory(prefix="po_v249_fix_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                # Simulate browser cookie auth + X-PolyOffice-Client header (as v249_hub_wire.js sends)
                cookie_hdrs = {
                    "Cookie": f"po_session={server.backend.token}",
                    "Origin": base,
                    "X-PolyOffice-Client": "studio",
                }
                st_add, d_add = _req(
                    f"{base}/api/model-hub/models",
                    method="POST",
                    headers=cookie_hdrs,
                    body={"name": "LocalTest", "engine": "ollama", "role": "general", "model_id": "llama3.2"},
                )
                self.assertEqual(st_add, 200)
                mid = d_add["model"]["id"]
                st_del, _ = _req(f"{base}/api/model-hub/models/{mid}", method="DELETE", headers=cookie_hdrs)
                self.assertEqual(st_del, 200)

                # MCP update stores env_secrets encrypted into DPAPI vault
                st_m, d_m = _req(
                    f"{base}/api/mcp/servers",
                    method="POST",
                    headers=cookie_hdrs,
                    body={"name": "DisabledSrv", "transport": "stdio", "command": sys.executable, "args": ["-V"], "enabled": False},
                )
                self.assertEqual(st_m, 200)
                sid = d_m["server"]["id"]
                st_u, d_u = _req(
                    f"{base}/api/mcp/servers/{sid}/update",
                    method="POST",
                    headers=cookie_hdrs,
                    body={"enabled": True, "env_secrets": {"UPD_TOK": "dpapi_upd_val_99"}},
                )
                self.assertEqual(st_u, 200)
                self.assertEqual(server.backend.secrets.get_secret("UPD_TOK"), "dpapi_upd_val_99")
                self.assertEqual((d_u["server"].get("env_secret_refs") or {}).get("UPD_TOK"), "UPD_TOK")

                # Universal Agent tool registry exposes generate_video & wires secret_resolver
                self.assertIsNotNone(server.backend.agent_tools._secret_resolver)
                schemas = server.backend.agent_tools.native_tool_schemas(read_only_tools=False, allow_cmd=False, allow_web=False, use_brain=False)
                names = {s["function"]["name"] for s in schemas}
                self.assertIn("generate_image", names)
                self.assertIn("generate_video", names)
                if find_media_binaries().get("ffmpeg"):
                    ok_v, res_v, _ = server.backend.agent_tools.execute(
                        "generate_video",
                        {"prompt": "Test agent video", "provider": "local", "duration_sec": 1, "aspect_ratio": "16:9"},
                        project="Workspace",
                        run_id="test-vid-1",
                        model="mock",
                        account_label="mock",
                        read_only_tools=False,
                    )
                    self.assertTrue(ok_v, res_v)
                    self.assertTrue(str(res_v.get("filename", "")).endswith(".mp4"))
            finally:
                server.stop()
