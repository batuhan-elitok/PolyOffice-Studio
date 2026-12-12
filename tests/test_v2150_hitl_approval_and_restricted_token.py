"""Faz 2 Regression Suite (v2.15.0-dev.1): HITL Tool Approval, Timed Full Dev,
Native Win32 Restricted Token Execution, and Expanded DLP / Dev Denylist.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice.agent_runtime import UniversalAgentRunner, classify_tool_risk
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.data_guard import reject_credentials
from polyoffice.model_policy import ModelPolicy, ModelPolicyStore
from polyoffice.providers.base import TurnResult
from polyoffice.safe_cmd_tool import (
    probe_cmd_isolation,
    probe_windows_restricted_token,
    run_developer_command,
    validate_developer_command,
)
from polyoffice.web_server import SSEHub, StudioServer, ToolApprovalBroker


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict | None = None,
) -> tuple[int, dict]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        exc.close()
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except ValueError:
            parsed = {"raw": raw}
        return int(exc.code), parsed


class _ScriptedRegistry:
    """Deterministic multi-turn mock provider registry for testing Agent HITL flows."""

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls = 0

    def execute_turn(self, *args, **kwargs):
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        txt = self._responses[idx]
        req = kwargs.get("request") or (args[1] if len(args) > 1 else None)
        return TurnResult(
            text=txt,
            session_id="s-v2150",
            provider_kind=ProviderKind.MOCK,
            model=getattr(req, "model", "mock-pro"),
            usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
        )


class TestV2150HitlApprovalAndRestrictedToken(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2150-")
        self.base_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_version_v2150(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 15, 0), msg=__version__)

    # 1) ToolApprovalBroker: Deny, Approve+Remember, Fail-Closed Timeout, Cancel, LAN 403
    def test_hitl_approval_broker_and_desktop_only_http_api(self):
        server = StudioServer(self.base_dir / "srv", port=0, enabled=False)
        server.start(background_discovery=False)
        try:
            b = server.backend
            desk_hdrs = {
                "X-PolyOffice-Token": b.token,
                "Origin": server.base_url,
                "Content-Type": "application/json",
            }
            # Spawn a background waiter on ToolApprovalBroker
            result_box: dict = {}

            def _wait_appr():
                result_box["res"] = b.approvals.request(
                    run_id="run-1",
                    chat_id="chat-1",
                    project="SUBÜ ASIC",
                    tool="cmd_run",
                    args={"command": "python -m unittest"},
                    args_summary='{"command": "python -m unittest"}',
                    risk="high",
                    risk_reason="Tam Yetki geliştirici komutu",
                    focus="Test çalıştır",
                    timeout_sec=15,
                )

            t = threading.Thread(target=_wait_appr, daemon=True)
            t.start()

            # Wait until pending approval appears in GET /api/agent/approvals
            pending = []
            for _ in range(40):
                st, data = _http_json(f"{server.base_url}/api/agent/approvals", headers=desk_hdrs)
                self.assertEqual(st, 200)
                pending = data.get("approvals") or []
                if pending:
                    break
                time.sleep(0.05)
            self.assertEqual(len(pending), 1)
            appr_id = pending[0]["id"]

            # LAN phone MUST get 403 on BOTH listing and deciding approvals!
            rst = server.remote.enable(port=0, tls=False)
            lan_base = f"http://127.0.0.1:{rst['port']}"
            lan_hdrs = {
                "X-PolyOffice-Token": b.remote_token,
                "Origin": lan_base,
                "Content-Type": "application/json",
            }
            st_lan_get, _ = _http_json(f"{lan_base}/api/agent/approvals", headers=lan_hdrs)
            self.assertEqual(st_lan_get, 403)
            st_lan_post, _ = _http_json(
                f"{lan_base}/api/agent/approvals/{appr_id}/decide",
                method="POST",
                headers=lan_hdrs,
                body={"approved": True},
            )
            self.assertEqual(st_lan_post, 403)

            # Desktop user approves with remember_for_run=True -> waiter unblocks cleanly!
            st_dec, dec_data = _http_json(
                f"{server.base_url}/api/agent/approvals/{appr_id}/decide",
                method="POST",
                headers=desk_hdrs,
                body={"approved": True, "remember_for_run": True},
            )
            self.assertEqual(st_dec, 200)
            self.assertTrue(dec_data["approved"])
            self.assertTrue(dec_data["remember_for_run"])
            t.join(timeout=3.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(result_box["res"][:2], (True, True))

            # Fail-closed on cancel_event
            cancel_ev = threading.Event()
            cancel_ev.set()
            ok_c, rem_c, reason_c = b.approvals.request(
                run_id="run-2",
                chat_id="chat-1",
                project="SUBÜ ASIC",
                tool="web_download",
                timeout_sec=10,
                cancel_event=cancel_ev,
            )
            self.assertFalse(ok_c)
            self.assertFalse(rem_c)
            self.assertIn("iptal", reason_c.lower())
        finally:
            server.stop()

    # 2) Agent Runner HITL End-to-End: Deny Protects File; Remember Approves Subsequent Calls
    def test_agent_runner_hitl_deny_protects_file_and_remember_allows_batch(self):
        server = StudioServer(self.base_dir / "srv_ag", port=0, enabled=False)
        try:
            b = server.backend
            ext_dir = self.base_dir / "ext_project"
            ext_dir.mkdir(parents=True, exist_ok=True)
            victim = ext_dir / "important.txt"
            victim.write_text("KEEP_ME_SAFE", encoding="utf-8")
            b.pc_fs.add_root(str(ext_dir), label="ExtProj", read_only=False)

            acc = next(a for a in b.all_accounts() if a.id == "mock-local")
            consent = ExecutionConsent(
                allowed_accounts=frozenset({"mock-local"}),
                allow_paid_api=False,
                allow_native_cli_tools=False,
                max_calls=10,
                expires_at=time.time() + 120,
                confirmed_by_user=True,
            )

            # A) DENY flow: Agent tries fs_delete -> user denies -> file stays untouched!
            reg_deny = _ScriptedRegistry(
                [
                    '<<<TOOL_CALL>>>\n' + json.dumps({"tool": "fs_delete", "args": {"path": str(victim)}}) + '\n<<<END_TOOL_CALL>>>',
                    '<<<TOOL_CALL>>>\n{"tool": "final", "args": {"answer": "Silme iptal edildi."}}\n<<<END_TOOL_CALL>>>',
                ]
            )
            runner_deny = UniversalAgentRunner(reg_deny, b.agent_tools)
            gate_calls = []

            def _deny_gate(**kw):
                gate_calls.append(kw["tool"])
                return False, False, "Kullanıcı silmeyi reddetti."

            res_deny = runner_deny.run(
                account=acc,
                model="mock-pro",
                effort="low",
                project="SUBÜ ASIC",
                user_prompt="Dosyayı sil",
                consent=consent,
                max_steps=4,
                full_access=True,
                approval_gate=_deny_gate,
            )
            self.assertEqual(gate_calls, ["fs_delete"])
            self.assertTrue(victim.is_file(), "Denied fs_delete MUST leave target file intact")
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP_ME_SAFE")
            self.assertEqual(res_deny.stopped_reason, "completed")

            # B) REMEMBER flow: Agent calls fs_write TWICE -> user approves 1st with remember=True -> gate called ONCE!
            f1 = ext_dir / "one.txt"
            f2 = ext_dir / "two.txt"
            reg_rem = _ScriptedRegistry(
                [
                    '<<<TOOL_CALL>>>\n' + json.dumps({"tool": "fs_write", "args": {"path": str(f1), "content": "A1"}}) + '\n<<<END_TOOL_CALL>>>',
                    '<<<TOOL_CALL>>>\n' + json.dumps({"tool": "fs_write", "args": {"path": str(f2), "content": "A2"}}) + '\n<<<END_TOOL_CALL>>>',
                    '<<<TOOL_CALL>>>\n{"tool": "final", "args": {"answer": "İkisi de yazıldı."}}\n<<<END_TOOL_CALL>>>',
                ]
            )
            runner_rem = UniversalAgentRunner(reg_rem, b.agent_tools)
            rem_calls = []

            def _rem_gate(**kw):
                rem_calls.append(kw["tool"])
                return True, True, ""

            res_rem = runner_rem.run(
                account=acc,
                model="mock-pro",
                effort="low",
                project="SUBÜ ASIC",
                user_prompt="İki dosya yaz",
                consent=consent,
                max_steps=5,
                full_access=True,
                approval_gate=_rem_gate,
            )
            self.assertEqual(rem_calls, ["fs_write"], "Remembered approval should prompt only once per tool class")
            self.assertEqual(f1.read_text(encoding="utf-8"), "A1")
            self.assertEqual(f2.read_text(encoding="utf-8"), "A2")
            self.assertEqual(res_rem.stopped_reason, "completed")

            # Risk classification sanity
            self.assertEqual(classify_tool_risk("cmd_run", {}, full_access=True)[0], "high")
            self.assertEqual(classify_tool_risk("web_download", {"url": "https://x"})[0], "high")
            self.assertEqual(classify_tool_risk("ws_read", {"path": "a.py"})[0], "low")
        finally:
            server.stop()

    # 3) Timed Full Dev Mode Auto-Revert & require_tool_approval Persistence
    def test_timed_full_access_auto_reverts_on_expiry(self):
        store = ModelPolicyStore(self.base_dir / "policy.json")
        saved = store.save({"access_mode": "full", "full_access_minutes": 60, "require_tool_approval": True})
        self.assertEqual(saved.access_mode, "full")
        self.assertTrue(saved.require_tool_approval)
        d = saved.to_dict()
        self.assertGreater(d["full_access_remaining_sec"], 3500)

        # Simulate expired timestamp on disk -> load() MUST automatically revert to 'project'
        expired_dict = dict(d)
        expired_dict["full_access_expires_at"] = int(time.time()) - 10
        store.path.write_text(json.dumps(expired_dict), encoding="utf-8")
        loaded = store.load()
        self.assertEqual(loaded.access_mode, "project")
        self.assertEqual(loaded.full_access_expires_at, 0)
        self.assertTrue(loaded.require_tool_approval)

    # 4) Native Windows Restricted Token Execution + Hardened Dev Command Denylist
    @unittest.skipUnless(os.name == "nt", "Windows-only Win32 Restricted Token test")
    def test_windows_restricted_token_developer_command_execution(self):
        self.assertTrue(probe_windows_restricted_token())
        info = probe_cmd_isolation()
        self.assertIn("restricted_token_available", info)
        self.assertTrue(info["restricted_token_available"])

        res = run_developer_command(
            [sys.executable, "-B", "-c", "print('WIN_RESTR_TOKEN_OK')"],
            cwd=self.base_dir,
            timeout=10,
            use_restricted_token=True,
        )
        self.assertTrue(res["ok"], f"Restricted token run failed: {res}")
        self.assertEqual(res["returncode"], 0)
        self.assertIn("WIN_RESTR_TOKEN_OK", res["stdout"])
        self.assertTrue(res.get("privilege_stripped"))
        self.assertEqual(res.get("isolation_backend"), "full_dev_restricted_token")

        # Timeout terminates cleanly without hanging
        res_to = run_developer_command(
            [sys.executable, "-B", "-c", "import time; time.sleep(15)"],
            cwd=self.base_dir,
            timeout=2,
            use_restricted_token=True,
        )
        self.assertFalse(res_to["ok"])
        self.assertTrue(res_to["timed_out"])

    def test_hardened_dev_denylist_and_expanded_dlp_guard(self):
        # Vault / SSH / obfuscated PowerShell blocked even in Full Dev Mode
        for bad_cmd in (
            "type providers.dpapi",
            "cat accounts.dpapi",
            "Get-Content lan_key.pem",
            r"dir C:\Users\x\.ssh\id_rsa",
            r"Remove-Item C:\Users\x\AppData\Local\PolyOffice\x",
            "powershell -EncodedCommand SQBFAFgAIAAoAE4AZQB3AC0ATwBiAGoAZQBjAHQAKQA=",
            "[Convert]::FromBase64String('AAAA')",
        ):
            with self.assertRaises(PermissionError, msg=f"Should block: {bad_cmd}"):
                validate_developer_command(bad_cmd)

        # Expanded DLP credential patterns
        for secret_sample in (
            "DATABASE_URL=postgresql://admin:s3cr3tPass@db.internal:5432/prod",
            "redis://default:myredispass@10.0.0.5:6379/0",
            "client_secret=GOCSPX-AbCdEfGhIjKlMnOpQrStUvWx",
            "HF_TOKEN=hf_AbCdEfGhIjKlMnOpQrStUvWxYz12",
            "GITLAB_PAT=glpat-AbCdEfGhIjKlMnOpQrStUv",
            "NPM_TOKEN=npm_AbCdEfGhIjKlMnOpQrStUvWxYz123456",
            "PYPI_TOKEN=pypi-AgEIcHlwaS5vcmcCJDEyMzQ1Njc4LTkwYWItY2RlZi0xMjM0",
            "SENDGRID_KEY=SG.AbCdEfGhIjKlMnOpQrStUv.WxYz0123456789AbCdEfGhIj",
        ):
            with self.assertRaises(ValueError, msg=f"DLP should catch: {secret_sample}"):
                reject_credentials(secret_sample)

        # Ordinary code/Turkish text MUST NOT false-positive
        reject_credentials("Normal Türkçe metin: PostgreSQL ve Redis kurulumu tamamlandı. https://example.com/docs")


if __name__ == "__main__":
    unittest.main()
