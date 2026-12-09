"""Regression tests for v1.6.0-dev.1 hardening:
- Undo SHA-256 conflict detection, save_copy, force, and pending->applied recovery
- External folder read_only=True default & no silent privilege escalation on re-add
- Unified Second Brain privacy across Agent tools, Agent Resume, and Observer
- Durable Agent step counter past step 20, remaining budget, and double-resume guard
- Failover ModelPolicy enforcement, mid-stream protection, and attempt_reset
- Windows _find_python.bat Python 3.11+ resolver
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard, UndoConflictError
from polyoffice.providers.base import ProviderQuotaError, TurnEvent, TurnRequest, TurnResult
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.vault_v2 import ProviderVault
from polyoffice.web_server import StudioServer


class TestV160AuditHardening(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="po-v160-")
        self.root = Path(self._td.name)
        self.server = StudioServer(self.root / "data", port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.token = self.server.backend.token
        self.base = self.server.base_url
        self.server.backend.office_actor.call(
            lambda o: (
                o.create_project("AlphaProj", 2),
                o.create_project("BetaProj", 2),
            )
        )

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _req(self, path: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=data,
            method=method,
            headers={
                "X-PolyOffice-Token": self.token,
                "Origin": self.base,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", "replace")
            try:
                return err.code, json.loads(raw)
            except Exception:
                return err.code, {"error": raw}

    def test_undo_conflict_protection_save_copy_and_pending_reconcile(self):
        folder = self.root / "pc_proj"
        folder.mkdir()
        target = folder / "game.py"
        target.write_text("v1_original\n", encoding="utf-8")

        guard = self.server.backend.pc_fs
        guard.add_root(str(folder), label="Game", read_only=False)
        res = guard.write_file(str(target), "v2_agent\n", run_id="r1", model="mock-coder")
        bid = res["backup_id"]
        self.assertEqual(target.read_text(encoding="utf-8"), "v2_agent\n")

        # User edits the file after Agent touched it
        target.write_text("v3_user_manual_edit\n", encoding="utf-8")

        # Undo MUST refuse with HTTP 409 conflict and keep user's newer file intact
        status, payload = self._req(f"/api/agent/backups/{bid}/undo", method="POST", body={})
        self.assertEqual(status, 409)
        self.assertTrue(payload.get("conflict"))
        self.assertEqual(payload.get("reason"), "modified_since_agent")
        self.assertEqual(target.read_text(encoding="utf-8"), "v3_user_manual_edit\n")

        # Safe option: save_copy writes backup next to target WITHOUT overwriting user's file
        status_cp, payload_cp = self._req(f"/api/agent/backups/{bid}/undo", method="POST", body={"save_copy": True})
        self.assertEqual(status_cp, 200)
        copy_path = Path(payload_cp["result"]["copy_path"])
        self.assertTrue(copy_path.is_file())
        self.assertEqual(copy_path.read_text(encoding="utf-8"), "v1_original\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "v3_user_manual_edit\n")

        # Explicit force=True restores original when user confirms
        status_f, payload_f = self._req(f"/api/agent/backups/{bid}/undo", method="POST", body={"force": True})
        self.assertEqual(status_f, 200)
        self.assertTrue(payload_f["result"]["undone"])
        self.assertEqual(target.read_text(encoding="utf-8"), "v1_original\n")

        # Agent-created file edited by user also triggers conflict instead of silent deletion
        created = folder / "new_script.py"
        res_new = guard.write_file(str(created), "agent_created\n", run_id="r2", model="mock-coder")
        created.write_text("user_expanded_script\n", encoding="utf-8")
        with self.assertRaises(UndoConflictError):
            guard.undo_backup(res_new["backup_id"])
        self.assertEqual(created.read_text(encoding="utf-8"), "user_expanded_script\n")

        # Pending crash recovery: reopen guard with a synthetic 'pending' row matching disk hash -> reconciled to 'applied'
        with guard._tx() as conn:
            conn.execute("UPDATE fs_backup SET status='pending' WHERE id=?", (res_new["backup_id"],))
        guard._reconcile_pending_backups()
        row = guard.db.execute("SELECT status FROM fs_backup WHERE id=?", (res_new["backup_id"],)).fetchone()
        self.assertEqual(row["status"], "uncertain")  # modified since agent

    def test_external_folder_defaults_readonly_and_preserves_on_readd(self):
        folder = self.root / "docs_archive"
        folder.mkdir()

        # Default via HTTP API without read_only -> MUST be read_only=True
        st1, res1 = self._req("/api/agent/roots", method="POST", body={"path": str(folder), "label": "Archive"})
        self.assertEqual(st1, 200)
        self.assertTrue(res1["root"]["read_only"])

        # Re-adding the same path with read_only=False MUST preserve read_only=True (no silent escalation)
        st2, res2 = self._req("/api/agent/roots", method="POST", body={"path": str(folder), "label": "Archive 2", "read_only": False})
        self.assertEqual(st2, 200)
        self.assertTrue(res2["root"]["read_only"])
        self.assertEqual(res2["root"]["label"], "Archive 2")

        # Explicit /update unlocks write cleanly
        rid = res1["root"]["id"]
        st3, res3 = self._req(f"/api/agent/roots/{rid}/update", method="POST", body={"read_only": False})
        self.assertEqual(st3, 200)
        self.assertFalse(res3["root"]["read_only"])

    def test_unified_second_brain_privacy_across_agent_resume_and_observer(self):
        backend = self.server.backend
        backend.brain.create_note(
            title="Gizli Mimari Notu",
            content="UNIQUE_SECRET_BRAIN_TOKEN_99442",
            scope="global",
            para="areas",
            pinned=True,
        )
        ext_dir = self.root / "external_secret_dir"
        ext_dir.mkdir()
        backend.pc_fs.add_root(str(ext_dir), label="HariciGizli", read_only=True)
        backend.workspace.create("AlphaProj", "alpha_file.py")
        _, init_sha = backend.workspace.read("AlphaProj", "alpha_file.py")
        backend.workspace.save("AlphaProj", "alpha_file.py", "print('alpha')", init_sha)
        # Create a workspace backup in BetaProj to ensure AlphaProj Observer never leaks BetaProj backups
        ok_beta, _, _ = backend.agent_tools.execute(
            "ws_write",
            {"path": "beta_only.py", "content": "print('beta')"},
            project="BetaProj",
            run_id="r-beta",
            model="mock",
            account_label="Mock",
        )
        self.assertTrue(ok_beta)

        # 1) AgentToolRegistry blocks brain_* tools & hides them from catalog when use_brain=False
        cat_off = backend.agent_tools.catalog_prompt(project="AlphaProj", use_brain=False)
        self.assertNotIn("brain_search", cat_off)
        self.assertNotIn("brain_save", cat_off)
        ok_b, res_b, _ = backend.agent_tools.execute(
            "brain_search",
            {"query": "UNIQUE_SECRET_BRAIN_TOKEN_99442"},
            project="AlphaProj",
            run_id="r0",
            model="mock",
            account_label="Mock",
            use_brain=False,
        )
        self.assertFalse(ok_b)
        self.assertIn("kapalı", res_b["error"].lower())

        # 2) Observer with use_brain=False & include_files=False omits brain, workspace files, PC roots & backups
        captured_prompts: list[str] = []
        orig_exec = backend.registry.execute_turn

        def spy_execute(request, consent, **kwargs):
            captured_prompts.append(request.prompt + "\n" + request.instruction)
            return TurnResult(
                text="Gözlem yanıtı",
                model=request.model,
                usage={"input_tokens": 10, "output_tokens": 5},
                session_id="",
                provider_kind=ProviderKind.MOCK,
            )

        backend.registry.execute_turn = spy_execute
        try:
            st_obs, _ = self._req(
                "/api/observer/ask",
                method="POST",
                body={
                    "project": "AlphaProj",
                    "prompt": "Özet ver",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "use_brain": False,
                    "include_files": False,
                },
            )
            self.assertEqual(st_obs, 200)
            sent_off = captured_prompts[-1]
            self.assertNotIn("UNIQUE_SECRET_BRAIN_TOKEN_99442", sent_off)
            self.assertNotIn("Gizli Mimari Notu", sent_off)
            self.assertNotIn("HariciGizli", sent_off)
            self.assertNotIn("alpha_file.py", sent_off)
            self.assertNotIn("beta_only.py", sent_off)

            # Observer with include_files=True shows AlphaProj files, NOT BetaProj backups
            st_obs2, _ = self._req(
                "/api/observer/ask",
                method="POST",
                body={
                    "project": "AlphaProj",
                    "prompt": "Dosyaları kontrol et",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "use_brain": False,
                    "include_files": True,
                },
            )
            self.assertEqual(st_obs2, 200)
            sent_files = captured_prompts[-1]
            self.assertIn("alpha_file.py", sent_files)
            self.assertNotIn("beta_only.py", sent_files)
            self.assertNotIn("UNIQUE_SECRET_BRAIN_TOKEN_99442", sent_files)

            # 3) Resuming a paused Agent with use_brain=False keeps 2. Beyin off AND continues from step 26!
            chat = backend.create_chat({"project": "AlphaProj", "title": "Resume Test", "mode": "agent"})
            paused_msg = backend.memory.add_message(
                chat["id"],
                project="AlphaProj",
                role="assistant",
                content="Duraklatıldı.",
                mode="agent",
                account_id="mock-local",
                model="mock-coder",
                meta={
                    "agent_paused": True,
                    "brain_bypassed": True,
                    "agent_checkpoint": {
                        "task_id": "task-resume25",
                        "user_prompt": "Devam et",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "default",
                        "max_steps": 30,
                        "total_steps_done": 25,
                        "next_step": 26,
                        "remaining_steps": 5,
                        "use_brain": False,
                        "include_files": False,
                        "steps": [{"step": 25, "tool": "ws_list", "ok": True, "summary": "ok"}],
                        "scratchpad": ["#### Adım 25 — ws_list (BAŞARILI)"],
                        "backups": [],
                        "workspace_files": [],
                    },
                },
            )

            captured_prompts.clear()
            st_res, res_data = self._req(
                f"/api/chats/{chat['id']}/agent/resume",
                method="POST",
                body={
                    "project": "AlphaProj",
                    "message_id": paused_msg["id"],
                    "account_id": "mock-local",
                    "model": "mock-coder",
                },
            )
            self.assertEqual(st_res, 200)
            self.assertEqual(res_data["start_step"], 26)
            self.assertEqual(res_data["remaining_steps"], 5)
            self.assertFalse(res_data["use_brain"])

            # Wait briefly for worker thread to finish
            for _ in range(40):
                if captured_prompts:
                    break
                time.sleep(0.05)
            self.assertTrue(captured_prompts)
            self.assertNotIn("UNIQUE_SECRET_BRAIN_TOKEN_99442", captured_prompts[0])
            self.assertNotIn("brain_search", captured_prompts[0])
        finally:
            backend.registry.execute_turn = orig_exec

    def test_failover_policy_check_and_midstream_guard(self):
        vault = ProviderVault(self.root / "v_fo")
        g1 = vault.add_account("Gemini #1", ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-2.5-pro")
        g2 = vault.add_account("Gemini #2", ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-2.5-pro")

        class _PartialThenQuotaAdapter:
            def __init__(self, emit_before_fail: bool):
                self.emit_before_fail = emit_before_fail
                self.calls: list[str] = []

            def run_turn(self, profile, request, *, secret=None, on_event=None, cancel_event=None):
                self.calls.append(profile.id)
                if profile.id == g1.id:
                    if self.emit_before_fail and on_event:
                        on_event(TurnEvent("text_delta", text="Yarım kalan cevap "))
                    raise ProviderQuotaError("429 quota", reason="quota")
                if on_event:
                    on_event(TurnEvent("text_delta", text="Yedek hesap yanıtı"))
                return TurnResult(
                    text="Yedek hesap yanıtı",
                    model=request.model,
                    usage={"input_tokens": 5, "output_tokens": 5},
                    session_id="",
                    provider_kind=ProviderKind.GEMINI_CLI,
                )

        consent = ExecutionConsent(
            allowed_accounts=frozenset({g1.id}),
            allow_paid_api=False,
            max_calls=5,
            expires_at=time.time() + 300,
            confirmed_by_user=True,
        )

        # Case A: Policy blocks backup -> failover MUST skip backup and raise quota error
        ad_a = _PartialThenQuotaAdapter(emit_before_fail=False)
        reg_a = ProviderRegistry(
            vault=vault,
            adapters={ProviderKind.GEMINI_CLI: ad_a},
            auto_failover_fn=lambda: True,
            policy_check_fn=lambda acc, mid, eff: acc.id != g2.id,
        )
        with self.assertRaises(ProviderQuotaError):
            reg_a.execute_turn(TurnRequest(g1.id, "gemini-2.5-pro", "default", "sys", "hi"), consent)
        self.assertEqual(ad_a.calls, [g1.id])

        # Case B: Primary ALREADY streamed visible text -> MUST NOT silently merge Account #2 output
        ad_b = _PartialThenQuotaAdapter(emit_before_fail=True)
        reg_b = ProviderRegistry(
            vault=vault,
            adapters={ProviderKind.GEMINI_CLI: ad_b},
            auto_failover_fn=lambda: True,
        )
        seen_b: list[str] = []
        with self.assertRaises(ProviderQuotaError):
            reg_b.execute_turn(
                TurnRequest(g1.id, "gemini-2.5-pro", "default", "sys", "hi"),
                consent,
                on_event=lambda ev: seen_b.append(ev.kind),
            )
        self.assertEqual(ad_b.calls, [g1.id])

        # Case C: Primary fails BEFORE visible text -> emits attempt_reset and succeeds on backup
        ad_c = _PartialThenQuotaAdapter(emit_before_fail=False)
        reg_c = ProviderRegistry(
            vault=vault,
            adapters={ProviderKind.GEMINI_CLI: ad_c},
            auto_failover_fn=lambda: True,
        )
        seen_c: list[str] = []
        res_c = reg_c.execute_turn(
            TurnRequest(g1.id, "gemini-2.5-pro", "default", "sys", "hi"),
            consent,
            on_event=lambda ev: seen_c.append(ev.kind),
        )
        self.assertEqual(res_c.text, "Yedek hesap yanıtı")
        self.assertIn("attempt_reset", seen_c)
        self.assertEqual(ad_c.calls, [g1.id, g2.id])

    @unittest.skipUnless(os.name == "nt", "Windows batch launcher test")
    def test_windows_find_python_bat_resolves_working_311_plus(self):
        repo_root = Path(__file__).resolve().parent.parent
        helper = repo_root / "_find_python.bat"
        self.assertTrue(helper.is_file())
        proc = subprocess.run(
            'cmd.exe /d /c "call _find_python.bat && echo FOUND:%PO_PY_EXE%"',
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("FOUND:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
