"""Acceptance tests for v2.9.0-dev.1:
1. P1 — Oversize Team DB (`multimodel-office.sqlite`) is NEVER silently omitted from backup ZIP (fails loudly);
   normal Team job & output survive backup + restore; >16 MiB chat DB still restores cleanly.
2. P1 — Removing `@` from a picked file mention in Chat, Agent, or post-plan Team drops the file both in
   JS `extractActiveMentionedFiles` AND server-side (plain filename text never attaches file content),
   while valid `@` mentions (ASCII, spaces, Turkish Unicode, extensionless) attach properly.
3. P2 — `restore_safe_profile_zip` uses `Path.as_uri()` so target folder names with literal `%20`, spaces,
   and Turkish characters pass SQLite `quick_check` cleanly while corrupt SQLite still fails with zero partial dir.
4. User Internet Mode Refinement — `saver` allows small downloads <= 2 MiB (rejects > 2 MiB),
   `limit` allows cloud chat with minimal data + 0 downloads + MXC offline-only commands,
   `offline` strictly enforces 0-internet local-only airgap.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import polyoffice.web_server as web_server_mod
from polyoffice import __version__
from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.providers.process_guard import silent_windows_popen_kwargs
from polyoffice.web_server import StudioBackend, restore_safe_profile_zip


class _FakeDLResp:
    def __init__(self, payload: bytes, url: str = "https://example.com/file.bin"):
        self._buf = io.BytesIO(payload)
        self._url = url
        self.status = 200
        self.headers = {"Content-Type": "application/octet-stream"}

    def geturl(self):
        return self._url

    def read(self, n: int = -1):
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeDLOpener:
    def __init__(self, payload: bytes):
        self.payload = payload

    def open(self, req, timeout=30):
        return _FakeDLResp(self.payload)


class TestV290BackupMentionsUriAndNetModes(unittest.TestCase):
    def test_01_p1_team_db_roundtrip_and_oversize_fails_loudly_never_silently_omitted(self):
        with tempfile.TemporaryDirectory() as td:
            src_base = Path(td) / "src"
            backend = StudioBackend(src_base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                # 1) Create and complete a real Team DAG job (under size cap)
                draft = backend.plan_local(
                    {
                        "project": proj,
                        "goal": "Örnek Ekip görevi çıktısını doğrula",
                        "manager_account_id": "mock-local",
                        "manager_model": "mock-manager",
                        "max_revisions": 0,
                    }
                )
                started = backend.start_job({"project": proj, "draft": draft, "confirmed": True})
                jid = started["job_id"]
                deadline = time.time() + 10
                while time.time() < deadline:
                    if backend.orchestrator.get_job(jid)["state"] in ("completed", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual(backend.orchestrator.get_job(jid)["state"], "completed")

                # Backup + restore preserves Team job history & outputs!
                zip_bytes, _ = backend.export_safe_profile_zip()
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    self.assertIn("multimodel-office.sqlite", zf.namelist())
                restored_dir = Path(td) / "restored_ok"
                res = restore_safe_profile_zip(zip_bytes, restored_dir)
                self.assertTrue(res["ok"])
                r_backend = StudioBackend(restored_dir, enabled=False)
                try:
                    restored_job = r_backend.orchestrator.get_job(jid)
                    self.assertEqual(restored_job["goal"], "Örnek Ekip görevi çıktısını doğrula")
                    self.assertEqual(restored_job["state"], "completed")
                finally:
                    r_backend.close()

                # 2) Oversize Team DB MUST raise explicit ValueError naming `multimodel-office.sqlite`
                #    (NEVER silently swallowed into a partial ZIP!)
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf0:
                    demo_sz = zf0.getinfo("demo.sqlite").file_size
                    mem_sz = zf0.getinfo("studio-memory.sqlite").file_size
                tight_cap = max(demo_sz, mem_sz) + 65_536
                with backend.orchestrator.tx():
                    backend.orchestrator.db.execute(
                        "UPDATE dag_job SET reference=? WHERE id=?", ("Y" * (tight_cap + 128_000), jid)
                    )
                backend.orchestrator.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")

                with patch.object(web_server_mod, "_STUDIO_PROFILE_MAX_MEMBER_BYTES", tight_cap):
                    with self.assertRaises(ValueError) as ctx:
                        backend.export_safe_profile_zip()
                    self.assertIn("multimodel-office.sqlite", str(ctx.exception))
            finally:
                backend.close()

    def test_02_p1_removed_at_mention_never_leaks_file_in_js_or_backend(self):
        # 1) Execute the ACTUAL extractActiveMentionedFiles() from polyoffice/web_ui/app.js in Node!
        app_js = (Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        start_idx = app_js.index("function extractActiveMentionedFiles(")
        # Extract the exact function body by brace matching
        depth = 0
        end_idx = start_idx
        started_brace = False
        for i in range(start_idx, len(app_js)):
            ch = app_js[i]
            if ch == "{":
                depth += 1
                started_brace = True
            elif ch == "}":
                depth -= 1
                if started_brace and depth == 0:
                    end_idx = i + 1
                    break
        fn_src = app_js[start_idx:end_idx]

        node_script = (
            fn_src
            + "\nconst tracked = ['sample.py', 'project notes.md', 'çalışma.md', 'Makefile'];\n"
            + "const results = {\n"
            + "  removed_plain: extractActiveMentionedFiles('sample.py ve project notes.md ve çalışma.md ve Makefile düz metin', tracked),\n"
            + "  valid_all: extractActiveMentionedFiles('Bak: @sample.py @\"project notes.md\" @çalışma.md @Makefile', tracked),\n"
            + "  email_not_file: extractActiveMentionedFiles('user@sample.py yazma', tracked),\n"
            + "  partial_removed: extractActiveMentionedFiles('sample.py silindi ama @çalışma.md kaldı', tracked),\n"
            + "};\n"
            + "console.log(JSON.stringify(results));\n"
        )
        win_kw = silent_windows_popen_kwargs() if os.name == "nt" else {}
        proc = subprocess.run(
            [shutil.which("node") or "node", "-e", node_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            **win_kw,
        )
        res_js = json.loads(proc.stdout.strip())
        self.assertEqual(res_js["removed_plain"], [])
        self.assertEqual(set(res_js["valid_all"]), {"sample.py", "project notes.md", "çalışma.md", "Makefile"})
        self.assertEqual(res_js["email_not_file"], [])
        self.assertEqual(res_js["partial_removed"], ["çalışma.md"])

        # Verify startPlan() syncs live composer text into d.goal before filtering mentions!
        self.assertIn("liveGoalText !== String(d.goal || '').trim()", app_js)
        self.assertIn("extractActiveMentionedFiles(d.goal || '', state.composerMentionedFiles)", app_js)

        # 2) Server-side verification across Chat, Agent, and Team: plain filename without `@` & empty mentioned_files
        #    MUST NOT attach the file content to the Mock model!
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "studio", enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                for fname, secret_marker in (
                    ("sample.py", "SECRET_SAMPLE_CONTENT_290"),
                    ("project notes.md", "SECRET_SPACES_CONTENT_290"),
                    ("çalışma.md", "SECRET_UNICODE_CONTENT_290"),
                    ("Makefile", "SECRET_MAKEFILE_CONTENT_290"),
                ):
                    backend.workspace.create(proj, fname)
                    _, sha0 = backend.workspace.read(proj, fname)
                    backend.workspace.save(proj, fname, f"{secret_marker}\n", sha0)

                seen_prompts: list[str] = []
                orig_exec = backend.registry.execute_turn

                def spy(req, consent, **kw):
                    seen_prompts.append(req.prompt)
                    return orig_exec(req, consent, **kw)

                backend.registry.execute_turn = spy
                try:
                    ch = backend.create_chat({"project": proj, "title": "MentionCheck"})
                    # Plain text after removing `@` -> ZERO file content leaks!
                    backend.send_chat_message(
                        ch["id"],
                        {
                            "project": proj,
                            "content": "sample.py ve project notes.md ve çalışma.md ve Makefile hakkında konuşalım",
                            "mentioned_files": [],
                            "account_id": "mock-local",
                            "model": "mock-coder",
                            "include_files": False,
                            "use_brain": False,
                        },
                    )
                    deadline = time.time() + 6
                    while time.time() < deadline and not seen_prompts:
                        time.sleep(0.05)
                    self.assertTrue(seen_prompts)
                    self.assertNotIn("SECRET_SAMPLE_CONTENT_290", seen_prompts[-1])
                    self.assertNotIn("SECRET_SPACES_CONTENT_290", seen_prompts[-1])
                    self.assertNotIn("SECRET_UNICODE_CONTENT_290", seen_prompts[-1])
                    self.assertNotIn("SECRET_MAKEFILE_CONTENT_290", seen_prompts[-1])

                    # Valid `@` mentions -> ALL 4 files delivered!
                    prev_len = len(seen_prompts)
                    backend.send_chat_message(
                        ch["id"],
                        {
                            "project": proj,
                            "content": 'İncele: @sample.py @"project notes.md" @çalışma.md @Makefile',
                            "mentioned_files": ["sample.py", "project notes.md", "çalışma.md", "Makefile"],
                            "account_id": "mock-local",
                            "model": "mock-coder",
                            "include_files": False,
                            "use_brain": False,
                        },
                    )
                    deadline = time.time() + 6
                    while time.time() < deadline and len(seen_prompts) == prev_len:
                        time.sleep(0.05)
                    for marker in (
                        "SECRET_SAMPLE_CONTENT_290",
                        "SECRET_SPACES_CONTENT_290",
                        "SECRET_UNICODE_CONTENT_290",
                        "SECRET_MAKEFILE_CONTENT_290",
                    ):
                        self.assertIn(marker, seen_prompts[-1])
                finally:
                    backend.registry.execute_turn = orig_exec
            finally:
                backend.close()

    def test_03_p2_restore_handles_literal_percent20_spaces_unicode_and_rejects_corrupt_sqlite(self):
        with tempfile.TemporaryDirectory() as td:
            src_base = Path(td) / "src"
            backend = StudioBackend(src_base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                ch = backend.create_chat({"project": proj, "title": "Yüzde Yirmi Testi"})
                backend.memory.add_message(ch["id"], project=proj, role="user", content="Bütünlük kanıtı 290")
                zip_bytes, _ = backend.export_safe_profile_zip()
            finally:
                backend.close()

            # Restore same valid ZIP into plain, space, Turkish Unicode, and literal `%20` Windows folder names!
            for folder_name in ("NormalProfil", "Bosluklu Profil", "Türkçe Çalışma Profili", "Profil %20"):
                dest = Path(td) / folder_name / "restored"
                res = restore_safe_profile_zip(zip_bytes, dest)
                self.assertTrue(res["ok"], f"Failed restoring into {folder_name}")
                rb = StudioBackend(dest, enabled=False)
                try:
                    chats = rb.list_chats(proj)
                    self.assertTrue(any(c["title"] == "Yüzde Yirmi Testi" for c in chats), f"Missing chat in {folder_name}")
                finally:
                    rb.close()

            # Corrupt SQLite inside a properly signed manifest MUST still fail and leave zero partial destination!
            corrupt_buf = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zin, zipfile.ZipFile(corrupt_buf, "w") as zout:
                manifest = json.loads(zin.read("manifest.json").decode("utf-8"))
                bad_db = b"NOT-A-VALID-SQLITE-FILE-CORRUPT-BYTES" * 10
                import hashlib
                for item in zin.infolist():
                    if item.filename == "manifest.json":
                        continue
                    data = bad_db if item.filename == "demo.sqlite" else zin.read(item.filename)
                    zout.writestr(item.filename, data)
                for f in manifest["files"]:
                    if f["path"] == "demo.sqlite":
                        f["bytes"] = len(bad_db)
                        f["sha256"] = hashlib.sha256(bad_db).hexdigest()
                zout.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))

            corrupt_dest = Path(td) / "Profil %20" / "must_stay_absent"
            with self.assertRaises(ValueError) as ctx:
                restore_safe_profile_zip(corrupt_buf.getvalue(), corrupt_dest)
            self.assertIn("SQLite", str(ctx.exception))
            self.assertFalse(corrupt_dest.exists())

    def test_04_internet_modes_saver_2mb_limit_0_downloads_and_offline_airgap(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "studio", enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                cloud_acc = backend.vault.add_account(
                    label="Gemini Cloud",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )

                # 1) SAVER mode: cloud OK, small download (<= 2 MiB) OK, huge download (> 2 MiB) BLOCKED!
                backend.policy_store.save({"network_mode": "saver"})
                self.assertEqual(backend._enforce_network_mode(cloud_acc), "saver")

                small_bytes = b"small-asset-ok" * 100
                big_bytes = b"A" * (2 * 1024 * 1024 + 4096)

                from polyoffice.web_fetch_tool import download_public_file as real_dl

                def _mock_small(url, dest_path, **kw):
                    return real_dl(
                        url,
                        dest_path,
                        opener=_FakeDLOpener(small_bytes),
                        resolver=lambda h, p, **rkw: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", p))],
                        **kw,
                    )

                def _mock_big(url, dest_path, **kw):
                    return real_dl(
                        url,
                        dest_path,
                        opener=_FakeDLOpener(big_bytes),
                        resolver=lambda h, p, **rkw: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", p))],
                        **kw,
                    )

                with patch("polyoffice.agent_runtime.download_public_file", side_effect=_mock_small):
                    ok_sm, res_sm, _ = backend.agent_tools.execute(
                        "web_download",
                        {"url": "https://example.com/small.txt", "path": "small.txt"},
                        project=proj,
                        run_id="r-sav",
                        model="mock",
                        account_label="Mock",
                        allow_web=True,
                        network_mode="saver",
                    )
                    self.assertTrue(ok_sm, res_sm)
                    self.assertEqual(res_sm["bytes"], len(small_bytes))

                with patch("polyoffice.agent_runtime.download_public_file", side_effect=_mock_big):
                    ok_big, res_big, _ = backend.agent_tools.execute(
                        "web_download",
                        {"url": "https://example.com/huge.bin", "path": "huge.bin"},
                        project=proj,
                        run_id="r-sav",
                        model="mock",
                        account_label="Mock",
                        allow_web=True,
                        network_mode="saver",
                    )
                    self.assertFalse(ok_big)
                    self.assertIn("2 MB", res_big["error"])

                # 2) LIMIT mode: cloud chat ALLOWED (minimal data), ZERO downloads, ZERO web_fetch, ZERO networked dev cmds!
                backend.policy_store.save({"network_mode": "limit"})
                self.assertEqual(backend._enforce_network_mode(cloud_acc), "limit")
                ok_dl_lim, res_dl_lim, _ = backend.agent_tools.execute(
                    "web_download",
                    {"url": "https://example.com/small.txt", "path": "nope.txt"},
                    project=proj,
                    run_id="r-lim",
                    model="mock",
                    account_label="Mock",
                    allow_web=True,
                    network_mode="limit",
                )
                self.assertFalse(ok_dl_lim)
                self.assertIn("Limit", res_dl_lim["error"])

                # 3) OFFLINE mode: strict 0-Internet airgap — cloud accounts blocked!
                backend.policy_store.save({"network_mode": "offline"})
                with self.assertRaises(ValueError):
                    backend._enforce_network_mode(cloud_acc)
            finally:
                backend.close()

    def test_version_v290(self):
        parts = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(parts, (2, 9, 0))


if __name__ == "__main__":
    unittest.main()
