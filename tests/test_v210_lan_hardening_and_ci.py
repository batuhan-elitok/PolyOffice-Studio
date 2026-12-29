"""Tests for Faz 4 + CI/Distribution (`v2.1.0-dev.1`):
1. LAN Auth Brute-Force Rate Limiter (HTTP 429 lockout) & Active Device Session Tracker
2. Token Rotation revokes active phone client list immediately
3. GitHub Actions CI workflow & Portable Windows ZIP build script verification
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from polyoffice import __version__
from polyoffice.remote_access import LAN_MAX_FAILURES, LanAuthGuard
from polyoffice.web_server import StudioServer


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestLanHardeningAndDistribution(unittest.TestCase):
    def test_version_v210(self):
        parts = __version__.split("-")[0].split(".")
        ver_tuple = tuple(int(p) for p in parts[:2])
        self.assertGreaterEqual(ver_tuple, (2, 1), msg=__version__)

    def test_lan_auth_guard_sliding_window_lockout_and_client_tracking(self):
        g = LanAuthGuard(max_failures=3, window_sec=60.0, lockout_sec=120.0)
        self.assertFalse(g.is_locked("192.168.1.99", now=10.0)[0])
        self.assertFalse(g.record_failure("192.168.1.99", now=10.0)[0])
        self.assertFalse(g.record_failure("192.168.1.99", now=11.0)[0])
        locked, secs = g.record_failure("192.168.1.99", now=12.0)
        self.assertTrue(locked)
        self.assertGreaterEqual(secs, 100)
        self.assertTrue(g.is_locked("192.168.1.99", now=50.0)[0])
        # Unlocked after lockout expires
        self.assertFalse(g.is_locked("192.168.1.99", now=200.0)[0])

        # Client tracking
        g.record_success("192.168.1.44", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)")
        clients = g.list_clients()
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0]["device"], "iPhone")
        self.assertEqual(clients[0]["ip"], "192.168.1.44")

        g.clear_clients()
        self.assertEqual(g.list_clients(), [])

    def test_live_lan_http_429_brute_force_lockout_and_client_list(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                st = server.remote.enable(port=0)
                lan_port = st["port"]
                tok = server.backend.remote_token

                # 1. Valid LAN request succeeds & registers connected device
                ok_req = Request(
                    f"http://127.0.0.1:{lan_port}/api/remote/status",
                    headers={
                        "Host": f"192.168.1.10:{lan_port}",
                        "X-PolyOffice-Token": tok,
                        "User-Agent": "Mozilla/5.0 (Linux; Android 15; Pixel 9)",
                    },
                )
                with urlopen(ok_req, timeout=5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(data["enabled"])
                st_after = server.remote.status()
                self.assertEqual(len(st_after["clients"]), 1)
                self.assertEqual(st_after["clients"][0]["device"], "Android")

                # 2. Rotate token clears active clients
                st_rot = server.remote.rotate_token()
                self.assertEqual(st_rot["clients"], [])

                # 3. Repeated bad token attempts trigger HTTP 429 lockout
                statuses: list[int] = []
                for _ in range(LAN_MAX_FAILURES + 1):
                    bad_req = Request(
                        f"http://127.0.0.1:{lan_port}/api/bootstrap",
                        headers={
                            "Host": f"192.168.1.10:{lan_port}",
                            "X-PolyOffice-Token": "wrong-token-attempt",
                        },
                    )
                    try:
                        urlopen(bad_req, timeout=5)
                        statuses.append(200)
                    except HTTPError as err:
                        statuses.append(err.code)
                        err.close()
                self.assertIn(401, statuses)
                self.assertEqual(statuses[-1], 429)
                self.assertGreaterEqual(server.remote.status()["blocked_ips"], 1)

                # 4. Desktop loopback server remains completely unaffected
                desk_req = Request(
                    server.base_url + "/api/remote/status",
                    headers={"X-PolyOffice-Token": server.backend.token},
                )
                with urlopen(desk_req, timeout=5) as dr:
                    self.assertEqual(dr.status, 200)
            finally:
                server.stop()

    def test_ci_workflow_and_portable_zip_packager(self):
        ci_path = REPO_ROOT / "docs" / "ci.workflow.yml"
        self.assertTrue(ci_path.is_file(), "Missing CI workflow template")
        ci_txt = ci_path.read_text(encoding="utf-8")
        self.assertTrue(
            "node --check polyoffice/web_ui/app.js" in ci_txt or "node --check $f.FullName" in ci_txt,
            "CI workflow must syntax-check frontend JS files via node --check",
        )
        self.assertIn("unittest discover", ci_txt)
        self.assertTrue((REPO_ROOT / "scripts" / "run_ci_checks.ps1").is_file(), "Missing local CI runner script")

        ps_script = REPO_ROOT / "scripts" / "build_portable_zip.ps1"
        self.assertTrue(ps_script.is_file(), "Missing portable packager script")

        if shutil.which("powershell"):
            with tempfile.TemporaryDirectory() as td:
                rel_out = Path(td)
                # Run packager into temp folder to prove zero broken paths
                res = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(ps_script),
                        "-OutDir",
                        str(rel_out),
                    ],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(res.returncode, 0, msg=res.stdout + "\n" + res.stderr)
                zips = list(rel_out.glob("PolyOffice-Studio-v*-portable.zip"))
                self.assertEqual(len(zips), 1)
                with zipfile.ZipFile(zips[0], "r") as zf:
                    names = zf.namelist()
                self.assertTrue(any(n.endswith("BASLAT.bat") for n in names))
                self.assertTrue(any(n.endswith("_find_python.bat") for n in names))
                self.assertTrue(any(n.endswith("polyoffice/web_server.py") for n in names))
                self.assertFalse(any("__pycache__" in n for n in names))


if __name__ == "__main__":
    unittest.main()
