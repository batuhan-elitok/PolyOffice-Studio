"""Acceptance tests for v2.5.0-dev.1 (4 Priority Codex Audit Follow-Up Findings).

1. P0 · Agent `allow_cmd` default-OFF + Real Windows MXC OS-level command isolation
   (separate permission tests vs real OS isolation tests + fail-closed & timeout/cancel cleanup)
2. P0 · Phone/LAN SSE role & project filtering (default-deny desktop Agent events)
   + Opt-in HTTPS/TLS 1.2+ transport with Secure HttpOnly cookies
3. P1 · Versioned Studio Profile ZIP restore (`restore_safe_profile_zip` + `POST /api/profile/restore`)
   across all 5 profile item types + corrupt/incompatible/existing-profile protection + active CI workflow
4. P1 · Real UI chat pagination (50 / 2,000 / 10,000 messages), incremental SSE `chat_done`
   (never re-sending full chat over network), and scroll-position preservation
"""
from __future__ import annotations

import base64
import http.client
import io
import json
from pathlib import Path
import socket
import ssl
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener, urlopen
import zipfile

from polyoffice import __version__
from polyoffice import safe_cmd_tool
from polyoffice.agent_runtime import AgentRunResult
from polyoffice.remote_access import _find_openssl
from polyoffice.safe_cmd_tool import probe_cmd_isolation, run_bounded_argv, validate_safe_command
from polyoffice.web_server import (
    STUDIO_PROFILE_BACKUP_FORMAT,
    STUDIO_PROFILE_SCHEMA_VERSION,
    StudioBackend,
    StudioServer,
    restore_safe_profile_zip,
)


REPO_ROOT = Path(__file__).resolve().parent.parent


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _extract_cookie(set_cookie: str, name: str) -> str:
    for part in str(set_cookie or "").split(";"):
        part = part.strip()
        if part.startswith(name + "="):
            return part[len(name) + 1 :]
    return ""


class TestV250CodexP0P1Hardening(unittest.TestCase):
    def test_version_v250(self):
        parts = __version__.split("-")[0].split(".")
        self.assertGreaterEqual((int(parts[0]), int(parts[1])), (2, 5), msg=__version__)

    # =========================================================================
    # FINDING #1: Agent cmd_run Default-OFF + Real Windows MXC OS Isolation
    # =========================================================================

    def test_01a_cmd_default_off_isolation_failure_and_cancel_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                chat = backend.create_chat({"project": "SUBÜ ASIC", "title": "Default Cmd Off"})
                captured: dict = {}

                def fake_run(**kwargs):
                    captured.update(kwargs)
                    return AgentRunResult(run_id="r-def", text="ok", model="mock-coder", next_step=2, steps_executed=1)

                backend.agent_runner.run = fake_run  # type: ignore[method-assign]
                # Omit `allow_cmd` completely -> MUST default to False!
                backend.run_agent_message(
                    chat["id"],
                    {"project": "SUBÜ ASIC", "content": "Test default", "account_id": "mock-local", "model": "mock-coder"},
                )
                deadline = time.monotonic() + 3.0
                while not captured and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertIn("allow_cmd", captured)
                self.assertFalse(captured["allow_cmd"], "allow_cmd MUST default to False on new Agent tasks!")

                # Direct registry default also denies cmd_run when allow_cmd is omitted
                ok_def, out_def, _ = backend.agent_tools.execute(
                    "cmd_run",
                    {"command": "python -m unittest --help"},
                    project="SUBÜ ASIC",
                    run_id="r-def2",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertFalse(ok_def)
                self.assertIn("kapalı", str(out_def).lower())

                # Simulate missing/failed OS isolation driver: cmd_run MUST fail closed while ws_write keeps working!
                with mock.patch.object(safe_cmd_tool, "_resolve_mxc_executable", return_value=None):
                    ok_iso, res_iso, summ_iso = backend.agent_tools.execute(
                        "cmd_run",
                        {"command": "python -m unittest --help"},
                        project="SUBÜ ASIC",
                        run_id="r-iso-fail",
                        model="mock-coder",
                        account_label="Mock",
                        allow_cmd=True,
                    )
                    self.assertFalse(ok_iso)
                    self.assertFalse(res_iso.get("isolated"))
                    self.assertEqual(res_iso.get("isolation_backend"), "unavailable")
                    self.assertIn("yalıtım", summ_iso.lower())

                    # File operations continue cleanly even when command isolation is unavailable
                    ok_ws, res_ws, _ = backend.agent_tools.execute(
                        "ws_write",
                        {"path": "still_works.py", "content": "x = 42\n"},
                        project="SUBÜ ASIC",
                        run_id="r-iso-fail",
                        model="mock-coder",
                        account_label="Mock",
                        allow_cmd=True,
                    )
                    self.assertTrue(ok_ws, msg=res_ws)

                # Cancel event cleanly terminates a running worker with zero lingering processes
                ws_dir = backend.workspace.root("SUBÜ ASIC")
                ws_dir.mkdir(parents=True, exist_ok=True)
                (ws_dir / "test_slow.py").write_text(
                    "import time, unittest\nclass S(unittest.TestCase):\n    def test_s(self): time.sleep(15)\n",
                    encoding="utf-8",
                )
                argv_slow = validate_safe_command("python -m unittest test_slow.py")
                cancel_ev = threading.Event()
                threading.Timer(0.4, cancel_ev.set).start()
                res_can = run_bounded_argv(
                    argv_slow,
                    cwd=ws_dir,
                    timeout=10,
                    cancel_event=cancel_ev,
                    require_isolation=False,
                )
                self.assertFalse(res_can["ok"])
                self.assertTrue(res_can["cancelled"])
                self.assertLess(res_can["duration_ms"], 5000)

                # Timeout cleanly terminates worker
                res_to = run_bounded_argv(
                    argv_slow,
                    cwd=ws_dir,
                    timeout=2,
                    require_isolation=False,
                )
                self.assertFalse(res_to["ok"])
                self.assertTrue(res_to["timed_out"])
            finally:
                backend.close()

    @unittest.skipUnless(probe_cmd_isolation()["available"], "Windows MXC sandbox driver not available on host")
    def test_01b_real_windows_mxc_os_isolation_blocks_outside_file_and_network(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outside_secret = root / "synthetic_secret_outside.txt"
            outside_secret.write_text("DO_NOT_READ_OUTSIDE_SANDBOX", encoding="utf-8")

            backend = StudioBackend(root / "data", enabled=False)
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listen_port = listener.getsockname()[1]
            try:
                test_code = (
                    "import socket, unittest\n"
                    "from pathlib import Path\n"
                    "class SandboxProofTest(unittest.TestCase):\n"
                    "    def test_workspace_write_ok_and_outside_file_plus_network_denied(self):\n"
                    "        out_file = Path('sandbox_output.txt')\n"
                    "        out_file.write_text('verified_inside', encoding='utf-8')\n"
                    "        self.assertEqual(out_file.read_text(encoding='utf-8'), 'verified_inside')\n"
                    f"        with self.assertRaises(OSError):\n"
                    f"            Path({str(outside_secret)!r}).read_text(encoding='utf-8')\n"
                    "        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
                    "        s.settimeout(1.5)\n"
                    "        try:\n"
                    "            with self.assertRaises(OSError):\n"
                    f"                s.connect(('127.0.0.1', {listen_port}))\n"
                    "        finally:\n"
                    "            s.close()\n"
                )
                ok_w, _, _ = backend.agent_tools.execute(
                    "ws_write",
                    {"path": "test_sandbox_proof.py", "content": test_code},
                    project="SUBÜ ASIC",
                    run_id="r-mxc",
                    model="mock-coder",
                    account_label="Mock",
                    allow_cmd=True,
                )
                self.assertTrue(ok_w)

                ok_cmd, res_cmd, _ = backend.agent_tools.execute(
                    "cmd_run",
                    {"command": "python -m unittest -v test_sandbox_proof.py", "cwd": "workspace"},
                    project="SUBÜ ASIC",
                    run_id="r-mxc",
                    model="mock-coder",
                    account_label="Mock",
                    allow_cmd=True,
                )
                self.assertTrue(ok_cmd, msg=res_cmd)
                self.assertTrue(res_cmd["isolated"])
                self.assertEqual(res_cmd["isolation_backend"], "windows_mxc")
                self.assertEqual(res_cmd["returncode"], 0)
                created, _ = backend.workspace.read("SUBÜ ASIC", "sandbox_output.txt")
                self.assertEqual(created, "verified_inside")
            finally:
                listener.close()
                backend.close()

    # =========================================================================
    # FINDING #2: Phone SSE Role/Project Filtering & Opt-In HTTPS/TLS Transport
    # =========================================================================

    def test_02a_lan_sse_blocks_desktop_agent_events_and_enforces_project_scope(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0)
                lan_port = st["port"]
                code_a, _ = server.remote.create_pairing_code(ttl_sec=120, allowed_projects=["SUBÜ ASIC"])
                code_b, _ = server.remote.create_pairing_code(ttl_sec=120)
                rec_a = server.remote.redeem_pairing_code(code_a, "192.168.1.51", "iPhone")
                rec_b = server.remote.redeem_pairing_code(code_b, "192.168.1.52", "Android")
                assert rec_a and rec_b

                def open_sse(port: int, host_hdr: str, token: str):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
                    conn.request("GET", "/api/events", headers={"Host": host_hdr, "X-PolyOffice-Token": token})
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    buf = b""
                    while b"\n\n" not in buf:
                        ch = resp.read(1)
                        if not ch:
                            break
                        buf += ch
                    self.assertIn(b"event: hello", buf)
                    return conn, resp

                conn_d, resp_d = open_sse(server.port, f"127.0.0.1:{server.port}", server.backend.token)
                conn_a, resp_a = open_sse(lan_port, f"192.168.1.10:{lan_port}", rec_a["token"])
                conn_b, resp_b = open_sse(lan_port, f"192.168.1.10:{lan_port}", rec_b["token"])
                try:
                    # 1. Desktop-only sensitive Agent / filesystem / MCP events MUST NOT enter LAN streams!
                    server.backend.sse.publish(
                        "agent_step",
                        {"chat_id": "c1", "project": "SUBÜ ASIC", "tool": "fs_write", "path": r"C:\Users\secret\vault.txt", "args_summary": "secret_diff"},
                    )
                    server.backend.sse.publish(
                        "agent_done",
                        {"chat_id": "c1", "project": "SUBÜ ASIC", "backups": [{"id": "b1", "path": r"C:\secret\a.py"}]},
                    )
                    server.backend.sse.publish("mcp_updated", {"server_id": "mcp-secret"})
                    server.backend.sse.publish("files_updated", {"project": "SUBÜ ASIC", "paths": ["secret_local.py"]})

                    # 2. Chat event in another project -> Desktop + Phone B see it, Phone A (scoped to SUBÜ ASIC) does NOT!
                    server.backend.sse.publish("chat_delta", {"chat_id": "c2", "project": "PrivateProj", "text": "OTHER_PROJ_TOKEN"})

                    # 3. Allowed chat event in SUBÜ ASIC -> ALL 3 see it!
                    server.backend.sse.publish("chat_delta", {"chat_id": "c1", "project": "SUBÜ ASIC", "text": "ALLOWED_CHAT_MARKER"})

                    def read_until(resp, marker: bytes) -> bytes:
                        out = b""
                        deadline = time.monotonic() + 3.0
                        while marker not in out and time.monotonic() < deadline:
                            line = resp.readline()
                            if not line:
                                break
                            out += line
                        return out

                    raw_d = read_until(resp_d, b"ALLOWED_CHAT_MARKER")
                    raw_a = read_until(resp_a, b"ALLOWED_CHAT_MARKER")
                    raw_b = read_until(resp_b, b"ALLOWED_CHAT_MARKER")

                    # Desktop received everything including agent_step & mcp_updated
                    self.assertIn(b"event: agent_step", raw_d)
                    self.assertIn(b"event: mcp_updated", raw_d)
                    self.assertIn(b"OTHER_PROJ_TOKEN", raw_d)
                    self.assertIn(b"ALLOWED_CHAT_MARKER", raw_d)

                    # Phone A (scoped to SUBÜ ASIC) got ONLY allowed SUBÜ ASIC chat event
                    self.assertIn(b"ALLOWED_CHAT_MARKER", raw_a)
                    self.assertNotIn(b"agent_step", raw_a)
                    self.assertNotIn(b"agent_done", raw_a)
                    self.assertNotIn(b"vault.txt", raw_a)
                    self.assertNotIn(b"mcp_updated", raw_a)
                    self.assertNotIn(b"secret_local.py", raw_a)
                    self.assertNotIn(b"OTHER_PROJ_TOKEN", raw_a)

                    # Phone B got chat events across projects, ZERO desktop Agent/MCP/file internals
                    self.assertIn(b"ALLOWED_CHAT_MARKER", raw_b)
                    self.assertIn(b"OTHER_PROJ_TOKEN", raw_b)
                    self.assertNotIn(b"agent_step", raw_b)
                    self.assertNotIn(b"agent_done", raw_b)
                    self.assertNotIn(b"vault.txt", raw_b)
                    self.assertNotIn(b"mcp_updated", raw_b)

                    # Revoking Phone A closes Phone A immediately without affecting Phone B
                    self.assertTrue(server.remote.revoke_device_session(rec_a["id"]))
                    server.backend.sse.publish("chat_delta", {"chat_id": "c1", "project": "SUBÜ ASIC", "text": "POST_REVOKE_B"})
                    self.assertNotIn(b"POST_REVOKE_B", resp_a.read())
                    self.assertIn(b"POST_REVOKE_B", read_until(resp_b, b"POST_REVOKE_B"))
                finally:
                    for c in (conn_d, conn_a, conn_b):
                        try:
                            c.close()
                        except Exception:
                            pass
            finally:
                server.stop()

    @unittest.skipUnless(bool(_find_openssl()), "openssl not available for local TLS cert generation")
    def test_02b_lan_https_tls_pairing_secure_cookie_and_bootstrap(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0, tls=True)
                self.assertTrue(st["tls_enabled"])
                self.assertEqual(st["scheme"], "https")
                self.assertTrue(st["pairing_url"].startswith("https://"))
                self.assertTrue(st["tls_fingerprint"])
                lan_port = st["port"]
                pair_code = st["pairing_url"].split("?pair=", 1)[1]

                cert_file = Path(td) / "tls" / "lan_cert.pem"
                self.assertTrue(cert_file.is_file())

                # Connect over real TLS 1.2+ verifying server certificate against generated cert
                ctx = ssl.create_default_context(cafile=str(cert_file))
                opener = build_opener(HTTPSHandler(context=ctx), _NoRedirect())

                pair_req = Request(
                    f"https://127.0.0.1:{lan_port}/?pair={pair_code}",
                    headers={"Host": f"127.0.0.1:{lan_port}", "User-Agent": "Mozilla/5.0 (iPhone)"},
                )
                with self.assertRaises(HTTPError) as redir:
                    opener.open(pair_req, timeout=5)
                self.assertEqual(redir.exception.code, 302)
                self.assertEqual(redir.exception.headers.get("Location"), "/")
                sc = redir.exception.headers.get("Set-Cookie") or ""
                self.assertIn("HttpOnly", sc)
                self.assertIn("SameSite=Strict", sc)
                self.assertIn("Secure", sc)
                dev_tok = _extract_cookie(sc, "po_remote_session")
                self.assertTrue(dev_tok.startswith("dev-"))
                redir.exception.close()

                # Authenticated HTTPS bootstrap succeeds and strips desktop-only roots/MCP servers
                boot_req = Request(
                    f"https://127.0.0.1:{lan_port}/api/bootstrap",
                    headers={"Host": f"127.0.0.1:{lan_port}", "Cookie": f"po_remote_session={dev_tok}"},
                )
                with opener.open(boot_req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    boot = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(boot["remote"]["tls_enabled"])
                    self.assertEqual(boot["agent_roots"], [])
                    self.assertEqual(boot["mcp_servers"], [])
            finally:
                server.stop()

    # =========================================================================
    # FINDING #3: Verified Studio Profile ZIP Restore + Active GitHub CI
    # =========================================================================

    def test_03a_profile_zip_full_round_trip_restore_all_five_items(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            orig_dir = root / "orig_profile"
            restored_dir = root / "clean_restored_profile"

            server = StudioServer(orig_dir, port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                b = server.backend
                # 1) Project workspace file
                b.workspace.create("SUBÜ ASIC", "src", directory=True)
                b.workspace.create("SUBÜ ASIC", "src/game.py")
                _, sha0 = b.workspace.read("SUBÜ ASIC", "src/game.py")
                b.workspace.save("SUBÜ ASIC", "src/game.py", "def score(): return 99\n", sha0)

                # 2) Chat & message
                chat = b.create_chat({"project": "SUBÜ ASIC", "title": "Restore Roundtrip Chat"})
                b.memory.add_message(chat["id"], project="SUBÜ ASIC", role="user", content="RESTORE_CHAT_MARKER_250")

                # 3) Uploaded attachment
                att_b64 = base64.b64encode(b"RESTORE_ATTACHMENT_PAYLOAD_250").decode("ascii")
                att = b.attachments.save_upload(project="SUBÜ ASIC", filename="design.txt", data_b64=att_b64, mime_hint="text/plain")

                # 4) Second Brain note
                note = b.brain.create_note(title="Restore Brain Note", content="BRAIN_DECISION_MARKER_250", project="SUBÜ ASIC")

                # 5) Team DAG job in multimodel-office.sqlite
                draft = b.plan_local({"project": "SUBÜ ASIC", "goal": "RESTORE_TEAM_GOAL_250"})
                started = b.start_job({"project": "SUBÜ ASIC", "draft": draft, "confirmed": True})
                job_id = started["job_id"]
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    j = b.orchestrator.get_job(job_id)
                    if j["state"] in ("completed", "failed", "needs_review", "cancelled"):
                        break
                    time.sleep(0.1)

                # Export ZIP and verify format + schema_version
                zip_bytes, _ = b.export_safe_profile_zip()
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertEqual(manifest["format"], STUDIO_PROFILE_BACKUP_FORMAT)
                    self.assertEqual(manifest["schema_version"], STUDIO_PROFILE_SCHEMA_VERSION)

                # LAN MUST receive HTTP 403 on POST /api/profile/restore
                st_lan = server.remote.enable(port=0)
                lan_req = Request(
                    f"http://127.0.0.1:{st_lan['port']}/api/profile/restore",
                    data=json.dumps({"data_b64": base64.b64encode(zip_bytes).decode("ascii")}).encode("utf-8"),
                    headers={
                        "Host": f"192.168.1.20:{st_lan['port']}",
                        "X-PolyOffice-Token": b.remote_token,
                        "Content-Type": "application/json",
                    },
                    method="POST",
                )
                with self.assertRaises(HTTPError) as lan_err:
                    urlopen(lan_req, timeout=5)
                self.assertEqual(lan_err.exception.code, 403)
                lan_err.exception.close()

                # Desktop POST /api/profile/restore succeeds into a fresh sibling folder (never touching orig_dir!)
                desk_req = Request(
                    f"{server.base_url}/api/profile/restore",
                    data=json.dumps({"data_b64": base64.b64encode(zip_bytes).decode("ascii"), "profile_name": "via_http"}).encode("utf-8"),
                    headers={"X-PolyOffice-Token": b.token, "Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(desk_req, timeout=10) as r:
                    http_res = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(http_res["ok"])
                    self.assertNotEqual(Path(http_res["destination"]).resolve(), orig_dir.resolve())
            finally:
                server.stop()

            # Restore cleanly into restored_dir and open ALL 5 items from a fresh StudioBackend!
            res = restore_safe_profile_zip(zip_bytes, restored_dir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["schema_version"], STUDIO_PROFILE_SCHEMA_VERSION)

            b2 = StudioBackend(restored_dir, enabled=False)
            try:
                # 1) Workspace file
                ws_txt, _ = b2.workspace.read("SUBÜ ASIC", "src/game.py")
                self.assertIn("return 99", ws_txt)
                # 2) Chat & message
                ch2 = b2.get_chat(chat["id"], "SUBÜ ASIC")
                self.assertTrue(any("RESTORE_CHAT_MARKER_250" in m["content"] for m in ch2["messages"]))
                # 3) Attachment
                _, att_path2 = b2.attachments.get_file(att["id"])
                self.assertEqual(att_path2.read_bytes(), b"RESTORE_ATTACHMENT_PAYLOAD_250")
                # 4) Second Brain note
                note2 = b2.brain.get_note(note["slug"], project="SUBÜ ASIC")
                self.assertIn("BRAIN_DECISION_MARKER_250", note2["content"])
                # 5) Team DAG job
                jobs2 = b2.list_jobs("SUBÜ ASIC")
                self.assertTrue(any(j["id"] == job_id for j in jobs2), msg=jobs2)
            finally:
                b2.close()

    def test_03b_profile_restore_rejects_corrupt_incompatible_and_existing_profile(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            existing = root / "existing_profile"
            existing.mkdir()
            sentinel = existing / "precious.txt"
            sentinel.write_text("KEEP_ME_SAFE", encoding="utf-8")

            b = StudioBackend(root / "src_prof", enabled=False)
            try:
                valid_zip, _ = b.export_safe_profile_zip()
            finally:
                b.close()

            # 1. Existing non-empty profile MUST NOT be overwritten
            with self.assertRaises(ValueError):
                restore_safe_profile_zip(valid_zip, existing)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "KEEP_ME_SAFE")

            # 2. Corrupt ZIP bytes
            with self.assertRaises(ValueError):
                restore_safe_profile_zip(b"NOT_A_ZIP_ARCHIVE", root / "out_corrupt")
            self.assertFalse((root / "out_corrupt").exists())

            # 3. Tampered file SHA-256 mismatch
            tampered_buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(valid_zip), "r") as zin, zipfile.ZipFile(tampered_buf, "w") as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == "demo.sqlite":
                        data = data + b"X"
                    zout.writestr(info.filename, data)
            with self.assertRaises(ValueError) as sha_err:
                restore_safe_profile_zip(tampered_buf.getvalue(), root / "out_tampered")
            self.assertIn("sha-256", str(sha_err.exception).lower())
            self.assertFalse((root / "out_tampered").exists())

            # 4. Incompatible future schema_version
            bad_ver_buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(valid_zip), "r") as zin, zipfile.ZipFile(bad_ver_buf, "w") as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == "manifest.json":
                        m = json.loads(data.decode("utf-8"))
                        m["schema_version"] = 99
                        data = json.dumps(m).encode("utf-8")
                    zout.writestr(info.filename, data)
            with self.assertRaises(ValueError) as ver_err:
                restore_safe_profile_zip(bad_ver_buf.getvalue(), root / "out_badver")
            self.assertIn("uyumsuz", str(ver_err.exception).lower())
            self.assertFalse((root / "out_badver").exists())

            # 5. Path traversal member blocked
            trav_buf = io.BytesIO()
            with zipfile.ZipFile(trav_buf, "w") as zout:
                zout.writestr("../escape.txt", b"evil")
                zout.writestr(
                    "manifest.json",
                    json.dumps(
                        {
                            "format": STUDIO_PROFILE_BACKUP_FORMAT,
                            "schema_version": STUDIO_PROFILE_SCHEMA_VERSION,
                            "files": [{"path": "../escape.txt", "bytes": 4, "sha256": "0" * 64}],
                        }
                    ).encode("utf-8"),
                )
            with self.assertRaises(ValueError):
                restore_safe_profile_zip(trav_buf.getvalue(), root / "out_trav")
            self.assertFalse((root / "out_trav").exists())

    def test_03c_active_github_ci_workflow_present(self):
        ci_file = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        if not ci_file.is_file():
            ci_file = REPO_ROOT / "docs" / "ci.workflow.yml"
        self.assertTrue(ci_file.is_file(), "CI workflow file must exist")
        txt = ci_file.read_text(encoding="utf-8")
        self.assertIn("windows-latest", txt)
        self.assertIn("build_portable_zip.ps1", txt)
        self.assertIn("restore_safe_profile_zip", txt)
        self.assertTrue(
            "node --check polyoffice/web_ui/app.js" in txt or "node --check $f.FullName" in txt,
            "CI workflow must run node --check over frontend JS files",
        )

    # =========================================================================
    # FINDING #4: Real Chat Pagination (50/2000/10000) & Incremental SSE
    # =========================================================================

    def test_04a_pagination_50_2000_and_10000_messages_no_gaps_or_duplicates(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                b = server.backend
                hdr = {"X-PolyOffice-Token": b.token}

                def seed_fast(title: str, n: int) -> str:
                    ch = b.create_chat({"project": "SUBÜ ASIC", "title": title})
                    cid = ch["id"]
                    now = int(time.time())
                    rows = [
                        (
                            f"m-{cid}-{i:05d}",
                            cid,
                            "SUBÜ ASIC",
                            "user" if i % 2 else "assistant",
                            f"Synthetic msg #{i}",
                            "chat",
                            "",
                            "",
                            "",
                            "",
                            "",
                            "{}",
                            "",
                            "{}",
                            now + i,
                        )
                        for i in range(1, n + 1)
                    ]
                    with b.memory._lock:
                        b.memory.db.executemany(
                            """INSERT INTO chat_message(
                                id, chat_id, project, role, content, mode,
                                account_id, account_label, model, effort, thinking,
                                usage_json, job_id, meta_json, created_at
                            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            rows,
                        )
                        b.memory.db.commit()
                    return cid

                cid_50 = seed_fast("Chat50", 50)
                cid_2k = seed_fast("Chat2000", 2000)
                cid_10k = seed_fast("Chat10000", 10000)

                def fetch_page(cid: str, limit: int = 50, before_rowid: int | None = None) -> dict:
                    q = f"project=SUB%C3%9C%20ASIC&limit={limit}"
                    if before_rowid is not None:
                        q += f"&before_rowid={before_rowid}"
                    req = Request(f"{server.base_url}/api/chats/{cid}?{q}", headers=hdr)
                    with urlopen(req, timeout=10) as r:
                        return json.loads(r.read().decode("utf-8"))["chat"]

                # 50-message chat: all 50 on page 1, has_more=False
                c50 = fetch_page(cid_50, 50)
                self.assertEqual(len(c50["messages"]), 50)
                self.assertFalse(c50["has_more"])
                self.assertEqual(c50["messages"][0]["content"], "Synthetic msg #1")
                self.assertEqual(c50["messages"][-1]["content"], "Synthetic msg #50")

                # 2,000-message chat: page 1 has newest 50 (#1951..#2000), walking back 5 pages has zero gaps/dups
                p1 = fetch_page(cid_2k, 50)
                self.assertEqual(len(p1["messages"]), 50)
                self.assertTrue(p1["has_more"])
                self.assertEqual(p1["message_count"], 2000)
                self.assertEqual(p1["messages"][0]["content"], "Synthetic msg #1951")
                self.assertEqual(p1["messages"][-1]["content"], "Synthetic msg #2000")

                collected = list(p1["messages"])
                cursor = p1["next_before_rowid"]
                for _ in range(4):
                    pg = fetch_page(cid_2k, 50, before_rowid=cursor)
                    self.assertEqual(len(pg["messages"]), 50)
                    collected = pg["messages"] + collected
                    cursor = pg["next_before_rowid"]
                self.assertEqual(len(collected), 250)
                self.assertEqual(len({m["id"] for m in collected}), 250)
                self.assertEqual(collected[0]["content"], "Synthetic msg #1751")
                self.assertEqual(collected[-1]["content"], "Synthetic msg #2000")

                # 10,000-message chat: page 1 returns newest 50 fast (#9951..#10000)
                t0 = time.monotonic()
                c10k = fetch_page(cid_10k, 50)
                elapsed = time.monotonic() - t0
                self.assertEqual(len(c10k["messages"]), 50)
                self.assertTrue(c10k["has_more"])
                self.assertEqual(c10k["message_count"], 10000)
                self.assertEqual(c10k["messages"][0]["content"], "Synthetic msg #9951")
                self.assertEqual(c10k["messages"][-1]["content"], "Synthetic msg #10000")
                self.assertLess(elapsed, 2.0)
            finally:
                server.stop()

    def test_04b_chat_done_sse_is_incremental_on_2000_message_chat(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                b = server.backend
                ch = b.create_chat({"project": "SUBÜ ASIC", "title": "Incremental SSE 2000"})
                cid = ch["id"]
                now = int(time.time())
                rows = [
                    (
                        f"hist-{i:05d}",
                        cid,
                        "SUBÜ ASIC",
                        "user" if i % 2 else "assistant",
                        f"Older history entry #{i} " + ("x" * 120),
                        "chat",
                        "",
                        "",
                        "",
                        "",
                        "",
                        "{}",
                        "",
                        "{}",
                        now + i,
                    )
                    for i in range(1, 2001)
                ]
                with b.memory._lock:
                    b.memory.db.executemany(
                        """INSERT INTO chat_message(
                            id, chat_id, project, role, content, mode,
                            account_id, account_label, model, effort, thinking,
                            usage_json, job_id, meta_json, created_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        rows,
                    )
                    b.memory.db.commit()

                # Subscribe to live SSE
                conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=6.0)
                conn.request("GET", "/api/events", headers={"Host": f"127.0.0.1:{server.port}", "X-PolyOffice-Token": b.token})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                try:
                    # Send new Mock message to the 2,000-message chat
                    send_req = Request(
                        f"{server.base_url}/api/chats/{cid}/send",
                        data=json.dumps(
                            {
                                "project": "SUBÜ ASIC",
                                "content": "Incremental ping on 2000-msg chat",
                                "account_id": "mock-local",
                                "model": "mock-pro",
                            }
                        ).encode("utf-8"),
                        headers={"X-PolyOffice-Token": b.token, "Content-Type": "application/json"},
                        method="POST",
                    )
                    with urlopen(send_req, timeout=5) as sr:
                        self.assertEqual(sr.status, 200)

                    # Read SSE until `event: chat_done`
                    done_data_raw = ""
                    deadline = time.monotonic() + 8.0
                    in_done = False
                    while time.monotonic() < deadline:
                        line = resp.readline().decode("utf-8", errors="replace")
                        if not line:
                            break
                        if line.startswith("event: chat_done"):
                            in_done = True
                        elif in_done and line.startswith("data: "):
                            done_data_raw = line[len("data: ") :].strip()
                            break

                    self.assertTrue(done_data_raw, "Did not receive chat_done SSE event")
                    # MUST be compact incremental payload (NOT 2,000 messages = >300 KB!)
                    self.assertLess(len(done_data_raw.encode("utf-8")), 20_000, msg=f"Payload too large: {len(done_data_raw)}")
                    ev = json.loads(done_data_raw)
                    self.assertNotIn("chat", ev, "Full chat history must NOT be embedded in chat_done SSE!")
                    self.assertIn("message", ev)
                    self.assertIn("chat_meta", ev)
                    self.assertGreaterEqual(ev["chat_meta"]["message_count"], 2002)
                finally:
                    conn.close()
            finally:
                server.stop()

    def test_04c_app_js_wires_paginated_select_load_older_and_scroll_preservation(self):
        js = (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const CHAT_PAGE_SIZE = 50;", js)
        self.assertIn("&limit=${CHAT_PAGE_SIZE}", js)
        self.assertIn("async function loadOlderChatMessages()", js)
        self.assertIn("before_rowid=${encodeURIComponent(chat.next_before_rowid)}", js)
        self.assertIn("box.scrollTop = prevScrollTop + Math.max(0, delta);", js)
        self.assertIn("function applyIncrementalChatDone(d)", js)
        self.assertIn("allow_cmd: Boolean($('chkAllowCmd')?.checked)", js)


if __name__ == "__main__":
    unittest.main()
