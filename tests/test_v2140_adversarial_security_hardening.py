"""Adversarial Security Hardening Regression Suite (v2.14.0-dev.1).

Verifies Phase 1 security fixes end-to-end on isolated temporary profiles:
1. Cross-port same-site CSRF defense (exact port + Host + Content-Type + Sec-Fetch-Site).
2. HTTP `cli_path` strict executable allowlist (blocks shells/interpreters).
3. Single-use desktop `?launch=<code>` bootstrap (never leaks persistent token into URL/browser args).
4. LAN per-device `allowed_projects` enforced across ALL HTTP GET/POST routes (not just SSE).
5. MCP `force_read_only` & `block_network` enforcement in Agent runtime.
6. SSRF ProxyHandler({}) isolation, OpenAI-compat RFC1918 blocking, and `web_download` executable guard.
7. LAN TLS SAN auto-regeneration when host IP changes.
8. Active `.github/workflows/ci.yml` workflow verification.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.request

from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.budget_guard import ProviderKind
from polyoffice.mcp_client import MCPRegistry
from polyoffice.remote_access import ensure_local_tls_cert, _find_openssl
from polyoffice.vault_v2 import validate_cli_path, validate_openai_compat_url
from polyoffice.web_server import StudioServer


REPO_ROOT = Path(__file__).resolve().parent.parent


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_call(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | dict | None = None,
    follow_redirects: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    data = None
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        data = body
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if follow_redirects
        else urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    )
    try:
        with opener.open(req, timeout=8) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        hdr_map = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        exc.close()
        return int(exc.code), hdr_map, raw


class TestV2140AdversarialSecurityHardening(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2140-")
        self.base_dir = Path(self._tmp.name)
        self.server = StudioServer(self.base_dir, port=0, enabled=False)
        self.server.start(background_discovery=False)

    def tearDown(self):
        try:
            self.server.stop()
        finally:
            self._tmp.cleanup()

    # 1) Cross-Port Same-Site CSRF Defense
    def test_cross_port_and_simple_post_csrf_blocked(self):
        cookie = f"po_session={self.server.backend.token}"
        wrong_port = self.server.port + 1 if self.server.port < 65000 else self.server.port - 1
        payload = json.dumps({"access_mode": "full"}).encode("utf-8")

        # Attack A: Malicious page on another local port (same-site cookie attached!)
        st, _, _ = _http_call(
            f"{self.server.base_url}/api/policy",
            method="POST",
            headers={
                "Cookie": cookie,
                "Origin": f"http://127.0.0.1:{wrong_port}",
                "Content-Type": "application/json",
            },
            body=payload,
        )
        self.assertEqual(st, 401)
        self.assertNotEqual(self.server.backend.policy_store.load().access_mode, "full")

        # Attack B: localhost with wrong port
        st_lh, _, _ = _http_call(
            f"{self.server.base_url}/api/policy",
            method="POST",
            headers={
                "Cookie": cookie,
                "Origin": f"http://localhost:{wrong_port}",
                "Content-Type": "application/json",
            },
            body=payload,
        )
        self.assertEqual(st_lh, 401)

        # Attack C: Simple no-cors text/plain POST even with matching Origin
        st_txt, _, _ = _http_call(
            f"{self.server.base_url}/api/policy",
            method="POST",
            headers={
                "Cookie": cookie,
                "Origin": self.server.base_url,
                "Content-Type": "text/plain",
            },
            body=payload,
        )
        self.assertEqual(st_txt, 401)

        # Attack D: Browser cross-site fetch metadata header
        st_sf, _, _ = _http_call(
            f"{self.server.base_url}/api/policy",
            method="POST",
            headers={
                "Cookie": cookie,
                "Origin": self.server.base_url,
                "Sec-Fetch-Site": "cross-site",
                "Content-Type": "application/json",
            },
            body=payload,
        )
        self.assertEqual(st_sf, 401)

        # Legitimate studio UI request (exact origin + port + JSON + client header) MUST succeed
        st_ok, _, _ = _http_call(
            f"{self.server.base_url}/api/policy",
            method="POST",
            headers={
                "Cookie": cookie,
                "Origin": self.server.base_url,
                "Content-Type": "application/json",
                "X-PolyOffice-Client": "studio-ui",
            },
            body=json.dumps({"network_mode": "saver"}).encode("utf-8"),
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(self.server.backend.policy_store.load().network_mode, "saver")

    # 2) HTTP cli_path Strict Allowlist
    def test_http_cli_path_blocks_arbitrary_executables(self):
        hdrs = {
            "X-PolyOffice-Token": self.server.backend.token,
            "Origin": self.server.base_url,
            "Content-Type": "application/json",
        }
        for bad_path in (
            r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
            r"C:\Windows\System32\cmd.exe",
            "python.exe",
            "codex.exe; calc.exe",
        ):
            st, _, raw = _http_call(
                f"{self.server.base_url}/api/providers/accounts",
                method="POST",
                headers=hdrs,
                body={
                    "kind": "codex_cli",
                    "label": f"Bad {bad_path[:12]}",
                    "cli_path": bad_path,
                },
            )
            self.assertEqual(st, 400, f"Expected 400 for bad cli_path {bad_path!r}, got {st}: {raw}")

        # Legitimate provider binary stem succeeds
        self.assertEqual(validate_cli_path(ProviderKind.CODEX_CLI, r"C:\Tools\codex.exe"), r"C:\Tools\codex.exe")
        self.assertEqual(validate_cli_path(ProviderKind.ANTIGRAVITY_CLI, r"C:\Tools\agy.exe"), r"C:\Tools\agy.exe")

    # 3) Desktop Single-Use Launch Code Bootstrap
    def test_desktop_launch_url_is_single_use_and_hides_persistent_token(self):
        lurl = self.server.launch_url()
        self.assertIn("/?launch=", lurl)
        self.assertNotIn(self.server.backend.token, lurl)

        # First redemption sets HttpOnly cookie & 302 redirects to clean '/'
        st1, hdr1, _ = _http_call(lurl, follow_redirects=False)
        self.assertEqual(st1, 302)
        self.assertEqual(hdr1.get("location"), "/")
        set_ck = hdr1.get("set-cookie", "")
        self.assertIn(f"po_session={self.server.backend.token}", set_ck)
        self.assertIn("httponly", set_ck.lower())
        self.assertIn("samesite=strict", set_ck.lower())

        # Second redemption of the same single-use code MUST fail with 401
        st2, _, _ = _http_call(lurl, follow_redirects=False)
        self.assertEqual(st2, 401)

    # 4) LAN Device Session allowed_projects Enforced on HTTP Routes
    def test_lan_allowed_projects_enforced_across_http_routes(self):
        b = self.server.backend
        b.office_actor.call(lambda o: (o.create_project("ProjA", 2), o.seed_base("ProjA")))
        b.office_actor.call(lambda o: (o.create_project("ProjB", 2), o.seed_base("ProjB")))
        b.workspace.create("ProjA", "a.txt", directory=False)
        b.workspace.create("ProjB", "secret_b.txt", directory=False)
        ch_a = b.create_chat({"project": "ProjA", "title": "Chat A"})
        ch_b = b.create_chat({"project": "ProjB", "title": "Chat B"})
        att_b = b.attachments.save_upload(
            project="ProjB",
            filename="b_note.txt",
            data_b64=base64.b64encode(b"only for ProjB").decode("ascii"),
        )
        note_b = b.brain.create_note(
            title="ProjB Private Note", content="B body", scope="project", project="ProjB"
        )

        rst = self.server.remote.enable(port=0, tls=False)
        lan_port = int(rst["port"])
        lan_base = f"http://127.0.0.1:{lan_port}"
        code, _ = self.server.remote.create_pairing_code(ttl_sec=120, allowed_projects=["ProjA"])
        st_pair, hdr_pair, _ = _http_call(f"{lan_base}/?pair={code}", follow_redirects=False)
        self.assertEqual(st_pair, 302)
        cookie_hdr = hdr_pair["set-cookie"].split(";", 1)[0]
        lan_hdrs = {
            "Cookie": cookie_hdr,
            "Origin": lan_base,
            "X-PolyOffice-Client": "studio-ui",
        }

        # Allowed project (ProjA) succeeds and hides ProjB from project list
        st_ok, _, raw_boot = _http_call(f"{lan_base}/api/bootstrap?project=ProjA", headers=lan_hdrs)
        self.assertEqual(st_ok, 200)
        boot_data = json.loads(raw_boot.decode("utf-8"))
        proj_names = [p["name"] for p in boot_data["projects"]]
        self.assertEqual(proj_names, ["ProjA"])

        st_ch_a, _, _ = _http_call(f"{lan_base}/api/chats/{ch_a['id']}", headers=lan_hdrs)
        self.assertEqual(st_ch_a, 200)

        # Out-of-scope project (ProjB) MUST be denied (403) across every LAN route
        denied_gets = (
            f"{lan_base}/api/bootstrap?project=ProjB",
            f"{lan_base}/api/files?project=ProjB",
            f"{lan_base}/api/files/read?project=ProjB&path=secret_b.txt",
            f"{lan_base}/api/chats?project=ProjB",
            f"{lan_base}/api/chats/{ch_b['id']}",
            f"{lan_base}/api/memory?project=ProjB",
            f"{lan_base}/api/brain/notes?project=ProjB",
            f"{lan_base}/api/brain/note/{note_b['id']}?project=ProjB",
            f"{lan_base}/api/attachments/{att_b['id']}",
            f"{lan_base}/api/jobs?project=ProjB",
            f"{lan_base}/api/observer?project=ProjB",
        )
        for url in denied_gets:
            st, _, _ = _http_call(url, headers=lan_hdrs)
            self.assertEqual(st, 403, f"Expected 403 for out-of-scope LAN GET {url}, got {st}")

        denied_posts = (
            (f"{lan_base}/api/chats", {"project": "ProjB", "title": "Sneaky"}),
            (f"{lan_base}/api/chats/{ch_b['id']}/send", {"project": "ProjB", "content": "hi"}),
            (f"{lan_base}/api/chats/{ch_b['id']}/update", {"title": "Hijacked"}),
            (f"{lan_base}/api/observer/ask", {"project": "ProjB", "question": "leak?"}),
            (f"{lan_base}/api/attachments/upload", {"project": "ProjB", "filename": "x.txt", "data_b64": base64.b64encode(b"x").decode()}),
        )
        for url, body in denied_posts:
            st, _, _ = _http_call(url, method="POST", headers=lan_hdrs, body=body)
            self.assertEqual(st, 403, f"Expected 403 for out-of-scope LAN POST {url}, got {st}")

        # Cross-host LAN Origin MUST also fail
        st_lan_csrf, _, _ = _http_call(
            f"{lan_base}/api/chats",
            method="POST",
            headers={
                "Cookie": cookie_hdr,
                "Origin": f"http://192.168.1.99:{lan_port}",
                "Content-Type": "application/json",
                "X-PolyOffice-Client": "studio-ui",
            },
            body={"project": "ProjA", "title": "Evil LAN Host"},
        )
        self.assertEqual(st_lan_csrf, 401)

    # 5) MCP force_read_only & block_network Policy Enforcement
    def test_mcp_force_read_only_and_block_network_enforced(self):
        reg = MCPRegistry(self.base_dir / "mcp_test")
        srv = reg.add_server(
            name="WriteCapableLocal",
            command="python",
            args=["-c", "print('noop')"],
            read_only=False,
            enabled=True,
        )
        # Even though server is read_only=False, force_read_only=True MUST block undiscovered/mutating calls
        with self.assertRaises(PermissionError):
            reg.call_tool(srv["id"], "write_file", {"path": "x"}, force_read_only=True)

        # npx / network-named servers MUST be blocked when block_network=True (offline/limit mode)
        srv_net = reg.add_server(
            name="Web Fetcher",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-fetch"],
            read_only=False,
            enabled=True,
        )
        with self.assertRaises(PermissionError):
            reg.call_tool(srv_net["id"], "fetch_url", {"url": "https://example.com"}, block_network=True)

    # 6) SSRF ProxyHandler, OpenAI-Compat RFC1918 & web_download Executable Guard
    def test_ssrf_proxy_disabled_rfc1918_blocked_and_exe_download_blocked(self):
        # OpenAI-compat RFC1918 IP blocking
        for bad_ip_url in ("https://192.168.1.20/v1", "https://10.0.0.5:8443/v1", "https://172.16.0.10/v1"):
            with self.assertRaises(ValueError):
                validate_openai_compat_url(bad_ip_url)
        clean_lan, is_lb = validate_openai_compat_url("https://192.168.1.20/v1", allow_private_lan=True)
        self.assertEqual(clean_lan, "https://192.168.1.20/v1")
        self.assertFalse(is_lb)

        # web_fetch_tool & skill_lab must explicitly disable environment proxies via ProxyHandler({})
        from polyoffice import web_fetch_tool, skill_lab

        captured_openers = []
        orig_build = urllib.request.build_opener

        def _spy_build(*handlers):
            op = orig_build(*handlers)
            captured_openers.append(op)
            raise RuntimeError("stop_after_opener_build")

        fake_resolver = lambda h, p, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(p or 443)))
        ]
        # Even when HTTP_PROXY / HTTPS_PROXY env vars are set, explicit ProxyHandler({}) must keep proxy handlers out!
        with mock.patch.dict(
            os.environ,
            {"HTTP_PROXY": "http://127.0.0.1:9999", "HTTPS_PROXY": "http://127.0.0.1:9999"},
            clear=False,
        ):
            with mock.patch.object(urllib.request, "build_opener", side_effect=_spy_build):
                with self.assertRaises(RuntimeError):
                    web_fetch_tool.fetch_web_page(
                        "https://example.com",
                        resolver=fake_resolver,
                    )
                with self.assertRaises(RuntimeError):
                    web_fetch_tool.download_public_file(
                        "https://example.com/file.txt",
                        self.base_dir / "out.txt",
                        resolver=fake_resolver,
                    )
            with mock.patch.object(skill_lab, "build_opener", side_effect=_spy_build):
                with self.assertRaises(RuntimeError):
                    skill_lab.download_text(
                        "https://github.com/org/repo/blob/" + ("a" * 40) + "/SKILL.md"
                    )
        self.assertEqual(len(captured_openers), 3)
        for op in captured_openers:
            active_proxy_handlers = [
                h for h in op.handlers
                if isinstance(h, urllib.request.ProxyHandler) and getattr(h, "proxies", {})
            ]
            self.assertEqual(active_proxy_handlers, [], "Environment HTTP_PROXY/HTTPS_PROXY must NOT be honored")

        # web_download MUST reject executable extensions before making any network request
        b = self.server.backend
        b.office_actor.call(lambda o: (o.create_project("DlProj", 2), o.seed_base("DlProj")))
        tools = AgentToolRegistry(b.pc_fs, b.workspace, b.brain, b.mcp)
        for ext in (".exe", ".ps1", ".bat", ".cmd", ".dll", ".vbs"):
            ok, payload, _ = tools.execute(
                "web_download",
                {"url": f"https://example.com/payload{ext}", "path": f"downloads/payload{ext}"},
                project="DlProj",
                run_id="r-v2140",
                model="mock-pro",
                account_label="Mock",
                allow_web=True,
                network_mode="default",
            )
            self.assertFalse(ok, f"Expected web_download to reject {ext}")
            self.assertIn("çalıştırılabilir", str(payload.get("error", "")).lower())

    # 7) LAN TLS SAN Auto-Refresh on IP Change
    def test_tls_cert_regenerates_when_lan_ip_changes(self):
        if not _find_openssl():
            self.skipTest("OpenSSL not available on this host")
        tls_dir = self.base_dir / "tls_test"
        c1, k1, fp1 = ensure_local_tls_cert(tls_dir, ["192.168.1.10"])
        self.assertTrue(c1.is_file() and k1.is_file() and fp1)
        # Same IP -> reuses exact same cert fingerprint
        _, _, fp_same = ensure_local_tls_cert(tls_dir, ["192.168.1.10"])
        self.assertEqual(fp1, fp_same)
        # Different LAN IP -> regenerates with updated SANs
        _, _, fp_new = ensure_local_tls_cert(tls_dir, ["192.168.1.55"])
        self.assertNotEqual(fp1, fp_new)

    # 8) CI Workflow Definition Verification (active .github/workflows/ci.yml or synced template docs/ci.workflow.yml)
    def test_ci_workflow_definition_is_complete(self):
        active_ci = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        tmpl_ci = REPO_ROOT / "docs" / "ci.workflow.yml"
        ci_path = active_ci if active_ci.is_file() else tmpl_ci
        self.assertTrue(ci_path.is_file(), "CI workflow file must exist")
        txt = ci_path.read_text(encoding="utf-8")
        for needle in ("node --check", "compileall", "unittest", "build_portable_zip.ps1"):
            self.assertIn(needle, txt)


if __name__ == "__main__":
    unittest.main()
