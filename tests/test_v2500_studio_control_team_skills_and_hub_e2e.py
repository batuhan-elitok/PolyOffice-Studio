"""Comprehensive /verify tests for v2.50 upgrades:
- PolyOffice Studio host identity guard & `studio_control` Universal Agent tool
- Project chat sub-branch automations (persistent linked chat thread across runs)
- Local Model Hub -> Chat/Team model pool activation & GGUF guard
- ComfyUI loopback workflow, Google Veo polling, Gallery delete/traversal guard
- Google OAuth loopback wizard with CSRF state guard & DPAPI encryption
- Deep Multi-Agent Team / Ekip consistency & dynamic task-customized skill packs across 5 domains
"""

from __future__ import annotations

import base64
import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from polyoffice.auto_planner import (
    ensure_sample_skills_approved,
    infer_model_family,
    materialize_plan,
    plan_deterministic,
    plan_with_manager_ai,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind, default_billing_mode
from polyoffice.capability_resolver import resolve_capabilities_for_prompt
from polyoffice.draft_codec import deserialize_draft, serialize_draft
from polyoffice.image_gen_tool import generate_image_asset
from polyoffice.studio_control_tool import host_identity_block
from polyoffice.video_gen_tool import poll_veo_operation
from polyoffice.web_server import StudioServer


def _req(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


class _MockComfyAndVeoServer:
    """Loopback stub simulating ComfyUI (:8188 API) and Google Veo operation polling."""

    PNG_1X1 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
    )

    def __enter__(self):
        srv_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                ln = int(self.headers.get("Content-Length") or "0")
                _ = self.rfile.read(ln)
                if self.path == "/prompt":
                    out = json.dumps({"prompt_id": "comfy-job-1"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(out)
                    return
                self.send_response(404)
                self.end_headers()

            def do_GET(self):
                if self.path == "/history/comfy-job-1":
                    out = json.dumps({
                        "comfy-job-1": {
                            "outputs": {
                                "9": {"images": [{"filename": "out.png", "subfolder": "", "type": "output"}]}
                            }
                        }
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(out)
                    return
                if self.path.startswith("/view?"):
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.end_headers()
                    self.wfile.write(srv_ref.PNG_1X1)
                    return
                if self.path.startswith("/operations/veo-op-1"):
                    out = json.dumps({
                        "done": True,
                        "response": {
                            "predictions": [
                                {"bytesBase64Encoded": base64.b64encode(b"FAKE_MP4_BYTES_VEO").decode("ascii")}
                            ]
                        },
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(out)
                    return
                self.send_response(404)
                self.end_headers()

        self._srv = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._srv.server_address[1]
        self._th = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *args):
        self._srv.shutdown()
        self._srv.server_close()


class TestV2500StudioControlTeamSkillsAndHub(unittest.TestCase):
    def test_01_host_identity_studio_control_and_chat_subbranch_automations(self) -> None:
        self.assertIn("PolyOffice Studio", host_identity_block(lang="tr"))
        self.assertIn("Antigravity IDE", host_identity_block(lang="tr"))
        self.assertIn("studio_control", host_identity_block(lang="tr"))

        # Capability resolver detects recurring automation intent
        sug = resolve_capabilities_for_prompt("Her 15 dakikada bir GitHub bildirimlerimi otomatik kontrol et")
        self.assertTrue(any(s["id"] == "automation_branch" and s["kind"] == "automation_modal" for s in sug))

        with tempfile.TemporaryDirectory(prefix="po_v250_ctrl_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                tools = server.backend.agent_tools
                # Agent prompt explicitly carries PolyOffice host identity & studio_control
                prompt_tr = tools.catalog_prompt(project="Workspace", read_only_tools=False, allow_cmd=False, allow_web=False, use_brain=False)
                self.assertIn("PolyOffice Studio", prompt_tr)
                self.assertIn("studio_control", prompt_tr)

                # Read-only mode permits list_settings_map but blocks create_chat
                ok_m, res_m, _ = tools.execute(
                    "studio_control", {"action": "list_settings_map"},
                    project="Workspace", run_id="r1", model="mock", account_label="mock", read_only_tools=True,
                )
                self.assertTrue(ok_m)
                self.assertIn("automations", res_m["settings_map"])

                ok_blk, _, _ = tools.execute(
                    "studio_control", {"action": "create_chat", "title": "Yasak"},
                    project="Workspace", run_id="r1", model="mock", account_label="mock", read_only_tools=True,
                )
                self.assertFalse(ok_blk)

                # Write mode creates a chat and a chat-subbranch automation
                parent_chat = server.backend.memory.create_chat("Workspace", title="Ana Proje Sohbeti", mode="agent")
                ok_a, res_a, _ = tools.execute(
                    "studio_control",
                    {
                        "action": "create_automation",
                        "name": "Saatlik Kontrol",
                        "prompt": "Kısa durum özeti yaz",
                        "interval_min": 30,
                        "mode": "chat",
                        "parent_chat_id": parent_chat["id"],
                    },
                    project="Workspace", run_id="r2", model="mock", account_label="mock", read_only_tools=False,
                )
                self.assertTrue(ok_a, res_a)
                job = res_a["automation"]
                linked_cid = job["chat_id"]
                self.assertTrue(linked_cid)
                self.assertEqual(job["parent_chat_id"], parent_chat["id"])

                # Running the automation twice reuses the SAME linked sub-branch chat (no orphan chats!)
                chats_before = len(server.backend.memory.list_chats("Workspace"))
                r_run1 = server.backend.scheduler.run_now(job["id"])
                r_run2 = server.backend.scheduler.run_now(job["id"])
                self.assertTrue(r_run1["ok"] and r_run2["ok"])
                self.assertEqual(r_run1["chat_id"], linked_cid)
                self.assertEqual(r_run2["chat_id"], linked_cid)
                chats_after = len(server.backend.memory.list_chats("Workspace"))
                self.assertEqual(chats_before, chats_after)

                # Customize automation directly from chat via update_automation
                ok_u, res_u, _ = tools.execute(
                    "studio_control",
                    {"action": "update_automation", "job_id": job["id"], "interval_min": 15, "prompt": "Güncellenmiş talimat"},
                    project="Workspace", run_id="r3", model="mock", account_label="mock", read_only_tools=False,
                )
                self.assertTrue(ok_u, res_u)
                self.assertEqual(res_u["automation"]["interval_min"], 15)
            finally:
                server.stop()

    def test_02_local_hub_activation_comfyui_veo_poll_gallery_del_and_google_oauth(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_v250_hub_") as td, _MockComfyAndVeoServer() as stub:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                hdrs = {
                    "Cookie": f"po_session={server.backend.token}",
                    "Origin": base,
                    "X-PolyOffice-Client": "studio",
                }
                # 1. Local Model Hub -> Activate into Chat/Team model pool
                st_add, d_add = _req(
                    f"{base}/api/model-hub/models", method="POST", headers=hdrs,
                    body={"name": "Qwen 7B Local", "engine": "ollama", "role": "coding", "model_id": "qwen2.5-coder:7b"},
                )
                self.assertEqual(st_add, 200)
                mid = d_add["model"]["id"]
                st_act, d_act = _req(f"{base}/api/model-hub/models/{mid}/activate", method="POST", headers=hdrs, body={})
                self.assertEqual(st_act, 200, d_act)
                act_aid = d_act["activated"]["account_id"]
                self.assertTrue(any(m["account_id"] == act_aid for m in d_act["model_pool"]))

                # 2. ComfyUI loopback workflow -> real PNG
                ws_root = server.backend.workspace.root("Workspace")
                res_cf = generate_image_asset(
                    "neon cyberpunk logo",
                    ws_root / "generated_images",
                    style="photo",
                    provider_preference="comfyui",
                    comfyui_url=f"http://127.0.0.1:{stub.port}",
                )
                self.assertTrue(res_cf["ok"], res_cf)
                self.assertEqual(res_cf["provider"], "local_comfyui")
                self.assertTrue(pathlib.Path(res_cf["path"]).is_file())

                # 3. Veo polling -> downloads MP4 into generated_media/
                res_vp = poll_veo_operation(
                    "operations/veo-op-1",
                    ws_root,
                    gemini_api_key="test-key",
                    api_base=f"http://127.0.0.1:{stub.port}",
                )
                self.assertTrue(res_vp["ok"] and res_vp["done"], res_vp)
                self.assertTrue(res_vp["workspace_path"].startswith("generated_media/"))
                self.assertTrue((ws_root / res_vp["workspace_path"]).is_file())

                # 4. Gallery delete works cleanly and blocks traversal
                st_bad_del, _ = _req(f"{base}/api/creative/gallery?project=Workspace&path=../secret.txt", method="DELETE", headers=hdrs)
                self.assertEqual(st_bad_del, 400)
                st_ok_del, d_del = _req(
                    f"{base}/api/creative/gallery?project=Workspace&path={res_vp['workspace_path']}",
                    method="DELETE", headers=hdrs,
                )
                self.assertEqual(st_ok_del, 200, d_del)
                self.assertFalse((ws_root / res_vp["workspace_path"]).exists())

                # 5. Google OAuth Wizard parses credentials.json, starts loopback server & rejects bad CSRF state
                cred_json = json.dumps({"installed": {"client_id": "cid-123.apps.googleusercontent.com", "client_secret": "csec-xyz"}})
                st_go, d_go = _req(
                    f"{base}/api/oauth/google/start", method="POST", headers=hdrs,
                    body={"credentials_json": cred_json, "services": ["gmail", "gdrive"], "open_browser": False},
                )
                self.assertEqual(st_go, 200, d_go)
                self.assertIn("accounts.google.com", d_go["auth_url"])
                self.assertTrue(d_go["status"]["has_client"])
                # Mismatched CSRF state hits local callback and marks error safely
                with urllib.request.urlopen(f"{d_go['redirect_uri']}?code=abc&state=WRONG_STATE", timeout=5) as cb:
                    self.assertEqual(cb.status, 200)
                st_gst, d_gst = _req(f"{base}/api/oauth/google/status", headers=hdrs)
                self.assertEqual(st_gst, 200)
                self.assertEqual(d_gst["state"], "error")
            finally:
                server.stop()

    def test_03_team_verify_5_domains_consistency_and_dynamic_task_skills(self) -> None:
        """Deep /verify of Multi-Agent Team selection, cross-model diversity, dynamic task-customized skills & DAG run."""
        with tempfile.TemporaryDirectory(prefix="po_v250_team_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                # Approve bundled skills so domain matcher has real approved skills to assign
                approved = server.backend.office_actor.call(lambda o: ensure_sample_skills_approved(o, "Workspace"))
                self.assertGreaterEqual(approved, 1)

                # Multi-family synthetic pool (Gemini + OpenAI + Anthropic) to verify cross-model QA diversity
                accounts = [
                    AccountProfile("acc-gem", "Antigravity", ProviderKind.ANTIGRAVITY_CLI, BillingMode.SUBSCRIPTION_CLI, default_model="gemini-4-neon-high", default_effort="high", enabled=True),
                    AccountProfile("acc-cod", "Codex", ProviderKind.CODEX_CLI, BillingMode.SUBSCRIPTION_CLI, default_model="gpt-6.2-sol", default_effort="high", enabled=True),
                    AccountProfile("acc-cla", "Claude", ProviderKind.CLAUDE_CLI, BillingMode.SUBSCRIPTION_CLI, default_model="sonnet", default_effort="high", enabled=True),
                    AccountProfile("mock-local", "Mock", ProviderKind.MOCK, default_billing_mode(ProviderKind.MOCK), default_model="mock-coder", default_effort="medium", enabled=True),
                ]

                cases = [
                    ("SUBU_ASIC", "Keccak-f[1600] sponge çekirdeğini Verilog RTL ile yaz ve testbench simülasyon doğrulaması ekle", "hardware_hdl", {"Developer", "QA"}, "Verilog"),
                    ("GameLab", "Unity 2D platformer oyunu için karakter hareket, hasar ve HUD sistemini geliştir", "game_dev", {"Developer", "UX", "QA"}, "HUD"),
                    ("WebPortal", "Koyu ve açık temalı responsive dashboard arayüzünü HTML CSS JS ile tasarla ve doğrula", "web_frontend", {"UX", "Developer", "QA"}, "390px"),
                    ("ApiSrv", "SQLite tabanlı REST API sunucusu ve güvenlik denetim testlerini Python ile yaz", "backend_api", {"Developer", "QA", "Critic"}, "SSRF"),
                    ("ResearchLab", "Açık kaynak vektör veritabanları neler var karşılaştır", "data_ai", {"Researcher"}, "karşılaştır"),
                ]

                for proj, goal, exp_dom, exp_roles, brief_kw in cases:
                    draft = server.backend.office_actor.call(lambda o, p=proj, g=goal: plan_deterministic(o, p, g, accounts=accounts))
                    self.assertEqual(draft.domain.get("id"), exp_dom, f"{proj} domain mismatch: {draft.domain}")
                    roles_got = {m.role for m in draft.members}
                    self.assertTrue(exp_roles.issubset(roles_got), f"{proj}: expected {exp_roles} in {roles_got}")
                    # Every member gets a dynamic task-customized skill brief tailored to this exact project & domain!
                    for m in [draft.manager, *draft.members]:
                        self.assertIn(proj, m.task_skill_brief)
                        self.assertIn(m.role, m.task_skill_brief)
                    all_briefs = "\n".join(m.task_skill_brief for m in draft.members)
                    self.assertIn(brief_kw, all_briefs, f"{proj} missing domain keyword {brief_kw}")
                    # Approved skills are assigned properly (not empty!) on Developer/QA
                    dev_m = next((m for m in draft.members if m.role == "Developer"), None)
                    qa_m = next((m for m in draft.members if m.role == "QA"), None)
                    if dev_m and qa_m:
                        self.assertTrue(len(dev_m.skills) >= 1, f"{proj} Developer got no skills!")
                        self.assertTrue(len(qa_m.skills) >= 1, f"{proj} QA got no skills!")
                        # Cross-model diversity: QA model family != Developer model family!
                        acc_by_id = {a.id: a for a in accounts}
                        dev_fam = infer_model_family(dev_m.model, acc_by_id[dev_m.account_id].kind)
                        qa_fam = infer_model_family(qa_m.model, acc_by_id[qa_m.account_id].kind)
                        self.assertNotEqual(dev_fam, qa_fam, f"{proj}: QA graded own Developer family ({dev_fam})!")

                    # Draft survives JSON serialize/deserialize roundtrip with task_skill_brief intact!
                    rt = deserialize_draft(serialize_draft(draft), fallback_project=proj)
                    self.assertEqual(rt.domain.get("id"), exp_dom)
                    self.assertEqual(rt.members[0].task_skill_brief, draft.members[0].task_skill_brief)

                # End-to-end Mock DAG execution verifying task_skill_brief reaches orchestrator worker context!
                mock_only = [accounts[-1]]
                draft_run = server.backend.office_actor.call(
                    lambda o: plan_deterministic(o, "Workspace", "Python ile calculator.py modülü ve birim testi yaz", accounts=mock_only)
                )
                bindings, prebuilt = server.backend.office_actor.call(lambda o: materialize_plan(o, "Workspace", draft_run))
                self.assertTrue(all(b.task_skill_brief for b in bindings))
                job_id = server.backend.orchestrator.create_job(
                    "Workspace", draft_run.goal, bindings, autonomy=2, max_revisions=0, prebuilt_tasks=prebuilt,
                )
                job_row = server.backend.orchestrator.get_job(job_id)
                nodes = server.backend.orchestrator.nodes(job_id)
                inst, pkt_json = server.backend.orchestrator._build_context(job_row, nodes[0], bindings, nodes)
                self.assertIn("Göreve Özel Skill Paketi", inst)
                self.assertIn("PolyOffice Studio", inst)
                self.assertIn("task_skill_brief", pkt_json)

                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    allow_paid_api=False,
                    max_calls=12,
                    expires_at=time.time() + 300,
                    confirmed_by_user=True,
                )
                final_state = server.backend.orchestrator.run(job_id, consent)
                self.assertEqual(final_state, "completed")
            finally:
                server.stop()

    def test_04_process_wide_silent_popen_guard_zero_cmd_flash(self) -> None:
        """Importing polyoffice installs a Windows Popen guard so non-interactive subprocesses never flash CMD."""
        import os
        import subprocess
        import sys

        if os.name != "nt":
            self.skipTest("Windows-only console flash guard")

        import polyoffice  # noqa: F401
        self.assertTrue(getattr(subprocess.Popen.__init__, "_po_silent_guard", False))

        # Spawn a windowless pythonw.exe child (host_console == 0) that imports polyoffice and runs plain
        # subprocess.run() WITHOUT explicit creationflags -> child MUST still have GetConsoleWindow() == 0!
        pythonw = pathlib.Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.is_file():
            self.skipTest("pythonw.exe not available")

        with tempfile.TemporaryDirectory(prefix="po_silent_guard_") as td:
            out_file = pathlib.Path(td) / "probe.json"
            repo_root = str(pathlib.Path(__file__).resolve().parent.parent)
            probe = (
                "import ctypes, json, pathlib, subprocess, sys\n"
                f"sys.path.insert(0, {repo_root!r})\n"
                "import polyoffice\n"
                "host_hwnd = int(ctypes.windll.kernel32.GetConsoleWindow())\n"
                "r = subprocess.run([sys.executable, '-B', '-c', 'import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())'], capture_output=True, text=True, timeout=15)\n"
                "child_hwnd = int((r.stdout or '0').strip() or '0')\n"
                f"pathlib.Path({str(out_file)!r}).write_text(json.dumps({{'host': host_hwnd, 'child': child_hwnd, 'rc': r.returncode}}), encoding='utf-8')\n"
            )
            p = subprocess.run([str(pythonw), "-B", "-c", probe], capture_output=True, timeout=25)
            self.assertEqual(p.returncode, 0)
            data = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(data["host"], 0, data)
            self.assertEqual(data["child"], 0, f"Plain subprocess leaked a visible console HWND: {data}")
            self.assertEqual(data["rc"], 0, data)
