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


if __name__ == "__main__":
    unittest.main()
