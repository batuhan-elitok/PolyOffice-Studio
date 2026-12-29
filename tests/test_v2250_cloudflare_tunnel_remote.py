"""v2.25.0-dev.1 Cloudflare Quick Tunnel (Anywhere Phone Access) security & lifecycle tests.

Verifies:
1. Strict `trycloudflare.com` URL parser & portable `cloudflared.exe` discovery.
2. Reverse-proxy `127.0.0.1` security trap prevention:
   - Tunnel runs on a dedicated loopback port (`lan_mode=True, tunnel_mode=True`), NEVER desktop port.
   - Desktop port strictly rejects tunnel `Host:` / `Origin:`.
   - Tunnel port strictly rejects foreign `Host:` / `Origin:` and static `?token=` URLs.
3. 6-digit PIN authentication + 5-attempt lockout keyed by `CF-Connecting-IP` + `HttpOnly; SameSite=Strict; Secure` cookie.
4. Dynamic Origin CSRF protection & default-deny remote route allowlist (blocks policy, vault, agent writes, full_access, DELETE, remote admin) + sensitive status scrubbing (`tunnel_pin`, `tunnel_pairing_url`, `sessions`, `agent_roots`).
5. Single-use QR pairing (`/?pair=`), ProcessTreeGuard teardown on `disable_tunnel()` / `StudioServer.stop()`, LAN/Tunnel independence, and Offline mode enforcement.
"""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from polyoffice.providers.process_guard import ProcessTreeGuard, silent_windows_popen_kwargs
from polyoffice.remote_access import (
    TUNNEL_MAX_FAILURES,
    find_cloudflared,
    parse_trycloudflare_url,
)
from polyoffice.web_server import StudioServer


def _req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    raw: bytes | None = None
    if isinstance(body, dict):
        raw = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        raw = body
    try:
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        # Preserve Set-Cookie cleanly
        sc = resp.headers.get_all("Set-Cookie")
        if sc:
            resp_hdrs["set-cookie"] = "\n".join(sc)
        return resp.status, resp_hdrs, data
    finally:
        conn.close()


def _extract_cookie_pair(set_cookie_header: str, name: str = "po_remote_session") -> str:
    for line in (set_cookie_header or "").splitlines():
        part = line.split(";", 1)[0].strip()
        if part.startswith(f"{name}="):
            return part
    return ""


class TestCloudflareTunnelHelpers(unittest.TestCase):
    def test_parse_trycloudflare_url_strict(self):
        line = "2026-12-14T13:00:00Z INF |  https://sunny-otter-9281.trycloudflare.com  |"
        url, host = parse_trycloudflare_url(line)
        self.assertEqual(url, "https://sunny-otter-9281.trycloudflare.com")
        self.assertEqual(host, "sunny-otter-9281.trycloudflare.com")

        # Reject non-HTTPS, foreign domains, lookalike suffixes, and paths
        for bad in (
            "http://sunny-otter-9281.trycloudflare.com",
            "https://trycloudflare.com.evil.com",
            "https://evil.com/?u=a.trycloudflare.com",
            "https://a.b.trycloudflare.com",
            "https://-bad.trycloudflare.com",
            "",
        ):
            u, h = parse_trycloudflare_url(bad)
            self.assertEqual((u, h), ("", ""), f"Should reject: {bad}")

    def test_find_cloudflared_prefers_portable_bin(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bin_dir = base / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            fake_exe = bin_dir / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
            fake_exe.write_bytes(b"MZ-fake")
            found = find_cloudflared(base)
            self.assertEqual(Path(found or "").resolve(), fake_exe.resolve())


class TestCloudflareTunnelSecurityAndLifecycle(unittest.TestCase):
    def _spawn_sleeper(self) -> tuple[subprocess.Popen, ProcessTreeGuard]:
        guard = ProcessTreeGuard()
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **silent_windows_popen_kwargs(),
        )
        guard.assign(proc)
        return proc, guard

    def test_isolated_tunnel_port_pin_lockout_csrf_and_route_allowlist(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            srv = StudioServer(base, port=0, enabled=False, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            holder: dict[str, object] = {}
            tunnel_host = "poly-safe-demo-42.trycloudflare.com"

            def _fake_runner(t_port: int):
                proc, guard = self._spawn_sleeper()
                holder["proc"] = proc
                holder["t_port"] = t_port
                return f"https://{tunnel_host}", proc, guard

            try:
                st = srv.remote.enable_tunnel(tunnel_runner=_fake_runner)
                self.assertTrue(st["tunnel_enabled"])
                self.assertFalse(st["enabled"])  # LAN stays off unless enabled
                self.assertTrue(st["any_remote_enabled"])
                self.assertEqual(st["tunnel_host"], tunnel_host)
                self.assertEqual(st["tunnel_url"], f"https://{tunnel_host}")
                self.assertEqual(len(st["tunnel_pin"]), 6)
                self.assertTrue(st["tunnel_pin"].isdigit())
                self.assertIn("?pair=", st["tunnel_pairing_url"])
                self.assertIn("<svg", st["tunnel_qr_svg"])
                t_port = int(st["tunnel_port"])
                self.assertGreater(t_port, 0)
                self.assertNotEqual(t_port, srv.port)

                # 1. Reverse-proxy Host isolation: desktop rejects tunnel Host; tunnel rejects foreign Host
                sc, _, _ = _req(srv.port, "GET", "/", headers={"Host": tunnel_host})
                self.assertEqual(sc, 403)
                sc, _, _ = _req(
                    t_port,
                    "GET",
                    "/",
                    headers={"Host": "evil-other.trycloudflare.com", "CF-Connecting-IP": "203.0.113.10"},
                )
                self.assertEqual(sc, 403)

                # 2. Unauthenticated tunnel GET / serves PIN gate (401) & public tunnel_login.js (200),
                #    while /api/* and static ?token= strictly fail with 401!
                cf_hdrs = {
                    "Host": tunnel_host,
                    "CF-Connecting-IP": "203.0.113.11",
                    "X-Forwarded-Proto": "https",
                }
                sc, hdrs, body = _req(t_port, "GET", "/", headers=cf_hdrs)
                self.assertEqual(sc, 401)
                self.assertIn(b"tunnel_login.js", body)
                self.assertIn(b"6 haneli PIN", body)

                sc, _, js_body = _req(t_port, "GET", "/assets/tunnel_login.js", headers=cf_hdrs)
                self.assertEqual(sc, 200)
                self.assertIn(b"/api/remote/pin-login", js_body)

                # Static ?token=<remote_token> MUST NEVER authenticate on tunnel
                sc, _, _ = _req(
                    t_port,
                    "GET",
                    f"/api/bootstrap?token={srv.backend.remote_token}",
                    headers=cf_hdrs,
                )
                self.assertEqual(sc, 401)

                # 3. Brute-force PIN protection: 5 wrong attempts from one CF-Connecting-IP -> 429 lockout
                bad_ip = "203.0.113.55"
                wrong_pin = "000000" if st["tunnel_pin"] != "000000" else "999999"
                pin_hdrs = {
                    "Host": tunnel_host,
                    "Origin": f"https://{tunnel_host}",
                    "CF-Connecting-IP": bad_ip,
                    "X-Forwarded-Proto": "https",
                    "X-PolyOffice-Client": "web-ui",
                }
                for attempt in range(TUNNEL_MAX_FAILURES - 1):
                    sc, _, _ = _req(t_port, "POST", "/api/remote/pin-login", headers=pin_hdrs, body={"pin": wrong_pin})
                    self.assertEqual(sc, 401, f"Attempt {attempt + 1} should return 401")
                sc, _, lock_body = _req(
                    t_port, "POST", "/api/remote/pin-login", headers=pin_hdrs, body={"pin": wrong_pin}
                )
                self.assertEqual(sc, 429)
                lock_data = json.loads(lock_body.decode("utf-8"))
                self.assertTrue(lock_data.get("locked"))
                self.assertGreater(int(lock_data.get("retry_after") or 0), 0)

                # Even the CORRECT PIN is rejected while that IP is locked out
                sc, _, _ = _req(
                    t_port, "POST", "/api/remote/pin-login", headers=pin_hdrs, body={"pin": st["tunnel_pin"]}
                )
                self.assertEqual(sc, 429)

                # 4. Valid 6-digit PIN from a clean phone IP issues HttpOnly; SameSite=Strict; Secure cookie
                good_ip = "198.51.100.77"
                good_hdrs = {
                    "Host": tunnel_host,
                    "Origin": f"https://{tunnel_host}",
                    "CF-Connecting-IP": good_ip,
                    "X-Forwarded-Proto": "https",
                    "X-PolyOffice-Client": "web-ui",
                    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
                }
                sc, resp_hdrs, ok_body = _req(
                    t_port, "POST", "/api/remote/pin-login", headers=good_hdrs, body={"pin": st["tunnel_pin"]}
                )
                self.assertEqual(sc, 200)
                self.assertTrue(json.loads(ok_body.decode("utf-8")).get("ok"))
                set_ck = resp_hdrs.get("set-cookie", "")
                self.assertIn("HttpOnly", set_ck)
                self.assertIn("SameSite=Strict", set_ck)
                self.assertIn("Secure", set_ck)
                cookie_pair = _extract_cookie_pair(set_ck)
                self.assertTrue(cookie_pair.startswith("po_remote_session=tun-"))

                # 5. Authenticated phone session works on allowed read + chat routes AND scrubs secrets
                auth_hdrs = {**good_hdrs, "Cookie": cookie_pair}
                sc, _, boot_raw = _req(t_port, "GET", "/api/bootstrap", headers=auth_hdrs)
                self.assertEqual(sc, 200)
                boot = json.loads(boot_raw.decode("utf-8"))
                self.assertTrue(boot["remote"]["client_is_remote"])
                self.assertTrue(boot["remote"]["via_tunnel"])
                self.assertEqual(boot["remote"]["tunnel_pin"], "")
                self.assertEqual(boot["remote"]["tunnel_pairing_url"], "")
                self.assertEqual(boot["remote"]["tunnel_qr_svg"], "")
                self.assertEqual(boot["remote"]["sessions"], [])
                self.assertEqual(boot["agent_roots"], [])
                self.assertEqual(boot["project_links"], {})

                sc, _, st_raw = _req(t_port, "GET", "/api/remote/status", headers=auth_hdrs)
                self.assertEqual(sc, 200)
                st_phone = json.loads(st_raw.decode("utf-8"))
                self.assertEqual(st_phone["tunnel_pin"], "")
                self.assertEqual(st_phone["tunnel_pairing_url"], "")
                self.assertTrue(st_phone["via_tunnel"])

                # 6. Dynamic Origin CSRF check: foreign trycloudflare Origin is rejected!
                evil_origin_hdrs = {
                    **auth_hdrs,
                    "Origin": "https://attacker-999.trycloudflare.com",
                }
                sc, _, _ = _req(
                    t_port, "POST", "/api/chats", headers=evil_origin_hdrs, body={"project": "default"}
                )
                self.assertEqual(sc, 401)

                # Valid matching Origin succeeds on allowed chat creation
                sc, _, chat_raw = _req(
                    t_port,
                    "POST",
                    "/api/chats",
                    headers=auth_hdrs,
                    body={"project": boot["active_project"], "title": "Telefondan Sohbet"},
                )
                self.assertEqual(sc, 200)
                chat_id = json.loads(chat_raw.decode("utf-8"))["chat"]["id"]

                # 7. Default-deny security boundary: admin/policy/agent/vault/DELETE all 403 on tunnel!
                for m, ep, payload in (
                    ("POST", "/api/policy", {"network_mode": "default"}),
                    ("POST", "/api/providers/accounts", {"name": "hack"}),
                    ("POST", "/api/agent/roots", {"path": str(base)}),
                    ("POST", "/api/remote/tunnel/disable", {}),
                    ("GET", "/api/profile/export", None),
                    ("DELETE", f"/api/chats/{chat_id}", None),
                ):
                    sc, _, _ = _req(t_port, m, ep, headers=auth_hdrs, body=payload)
                    self.assertEqual(sc, 403, f"{m} {ep} must be 403 on tunnel")

                # 8. Single-use QR pairing link (`/?pair=`) works once and cannot be replayed
                pair_q = st["tunnel_pairing_url"].split("/?", 1)[1]
                qr_hdrs = {
                    "Host": tunnel_host,
                    "CF-Connecting-IP": "198.51.100.88",
                    "X-Forwarded-Proto": "https",
                }
                sc, qr_resp_hdrs, _ = _req(t_port, "GET", f"/?{pair_q}", headers=qr_hdrs)
                self.assertEqual(sc, 302)
                self.assertEqual(qr_resp_hdrs.get("location"), "/")
                qr_ck = _extract_cookie_pair(qr_resp_hdrs.get("set-cookie", ""))
                self.assertTrue(qr_ck.startswith("po_remote_session=tun-"))
                self.assertIn("Secure", qr_resp_hdrs.get("set-cookie", ""))

                # Replay of the same single-use pairing code fails with 401
                sc, _, _ = _req(t_port, "GET", f"/?{pair_q}", headers=qr_hdrs)
                self.assertEqual(sc, 401)

                # 9. Desktop disable_tunnel() terminates child process and revokes all tunnel sessions
                proc = holder["proc"]
                assert isinstance(proc, subprocess.Popen)
                self.assertIsNone(proc.poll())
                st_off = srv.remote.disable_tunnel()
                self.assertFalse(st_off["tunnel_enabled"])
                self.assertEqual(st_off["tunnel_url"], "")
                self.assertEqual(st_off["tunnel_pin"], "")
                proc.wait(timeout=5)
                self.assertIsNotNone(proc.poll())
                self.assertEqual(srv.remote.list_device_sessions(), [])
            finally:
                srv.stop()

    def test_offline_mode_blocks_tunnel_and_stop_kills_process(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            srv = StudioServer(base, port=0, enabled=False, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            proc_holder: list[subprocess.Popen] = []

            def _fake_runner(t_port: int):
                proc, guard = self._spawn_sleeper()
                proc_holder.append(proc)
                return "https://auto-close-check.trycloudflare.com", proc, guard

            try:
                # Offline mode strictly refuses to start external tunnel
                srv.backend.policy_store.save({"network_mode": "offline"})
                with self.assertRaises(ValueError):
                    srv.remote.enable_tunnel(tunnel_runner=_fake_runner)

                # Switching back to default allows starting tunnel
                srv.backend.policy_store.save({"network_mode": "default"})
                st = srv.remote.enable_tunnel(tunnel_runner=_fake_runner)
                self.assertTrue(st["tunnel_enabled"])
                self.assertEqual(len(proc_holder), 1)
                self.assertIsNone(proc_holder[0].poll())
            finally:
                # StudioServer.stop() MUST automatically terminate cloudflared via disable()
                srv.stop()
            if proc_holder:
                proc_holder[0].wait(timeout=5)
                self.assertIsNotNone(proc_holder[0].poll())


if __name__ == "__main__":
    unittest.main()
