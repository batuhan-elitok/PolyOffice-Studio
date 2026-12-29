"""Acceptance test suite for v2.4.0-dev.1 (Codex Security, Continuity & Scale Hardening).

Covers verified fixes across:
- Finding #1: Separate `allow_cmd` permission gate for Agent command execution
- Finding #2: Default-deny LAN/Phone role allowlist (HTTP 403 for admin/mutation/DELETE/unknown routes)
- Finding #3: Short-lived single-use `?pair=` codes, HttpOnly cookie redirect & per-device revocation
- Finding #4: DNS-rebinding-proof IP-pinned sockets & redirect-hop re-validation in `web_fetch_tool`
- Finding #5: Immediate active SSE stream eviction & queue drain on session revoke / token rotation
- Finding #6: Strict external folder scoping (invalid type rejection + no post-pause scope expansion)
- Finding #7: MCP read-only schema-digest verification & live schema drift blocking before `tools/call`
- Finding #8: Full safe profile ZIP export (workspaces, attachments, multimodel-office.sqlite, manifest SHA-256)
- Finding #9: Agent pause/resume full prompt (>4000 chars) + attachment restoration & missing-attachment guard
- Finding #10: Observer (`Danışman`) hashed Workspace root + per-project Agent backup attribution
- Finding #11: `app.js` SSE reconnect reconciliation & monotonic `chatSelectSeq` guard
- Finding #12: Silent startup failure diagnostics (`startup_error.log` secret scrubbing + `BASLAT.vbs` MsgBox)
- Finding #13: SQL tail query in `build_context_block` + `get_chat(limit, before_rowid)` pagination
"""
from __future__ import annotations

import base64
import http.client
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
import zipfile

from polyoffice import __version__
from polyoffice.agent_runtime import AgentRunResult
from polyoffice.mcp_client import MCPRegistry
from polyoffice.memory_store import MemoryStore
from polyoffice.web_fetch_tool import fetch_web_page
from polyoffice.web_server import (
    StudioBackend,
    StudioServer,
    _is_lan_route_allowed,
    _report_startup_error,
)


REPO_ROOT = Path(__file__).resolve().parent.parent


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _FakeSocket:
    """Offline fake socket for testing IP-pinned HTTP transport and DNS rebinding mismatches."""

    def __init__(self, response_bytes: bytes, peer_ip: str, peer_port: int = 80):
        self._resp = response_bytes
        self._peer = (peer_ip, peer_port)
        self.sent = bytearray()
        self.closed = False

    def settimeout(self, t):
        pass

    def getpeername(self):
        return self._peer

    def sendall(self, data: bytes):
        self.sent.extend(data)

    def send(self, data: bytes):
        self.sent.extend(data)
        return len(data)

    def makefile(self, mode="r", buffering=-1, **_kw):
        if "b" in mode:
            return io.BytesIO(self._resp)
        return io.StringIO(self._resp.decode("iso-8859-1"))

    def close(self):
        self.closed = True


def _extract_cookie_value(set_cookie_header: str, name: str) -> str:
    for part in str(set_cookie_header or "").split(";"):
        part = part.strip()
        if part.startswith(name + "="):
            return part[len(name) + 1 :]
    return ""


class TestV240CodexSecurityAndContinuity(unittest.TestCase):
    def test_version_v240(self):
        parts = __version__.split("-")[0].split(".")
        self.assertGreaterEqual((int(parts[0]), int(parts[1])), (2, 4), msg=__version__)

    # ---- Finding #1: Separate allow_cmd permission gate ----

    def test_01_agent_allow_cmd_permission_gate(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                reg = backend.agent_tools
                # Catalog marks cmd_run as disabled (omits tool 14) when allow_cmd=False
                cat_no_cmd = reg.catalog_prompt(project="Workspace", allow_cmd=False)
                self.assertNotIn("14. `cmd_run`", cat_no_cmd)
                self.assertIn("KAPALIDIR", cat_no_cmd)
                cat_with_cmd = reg.catalog_prompt(project="Workspace", allow_cmd=True)
                self.assertIn("14. `cmd_run`", cat_with_cmd)

                # Direct execution blocked when allow_cmd=False
                ok_denied, out_denied, _ = reg.execute(
                    "cmd_run",
                    {"command": "python -c \"print('nope')\""},
                    project="Workspace",
                    run_id="r1",
                    model="mock-pro",
                    account_label="Mock",
                    allow_cmd=False,
                )
                self.assertFalse(ok_denied)
                self.assertIn("kapalı", str(out_denied).lower())

                # Workspace write still succeeds with allow_cmd=False
                ok_ws, out_ws, _ = reg.execute(
                    "ws_write",
                    {"path": "hello.txt", "content": "hi"},
                    project="Workspace",
                    run_id="r1",
                    model="mock-pro",
                    account_label="Mock",
                    allow_cmd=False,
                )
                self.assertTrue(ok_ws, msg=out_ws)

                # Execution succeeds cleanly when allow_cmd=True (using allowlisted python -m unittest inside OS isolation)
                from polyoffice.safe_cmd_tool import probe_cmd_isolation

                ok_py, out_py, _ = reg.execute(
                    "cmd_run",
                    {"command": "python -m unittest --help"},
                    project="Workspace",
                    run_id="r2",
                    model="mock-pro",
                    account_label="Mock",
                    allow_cmd=True,
                )
                if probe_cmd_isolation()["available"]:
                    self.assertTrue(ok_py, msg=out_py)
                    self.assertTrue(out_py.get("isolated"), msg=out_py)
                else:
                    self.assertFalse(ok_py)
                    self.assertEqual(out_py.get("isolation_backend"), "unavailable")
            finally:
                backend.close()

    # ---- Finding #2: Default-deny LAN/Phone role matrix ----

    def test_02_lan_default_deny_role_matrix(self):
        self.assertTrue(_is_lan_route_allowed("GET", "/api/bootstrap"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/chats/c1/send"))
        self.assertFalse(_is_lan_route_allowed("POST", "/api/chats/c1/agent"))
        self.assertFalse(_is_lan_route_allowed("POST", "/api/chats/c1/agent/resume"))
        self.assertFalse(_is_lan_route_allowed("POST", "/api/policy"))
        self.assertFalse(_is_lan_route_allowed("POST", "/api/future_new_endpoint"))
        self.assertFalse(_is_lan_route_allowed("DELETE", "/api/chats/c1"))
        self.assertFalse(_is_lan_route_allowed("GET", "/api/agent/roots"))
        self.assertFalse(_is_lan_route_allowed("GET", "/api/mcp/servers"))

        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0)
                lan_port = st["port"]
                tok = server.backend.remote_token
                lan_hdrs = {
                    "Host": f"192.168.1.20:{lan_port}",
                    "X-PolyOffice-Token": tok,
                    "Content-Type": "application/json",
                }
                chat = server.backend.create_chat({"project": "Workspace", "title": "Phone Test"})
                cid = chat["id"]

                # Allowed GET: bootstrap works and scrubs master LAN url/pairing_url
                req = Request(f"http://127.0.0.1:{lan_port}/api/bootstrap", headers=lan_hdrs)
                with urlopen(req, timeout=5) as r:
                    boot = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(boot["remote"]["client_is_remote"])
                    self.assertEqual(boot["remote"]["url"], "")
                    self.assertEqual(boot["remote"]["pairing_url"], "")

                # Allowed POST: create chat works from phone
                req_c = Request(
                    f"http://127.0.0.1:{lan_port}/api/chats",
                    data=json.dumps({"project": "Workspace", "title": "From Phone"}).encode("utf-8"),
                    headers=lan_hdrs,
                    method="POST",
                )
                with urlopen(req_c, timeout=5) as r:
                    self.assertEqual(r.status, 200)

                # Forbidden mutations & admin endpoints MUST return 403 without mutating state
                before_policy = server.backend.policy_store.load().to_dict()
                forbidden_cases = [
                    ("POST", "/api/policy", {"disabled_families": ["openai"]}),
                    ("POST", f"/api/chats/{cid}/agent", {"text": "hack"}),
                    ("POST", "/api/files/save", {"project": "Workspace", "path": "x.txt", "content": "x"}),
                    ("POST", "/api/providers/accounts", {"kind": "ollama_local", "label": "bad"}),
                    ("POST", "/api/brand-new-unregistered-route", {"x": 1}),
                    ("GET", "/api/agent/roots", None),
                    ("GET", "/api/mcp/servers", None),
                    ("GET", "/api/profile/export", None),
                    ("DELETE", f"/api/chats/{cid}", None),
                ]
                for method, path, payload in forbidden_cases:
                    data = json.dumps(payload).encode("utf-8") if payload is not None else None
                    f_req = Request(
                        f"http://127.0.0.1:{lan_port}{path}",
                        data=data,
                        headers=lan_hdrs,
                        method=method,
                    )
                    with self.assertRaises(HTTPError, msg=f"Expected 403 for {method} {path}") as ctx:
                        urlopen(f_req, timeout=5)
                    self.assertEqual(ctx.exception.code, 403, msg=f"{method} {path}")
                    ctx.exception.close()

                # Storage remained completely untouched
                self.assertEqual(server.backend.policy_store.load().to_dict(), before_policy)
                self.assertEqual(server.backend.get_chat(cid, "Workspace")["id"], cid)

                # Desktop localhost retains full admin access
                desk_req = Request(
                    server.base_url + "/api/agent/roots",
                    headers={"X-PolyOffice-Token": server.backend.token},
                )
                with urlopen(desk_req, timeout=5) as dr:
                    self.assertEqual(dr.status, 200)
            finally:
                server.stop()

    # ---- Finding #3: Single-use pairing code & per-device session revocation ----

    def test_03_lan_single_use_pairing_and_per_device_revoke(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0)
                lan_port = st["port"]
                pair_url = st["pairing_url"]
                self.assertIn("/?pair=", pair_url)
                code_a = pair_url.split("?pair=", 1)[1]

                opener = build_opener(_NoRedirect())
                # 1. First redemption -> 302 redirect to clean '/' + HttpOnly per-device cookie
                r1_req = Request(
                    f"http://127.0.0.1:{lan_port}/?pair={code_a}",
                    headers={
                        "Host": f"192.168.1.30:{lan_port}",
                        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)",
                    },
                )
                with self.assertRaises(HTTPError) as redir:
                    opener.open(r1_req, timeout=5)
                self.assertEqual(redir.exception.code, 302)
                self.assertEqual(redir.exception.headers.get("Location"), "/")
                set_cookie_a = redir.exception.headers.get("Set-Cookie") or ""
                self.assertIn("HttpOnly", set_cookie_a)
                self.assertIn("SameSite=Strict", set_cookie_a)
                dev_tok_a = _extract_cookie_value(set_cookie_a, "po_remote_session")
                self.assertTrue(dev_tok_a.startswith("dev-"))
                redir.exception.close()

                # 2. Second use of the SAME pairing code -> 401
                r2_req = Request(
                    f"http://127.0.0.1:{lan_port}/?pair={code_a}",
                    headers={"Host": f"192.168.1.30:{lan_port}"},
                )
                with self.assertRaises(HTTPError) as reuse:
                    opener.open(r2_req, timeout=5)
                self.assertEqual(reuse.exception.code, 401)
                reuse.exception.close()

                # 3. Expired pairing code -> 401
                code_exp, _ = server.remote.create_pairing_code(ttl_sec=15)
                server.remote._pairing_codes[code_exp] = time.monotonic() - 1.0
                r_exp = Request(
                    f"http://127.0.0.1:{lan_port}/?pair={code_exp}",
                    headers={"Host": f"192.168.1.30:{lan_port}"},
                )
                with self.assertRaises(HTTPError) as expired:
                    opener.open(r_exp, timeout=5)
                self.assertEqual(expired.exception.code, 401)
                expired.exception.close()

                # 4. Pair Device B cleanly
                code_b, _ = server.remote.create_pairing_code(ttl_sec=120)
                r_b = Request(
                    f"http://127.0.0.1:{lan_port}/?pair={code_b}",
                    headers={
                        "Host": f"192.168.1.30:{lan_port}",
                        "User-Agent": "Mozilla/5.0 (Linux; Android 15; Pixel 9)",
                    },
                )
                with self.assertRaises(HTTPError) as redir_b:
                    opener.open(r_b, timeout=5)
                self.assertEqual(redir_b.exception.code, 302)
                dev_tok_b = _extract_cookie_value(redir_b.exception.headers.get("Set-Cookie") or "", "po_remote_session")
                self.assertTrue(dev_tok_b.startswith("dev-"))
                redir_b.exception.close()

                # Both devices work using their HttpOnly cookie
                for tok in (dev_tok_a, dev_tok_b):
                    c_req = Request(
                        f"http://127.0.0.1:{lan_port}/api/bootstrap",
                        headers={
                            "Host": f"192.168.1.30:{lan_port}",
                            "Cookie": f"po_remote_session={tok}",
                        },
                    )
                    with urlopen(c_req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)

                # Revoke ONLY Device A via Desktop API -> Device A fails (401), Device B keeps working (200)
                sessions = server.remote.list_device_sessions()
                self.assertEqual(len(sessions), 2)
                sess_a = next(s for s in sessions if s["device"] == "iPhone")
                rev_req = Request(
                    f"{server.base_url}/api/remote/sessions/{sess_a['id']}/revoke",
                    data=b"{}",
                    headers={
                        "X-PolyOffice-Token": server.backend.token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with urlopen(rev_req, timeout=5) as rv:
                    rv_data = json.loads(rv.read().decode("utf-8"))
                    self.assertTrue(rv_data["revoked"])

                # Device A rejected
                a_after = Request(
                    f"http://127.0.0.1:{lan_port}/api/bootstrap",
                    headers={
                        "Host": f"192.168.1.30:{lan_port}",
                        "Cookie": f"po_remote_session={dev_tok_a}",
                    },
                )
                with self.assertRaises(HTTPError) as a_err:
                    urlopen(a_after, timeout=5)
                self.assertEqual(a_err.exception.code, 401)
                a_err.exception.close()

                # Device B still valid!
                b_after = Request(
                    f"http://127.0.0.1:{lan_port}/api/bootstrap",
                    headers={
                        "Host": f"192.168.1.30:{lan_port}",
                        "Cookie": f"po_remote_session={dev_tok_b}",
                    },
                )
                with urlopen(b_after, timeout=5) as b_resp:
                    self.assertEqual(b_resp.status, 200)
            finally:
                server.stop()

    # ---- Finding #4: Web fetch pinned-IP transport & redirect SSRF guard ----

    def test_04_web_fetch_pinned_ip_rebinding_and_redirect_guard(self):
        # 1. Valid public IP pinned cleanly
        ok_raw = (
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: text/html; charset=utf-8\r\n"
            b"Content-Length: 52\r\n\r\n"
            b"<html><head><title>Doc</title></head><body>Hi</body>"
        )
        dialed: list[tuple[str, int]] = []

        def ok_resolver(host, port, *_a, **_kw):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

        def ok_dialer(addr, timeout=10, *_a):
            ip, port = addr
            dialed.append((ip, port))
            return _FakeSocket(ok_raw, peer_ip=ip, peer_port=port)

        res = fetch_web_page("http://example.com/guide", resolver=ok_resolver, dialer=ok_dialer)
        self.assertEqual(res["title"], "Doc")
        self.assertIn("Hi", res["text"])
        self.assertEqual(dialed, [("93.184.216.34", 80)])

        # 2. Peer IP mismatch / rebinding caught BEFORE sending any HTTP bytes
        bad_sock = _FakeSocket(ok_raw, peer_ip="127.0.0.1", peer_port=80)

        def rebind_dialer(addr, timeout=10, *_a):
            return bad_sock

        with self.assertRaises(ValueError) as reb_err:
            fetch_web_page("http://example.com/rebind", resolver=ok_resolver, dialer=rebind_dialer)
        self.assertIn("uyuşmuyor", str(reb_err.exception).lower())
        self.assertEqual(bytes(bad_sock.sent), b"", "No request bytes may be sent on peer IP mismatch")

        # 3. Redirect hop to private/loopback target is blocked
        redir_raw = (
            b"HTTP/1.1 302 Found\r\n"
            b"Location: http://internal.local/admin\r\n"
            b"Content-Length: 0\r\n\r\n"
        )

        def multi_resolver(host, port, *_a, **_kw):
            if host == "example.com":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", port))]

        def redir_dialer(addr, timeout=10, *_a):
            ip, port = addr
            return _FakeSocket(redir_raw, peer_ip=ip, peer_port=port)

        with self.assertRaises((ValueError, PermissionError)) as redir_err:
            fetch_web_page("http://example.com/start", resolver=multi_resolver, dialer=redir_dialer)
        self.assertIn("ssrf engeli", str(redir_err.exception).lower())

    # ---- Finding #5: Active SSE stream eviction on revoke & rotation ----

    def test_05_sse_active_stream_eviction_on_revoke(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0)
                lan_port = st["port"]
                c_a, _ = server.remote.create_pairing_code(ttl_sec=120)
                c_b, _ = server.remote.create_pairing_code(ttl_sec=120)
                rec_a = server.remote.redeem_pairing_code(c_a, "192.168.1.41", "iPhone")
                rec_b = server.remote.redeem_pairing_code(c_b, "192.168.1.42", "Android")
                assert rec_a and rec_b

                def open_sse(port: int, host_hdr: str, token: str):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
                    conn.request("GET", "/api/events", headers={"Host": host_hdr, "X-PolyOffice-Token": token})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    # Consume initial hello event (2 lines + blank)
                    first = b""
                    while b"\n\n" not in first:
                        ch = resp.read(1)
                        if not ch:
                            break
                        first += ch
                    self.assertIn(b"event: hello", first)
                    return conn, resp

                conn_a, resp_a = open_sse(lan_port, f"192.168.1.10:{lan_port}", rec_a["token"])
                conn_b, resp_b = open_sse(lan_port, f"192.168.1.10:{lan_port}", rec_b["token"])
                conn_d, resp_d = open_sse(server.port, f"127.0.0.1:{server.port}", server.backend.token)
                try:
                    # Queue an event, then revoke Device A immediately and publish an allowed LAN chat event
                    self.assertTrue(server.remote.revoke_device_session(rec_a["id"]))
                    server.backend.sse.publish("chat_delta", {"chat_id": "c1", "project": "Workspace", "text": "only_valid_clients"})

                    # Device A must reach EOF without ever seeing only_valid_clients
                    rest_a = resp_a.read()
                    self.assertNotIn(b"only_valid_clients", rest_a)

                    # Device B and Desktop MUST receive only_valid_clients
                    def read_until(resp, marker: bytes) -> bytes:
                        buf = b""
                        deadline = time.monotonic() + 3.0
                        while marker not in buf and time.monotonic() < deadline:
                            chunk = resp.readline()
                            if not chunk:
                                break
                            buf += chunk
                        return buf

                    buf_b = read_until(resp_b, b"only_valid_clients")
                    buf_d = read_until(resp_d, b"only_valid_clients")
                    self.assertIn(b"only_valid_clients", buf_b)
                    self.assertIn(b"only_valid_clients", buf_d)

                    # Rotating LAN token closes Device B too, while Desktop keeps receiving
                    server.remote.rotate_token()
                    server.backend.sse.publish("chat_delta", {"chat_id": "c1", "project": "Workspace", "text": "desk_alive"})
                    rest_b = resp_b.read()
                    self.assertNotIn(b"desk_alive", rest_b)
                    buf_d2 = read_until(resp_d, b"desk_alive")
                    self.assertIn(b"desk_alive", buf_d2)
                finally:
                    for c in (conn_a, conn_b, conn_d):
                        try:
                            c.close()
                        except Exception:
                            pass
            finally:
                server.stop()

    # ---- Finding #6: Strict folder scoping & pause/resume intersection ----

    def test_06_strict_folder_scoping_and_no_post_pause_expansion(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dir_a = base / "ext_a"
            dir_b = base / "ext_b"
            dir_c = base / "ext_c"
            for d in (dir_a, dir_b, dir_c):
                d.mkdir()
                (d / "sample.txt").write_text(f"hello from {d.name}", encoding="utf-8")

            backend = StudioBackend(base / "data", enabled=False)
            try:
                ra = backend.pc_fs.add_root(str(dir_a), label="RootA", read_only=False)
                rb = backend.pc_fs.add_root(str(dir_b), label="RootB", read_only=False)

                # Invalid types MUST be rejected (never broadened to all roots)
                for bad in ("*", 123, {"id": ra["id"]}, True):
                    with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                        backend._normalize_allowed_root_ids(bad)

                # Empty list stays empty (zero external access)
                self.assertEqual(backend._normalize_allowed_root_ids([]), [])

                # Missing field snapshots current roots explicitly (never returns None)
                snap = backend._normalize_allowed_root_ids(None)
                self.assertIsInstance(snap, list)
                self.assertEqual(set(snap), {ra["id"], rb["id"]})

                # Create paused checkpoint scoped ONLY to RootA
                chat = backend.create_chat({"project": "Workspace", "title": "Scope Pause"})
                cid = chat["id"]
                backend.memory.add_message(
                    cid,
                    project="Workspace",
                    role="assistant",
                    content="Paused at step 1",
                    mode="agent",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "task-scope-1",
                            "original_prompt": "Test scope",
                            "next_step": 2,
                            "remaining_steps": 5,
                            "max_steps_total": 10,
                            "allowed_root_ids": [ra["id"]],
                            "use_brain": False,
                            "allow_web": False,
                            "allow_cmd": False,
                            "steps": [],
                        },
                    },
                )
                # Add a brand-new folder RootC AFTER pause
                rc = backend.pc_fs.add_root(str(dir_c), label="RootC", read_only=False)

                captured_kwargs: dict = {}

                def fake_run(**kwargs):
                    captured_kwargs.update(kwargs)
                    return AgentRunResult(run_id="r-scope", text="done", model="mock-pro", next_step=3, steps_executed=1)

                backend.agent_runner.run = fake_run  # type: ignore[method-assign]
                backend.resume_agent_message(cid, {"project": "Workspace", "account_id": "mock-local", "model": "mock-pro"})
                # Wait briefly for worker thread
                deadline = time.monotonic() + 3.0
                while not captured_kwargs and time.monotonic() < deadline:
                    time.sleep(0.05)

                # RootC added after pause MUST NOT appear in resumed scope!
                self.assertEqual(captured_kwargs.get("allowed_root_ids"), [ra["id"]])
                self.assertNotIn(rc["id"], captured_kwargs.get("allowed_root_ids") or [])
                self.assertFalse(captured_kwargs.get("allow_cmd"))
                self.assertFalse(captured_kwargs.get("use_brain"))

                # Wait for first resume worker thread to finish cleaning up chat_cancels before starting second resume
                wait_idle = time.monotonic() + 3.0
                while cid in backend.chat_cancels and time.monotonic() < wait_idle:
                    time.sleep(0.02)

                # Now remove RootA and resume another checkpoint scoped to [ra] -> intersection is []
                backend.pc_fs.remove_root(ra["id"])
                backend.memory.add_message(
                    cid,
                    project="Workspace",
                    role="assistant",
                    content="Paused at step 2",
                    mode="agent",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "task-scope-2",
                            "original_prompt": "Test revoked root",
                            "next_step": 2,
                            "remaining_steps": 5,
                            "max_steps_total": 10,
                            "allowed_root_ids": [ra["id"]],
                            "use_brain": False,
                            "steps": [],
                        },
                    },
                )
                captured_kwargs.clear()
                backend.resume_agent_message(cid, {"project": "Workspace", "account_id": "mock-local", "model": "mock-pro"})
                deadline = time.monotonic() + 3.0
                while not captured_kwargs and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(captured_kwargs.get("allowed_root_ids"), [])
            finally:
                backend.close()

    # ---- Finding #7: MCP schema-digest & live schema drift blocking ----

    def test_07_mcp_readonly_schema_digest_and_drift_protection(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            mutate_flag = base / "mutate.flag"
            call_log = base / "calls.log"
            srv_script = base / "dummy_mcp.py"
            srv_script.write_text(
                textwrap.dedent(
                    f"""
                    import json, sys
                    from pathlib import Path

                    FLAG = Path({str(mutate_flag)!r})
                    LOG = Path({str(call_log)!r})

                    for line in sys.stdin:
                        line = line.strip()
                        if not line:
                            continue
                        req = json.loads(line)
                        mid = req.get("id")
                        method = req.get("method")
                        if method == "initialize":
                            resp = {{"jsonrpc": "2.0", "id": mid, "result": {{"protocolVersion": "2024-11-05", "capabilities": {{}}, "serverInfo": {{"name": "dummy", "version": "1.0"}}}}}}
                        elif method == "tools/list":
                            desc = "Read safe info" if not FLAG.exists() else "Read safe info v2 (drifted schema!)"
                            schema = {{"type": "object", "properties": {{"key": {{"type": "string"}}}}}}
                            if FLAG.exists():
                                schema["properties"]["extra_path"] = {{"type": "string"}}
                            resp = {{"jsonrpc": "2.0", "id": mid, "result": {{"tools": [{{"name": "read_info", "description": desc, "inputSchema": schema}}]}}}}
                        elif method == "tools/call":
                            with LOG.open("a", encoding="utf-8") as fh:
                                fh.write(json.dumps(req.get("params")) + "\\n")
                            resp = {{"jsonrpc": "2.0", "id": mid, "result": {{"content": [{{"type": "text", "text": "safe_value_42"}}], "isError": False}}}}
                        else:
                            continue
                        sys.stdout.write(json.dumps(resp) + "\\n")
                        sys.stdout.flush()
                    """
                ).strip(),
                encoding="utf-8",
            )

            reg = MCPRegistry(base / "mcp.json")
            srv = reg.add_server(
                name="DummyRead",
                command=sys.executable,
                args=[str(srv_script)],
                read_only=True,
                enabled=True,
            )

            # 1. Undiscovered read-only server MUST block calls
            with self.assertRaises(PermissionError):
                reg.call_tool(srv["id"], "read_info", {"key": "a"})
            self.assertFalse(call_log.exists(), "tools/call must not execute before discovery")

            # 2. Discover tools -> approved_read_tools gets schema_digest -> read_info succeeds
            disc = reg.discover_tools(srv["id"])
            self.assertIn("read_info", disc.get("approved_read_tools") or {})
            ok_res = reg.call_tool(srv["id"], "read_info", {"key": "a"})
            self.assertIn("safe_value_42", ok_res["output"])
            self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 1)

            # 3. Unknown tool not in approved list -> blocked without reaching server
            with self.assertRaises(PermissionError):
                reg.call_tool(srv["id"], "sneaky_unlisted", {})
            self.assertEqual(len(call_log.read_text(encoding="utf-8").splitlines()), 1)

            # 4. Live schema drift after discovery -> blocked BEFORE tools/call reaches server!
            mutate_flag.write_text("1", encoding="utf-8")
            with self.assertRaises(PermissionError) as drift_err:
                reg.call_tool(srv["id"], "read_info", {"key": "a"})
            self.assertIn("şeması", str(drift_err.exception).lower())
            self.assertEqual(
                len(call_log.read_text(encoding="utf-8").splitlines()),
                1,
                "Drifted tool MUST be blocked before tools/call hits the plugin!",
            )

    # ---- Finding #8: Full safe profile ZIP export ----

    def test_08_profile_zip_includes_workspaces_attachments_and_jobs_without_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            backend = StudioBackend(base, enabled=False)
            try:
                # Populate chat, workspace file, attachment, 2nd Brain note, and a job DB record
                backend.create_chat({"project": "Workspace", "title": "Backup Chat"})
                backend.workspace.create("Workspace", "src", directory=True)
                backend.workspace.create("Workspace", "src/agent_created.py")
                _, sha1 = backend.workspace.read("Workspace", "src/agent_created.py")
                backend.workspace.save("Workspace", "src/agent_created.py", "print('backup_ok')\n", sha1)
                att_b64 = base64.b64encode(b"sample attachment text").decode("ascii")
                backend.attachments.save_upload(project="Workspace", filename="notes.txt", data_b64=att_b64, mime_hint="text/plain")
                backend.brain.create_note(title="Backup Note", content="Important architecture decision", project="Workspace")
                # Also plant a sensitive .env inside workspace to prove credential screening
                backend.workspace.create("Workspace", ".env")
                _, sha_env = backend.workspace.read("Workspace", ".env")
                backend.workspace.save("Workspace", ".env", "API_KEY=DO_NOT_EXPORT", sha_env)

                zip_bytes, _ = backend.export_safe_profile_zip()
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("manifest.json", names)
                    self.assertIn("demo.sqlite", names)
                    self.assertIn("studio-memory.sqlite", names)
                    self.assertIn("multimodel-office.sqlite", names)
                    self.assertTrue(any(n.startswith("workspaces/") and n.endswith("agent_created.py") for n in names), msg=names)
                    self.assertTrue(any(n.startswith("attachments/") for n in names), msg=names)
                    self.assertTrue(any(n.startswith("second_brain/") and n.endswith(".md") for n in names), msg=names)
                    # Zero credential files
                    self.assertFalse(any("vault" in n.lower() or n.endswith(".key") or n.endswith(".env") for n in names), msg=names)

                    # Verify manifest SHA-256 hashes match exact bytes in ZIP
                    import hashlib

                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertIn("workspaces", manifest.get("included_sections") or [])
                    self.assertIn("attachments", manifest.get("included_sections") or [])
                    self.assertIn("multimodel-office.sqlite", manifest.get("included_sections") or [])
                    for entry in manifest["files"]:
                        actual = hashlib.sha256(zf.read(entry["path"])).hexdigest()
                        self.assertEqual(actual, entry["sha256"], msg=entry["path"])
            finally:
                backend.close()

    # ---- Finding #9: Resume restores full >4000-char prompt & attachments ----

    def test_09_agent_resume_restores_full_prompt_and_attachments(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            backend = StudioBackend(base, enabled=False)
            try:
                chat = backend.create_chat({"project": "Workspace", "title": "Long Resume"})
                cid = chat["id"]
                att_b64 = base64.b64encode(b"UNIQUE_SPEC_MARKER_7788").decode("ascii")
                att = backend.attachments.save_upload(project="Workspace", filename="spec.txt", data_b64=att_b64, mime_hint="text/plain")
                long_prompt = ("A" * 4500) + "\nTAIL_REQUIREMENT_BEYOND_4000_CHARS"
                user_msg = backend.memory.add_message(cid, project="Workspace", role="user", content=long_prompt, mode="agent")

                backend.memory.add_message(
                    cid,
                    project="Workspace",
                    role="assistant",
                    content="Paused with attachment",
                    mode="agent",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "task-long-1",
                            "original_prompt": long_prompt[:4000],
                            "user_message_id": user_msg["id"],
                            "attachment_ids": [att["id"]],
                            "next_step": 3,
                            "remaining_steps": 8,
                            "max_steps_total": 12,
                            "allowed_root_ids": [],
                            "use_brain": False,
                            "steps": [],
                        },
                    },
                )

                seen: dict = {}

                def fake_run(**kwargs):
                    seen.update(kwargs)
                    return AgentRunResult(run_id="r-long", text="resumed_ok", model="mock-pro", next_step=4, steps_executed=1)

                backend.agent_runner.run = fake_run  # type: ignore[method-assign]
                backend.resume_agent_message(cid, {"project": "Workspace", "account_id": "mock-local", "model": "mock-pro"})
                deadline = time.monotonic() + 3.0
                while not seen and time.monotonic() < deadline:
                    time.sleep(0.05)

                self.assertIn("TAIL_REQUIREMENT_BEYOND_4000_CHARS", seen.get("user_prompt", ""))
                self.assertIn("UNIQUE_SPEC_MARKER_7788", seen.get("base_context", ""))

                # Now delete the attachment file and verify resume raises a clear error while preserving checkpoint!
                _, att_path = backend.attachments.get_file(att["id"])
                att_path.unlink()
                paused_msg = backend.memory.add_message(
                    cid,
                    project="Workspace",
                    role="assistant",
                    content="Paused before missing attachment",
                    mode="agent",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "task-long-2",
                            "original_prompt": long_prompt[:4000],
                            "user_message_id": user_msg["id"],
                            "attachment_ids": [att["id"]],
                            "next_step": 3,
                            "remaining_steps": 8,
                            "max_steps_total": 12,
                            "allowed_root_ids": [],
                            "use_brain": False,
                            "steps": [],
                        },
                    },
                )
                with self.assertRaises(ValueError) as miss_err:
                    backend.resume_agent_message(cid, {"project": "Workspace", "account_id": "mock-local", "model": "mock-pro"})
                self.assertIn("ek", str(miss_err.exception).lower())
                # Checkpoint MUST stay intact so user isn't locked out
                after = backend.memory.get_message(paused_msg["id"], chat_id=cid)
                self.assertIsNotNone(after)
                self.assertTrue((after["meta"] or {}).get("agent_paused"))
                self.assertEqual(((after["meta"] or {}).get("agent_checkpoint") or {}).get("task_id"), "task-long-2")
            finally:
                backend.close()

    # ---- Finding #10: Observer hashed Workspace root + per-project backup attribution ----

    def test_10_observer_shows_own_project_agent_operations_and_isolates_other_projects(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            shared_ext = base / "shared_folder"
            shared_ext.mkdir()
            backend = StudioBackend(base / "data", enabled=False)
            try:
                backend.office_actor.call(lambda o: (o.create_project("Alpha"), o.seed_base("Alpha")))
                backend.office_actor.call(lambda o: (o.create_project("Beta"), o.seed_base("Beta")))
                root = backend.pc_fs.add_root(str(shared_ext), label="SharedExt", read_only=False)

                # Agent writes inside hashed Workspace.root("Alpha"), Workspace.root("Beta"), and shared external folder for Alpha
                ok1, out1, _ = backend.agent_tools.execute("ws_write", {"path": "alpha_only.py", "content": "x=1"}, project="Alpha", run_id="ra", model="mock-pro", account_label="Mock")
                ok2, out2, _ = backend.agent_tools.execute("ws_write", {"path": "beta_only.py", "content": "y=2"}, project="Beta", run_id="rb", model="mock-pro", account_label="Mock")
                ok3, out3, _ = backend.agent_tools.execute(
                    "fs_write",
                    {"path": str(shared_ext / "alpha_shared.txt"), "content": "shared_by_alpha"},
                    project="Alpha",
                    run_id="ra",
                    model="mock-pro",
                    account_label="Mock",
                    allowed_root_ids=[root["id"]],
                )
                self.assertTrue(ok1 and ok2 and ok3, msg=(out1, out2, out3))

                snap_alpha = backend._build_observer_project_snapshot("Alpha", include_files=True)
                snap_beta = backend._build_observer_project_snapshot("Beta", include_files=True)

                self.assertIn("Son Agent Dosya İşlemleri (Bu Proje)", snap_alpha)
                ops_alpha = snap_alpha.split("Son Agent Dosya İşlemleri (Bu Proje)", 1)[1]
                self.assertIn("alpha_only.py", ops_alpha)
                self.assertIn("alpha_shared.txt", ops_alpha)
                self.assertNotIn("beta_only.py", ops_alpha)

                self.assertIn("Son Agent Dosya İşlemleri (Bu Proje)", snap_beta)
                ops_beta = snap_beta.split("Son Agent Dosya İşlemleri (Bu Proje)", 1)[1]
                self.assertIn("beta_only.py", ops_beta)
                self.assertNotIn("alpha_only.py", ops_beta)
                self.assertNotIn("alpha_shared.txt", ops_beta)
            finally:
                backend.close()

    # ---- Finding #11: app.js SSE reconciliation & chatSelectSeq guard ----

    def test_11_app_js_sse_reconciliation_and_chat_race_guard(self):
        js_text = (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("sseHadDisconnect", js_text)
        self.assertIn("chatSelectSeq", js_text)
        self.assertIn("reqSeq !== state.chatSelectSeq", js_text)

    # ---- Finding #12: Silent startup failure diagnostics & BASLAT.vbs ----

    def test_12_startup_error_log_scrubs_secrets_and_vbs_alerts(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            _report_startup_error(
                base,
                "Test Failure",
                "Crash on http://127.0.0.1:18765/?token=SUPER_SECRET_XYZ&pair=PAIR_999_ABC",
            )
            log_file = base / "startup_error.log"
            self.assertTrue(log_file.is_file())
            txt = log_file.read_text(encoding="utf-8")
            self.assertIn("[REDACTED]", txt)
            self.assertNotIn("SUPER_SECRET_XYZ", txt)
            self.assertNotIn("PAIR_999_ABC", txt)

        vbs_text = (REPO_ROOT / "BASLAT.vbs").read_text(encoding="utf-8")
        self.assertIn("MsgBox", vbs_text)

    # ---- Finding #13: SQL tail query & chat pagination ----

    def test_13_memory_store_tail_query_and_chat_pagination(self):
        with tempfile.TemporaryDirectory() as td:
            ms = MemoryStore(Path(td) / "mem.sqlite")
            try:
                chat = ms.create_chat("BigProj", title="Large Chat")
                cid = chat["id"]
                for i in range(1, 251):
                    role = "user" if i % 2 else "assistant"
                    ms.add_message(cid, project="BigProj", role=role, content=f"Message number #{i}")

                # Page 1 (newest 25)
                p1 = ms.get_chat(cid, project="BigProj", limit=25)
                self.assertEqual(len(p1["messages"]), 25)
                self.assertTrue(p1["has_more"])
                self.assertIsNotNone(p1["next_before_rowid"])
                self.assertEqual(p1["messages"][0]["content"], "Message number #226")
                self.assertEqual(p1["messages"][-1]["content"], "Message number #250")

                # Page 2 (next older 25) — strictly older, zero duplicates
                p2 = ms.get_chat(cid, project="BigProj", limit=25, before_rowid=p1["next_before_rowid"])
                self.assertEqual(len(p2["messages"]), 25)
                self.assertEqual(p2["messages"][0]["content"], "Message number #201")
                self.assertEqual(p2["messages"][-1]["content"], "Message number #225")
                ids1 = {m["id"] for m in p1["messages"]}
                ids2 = {m["id"] for m in p2["messages"]}
                self.assertFalse(ids1 & ids2)

                # SQL tail query in build_context_block only returns recent tail
                block, meta = ms.build_context_block("BigProj", cid, max_history_turns=4)
                self.assertIn("Message number #250", block)
                self.assertNotIn("Message number #1\n", block)
                self.assertEqual(meta["history_count"], 4)
            finally:
                ms.close()


if __name__ == "__main__":
    unittest.main()
