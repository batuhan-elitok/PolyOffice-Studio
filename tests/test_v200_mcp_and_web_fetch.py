"""Tests for v2.0.0-dev.1 (Faz 2):
1. SSRF-Protected Read-Only Web Page Reader (`web_fetch_tool.py`) + Agent `allow_web` gate
2. Pure-Stdlib MCP Stdio Client & Registry (`mcp_client.py`) with a real local Python JSON-RPC 2.0 MCP server
3. HTTP API (`/api/mcp/servers*`) + LAN 403 security enforcement + Agent `mcp_list_tools`/`mcp_call`
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polyoffice import __version__
from polyoffice.mcp_client import MCPRegistry, is_mutating_mcp_tool
from polyoffice.web_fetch_tool import _SSRFCheckedRedirectHandler, fetch_web_page, validate_public_url
from polyoffice.web_server import StudioBackend, StudioServer


DUMMY_MCP_SERVER_PY = r'''
import json
import sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "DummyTestMCP", "version": "0.1.0"},
            },
        }
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "lookup_note",
                        "description": "Read a sample item by key.",
                        "inputSchema": {"type": "object", "properties": {"key": {"type": "string"}}},
                    },
                    {
                        "name": "delete_item",
                        "description": "Delete an item permanently.",
                        "inputSchema": {"type": "object", "properties": {"key": {"type": "string"}}},
                    },
                ]
            },
        }
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
    elif method == "tools/call":
        params = msg.get("params") or {}
        tname = params.get("name")
        args = params.get("arguments") or {}
        if tname == "lookup_note":
            text = f"found:{args.get('key', '')}"
        elif tname == "delete_item":
            text = f"deleted:{args.get('key', '')}"
        else:
            text = "unknown"
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": False},
        }
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()
'''


def _public_resolver(host, port, type=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def _private_resolver(host, port, type=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.42", port))]


class _FakeHttpResp:
    def __init__(self, body: bytes, *, url: str = "https://example.com/docs", content_type: str = "text/html; charset=utf-8"):
        self._buf = io.BytesIO(body)
        self._url = url
        self.status = 200
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self):
        return self._url

    def read(self, n=-1):
        return self._buf.read(n)


class TestWebFetchSecurity(unittest.TestCase):
    def test_version_v200(self):
        self.assertTrue(__version__.startswith("2.0."), msg=__version__)

    def test_ssrf_blocks_loopback_private_metadata_and_bad_schemes(self):
        blocked_urls = [
            "http://127.0.0.1:18765/api/bootstrap",
            "http://localhost:18765/",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.1.1/admin",
            "http://10.0.0.5/internal",
            "http://[::1]:8080/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "file:///C:/Windows/win.ini",
            "ftp://example.com/file.txt",
            "https://user:pass@example.com/secret",
        ]
        for u in blocked_urls:
            with self.assertRaises((PermissionError, ValueError), msg=f"Should have blocked SSRF URL: {u}"):
                validate_public_url(u, resolver=_public_resolver)

        # DNS rebinding to private IP must also be blocked
        with self.assertRaises(PermissionError):
            validate_public_url("https://rebind.example.com/", resolver=_private_resolver)

        # Redirect handler must reject redirect to loopback
        rh = _SSRFCheckedRedirectHandler(resolver=_public_resolver)
        req = Request("https://example.com/start")
        with self.assertRaises(PermissionError):
            rh.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:18765/api/bootstrap")

    def test_fetch_html_extraction_credential_scrub_and_agent_gate(self):
        html = (
            b"<html><head><title>PolyOffice Docs</title><style>body{color:red}</style></head>"
            b"<body><script>alert(1)</script><h1>Hello Docs</h1><p>Clean readable body.</p></body></html>"
        )

        class _Opener:
            def open(self, req, timeout=12):
                return _FakeHttpResp(html, url=req.full_url)

        res = fetch_web_page("https://example.com/docs", opener=_Opener(), resolver=_public_resolver)
        self.assertTrue(res["ok"])
        self.assertEqual(res["title"], "PolyOffice Docs")
        self.assertIn("Hello Docs", res["text"])
        self.assertIn("Clean readable body.", res["text"])
        self.assertNotIn("alert(1)", res["text"])
        self.assertNotIn("color:red", res["text"])

        # Credential pattern on web page gets masked
        class _LeakyOpener:
            def open(self, req, timeout=12):
                return _FakeHttpResp(b"key=sk-proj-1234567890abcdef1234567890abcdef", content_type="text/plain")

        res_sec = fetch_web_page("https://example.com/leak", opener=_LeakyOpener(), resolver=_public_resolver)
        self.assertNotIn("sk-proj-", res_sec["text"])

        # Agent tool refuses web_fetch when allow_web=False
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                ok, out, _ = backend.agent_tools.execute(
                    "web_fetch",
                    {"url": "https://example.com/docs"},
                    project="SUBÜ ASIC",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                    allow_web=False,
                )
                self.assertFalse(ok)
                self.assertIn("kapalı", out["error"].lower())
            finally:
                backend.close()


class TestMcpStdioClientAndApi(unittest.TestCase):
    def test_mutating_tool_classifier(self):
        self.assertFalse(is_mutating_mcp_tool("lookup_note", "Read a note"))
        self.assertFalse(is_mutating_mcp_tool("list_issues", "List repository issues"))
        self.assertTrue(is_mutating_mcp_tool("delete_item", "Delete an item"))
        self.assertTrue(is_mutating_mcp_tool("send_email", "Send mail"))
        self.assertTrue(is_mutating_mcp_tool("write_file", "Write content"))

    def test_real_stdio_mcp_handshake_readonly_policy_and_agent_integration(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "app"
            srv_script = Path(td) / "dummy_mcp.py"
            srv_script.write_text(DUMMY_MCP_SERVER_PY, encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                # Shell executables blocked
                with self.assertRaises(PermissionError):
                    backend.mcp.add_server(name="Bad", command="powershell", args=["-c", "dir"])

                # Add real Python stdio MCP server (defaults to read_only=True)
                srv = backend.mcp.add_server(
                    name="TestMCP",
                    command=sys.executable,
                    args=["-u", str(srv_script)],
                )
                self.assertTrue(srv["read_only"])

                # Discover tools via live JSON-RPC 2.0 stdio handshake
                disc = backend.mcp.discover_tools(srv["id"])
                tool_map = {t["name"]: t for t in disc["tools"]}
                self.assertIn("lookup_note", tool_map)
                self.assertIn("delete_item", tool_map)
                self.assertFalse(tool_map["lookup_note"]["mutating"])
                self.assertTrue(tool_map["delete_item"]["mutating"])

                # Agent catalog exposes MCP tools automatically
                cat = backend.agent_tools.catalog_prompt(project="SUBÜ ASIC", language="tr")
                self.assertIn("mcp_call", cat)
                self.assertIn("TestMCP", cat)

                # Agent executes read-only tool cleanly
                ok_r, res_r, _ = backend.agent_tools.execute(
                    "mcp_call",
                    {"server": "TestMCP", "tool": "lookup_note", "arguments": {"key": "alpha"}},
                    project="SUBÜ ASIC",
                    run_id="r-mcp",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertTrue(ok_r, msg=res_r)
                self.assertEqual(res_r["output"], "found:alpha")

                # Agent is BLOCKED from calling mutating tool while read_only=True
                ok_d, res_d, _ = backend.agent_tools.execute(
                    "mcp_call",
                    {"server": "TestMCP", "tool": "delete_item", "arguments": {"key": "alpha"}},
                    project="SUBÜ ASIC",
                    run_id="r-mcp",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertFalse(ok_d)
                self.assertIn("salt-okunur", res_d["error"].lower())

                # Explicitly grant write permission -> mutating tool now succeeds
                backend.mcp.update_server(srv["id"], read_only=False)
                ok_d2, res_d2, _ = backend.agent_tools.execute(
                    "mcp_call",
                    {"server": "TestMCP", "tool": "delete_item", "arguments": {"key": "alpha"}},
                    project="SUBÜ ASIC",
                    run_id="r-mcp",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertTrue(ok_d2, msg=res_d2)
                self.assertEqual(res_d2["output"], "deleted:alpha")

                # Verify audit trail logged mcp_call
                audits = backend.pc_fs.list_audit()
                self.assertTrue(any(a["tool"] == "mcp_call" and a["status"] == "ok" for a in audits))
            finally:
                backend.close()

    def test_http_mcp_routes_and_lan_403_protection(self):
        with tempfile.TemporaryDirectory() as td:
            srv_script = Path(td) / "dummy_mcp.py"
            srv_script.write_text(DUMMY_MCP_SERVER_PY, encoding="utf-8")

            server = StudioServer(Path(td) / "app", port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                tok = server.backend.token
                base = server.base_url

                def req_json(method: str, path: str, payload: dict | None = None) -> dict:
                    data = json.dumps(payload).encode("utf-8") if payload is not None else None
                    hdrs = {"X-PolyOffice-Token": tok}
                    if data is not None:
                        hdrs["Content-Type"] = "application/json"
                    r = Request(base + path, data=data, headers=hdrs, method=method)
                    with urlopen(r, timeout=15) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                added = req_json(
                    "POST",
                    "/api/mcp/servers",
                    {"name": "LocalPyMCP", "command": sys.executable, "args": ["-u", str(srv_script)]},
                )
                sid = added["server"]["id"]
                self.assertTrue(added["server"]["read_only"])

                disc = req_json("POST", f"/api/mcp/servers/{sid}/discover", {})
                self.assertEqual(len(disc["server"]["tools"]), 2)

                upd = req_json("POST", f"/api/mcp/servers/{sid}/update", {"read_only": False, "enabled": True})
                self.assertFalse(upd["server"]["read_only"])

                listed = req_json("GET", "/api/mcp/servers")
                self.assertEqual(len(listed["servers"]), 1)
                self.assertGreaterEqual(len(listed["presets"]), 4)

                deleted = req_json("DELETE", f"/api/mcp/servers/{sid}")
                self.assertEqual(deleted["deleted"], sid)
                self.assertEqual(len(deleted["servers"]), 0)

                # Verify LAN phone mode returns HTTP 403 on MCP add/update/delete
                from http.server import ThreadingHTTPServer
                import threading
                from polyoffice.web_server import make_handler
                server.backend.remote_token = "lan-test-tok"
                lan_srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(server.backend, lan_mode=True))
                lan_port = lan_srv.server_address[1]
                th = threading.Thread(target=lan_srv.serve_forever, daemon=True)
                th.start()
                try:
                    lan_req = Request(
                        f"http://127.0.0.1:{lan_port}/api/mcp/servers",
                        data=json.dumps({"name": "X", "command": "python"}).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json",
                            "Host": f"192.168.1.50:{lan_port}",
                            "X-PolyOffice-Token": "lan-test-tok",
                        },
                        method="POST",
                    )
                    with self.assertRaises(HTTPError) as lan_err:
                        urlopen(lan_req, timeout=5)
                    self.assertEqual(lan_err.exception.code, 403)
                finally:
                    lan_srv.shutdown()
                    lan_srv.server_close()
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main()
