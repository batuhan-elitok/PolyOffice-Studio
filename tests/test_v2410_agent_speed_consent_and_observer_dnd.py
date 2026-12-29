"""v2.41.0 Regression Tests:
1. Direct Windows `python -c` (single & multi-line, single & double quotes) bypasses slow PowerShell 5.1 quote mangling
2. Agent & Team consent TTL raised to 7200s (no 15-minute mid-run consent_expired crash) + cmd_run timeout hint
3. Advisor (Danışman) supports universal attachments (files & images via DnD/paste with zero extra buttons)
4. Live 1-second elapsed timer in bottom composer running bar (`#composerRunLabel`)
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.request import Request, urlopen

from polyoffice.safe_cmd_tool import run_developer_command, validate_developer_command
from polyoffice.web_server import StudioServer


def _http_json(url: str, token: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-PolyOffice-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=12) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class TestV2410Suite(unittest.TestCase):
    def test_direct_multiline_python_c_executes_fast_without_powershell_mangling(self):
        with tempfile.TemporaryDirectory(prefix="po-v2410-cmd-") as td:
            cwd = Path(td)
            # Multi-line double-quoted python -c with inner single quotes & $ sign (previously mangled by PowerShell!)
            cmd_dq = 'python -c "import pathlib\ndollar = chr(36)\nprint(\'OK_DQ:\', dollar, 2+2)"'
            argv_dq = validate_developer_command(cmd_dq)
            self.assertNotIn("powershell", argv_dq[0].lower())
            self.assertIn("-c", argv_dq)
            res_dq = run_developer_command(cmd_dq, cwd=cwd, timeout=15, use_restricted_token=False)
            self.assertTrue(res_dq["ok"], res_dq)
            self.assertIn("OK_DQ: $ 4", res_dq["stdout"])

            # Multi-line single-quoted python -c with inner double quotes
            cmd_sq = "python -c 'import json\nprint(json.dumps({\"ok\": True, \"n\": 7}))'"
            argv_sq = validate_developer_command(cmd_sq)
            self.assertNotIn("powershell", argv_sq[0].lower())
            res_sq = run_developer_command(cmd_sq, cwd=cwd, timeout=15, use_restricted_token=False)
            self.assertTrue(res_sq["ok"], res_sq)
            self.assertIn('"ok": true', res_sq["stdout"].lower())

            # Catastrophic commands MUST still be blocked even with direct parser
            with self.assertRaises(PermissionError):
                validate_developer_command('python -c "open(\'providers-vault.sqlite\')"')

    def test_advisor_accepts_uploaded_file_and_image_attachments(self):
        with tempfile.TemporaryDirectory(prefix="po-v2410-obs-att-") as td:
            root = Path(td)
            srv = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv.start(background_discovery=False)
            try:
                tok = srv.backend.token
                base = srv.base_url
                proj = srv.backend._ensure_project_exists("Global")

                # Upload a small text file attachment
                b64_txt = base64.b64encode(b"RTL_TEST_MARKER=42\n").decode("ascii")
                st, up = _http_json(
                    f"{base}/api/attachments/upload",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "filename": "keccak_notes.txt",
                        "mime": "text/plain",
                        "data_b64": f"data:text/plain;base64,{b64_txt}",
                    },
                )
                self.assertEqual(st, 200)
                att_id = up["attachment"]["id"]

                # Send to Advisor with empty text (attachment-only drop!)
                st, ask = _http_json(
                    f"{base}/api/observer/ask",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "prompt": "",
                        "attachments": [att_id],
                        "account_id": "mock-local",
                        "model": "mock-manager",
                        "effort": "medium",
                        "confirmed": True,
                    },
                )
                self.assertEqual(st, 200)
                deadline = time.time() + 6.0
                poll = {}
                while time.time() < deadline:
                    _, poll = _http_json(f"{base}/api/observer/{ask['ask_id']}", tok)
                    if poll.get("status") == "done":
                        break
                    time.sleep(0.05)
                self.assertEqual(poll.get("status"), "done")

                # Persisted message shows attachment tag
                _, obs = _http_json(f"{base}/api/observer?project={proj}", tok)
                self.assertIn("keccak_notes.txt", obs["messages"][0]["text"])
            finally:
                srv.stop()

    def test_long_consent_ttl_live_elapsed_timer_and_no_extra_advisor_button(self):
        root = Path(__file__).resolve().parents[1]
        ws = (root / "polyoffice" / "web_server.py").read_text(encoding="utf-8")
        self.assertIn("expires_at=time.time() + 7200", ws)
        self.assertNotIn("expires_at=time.time() + 900", ws)

        idx = (root / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="observerPendingAttachments"', idx)
        self.assertNotIn('id="btnAttachObserverFile"', idx)

        app = (root / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("composerRunTimer", app)
        self.assertIn("chat-drop-active", app)


if __name__ == "__main__":
    unittest.main()
