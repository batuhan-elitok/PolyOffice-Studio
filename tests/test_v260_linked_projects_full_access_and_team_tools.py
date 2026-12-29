"""Acceptance tests for v2.6.0-dev.1:
1. 1-Click Linked PC Folder per Project (Workspace + desktop-only API + LAN 403 & scrubbing)
2. 3-Tier Desktop Access Mode (`safe` | `project` | `full`) & Full Dev Mode PC FS guardrails
3. Workspace search (`ws_search`) & IP-pinned SSRF-guarded `web_download`
4. Full Dev Mode developer commands (`run_developer_command`) + catastrophic OS-wipe blocklist
5. Live tool-using Multi-AI Team (`orchestrator.run(..., node_runner=...)` + `start_job`)
6. UI controls & i18n presence
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from polyoffice.agent_runtime import AgentToolRegistry, UniversalAgentRunner
from polyoffice.budget_guard import ExecutionConsent, ProviderKind
from polyoffice.model_policy import ModelPolicyStore
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.base import TurnResult
from polyoffice.safe_cmd_tool import run_developer_command, validate_developer_command
from polyoffice.web_fetch_tool import download_public_file
from polyoffice.web_server import StudioBackend, StudioServer


class _FakeHTTPResp:
    def __init__(self, body: bytes, url: str = "https://example.com/data.txt", ctype: str = "text/plain"):
        self._buf = io.BytesIO(body)
        self._url = url
        self.status = 200
        self.headers = {"Content-Type": ctype}

    def geturl(self):
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, body: bytes, url: str = "https://example.com/data.txt"):
        self.body = body
        self.url = url

    def open(self, req, timeout=30):
        return _FakeHTTPResp(self.body, url=self.url)


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"raw": raw}
        return exc.code, parsed


class TestV260LinkedProjectsFullAccessAndTeamTools(unittest.TestCase):
    def test_linked_project_folder_api_and_lan_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "my_real_repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "engine.py").write_text("def hello():\n    return 'polyoffice-v260'\n", encoding="utf-8")
            (repo / ".git").mkdir()
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/master\n", encoding="utf-8")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "engine.cpython-311.pyc").write_bytes(b"\x00\x01")
            (repo / "node_modules").mkdir()
            (repo / "node_modules" / "pkg.js").write_text("module.exports = 1;\n", encoding="utf-8")

            srv = StudioServer(base, enabled=False, port=0)
            srv.start()
            backend = srv.backend
            try:
                tok = backend.token
                base_url = f"http://127.0.0.1:{srv.port}"
                hdr = {"X-PolyOffice-Token": tok, "Origin": base_url}

                st, boot0 = _http_json(f"{base_url}/api/bootstrap", headers=hdr)
                self.assertEqual(st, 200)
                proj = boot0["active_project"]
                self.assertEqual(boot0["active_project_folder"], "")

                # Link real repo folder
                st, linked = _http_json(
                    f"{base_url}/api/projects/link-folder",
                    method="POST",
                    body={"project": proj, "path": str(repo)},
                    headers=hdr,
                )
                self.assertEqual(st, 200, linked)
                self.assertEqual(Path(linked["linked_path"]).resolve(), repo.resolve())

                # Files endpoint reads real repo and skips .git / __pycache__ / node_modules
                st, files_res = _http_json(f"{base_url}/api/files?project={urllib.parse.quote(proj)}", headers=hdr)
                self.assertEqual(st, 200)
                paths = [e["path"] for e in files_res["entries"]]
                self.assertIn("src/engine.py", paths)
                self.assertFalse(any(".git" in p or "__pycache__" in p or "node_modules" in p for p in paths))

                # Protected OS system dir & PolyOffice vault dir rejected
                with self.assertRaises(PermissionError):
                    backend.link_project_folder(proj, str(base))
                if os.name == "nt" and os.environ.get("WINDIR"):
                    with self.assertRaises((PermissionError, ValueError)):
                        backend.link_project_folder(proj, os.environ["WINDIR"])

                # LAN session cannot link/unlink folders or change access_mode, & bootstrap scrubs desktop paths!
                lan_st = srv.remote.enable(port=0)
                lan_port = lan_st["port"]
                code, _ = srv.remote.create_pairing_code(ttl_sec=120)
                rec = srv.remote.redeem_pairing_code(code, "192.168.1.55", "Phone")
                self.assertIsNotNone(rec)
                lan_base = f"http://127.0.0.1:{lan_port}"
                lan_hdr = {
                    "X-PolyOffice-Token": rec["token"],
                    "Origin": lan_base,
                }
                st_lan_link, _ = _http_json(
                    f"{lan_base}/api/projects/link-folder",
                    method="POST",
                    body={"project": proj, "path": str(repo)},
                    headers=lan_hdr,
                )
                self.assertEqual(st_lan_link, 403)
                st_lan_pol, _ = _http_json(
                    f"{lan_base}/api/policy",
                    method="POST",
                    body={"access_mode": "full"},
                    headers=lan_hdr,
                )
                self.assertEqual(st_lan_pol, 403)
                st_lan_boot, lan_boot = _http_json(f"{lan_base}/api/bootstrap", headers=lan_hdr)
                self.assertEqual(st_lan_boot, 200)
                self.assertEqual(lan_boot["project_links"], {})
                self.assertEqual(lan_boot["active_project_folder"], "")

                # Unlink does not delete PC files
                st, unlinked = _http_json(
                    f"{base_url}/api/projects/unlink-folder",
                    method="POST",
                    body={"project": proj},
                    headers=hdr,
                )
                self.assertEqual(st, 200)
                self.assertTrue(unlinked["unlinked"])
                self.assertTrue((repo / "src" / "engine.py").is_file())
            finally:
                srv.stop()

    def test_full_access_fs_guard_allows_user_dirs_with_undo_and_protects_vault(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio_data"
            user_proj = Path(td) / "unregistered_user_folder"
            user_proj.mkdir()
            target = user_proj / "notes.txt"
            target.write_text("alpha = 1\n", encoding="utf-8")

            ssh_dir = Path(td) / "fake_home" / ".ssh"
            ssh_dir.mkdir(parents=True)
            (ssh_dir / "id_rsa").write_text("not-a-real-key\n", encoding="utf-8")

            guard = PCFilesystemGuard(base)
            try:
                # Safe mode (default full_access=False): unregistered folder is blocked!
                with self.assertRaises(PermissionError):
                    guard.read_file(str(target), full_access=False)

                # Full Dev Mode (full_access=True): works directly without registering root!
                read_res = guard.read_file(str(target), full_access=True)
                self.assertIn("alpha = 1", read_res["content"])

                # Edit creates SHA-256 Undo backup and can be undone cleanly!
                edit_res = guard.edit_file(str(target), "alpha = 1", "alpha = 42", full_access=True)
                self.assertTrue(edit_res["can_undo"])
                self.assertEqual(target.read_text(encoding="utf-8"), "alpha = 42\n")
                guard.undo_backup(edit_res["backup_id"])
                self.assertEqual(target.read_text(encoding="utf-8"), "alpha = 1\n")

                # Vault / sensitive names / OS dirs / drive root STILL permanently blocked!
                vault_probe = base / "providers-vault.sqlite"
                vault_probe.write_text("protected", encoding="utf-8")
                with self.assertRaises(PermissionError):
                    guard.read_file(str(vault_probe), full_access=True)
                with self.assertRaises(PermissionError):
                    guard.read_file(str(ssh_dir / "id_rsa"), full_access=True)
                bad_vault_copy = user_proj / "vault.key"
                bad_vault_copy.write_text("secret", encoding="utf-8")
                with self.assertRaises(PermissionError):
                    guard.read_file(str(bad_vault_copy), full_access=True)
                if os.name == "nt":
                    with self.assertRaises(PermissionError):
                        guard.list_dir("C:\\", full_access=True)
                    if os.environ.get("WINDIR"):
                        with self.assertRaises(PermissionError):
                            guard.list_dir(os.environ["WINDIR"], full_access=True)
            finally:
                guard.close()

    def test_ws_search_and_web_download_ssrf_guard(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "repo"
            (repo / "pkg").mkdir(parents=True)
            (repo / "pkg" / "core.py").write_text("MAGIC_TOKEN_XYZ = 9876\n", encoding="utf-8")
            (repo / "__pycache__").mkdir()
            (repo / "__pycache__" / "junk.py").write_text("MAGIC_TOKEN_XYZ = 0\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.link_project_folder(proj, str(repo))

                ok, res, _ = backend.agent_tools.execute(
                    "ws_search",
                    {"query": "MAGIC_TOKEN_XYZ", "glob": "*.py"},
                    project=proj,
                    run_id="r1",
                    model="mock",
                    account_label="Mock",
                )
                self.assertTrue(ok, res)
                self.assertEqual(len(res["hits"]), 1)
                self.assertEqual(res["hits"][0]["path"], "pkg/core.py")

                # Download public file with pinned resolver & mock opener
                payload = b"hello-polyoffice-download-260\n"
                dest = repo / "downloads" / "sample.txt"
                dl = download_public_file(
                    "https://example.com/sample.txt",
                    dest,
                    opener=_FakeOpener(payload, "https://example.com/sample.txt"),
                    resolver=lambda h, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", p))],
                )
                self.assertTrue(dl["ok"])
                self.assertEqual(dest.read_bytes(), payload)
                self.assertEqual(dl["sha256"], hashlib.sha256(payload).hexdigest())

                # SSRF: private/loopback IP must be rejected before download!
                with self.assertRaises((ValueError, PermissionError)):
                    download_public_file(
                        "http://127.0.0.1/secret.txt",
                        repo / "downloads" / "bad.txt",
                    )
                with self.assertRaises((ValueError, PermissionError)):
                    download_public_file(
                        "https://evil.local/meta",
                        repo / "downloads" / "bad2.txt",
                        resolver=lambda h, p, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("169.254.169.254", p))],
                    )
            finally:
                backend.close()

    def test_developer_command_runner_and_catastrophic_blocklist(self):
        with tempfile.TemporaryDirectory() as td:
            cwd = Path(td)
            # Catastrophic commands blocked even in Full Dev Mode
            for bad in (
                "format C: /q",
                "diskpart /s wipe.txt",
                "shutdown /s /t 0",
                "reg delete HKLM\\Software\\Test",
                "rm -rf /",
                "cat providers-vault.sqlite",
            ):
                with self.assertRaises(PermissionError, msg=f"Should block: {bad}"):
                    validate_developer_command(bad)

            # Normal developer script runs cleanly (direct argv list avoids shell overhead)
            res = run_developer_command(
                [sys.executable, "-c", "print('dev-cmd-ok-260')"],
                cwd=cwd,
                timeout=15,
            )
            self.assertTrue(res["ok"], res)
            self.assertIn("dev-cmd-ok-260", res["stdout"])
            self.assertIn(res["isolation_backend"], ("full_dev_restricted_token", "full_dev_process_guard"))

            # Cancellation terminates promptly
            cancel = threading.Event()
            threading.Timer(0.25, cancel.set).start()
            res_c = run_developer_command(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                cwd=cwd,
                timeout=15,
                cancel_event=cancel,
            )
            self.assertTrue(res_c["cancelled"])
            self.assertFalse(res_c["ok"])

    def test_tool_enabled_multi_ai_team_live_edits_linked_repo(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "target_app"
            repo.mkdir()
            (repo / "app.py").write_text("VERSION = '1.0'\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.link_project_folder(proj, str(repo))
                backend.policy_store.save({"access_mode": "project"})
                self.assertEqual(backend.policy_store.load().access_mode, "project")

                # Intercept registry.execute_turn to drive scripted ReAct tool calls for Team Developer & QA!
                dev_calls = {"n": 0}
                qa_blocked_write = {"checked": False}
                orig_execute = backend.registry.execute_turn

                def scripted_execute(req, consent, **kw):
                    meta = req.metadata or {}
                    step_id = str(kw.get("step_id") or "")
                    job_tag = str(kw.get("job_id") or "")
                    # UniversalAgentRunner calls with metadata.kind == 'universal_agent'
                    if meta.get("kind") == "universal_agent":
                        # QA node is read-only: attempt ws_write to confirm read_only_tools blocks it!
                        if "qa" in job_tag or step_id.startswith("qa"):
                            if step_id.endswith("s1"):
                                return TurnResult(
                                    text='<<<TOOL_CALL>>>\n{"tool":"ws_write","args":{"path":"qa_hack.txt","content":"no"}}\n<<<END_TOOL_CALL>>>',
                                    usage={"input_tokens": 20, "output_tokens": 15, "total_tokens": 35},
                                    session_id="s-qa",
                                    model="mock-qa",
                                    provider_kind=ProviderKind.MOCK,
                                )
                            qa_blocked_write["checked"] = "Engellendi" in req.prompt or "Salt-okunur" in req.prompt
                            return TurnResult(
                                text="VERDICT: APPROVE\nGüncelleme dosyası doğrulandı.",
                                usage={"input_tokens": 25, "output_tokens": 15, "total_tokens": 40},
                                session_id="s-qa",
                                model="mock-qa",
                                provider_kind=ProviderKind.MOCK,
                            )
                        # Developer node: step 1 ws_read, step 2 ws_edit, step 3 final report
                        dev_calls["n"] += 1
                        if step_id.endswith("s1"):
                            return TurnResult(
                                text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"app.py"}}\n<<<END_TOOL_CALL>>>',
                                usage={"input_tokens": 20, "output_tokens": 15, "total_tokens": 35},
                                session_id="s-dev",
                                model="mock-dev",
                                provider_kind=ProviderKind.MOCK,
                            )
                        if step_id.endswith("s2"):
                            return TurnResult(
                                text='<<<TOOL_CALL>>>\n{"tool":"ws_edit","args":{"path":"app.py","target":"VERSION = \'1.0\'","replacement":"VERSION = \'2.6\'"}}\n<<<END_TOOL_CALL>>>',
                                usage={"input_tokens": 25, "output_tokens": 20, "total_tokens": 45},
                                session_id="s-dev",
                                model="mock-dev",
                                provider_kind=ProviderKind.MOCK,
                            )
                        return TurnResult(
                            text="app.py başarıyla 2.6 sürümüne güncellendi.",
                            usage={"input_tokens": 30, "output_tokens": 20, "total_tokens": 50},
                            session_id="s-dev",
                            model="mock-dev",
                            provider_kind=ProviderKind.MOCK,
                        )
                    return orig_execute(req, consent, **kw)

                backend.registry.execute_turn = scripted_execute

                draft = backend.plan_local(
                    {
                        "project": proj,
                        "goal": "app.py sürümünü 2.6 olarak güncelle",
                        "manager_account_id": "mock-local",
                        "manager_model": "mock-manager",
                        "max_revisions": 0,
                    }
                )
                # Simplify draft to 1 Developer task so test is fast & deterministic
                dev_m = next((m for m in draft["members"] if m["role"].lower() != "qa"), draft["members"][0])
                draft["members"] = [dev_m]
                draft["tasks"] = [
                    {
                        "id": "t1",
                        "member_id": dev_m["temp_id"],
                        "agent_name": dev_m["name"],
                        "role": "Developer",
                        "task": "app.py dosyasını oku ve VERSION değerini 2.6 yap",
                        "depends_on": [],
                    }
                ]

                started = backend.start_job(
                    {
                        "project": proj,
                        "draft": draft,
                        "confirmed": True,
                        "force_mock_tools": True,
                        "enable_team_tools": True,
                    }
                )
                jid = started["job_id"]
                deadline = time.time() + 12
                while time.time() < deadline:
                    j = backend.orchestrator.get_job(jid)
                    if j["state"] in ("completed", "failed", "uncertain", "cancelled", "paused"):
                        break
                    time.sleep(0.05)

                self.assertEqual(backend.orchestrator.get_job(jid)["state"], "completed")
                self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "VERSION = '2.6'\n")
                self.assertFalse((repo / "qa_hack.txt").exists())
                self.assertGreaterEqual(dev_calls["n"], 3)
                # Automatic SHA-256 Undo backup recorded AND 1-click Undo restores linked repo file!
                backups = backend.pc_fs.list_backups(limit=10)
                edit_bak = next((b for b in backups if b["op"] == "ws_edit" and b["path"].endswith("app.py")), None)
                self.assertIsNotNone(edit_bak)
                backend.pc_fs.undo_backup(edit_bak["id"])
                self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
            finally:
                backend.close()

    def test_preflight_bypass_in_full_mode_and_ui_controls(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                draft = backend.plan_local(
                    {
                        "project": proj,
                        "goal": "PolyOffice uygulamasını tamamen tara ve eksiklik özeti çıkart",
                        "manager_account_id": "mock-local",
                        "manager_model": "mock-manager",
                        "max_revisions": 0,
                    }
                )
                # In default Safe mode with zero files & no linked folder: 0-token preflight MUST still guard!
                with self.assertRaises(ValueError):
                    backend.start_job({"project": proj, "draft": draft, "confirmed": True})

                # In Full Dev Mode: preflight allows starting immediately so Team can scan freely!
                backend.policy_store.save({"access_mode": "full"})
                started = backend.start_job({"project": proj, "draft": draft, "confirmed": True})
                jid = started["job_id"]
                deadline = time.time() + 10
                while time.time() < deadline:
                    if backend.orchestrator.get_job(jid)["state"] in ("completed", "failed", "cancelled"):
                        break
                    time.sleep(0.05)
                self.assertEqual(backend.orchestrator.get_job(jid)["state"], "completed")
            finally:
                backend.close()

        # Verify UI controls & policy persistence
        ui_dir = Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        i18n = (ui_dir / "i18n.js").read_text(encoding="utf-8")
        self.assertIn('id="btnLinkProjectFolder"', html)
        self.assertIn('id="accessModeSelect"', html)
        for key in ("topbar.link_folder", "access.safe", "access.project", "access.full"):
            self.assertEqual(i18n.count(f"'{key}'"), 2, f"Missing TR/EN pair for {key}")


if __name__ == "__main__":
    unittest.main()
