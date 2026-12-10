"""Tests for v2.3.0-dev.1:
1. Per-task external PC folder scoping (`allowed_root_ids`) in PCFilesystemGuard & AgentToolRegistry (incl. cmd_run & git_status).
2. `resume_agent_message` enforces `network_mode='limit'` (0 Internet) + checkpoint/request root scope intersection.
3. Safe Credential-Free Profile Backup ZIP (`export_safe_profile_zip` + `GET /api/profile/export`, PC-only / LAN 403).
4. TR/EN `i18n.js` key parity (0 missing used keys in app.js/index.html) & zero dangling legacy badge refs.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend, StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestV230ScopingBackupAndI18n(unittest.TestCase):
    def test_per_task_allowed_root_ids_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "data"
            dir_work = Path(td) / "WorkFolder"
            dir_arch = Path(td) / "ArchiveFolder"
            dir_work.mkdir()
            dir_arch.mkdir()
            (dir_work / "main.py").write_text("x = 1\n", encoding="utf-8")
            (dir_arch / "old.txt").write_text("archived\n", encoding="utf-8")

            guard = PCFilesystemGuard(base)
            brain = SecondBrain(base / "brain")
            try:
                r_work = guard.add_root(str(dir_work), label="Work", read_only=False)
                r_arch = guard.add_root(str(dir_arch), label="Archive", read_only=True)

                # Unscoped (None): sees both roots
                self.assertEqual(len(guard.list_roots()), 2)

                # Scoped to Work ONLY: sees Work, blocks Archive on read & list & cmd_run!
                scoped_ids = [r_work["id"]]
                self.assertEqual([r["id"] for r in guard.list_roots(allowed_root_ids=scoped_ids)], [r_work["id"]])
                rd_ok = guard.read_file(str(dir_work / "main.py"), allowed_root_ids=scoped_ids)
                self.assertIn("x = 1", rd_ok["content"])
                with self.assertRaises(PermissionError):
                    guard.read_file(str(dir_arch / "old.txt"), allowed_root_ids=scoped_ids)
                with self.assertRaises(PermissionError):
                    guard.list_dir(str(dir_arch), allowed_root_ids=scoped_ids)

                # Empty scope ([]): blocks ALL external PC folders cleanly
                with self.assertRaises(PermissionError):
                    guard.read_file(str(dir_work / "main.py"), allowed_root_ids=[])

                # AgentToolRegistry respects allowed_root_ids in catalog_prompt, fs_roots, fs_read, and cmd_run
                tools = AgentToolRegistry(guard, brain)
                prompt_scoped = tools.catalog_prompt(project="P1", allowed_root_ids=scoped_ids)
                self.assertIn("Work", prompt_scoped)
                self.assertNotIn("ArchiveFolder", prompt_scoped)

                ok_r, res_r, _ = tools.execute(
                    "fs_roots", {}, project="P1", run_id="r1", model="mock", account_label="Mock", allowed_root_ids=scoped_ids
                )
                self.assertTrue(ok_r)
                self.assertEqual([r["id"] for r in res_r["roots"]], [r_work["id"]])

                ok_blk, res_blk, _ = tools.execute(
                    "cmd_run",
                    {"command": "python --version", "cwd": str(dir_arch)},
                    project="P1",
                    run_id="r1",
                    model="mock",
                    account_label="Mock",
                    allow_cmd=True,
                    allowed_root_ids=scoped_ids,
                )
                self.assertFalse(ok_blk)
                self.assertIn("dışında", res_blk.get("error", ""))
            finally:
                brain.close()
                guard.close()

    def test_resume_agent_enforces_zero_internet_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            b = StudioBackend(Path(td), enabled=False, vault_dir=Path(td) / "vault_test")
            b.enabled = True
            try:
                cloud_acc = b.vault.add_account(
                    label="Cloud Gemini",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                chat = b.create_chat({"project": "SUBÜ ASIC", "title": "Resume Net Test", "mode": "agent"})
                paused_msg = b.memory.add_message(
                    chat["id"],
                    project="SUBÜ ASIC",
                    role="assistant",
                    content="Paused at step 1",
                    mode="agent",
                    account_id=cloud_acc.id,
                    model="gemini-2.5-pro",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "t-net-1",
                            "user_prompt": "Test task",
                            "account_id": cloud_acc.id,
                            "model": "gemini-2.5-pro",
                            "effort": "medium",
                            "max_steps": 8,
                            "total_steps_done": 1,
                            "next_step": 2,
                            "remaining_steps": 7,
                            "use_brain": False,
                            "allow_web": True,
                        },
                    },
                )
                # Switch to 0-Internet Offline mode -> resume MUST block cloud account!
                b.policy_store.save({"network_mode": "offline"})
                with self.assertRaises(ValueError) as exc:
                    b.resume_agent_message(
                        chat["id"],
                        {"project": "SUBÜ ASIC", "message_id": paused_msg["id"], "confirmed": True},
                    )
                self.assertIn("0 İnternet", str(exc.exception))
            finally:
                b.close()

    def test_safe_profile_backup_zip_excludes_secrets_and_blocks_remote_lan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv = StudioServer(Path(td), port=0, enabled=False)
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                base_url = f"http://127.0.0.1:{srv.port}"
                # Seed real user data: a chat, a Second Brain note, AND a secret API key + .env decoy
                secret_token = "sk-proj-SUPERSECRETKEY1234567890ABCDEFGH"
                b.vault.add_account(
                    label="Secret OpenAI",
                    kind=ProviderKind.OPENAI_API,
                    billing_mode=BillingMode.API_BUDGETED,
                    secret=secret_token,
                )
                b.brain.create_note(
                    title="Mimari Tercih",
                    content="Python ve SQLite tercih edilir.",
                    scope="global",
                    para="areas",
                )
                # Plant a decoy sensitive file inside second_brain to ensure it is NEVER exported
                decoy = b.base_dir / "second_brain" / ".env"
                decoy.write_text(f"OPENAI_API_KEY={secret_token}\n", encoding="utf-8")
                decoy_md = b.base_dir / "second_brain" / "leak.md"
                decoy_md.write_text(f"my key is {secret_token}\n", encoding="utf-8")

                # 1) Localhost HTTP download succeeds
                req = Request(
                    f"{base_url}/api/profile/export",
                    headers={"X-PolyOffice-Token": b.token, "Origin": base_url},
                )
                with urlopen(req, timeout=10) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("application/zip", resp.headers.get("Content-Type", ""))
                    self.assertIn("attachment; filename=", resp.headers.get("Content-Disposition", ""))
                    zip_bytes = resp.read()

                # Verify ZIP integrity, manifest checksums, SQLite validity, and ZERO secret leakage!
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("demo.sqlite", names)
                    self.assertIn("studio-memory.sqlite", names)
                    self.assertIn("manifest.json", names)
                    self.assertTrue(any(n.startswith("second_brain/") and n.endswith(".md") for n in names))
                    self.assertNotIn("second_brain/.env", names)
                    self.assertNotIn("second_brain/leak.md", names)

                    # No file anywhere in the archive may contain the secret or vault files
                    for n in names:
                        self.assertNotIn("vault", n.lower())
                        raw = zf.read(n)
                        self.assertNotIn(secret_token.encode("utf-8"), raw)

                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertGreaterEqual(manifest["file_count"], 3)
                    for entry in manifest["files"]:
                        actual_sha = hashlib.sha256(zf.read(entry["path"])).hexdigest()
                        self.assertEqual(actual_sha, entry["sha256"])

                    # Verify hot SQLite snapshot is actually readable & intact
                    tmp_db = Path(td) / "check_mem.sqlite"
                    tmp_db.write_bytes(zf.read("studio-memory.sqlite"))
                    conn = sqlite3.connect(str(tmp_db))
                    try:
                        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                        self.assertIn("chat_thread", tables)
                        self.assertIn("chat_message", tables)
                    finally:
                        conn.close()

                # 2) Remote LAN server MUST return 403 Forbidden on /api/profile/export
                rem_st = srv.remote.enable(port=0)
                lan_port = rem_st["port"]
                rem_tok = b.remote_token
                req_lan = Request(
                    f"http://127.0.0.1:{lan_port}/api/profile/export",
                    headers={"Host": f"192.168.1.10:{lan_port}", "X-PolyOffice-Token": rem_tok},
                )
                with self.assertRaises(HTTPError) as he:
                    urlopen(req_lan, timeout=5)
                self.assertEqual(he.exception.code, 403)
            finally:
                srv.stop()

    def test_i18n_tr_en_parity_and_no_dangling_badges(self) -> None:
        i18n_js = (REPO_ROOT / "polyoffice/web_ui/i18n.js").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "polyoffice/web_ui/app.js").read_text(encoding="utf-8")
        idx_html = (REPO_ROOT / "polyoffice/web_ui/index.html").read_text(encoding="utf-8")

        idx_tr = i18n_js.find("tr: {")
        idx_en = i18n_js.find("en: {")
        self.assertGreater(idx_tr, 0)
        self.assertGreater(idx_en, idx_tr)
        tr_k = set(re.findall(r"'([^']+)'\s*:", i18n_js[idx_tr:idx_en]))
        en_k = set(re.findall(r"'([^']+)'\s*:", i18n_js[idx_en:]))

        used_js = set(re.findall(r"\bt\(\s*'([^']+)'", app_js))
        used_html = set(re.findall(r'data-i18n(?:-placeholder|-title)?="([^"]+)"', idx_html))
        all_used = used_js | used_html

        self.assertEqual(sorted(all_used - tr_k), [], "Missing TR i18n keys!")
        self.assertEqual(sorted(all_used - en_k), [], "Missing EN i18n keys!")

        # Legacy removed static badges must not be referenced anymore
        for stale in ("badgeAgentRoots", "badgeArtifacts", "badgeBrain"):
            self.assertNotIn(stale, app_js)


if __name__ == "__main__":
    unittest.main()
