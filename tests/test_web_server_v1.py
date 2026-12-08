"""End-to-end automated tests for PolyOffice Studio local HTTP + SSE backend."""
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from polyoffice.web_server import StudioServer, compute_dag_waves


class PolyOfficeStudioServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = StudioServer(Path(self.tmp.name), port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.addCleanup(self.server.stop)
        self.base = self.server.base_url
        self.token = self.server.backend.token

    def _req(self, path: str, *, method: str = "GET", body=None, auth: bool = True, headers: dict | None = None):
        hdrs = {"Content-Type": "application/json"}
        if auth:
            hdrs["X-PolyOffice-Token"] = self.token
        if headers:
            hdrs.update(headers)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method)
        return urllib.request.urlopen(req, timeout=10)

    def test_auth_csrf_and_static_security_headers(self):
        # Unauthenticated requests must be rejected
        for path in ("/", "/api/bootstrap", "/assets/app.js"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(path, auth=False)
            self.assertEqual(ctx.exception.code, 401)

        # Cross-origin request must be blocked even with token
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/bootstrap", headers={"Origin": "https://evil.example"})
        self.assertEqual(ctx.exception.code, 401)

        # Non-loopback Host header (DNS rebinding) must be blocked even with valid token
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/bootstrap", headers={"Host": "evil.attacker.com:1234"})
        self.assertEqual(ctx.exception.code, 403)

        # Authenticated index sets HttpOnly SameSite=Strict session cookie and security headers
        resp = urllib.request.urlopen(f"{self.base}/?token={self.token}", timeout=5)
        self.assertEqual(resp.status, 200)
        html = resp.read().decode("utf-8")
        self.assertIn("PolyOffice Studio", html)
        self.assertIn("HttpOnly", resp.headers.get("Set-Cookie", ""))
        self.assertIn("SameSite=Strict", resp.headers.get("Set-Cookie", ""))
        self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")

        # Static assets load cleanly
        js = self._req("/assets/app.js").read().decode("utf-8")
        css = self._req("/assets/styles.css").read().decode("utf-8")
        self.assertIn("EventSource", js)
        self.assertIn("--bg-void", css)

    def test_bootstrap_projects_skills_and_vault_no_secret_echo(self):
        boot = json.loads(self._req("/api/bootstrap").read().decode("utf-8"))
        self.assertEqual(boot["active_project"], "SUBÜ ASIC")
        self.assertGreaterEqual(len(boot["accounts"]), 1)

        # Load all 15 sample skills
        sk_res = json.loads(self._req("/api/skills/load-samples", method="POST", body={"project": "SUBÜ ASIC"}).read())
        self.assertGreaterEqual(sk_res["approved_count"], 15)

        # Create custom skill with auto-approve
        custom = json.loads(
            self._req(
                "/api/skills/create",
                method="POST",
                body={
                    "name": "studio-custom-qa",
                    "description": "Özel QA kontrol listesi",
                    "body": "## Kurallar\n- Tüm kenar durumları test et.",
                    "auto_approve": True,
                    "confirmed": True,
                },
            ).read()
        )
        self.assertTrue(custom["report"]["passed"])
        self.assertTrue(any(s["name"] == "studio-custom-qa" and s["state"] == "approved" for s in custom["skills"]))

        # Add API account and ensure secret is NEVER echoed in response or bootstrap
        fake_secret = "sk-proj-studio-never-echo-9988776655"
        added = json.loads(
            self._req(
                "/api/providers/accounts",
                method="POST",
                body={
                    "kind": "openai_api",
                    "label": "OpenAI Test API",
                    "billing_mode": "api_budgeted",
                    "secret": fake_secret,
                    "default_model": "gpt-5.4",
                    "max_concurrency": 2,
                    "max_daily_calls": 50,
                    "max_daily_usd": 3.0,
                },
            ).read()
        )
        self.assertNotIn(fake_secret, json.dumps(added))
        self.assertTrue(added["account"]["has_secret"])
        acc_id = added["account"]["id"]
        deleted = json.loads(self._req(f"/api/providers/accounts/{acc_id}", method="DELETE").read())
        self.assertEqual(deleted["deleted"], acc_id)

    def test_plan_manual_edit_parallel_dag_artifacts_files_and_observer(self):
        # Load skills first
        self._req("/api/skills/load-samples", method="POST", body={"project": "SUBÜ ASIC"})

        # Local deterministic plan
        plan_res = json.loads(
            self._req(
                "/api/plan/local",
                method="POST",
                body={
                    "project": "SUBÜ ASIC",
                    "goal": "Python CLI todo.py ve test_todo.py modüllerini geliştir ve QA ile doğrula",
                    "manager_choice": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
                },
            ).read()
        )
        draft = plan_res["draft"]
        self.assertGreaterEqual(len(draft["members"]), 2)
        self.assertGreaterEqual(len(draft["tasks"]), 2)

        # Manual validation catches cycles and computes waves cleanly
        waves = compute_dag_waves([{"id": "a", "depends_on": []}, {"id": "b", "depends_on": []}, {"id": "c", "depends_on": ["a", "b"]}])
        self.assertEqual(waves, {"a": 0, "b": 0, "c": 1})
        val_ok = json.loads(self._req("/api/plan/validate", method="POST", body={"draft": draft}).read())
        self.assertTrue(val_ok["valid"])

        # Launch parallel DAG job with Mock
        started = json.loads(
            self._req(
                "/api/jobs/start",
                method="POST",
                body={"project": "SUBÜ ASIC", "draft": draft, "confirmed": True},
            ).read()
        )
        job_id = started["job_id"]
        deadline = time.monotonic() + 10.0
        detail = None
        while time.monotonic() < deadline:
            detail = json.loads(self._req(f"/api/jobs/{job_id}").read())
            if not detail["is_active"] and detail["state"] != "running":
                break
            time.sleep(0.08)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["state"], "completed")
        self.assertGreaterEqual(len(detail["nodes"]), 2)

        # Workspace file create / read / save / delete
        self._req("/api/files/create", method="POST", body={"project": "SUBÜ ASIC", "path": "notes.md", "is_dir": False})
        r1 = json.loads(self._req("/api/files/read?project=SUB%C3%9C%20ASIC&path=notes.md").read())
        s1 = json.loads(
            self._req(
                "/api/files/save",
                method="POST",
                body={"project": "SUBÜ ASIC", "path": "notes.md", "content": "# PolyOffice Studio\n", "expected_sha": r1["sha256"]},
            ).read()
        )
        self.assertNotEqual(s1["sha256"], r1["sha256"])

        # Observer live read-only ask (Mock)
        self._req(
            "/api/observer/ask",
            method="POST",
            body={
                "project": "SUBÜ ASIC",
                "prompt": "Proje durumunu kısaca özetle",
                "account_id": "mock-local",
                "model": "mock-coder",
                "effort": "medium",
                "confirmed": True,
            },
        )
        obs_deadline = time.monotonic() + 5.0
        obs_msgs = []
        while time.monotonic() < obs_deadline:
            obs_msgs = json.loads(self._req("/api/observer?project=SUB%C3%9C%20ASIC").read())["messages"]
            if any(m["role"] == "assistant" for m in obs_msgs):
                break
            time.sleep(0.05)
        self.assertTrue(any(m["role"] == "assistant" for m in obs_msgs))

        # Analytics endpoint
        an = json.loads(self._req("/api/analytics?project=SUB%C3%9C%20ASIC").read())
        self.assertGreaterEqual(an["kpi"]["total_jobs"], 1)
        self.assertGreaterEqual(an["kpi"]["completed_jobs"], 1)

        # Plan cancel endpoint works cleanly even for unknown/finished plan IDs
        cn = json.loads(self._req("/api/plan/plan-nonexistent/cancel", method="POST", body={}).read())
        self.assertFalse(cn["cancelled"])

    def test_cross_family_routing_codex_quota_and_mock_pool_availability(self):
        from polyoffice.auto_planner import infer_model_family, plan_deterministic
        from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
        from polyoffice.providers.antigravity_cli import parse_agy_models_output
        from polyoffice.providers.codex_cli import _format_codex_limits_as_usage

        # 1. Antigravity Claude models infer 'anthropic' family (not 'gemini')
        self.assertEqual(infer_model_family("claude-opus-5-5-high", ProviderKind.ANTIGRAVITY_CLI), "anthropic")
        self.assertEqual(infer_model_family("gemini-4-neon-high", ProviderKind.ANTIGRAVITY_CLI), "gemini")
        self.assertEqual(infer_model_family("gpt-6.2-sol", ProviderKind.CODEX_CLI), "openai")

        # 2. Tier-suffixed agy models put their own tier first (never silently upgrade -high to xhigh)
        specs = parse_agy_models_output("gemini-4-neon-high\tGemini 4 Neon (High)\ngemini-4-neon-low\tGemini 4 Neon (Low)\n")
        self.assertEqual(specs[0].efforts[0], "high")
        self.assertEqual(specs[1].efforts[0], "low")

        # 3. Codex CLI limits convert to standard Studio usage bars
        rows = _format_codex_limits_as_usage(
            {"primary": {"usedPercent": 15, "windowDurationMins": 300, "resetsAt": 1796685639}}
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["remaining"], "85%")
        self.assertEqual(rows[0]["bucket"], "Codex (GPT)")

        # 4. Architecture/security review goal ALWAYS includes a producer role before Critic/QA
        agy_acc = AccountProfile("ag1", "Antigravity", ProviderKind.ANTIGRAVITY_CLI, BillingMode.SUBSCRIPTION_CLI)
        cdx_acc = AccountProfile("cx1", "Codex CLI", ProviderKind.CODEX_CLI, BillingMode.SUBSCRIPTION_CLI)
        draft = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(
                o,
                "SUBÜ ASIC",
                "REST API mimarisi ve güvenlik tehdit modeli dokümanı hazırla ve Eleştirmen ile açıkları tara",
                accounts=[agy_acc, cdx_acc],
            )
        )
        roles = [m.role for m in draft.members]
        self.assertIn("Developer", roles)
        self.assertIn("Critic", roles)
        self.assertIn("QA", roles)
        # Uses all 3 model families (gemini, anthropic, openai) across the mixed team
        self.assertIn("openai", draft.rationale)

        # 5. Even when real accounts exist, Studio model_pool still appends Mock for Observer testing
        self.server.backend.vault.add_account("Antigravity Test", ProviderKind.ANTIGRAVITY_CLI, default_model="gemini-4-neon-high")
        boot = json.loads(self._req("/api/bootstrap").read())
        self.assertTrue(any(m["kind"] == "mock" for m in boot["model_pool"]))
        self.assertTrue(any(m["kind"] == "antigravity_cli" for m in boot["model_pool"]))

    def test_model_policy_complexity_scaling_and_app_icons(self):
        from polyoffice.auto_planner import assess_task_complexity, plan_deterministic
        from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
        from polyoffice.model_policy import ModelPolicy
        from polyoffice.providers.antigravity_cli import parse_agy_models_output

        # 1. Brand icons & PWA manifest serve cleanly for Edge/Chrome taskbar
        ico = urllib.request.urlopen(f"{self.base}/favicon.ico", timeout=5)
        self.assertEqual(ico.status, 200)
        self.assertGreater(len(ico.read()), 500)
        png = urllib.request.urlopen(f"{self.base}/assets/icon-256.png", timeout=5)
        self.assertEqual(png.status, 200)
        self.assertTrue(png.read().startswith(b"\x89PNG"))
        mf = json.loads(urllib.request.urlopen(f"{self.base}/assets/manifest.json", timeout=5).read().decode("utf-8"))
        self.assertEqual(mf["name"], "PolyOffice Studio")

        # 2. Task complexity automatically scales down for greetings & up for deep architecture
        c_hi = assess_task_complexity("Selam")
        self.assertEqual(c_hi["level"], "trivial")
        self.assertEqual(c_hi["target_effort"], "low")
        c_deep = assess_task_complexity(
            "Dağıtık paralel Verilog FPGA RTL mimarisi, güvenlik tehdit modeli, SQLite migrasyonu ve benchmark testleri (rtl.v, tb.v, audit.md) geliştir ve Eleştirmen ile denetle"
        )
        self.assertIn(c_deep["level"], ("complex", "critical"))
        self.assertIn(c_deep["target_effort"], ("high", "xhigh"))

        # 3. Granular ModelPolicy: disable Claude family OR disable Claude Sonnet 'high' tier only
        p_no_claude = ModelPolicy(disabled_families=["anthropic"])
        self.assertFalse(p_no_claude.allows(family="anthropic", model_id="claude-sonnet-5-5-high", effort="high"))
        self.assertTrue(p_no_claude.allows(family="gemini", model_id="gemini-4-neon-high", effort="high"))

        p_tier = ModelPolicy(disabled_model_efforts=["claude-sonnet-5-5::high"])
        self.assertFalse(p_tier.allows(family="anthropic", model_id="claude-sonnet-5-5-high", effort="high"))
        self.assertTrue(p_tier.allows(family="anthropic", model_id="claude-sonnet-5-5-medium", effort="medium"))

        p_only = ModelPolicy(mode="only_allowed", allowed_models=["gemini-4-carbon"])
        self.assertTrue(p_only.allows(family="gemini", model_id="gemini-4-carbon-low", effort="low"))
        self.assertFalse(p_only.allows(family="gemini", model_id="gemini-4-neon-high", effort="high"))

        # 4. Persisted /api/policy + planner enforcement
        saved = json.loads(
            self._req(
                "/api/policy",
                method="POST",
                body={
                    "mode": "all_except_blocked",
                    "disabled_families": ["anthropic"],
                    "disabled_model_efforts": ["gemini-4-neon::xhigh"],
                    "max_effort": "high",
                    "auto_scale_complexity": True,
                },
            ).read()
        )["policy"]
        self.assertIn("anthropic", saved["disabled_families"])
        self.assertEqual(saved["max_effort"], "high")
        loaded = json.loads(self._req("/api/policy").read())["policy"]
        self.assertEqual(loaded["disabled_families"], ["anthropic"])

        # Planner strictly obeys policy AND scales down trivial goal to 1 lightweight agent
        agy = AccountProfile("ag1", "Antigravity", ProviderKind.ANTIGRAVITY_CLI, BillingMode.SUBSCRIPTION_CLI)
        specs = parse_agy_models_output(
            "gemini-4-neon-xhigh\tNeon XHigh\n"
            "gemini-4-neon-high\tNeon High\n"
            "gemini-4-carbon-low\tCarbon Low\n"
            "claude-opus-5-5-high\tOpus High\n"
            "claude-sonnet-5-5-high\tSonnet High\n"
        )
        pol = ModelPolicy.from_dict(loaded)
        d_triv = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(o, "SUBÜ ASIC", "Selam", accounts=[agy], model_cache={"ag1": specs}, policy=pol)
        )
        self.assertEqual(len(d_triv.members), 1)
        self.assertEqual(d_triv.members[0].model, "gemini-4-carbon-low")
        self.assertEqual(d_triv.complexity["level"], "trivial")

        d_arch = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(
                o,
                "SUBÜ ASIC",
                "REST API mimarisi ve güvenlik tehdit modeli dokümanı hazırla ve Eleştirmen ile açıkları tara",
                accounts=[agy],
                model_cache={"ag1": specs},
                policy=pol,
            )
        )
        for m in [d_arch.manager, *d_arch.members]:
            self.assertNotIn("claude", m.model.lower())
            self.assertNotIn("xhigh", m.model.lower())

    def test_token_efficiency_qa_research_and_latest_round_final_handoff(self):
        from polyoffice.auto_planner import assess_task_complexity, plan_deterministic
        from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
        from polyoffice.orchestrator import AgentBinding, _goal_wants_files

        # 1. Pure research / Q&A prompt does NOT ask for <<<FILE:...>>> and scales to lean team
        q = "Bana temel olarak unity üzerinden oyun yaparken ai larda kullanabileceğim skill setlerini bul."
        self.assertFalse(_goal_wants_files(q))
        self.assertTrue(_goal_wants_files("Python ile todo.py CLI modülü tasarla ve uygula"))
        comp = assess_task_complexity(q)
        self.assertEqual(comp["level"], "simple")
        self.assertTrue(comp.get("is_qa_research"))

        mock_acc = AccountProfile("mock-local", "Mock", ProviderKind.MOCK, BillingMode.MOCK)
        d_zero = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(o, "SUBÜ ASIC", q, accounts=[mock_acc], max_revisions=0)
        )
        self.assertEqual([m.role for m in d_zero.members], ["Researcher"])
        self.assertEqual(d_zero.max_revisions, 0)
        # Even with default max_revisions=1, pure Q&A/research stays lean (1 Researcher, 0 QA loop)
        d_auto = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(o, "SUBÜ ASIC", q, accounts=[mock_acc], max_revisions=1)
        )
        self.assertEqual([m.role for m in d_auto.members], ["Researcher"])
        self.assertEqual(d_auto.max_revisions, 0)
        # Explicit deep mode opts into cross-model QA review (capped cleanly)
        d_deep = self.server.backend.office_actor.call(
            lambda o: plan_deterministic(o, "SUBÜ ASIC", q, accounts=[mock_acc], max_revisions=2, complexity_mode="deep")
        )
        self.assertEqual([m.role for m in d_deep.members], ["Researcher", "QA"])
        self.assertEqual(d_deep.max_revisions, 1)

        # 2. Single-worker prebuilt job (even with a QA node!) skips redundant Manager final synthesis node
        orch = self.server.backend.orchestrator
        team = [
            AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "mock-manager", "medium"),
            AgentBinding("res", "Araştırmacı", "Researcher", "Araştırma", "mock-local", "mock-coder", "low"),
            AgentBinding("qa", "Test Uzmanı", "QA", "Kalite", "mock-local", "mock-qa", "medium"),
        ]
        jid_single = orch.create_job(
            "SUBÜ ASIC",
            q,
            team,
            max_revisions=0,
            prebuilt_tasks=[{"id": "t1", "agent": "res", "task": q, "depends_on": []}],
        )
        self.assertEqual([n["node_id"] for n in orch.nodes(jid_single)], ["t1"])

        jid_single_qa = orch.create_job(
            "SUBÜ ASIC",
            q,
            team,
            max_revisions=1,
            prebuilt_tasks=[
                {"id": "t1", "agent": "res", "task": q, "depends_on": []},
                {"id": "t2", "agent": "qa", "task": "İncele", "depends_on": ["t1"]},
            ],
        )
        self.assertEqual([n["node_id"] for n in orch.nodes(jid_single_qa)], ["t1", "t2"])

        # 3. Final synthesis node ONLY includes latest completed round per branch (no duplicate Round-0 bloat)
        jid_multi = orch.create_job(
            "SUBÜ ASIC",
            "Çok turlu görev",
            team,
            max_revisions=1,
            prebuilt_tasks=[
                {"id": "t1", "agent": "res", "task": "Adım 1", "depends_on": []},
                {"id": "t2", "agent": "res", "task": "Adım 2", "depends_on": ["t1"]},
            ],
        )
        with orch.tx():
            orch.db.execute("UPDATE dag_node SET state='completed', answer='OLD_ROUND_0_MARKER' WHERE job_id=? AND node_id='t1'", (jid_multi,))
            orch.db.execute(
                """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                   kind, task, depends_on, state, answer) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (jid_multi, "t1__r1", 1, 5, "res", "mock-local", "mock-coder", "low", "worker", "Rev1", '["t1"]', "completed", "FRESH_ROUND_1_MARKER"),
            )
            orch.db.execute("UPDATE dag_node SET state='completed', answer='STEP2_DONE' WHERE job_id=? AND node_id='t2'", (jid_multi,))
        job_row = orch.get_job(jid_multi)
        all_nodes = orch.nodes(jid_multi)
        final_node = next(n for n in all_nodes if n["node_id"] == "final")
        _, prompt_json = orch._build_context(job_row, final_node, team, all_nodes)
        self.assertIn("FRESH_ROUND_1_MARKER", prompt_json)
        self.assertNotIn("OLD_ROUND_0_MARKER", prompt_json)

    def test_observer_project_visibility_and_strict_isolation(self):
        import tempfile
        from pathlib import Path
        from polyoffice.providers.mock_adapter import MockProviderAdapter
        from polyoffice.budget_guard import ProviderKind

        backend = self.server.backend
        # Create a second project to verify strict project isolation
        backend.office_actor.call(lambda o: o.create_project("Gizli Proje", 2))

        # Seed project chats in both projects
        ch_a = backend.create_chat({"project": "SUBÜ ASIC", "title": "Unity Skill Sohbeti", "mode": "chat"})
        backend.memory.add_message(ch_a["id"], project="SUBÜ ASIC", role="user", content="Unity oyun gelistirme skill setlerini bul")
        backend.memory.add_message(ch_a["id"], project="SUBÜ ASIC", role="assistant", content="12 moduler Unity skill seti onerildi.", model="gemini-4-neon-medium")

        ch_b = backend.create_chat({"project": "Gizli Proje", "title": "Gizli Sohbet", "mode": "chat"})
        backend.memory.add_message(ch_b["id"], project="Gizli Proje", role="user", content="SECRET_OTHER_PROJECT_QUESTION_999")

        # Seed 2. Beyin notes: Global, Project-A, Project-B
        backend.brain_create({"title": "Global Mimari Kural", "content": "Her zaman sade ve guvenli kod yaz.", "scope": "global", "para": "areas"})
        backend.brain_create({"title": "SUBU ASIC Veri Yolu", "content": "AXI-Lite bus mimarisi secildi.", "scope": "project", "project": "SUBÜ ASIC", "para": "projects"})
        backend.brain_create({"title": "Gizli Proje Notu", "content": "SECRET_OTHER_BRAIN_NOTE_888", "scope": "project", "project": "Gizli Proje", "para": "projects"})

        # Seed workspace file & allowed PC folder
        backend.workspace.create("SUBÜ ASIC", "docs", directory=True)
        backend.workspace.create("SUBÜ ASIC", "docs/asic_plan.md", directory=False)
        _, sha_a = backend.workspace.read("SUBÜ ASIC", "docs/asic_plan.md")
        backend.workspace.save("SUBÜ ASIC", "docs/asic_plan.md", "# ASIC Plan\nPipeline tasarimi", sha_a)
        backend.workspace.create("Gizli Proje", "secret_other.txt", directory=False)
        _, sha_b = backend.workspace.read("Gizli Proje", "secret_other.txt")
        backend.workspace.save("Gizli Proje", "secret_other.txt", "SECRET_OTHER_FILE_777", sha_b)

        with tempfile.TemporaryDirectory(prefix="po-obs-pc-") as pc_dir:
            (Path(pc_dir) / "notes_pc_visible.txt").write_text("hello", encoding="utf-8")
            backend.pc_fs.add_root(pc_dir, label="Oyun Klasoru", read_only=True)

            captured: list[str] = []
            orig_adapter = backend.registry._adapters[ProviderKind.MOCK]
            backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
                responder=lambda prof, req: (captured.append(req.prompt), "Danisman ozeti hazir.")[1]
            )
            try:
                resp = backend.ask_observer(
                    {
                        "project": "SUBÜ ASIC",
                        "prompt": "şu ana kadar bu uygulama içerisinde neler yaptık neler sorduk",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "medium",
                        "include_files": True,
                    }
                )
                self.assertIn("ask_id", resp)
                for _ in range(80):
                    if captured:
                        break
                    time.sleep(0.05)
            finally:
                backend.registry._adapters[ProviderKind.MOCK] = orig_adapter

            self.assertEqual(len(captured), 1)
            obs_prompt = captured[0]
            # Must see SUBÜ ASIC chats, brain notes (Global + project), workspace file, and PC folder listing
            self.assertIn("Unity oyun gelistirme skill setlerini bul", obs_prompt)
            self.assertIn("Global Mimari Kural", obs_prompt)
            self.assertIn("SUBU ASIC Veri Yolu", obs_prompt)
            self.assertIn("docs/asic_plan.md", obs_prompt)
            self.assertIn("notes_pc_visible.txt", obs_prompt)
            # Must NEVER leak Gizli Proje content into SUBÜ ASIC Observer
            self.assertNotIn("SECRET_OTHER_PROJECT_QUESTION_999", obs_prompt)
            self.assertNotIn("SECRET_OTHER_BRAIN_NOTE_888", obs_prompt)
            self.assertNotIn("SECRET_OTHER_FILE_777", obs_prompt)

    def test_qa_rejection_cap_skips_final_and_delivers_worker_answer_with_findings(self):
        from polyoffice.budget_guard import ExecutionConsent, ProviderKind
        from polyoffice.orchestrator import AgentBinding
        from polyoffice.providers.mock_adapter import MockProviderAdapter
        from polyoffice.providers.codex_cli import CodexCliAdapter
        from polyoffice.providers.base import TurnRequest

        # 1. Codex CLI stateless argv passes --ephemeral and --ignore-rules; resume omits --ephemeral
        codex = CodexCliAdapter()
        stateless_argv = codex.build_argv(["codex"], TurnRequest("a1", "gpt-5.4", "medium", "sys", "hi"), "C:\\tmp")
        self.assertIn("--ephemeral", stateless_argv)
        self.assertIn("--ignore-rules", stateless_argv)
        resumed_argv = codex.build_argv(
            ["codex"],
            TurnRequest("a1", "gpt-5.4", "medium", "sys", "hi", session_id="11111111-2222-3333-4444-555555555555"),
            "C:\\tmp",
        )
        self.assertNotIn("--ephemeral", resumed_argv)
        self.assertIn("--ignore-rules", resumed_argv)

        # 2. Multi-worker DAG where QA rejects up to max_revisions NEVER leaves `final` stuck in `ready`
        backend = self.server.backend
        orch = backend.orchestrator
        team = [
            AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "mock-manager", "medium"),
            AgentBinding("w1", "Araştırmacı", "Researcher", "Araştırma", "mock-local", "mock-coder", "low"),
            AgentBinding("w2", "Geliştirici", "Developer", "Mühendislik", "mock-local", "mock-coder", "medium"),
            AgentBinding("qa1", "Test Uzmanı", "QA", "Kalite", "mock-local", "mock-qa", "medium"),
        ]
        jid = orch.create_job(
            "SUBÜ ASIC",
            "Çoklu uzman modül geliştir ve doğrula",
            team,
            max_revisions=0,
            prebuilt_tasks=[
                {"id": "t1", "agent": "w1", "task": "Araştır", "depends_on": []},
                {"id": "t2", "agent": "w2", "task": "Uygula", "depends_on": []},
                {"id": "t3", "agent": "qa1", "task": "İncele", "depends_on": ["t1", "t2"]},
            ],
        )
        self.assertIn("final", [n["node_id"] for n in orch.nodes(jid)])

        orig_adapter = backend.registry._adapters[ProviderKind.MOCK]
        backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
            responder=lambda prof, req: (
                json.dumps({"decision": "reject", "summary": "Eksik test", "findings": ["Birim test dosyası eklenmeli"]})
                if str(req.metadata.get("node_id", "")).startswith("t3")
                else f"Tam uzman çıktısı ({req.metadata.get('node_id')})"
            )
        )
        try:
            consent = ExecutionConsent(
                allowed_accounts=frozenset({"mock-local"}),
                allow_paid_api=False,
                allow_native_cli_tools=False,
                max_calls=12,
                expires_at=time.time() + 120,
                confirmed_by_user=True,
            )
            st = orch.run(jid, consent)
        finally:
            backend.registry._adapters[ProviderKind.MOCK] = orig_adapter

        self.assertEqual(st, "needs_review")
        nodes_map = {n["node_id"]: n for n in orch.nodes(jid)}
        self.assertEqual(nodes_map["final"]["state"], "skipped")
        self.assertEqual(nodes_map["final"]["answer"] or "", "")

        # Primary reply extracts the workers' full answers + QA findings banner (no blank/stuck final)
        detail = backend.serialize_job_detail(jid, include_buffers=False)
        reply_text, *_ = backend._extract_job_primary_reply(detail)
        self.assertIn("Tam uzman çıktısı (t1)", reply_text)
        self.assertIn("Tam uzman çıktısı (t2)", reply_text)
        self.assertIn("QA İnceleme Notları", reply_text)
        self.assertIn("Birim test dosyası eklenmeli", reply_text)


if __name__ == "__main__":
    unittest.main()
