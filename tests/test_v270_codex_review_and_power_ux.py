"""Acceptance tests for v2.7.0-dev.1 (Codex 86/100 review fixes + Antigravity/Codex UX):
1. Team resume (`resume_job`) preserves persisted `tool_config` AND intersects with live policy/roots.
2. Profile ZIP manifest & restore explicitly report `linked_external_folders` and `external_linked_files_included=False`.
3. Explicit `@path/file.ext` mentions auto-attach line-numbered workspace files (ignoring emails & secrets).
4. HTTPS default-ON in Phone Access UI, Full-Access command isolation badges (`🛡 MXC` vs `⚡ Direkt`),
   and `@file` / `/slash` / `Ctrl+K` composer autocomplete.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import zipfile

from polyoffice import __version__
from polyoffice.budget_guard import ProviderKind
from polyoffice.providers.base import TurnResult
from polyoffice.web_server import StudioBackend, restore_safe_profile_zip


class TestV270CodexReviewAndPowerUX(unittest.TestCase):
    def test_01_team_resume_preserves_and_intersects_tool_config(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "linked_repo"
            repo.mkdir()
            (repo / "ver.py").write_text("VER = 'old'\n", encoding="utf-8")
            ext_root = Path(td) / "extra_pc"
            ext_root.mkdir()

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.link_project_folder(proj, str(repo))
                r_item = backend.pc_fs.add_root(str(ext_root), label="ExtraPC", read_only=True)
                backend.policy_store.save({"access_mode": "full", "network_mode": "default"})

                # Create a Team job durably with full tool_config
                draft = backend.plan_local(
                    {
                        "project": proj,
                        "goal": "ver.py dosyasını 2.7 yap",
                        "manager_account_id": "mock-local",
                        "manager_model": "mock-manager",
                        "max_revisions": 0,
                    }
                )
                dev_m = next((m for m in draft["members"] if m["role"].lower() != "qa"), draft["members"][0])
                draft["members"] = [dev_m]
                draft["tasks"] = [
                    {
                        "id": "t1",
                        "member_id": dev_m["temp_id"],
                        "agent_name": dev_m["name"],
                        "role": "Developer",
                        "task": "ver.py dosyasını düzenle",
                        "depends_on": [],
                    }
                ]

                from polyoffice.auto_planner import materialize_plan
                from polyoffice.web_server import deserialize_draft

                parsed_draft = deserialize_draft(draft, fallback_project=proj)
                bindings, prebuilt_tasks = backend.office_actor.call(lambda o: materialize_plan(o, proj, parsed_draft))
                tool_cfg = {
                    "enabled": True,
                    "access_mode": "full",
                    "use_brain": True,
                    "allow_web": True,
                    "allow_cmd": True,
                    "language": "tr",
                    "token_mode": "default",
                    "allowed_root_ids": [r_item["id"]],
                    "force_mock_tools": True,
                }
                jid = backend.orchestrator.create_job(
                    proj,
                    parsed_draft.goal,
                    bindings,
                    max_revisions=0,
                    prebuilt_tasks=prebuilt_tasks,
                    tool_config=tool_cfg,
                )
                # Simulate job paused mid-execution
                with backend.orchestrator.tx():
                    backend.orchestrator.db.execute("UPDATE dag_job SET state='paused' WHERE id=?", (jid,))
                    backend.orchestrator.db.execute(
                        "UPDATE dag_node SET state='paused' WHERE job_id=? AND node_id='t1'", (jid,)
                    )

                # A) Policy downgrade intersection BEFORE resume: full -> safe, network -> limit, root removed
                backend.policy_store.save({"access_mode": "safe", "network_mode": "limit"})
                backend.pc_fs.remove_root(r_item["id"])
                downgraded = backend._resolve_resumed_team_tool_cfg(backend.orchestrator.get_job(jid), {})
                self.assertIsNotNone(downgraded)
                self.assertEqual(downgraded["access_mode"], "safe")
                self.assertFalse(downgraded["allow_web"])
                self.assertFalse(downgraded["allow_cmd"])
                self.assertEqual(downgraded["allowed_root_ids"], [])

                # B) Restore project dev mode and verify resume_job ACTUALLY runs tools via UniversalAgentRunner!
                backend.policy_store.save({"access_mode": "project", "network_mode": "default"})
                orig_exec = backend.registry.execute_turn

                def scripted_exec(req, consent, **kw):
                    if (req.metadata or {}).get("kind") == "universal_agent":
                        sid = str(kw.get("step_id") or "")
                        if sid.endswith("s1"):
                            return TurnResult(
                                text='<<<TOOL_CALL>>>\n{"tool":"ws_edit","args":{"path":"ver.py","target":"VER = \'old\'","replacement":"VER = \'2.7\'"}}\n<<<END_TOOL_CALL>>>',
                                usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
                                session_id="s-res",
                                model="mock-dev",
                                provider_kind=ProviderKind.MOCK,
                            )
                        return TurnResult(
                            text="ver.py 2.7 olarak güncellendi.",
                            usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
                            session_id="s-res",
                            model="mock-dev",
                            provider_kind=ProviderKind.MOCK,
                        )
                    return orig_exec(req, consent, **kw)

                backend.registry.execute_turn = scripted_exec
                backend.resume_job(jid, {"confirmed": True})

                deadline = time.time() + 10
                while time.time() < deadline:
                    st = backend.orchestrator.get_job(jid)["state"]
                    if st in ("completed", "failed", "uncertain", "cancelled"):
                        break
                    time.sleep(0.05)

                self.assertEqual(backend.orchestrator.get_job(jid)["state"], "completed")
                self.assertEqual((repo / "ver.py").read_text(encoding="utf-8"), "VER = '2.7'\n")
            finally:
                backend.close()

    def test_02_profile_zip_manifest_declares_linked_external_folders_and_restores_links(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            ext_repo = Path(td) / "external_pc_repo"
            ext_repo.mkdir()
            (ext_repo / "external_only.py").write_text("EXTERNAL_FILE = True\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                # Project A: managed workspace file
                proj_a = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.workspace.create(proj_a, "managed.py")
                _, empty_sha = backend.workspace.read(proj_a, "managed.py")
                backend.workspace.save(proj_a, "managed.py", "MANAGED = True\n", empty_sha)

                # Project B: linked external PC folder
                backend.office_actor.call(lambda o: (o.create_project("LinkedApp", 2), o.seed_base("LinkedApp")))
                backend.link_project_folder("LinkedApp", str(ext_repo))

                zip_bytes, _fname = backend.export_safe_profile_zip()
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("manifest.json", names)
                    self.assertIn("project_links.json", names)
                    self.assertTrue(any(n.endswith("managed.py") for n in names))
                    # External repo file MUST NOT be silently duplicated into profile ZIP
                    self.assertFalse(any("external_only.py" in n for n in names))
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertFalse(manifest["external_linked_files_included"])
                    self.assertIn("LinkedApp", manifest["linked_external_folders"])
                    self.assertEqual(Path(manifest["linked_external_folders"]["LinkedApp"]).resolve(), ext_repo.resolve())
                    self.assertTrue(manifest["excluded_scope_notes"])

                # Round-trip restore keeps external links pending review (NOT auto-mounted!)
                restored_dir = Path(td) / "restored_profile"
                res = restore_safe_profile_zip(zip_bytes, restored_dir)
                self.assertTrue(res["ok"])
                self.assertFalse(res["external_linked_files_included"])
                self.assertIn("LinkedApp", res["linked_external_folders"])
                self.assertFalse((restored_dir / "project_links.json").exists())
                self.assertTrue((restored_dir / "pending_project_links.json").is_file())
                self.assertTrue((restored_dir / "pending_restore_review.json").is_file())
            finally:
                backend.close()

    def test_03_explicit_at_file_mentions_inject_context_and_ignore_emails(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "repo"
            (repo / "src").mkdir(parents=True)
            (repo / "src" / "calc.py").write_text("def add_v270(a, b):\n    return a + b\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET_KEY=sk-1234567890abcdef1234567890\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.link_project_folder(proj, str(repo))

                block, files, _missing = backend._resolve_explicit_file_mentions(
                    proj,
                    "Lütfen @src/calc.py dosyasını incele, mailim batuhan@gmail.com ve @.env veya @../evil.py okunmasın.",
                )
                self.assertEqual(files, ["src/calc.py"])
                self.assertIn("add_v270", block)
                self.assertNotIn("SECRET_KEY", block)

                # Verify direct chat attaches @src/calc.py even when include_files=False!
                captured_prompt = {"text": ""}
                orig_exec = backend.registry.execute_turn

                def spy_exec(req, consent, **kw):
                    captured_prompt["text"] = req.prompt
                    return orig_exec(req, consent, **kw)

                backend.registry.execute_turn = spy_exec
                ch = backend.create_chat({"project": proj, "title": "MentionTest"})
                backend.send_chat_message(
                    ch["id"],
                    {
                        "project": proj,
                        "content": "@src/calc.py fonksiyonunu açıkla",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "include_files": False,
                        "use_brain": False,
                    },
                )
                deadline = time.time() + 6
                while time.time() < deadline:
                    msgs = backend.memory.get_chat(ch["id"], project=proj).get("messages") or []
                    if any(m["role"] == "assistant" for m in msgs):
                        break
                    time.sleep(0.05)
                self.assertIn("add_v270", captured_prompt["text"])
            finally:
                backend.close()

    def test_04_https_default_on_isolation_badges_and_power_ux_ui(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split("-")[0].split(".")), (2, 7, 0))
        ui_dir = Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        app_js = "\n".join((ui_dir / f).read_text(encoding="utf-8") for f in ("app.js", "model_picker.js", "live_stream_cards.js"))
        self.assertIn('id="composerSuggestPopover"', html)
        self.assertIn("rem.tls_available ? 'checked' : 'disabled'", app_js)
        self.assertIn("openExportProfileModal", app_js)
        self.assertIn("iso-badge-mxc", app_js)
        self.assertIn("iso-badge-direct", app_js)
        self.assertIn("SLASH_COMMANDS", app_js)
        self.assertIn("updateComposerSuggest", app_js)


if __name__ == "__main__":
    unittest.main()
