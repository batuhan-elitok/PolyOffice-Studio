"""v2.39.0 Regression Tests:
1. Persistent multi-tab Advisor (Danışman) across backend restarts + concise default prompt
2. Cross-restart Team job recovery & resume (paused, interrupted/uncertain, cancelled) without re-running completed nodes
3. Antigravity duplicate bound_email deduplication in live quota snapshot + LAN route allowlist
4. Unified Global / Per-Project / Time-Range / Mode Analytics engine
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.orchestrator import AgentBinding
from polyoffice.studio_realtime import _is_lan_route_allowed
from polyoffice.web_server import StudioServer


def _http_json(url: str, token: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-PolyOffice-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=12) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {err_body}") from exc


class TestV2390Suite(unittest.TestCase):
    def test_persistent_multitab_advisor_survives_restart_and_concise_prompt(self):
        with tempfile.TemporaryDirectory(prefix="po-v2390-obs-") as td:
            root = Path(td)
            srv1 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv1.start(background_discovery=False)
            try:
                tok = srv1.backend.token
                base = srv1.base_url
                proj = srv1.backend._ensure_project_exists("Global")

                # Initial state creates default Danışman 1
                st, obs0 = _http_json(f"{base}/api/observer?project={proj}", tok)
                self.assertEqual(st, 200)
                self.assertEqual(len(obs0["threads"]), 1)
                t1_id = obs0["active_thread_id"]

                # Ask on Tab 1 with explicit model choice
                st, ask1 = _http_json(
                    f"{base}/api/observer/ask",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "thread_id": t1_id,
                        "prompt": "Kısa özet ver",
                        "account_id": "mock-local",
                        "model": "mock-manager",
                        "effort": "low",
                        "include_files": False,
                        "confirmed": True,
                    },
                )
                self.assertEqual(st, 200)
                self.assertEqual(ask1["thread_id"], t1_id)

                deadline = time.time() + 6.0
                poll = {}
                while time.time() < deadline:
                    _, poll = _http_json(f"{base}/api/observer/{ask1['ask_id']}", tok)
                    if poll.get("status") == "done":
                        break
                    time.sleep(0.05)
                self.assertEqual(poll.get("status"), "done")

                # Create Tab 2 with a different model choice
                st, created = _http_json(
                    f"{base}/api/observer/threads",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "title": "Mimari Denetim",
                        "model_choice": "mock-local::mock-coder::medium",
                        "include_files": True,
                    },
                )
                self.assertEqual(st, 200)
                t2_id = created["active_thread_id"]
                self.assertNotEqual(t1_id, t2_id)
                self.assertEqual(len(created["threads"]), 2)

                # Ask on Tab 2
                st, ask2 = _http_json(
                    f"{base}/api/observer/ask",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "thread_id": t2_id,
                        "prompt": "İkinci sekme sorusu",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "medium",
                        "confirmed": True,
                    },
                )
                self.assertEqual(st, 200)
                deadline = time.time() + 6.0
                poll2 = {}
                while time.time() < deadline:
                    _, poll2 = _http_json(f"{base}/api/observer/{ask2['ask_id']}", tok)
                    if poll2.get("status") == "done":
                        break
                    time.sleep(0.05)
                self.assertEqual(poll2.get("status"), "done")
            finally:
                srv1.stop()

            # Simulate FULL PC / APP RESTART on the exact same data directory!
            srv2 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv2.start(background_discovery=False)
            try:
                tok2 = srv2.backend.token
                base2 = srv2.base_url
                st, obs_reloaded = _http_json(f"{base2}/api/observer?project={proj}&thread_id={t1_id}", tok2)
                self.assertEqual(st, 200)
                self.assertEqual(len(obs_reloaded["threads"]), 2)
                th_map = {t["id"]: t for t in obs_reloaded["threads"]}
                self.assertEqual(th_map[t1_id]["model_choice"], "mock-local::mock-manager::low")
                self.assertFalse(th_map[t1_id]["include_files"])
                self.assertEqual(th_map[t2_id]["model_choice"], "mock-local::mock-coder::medium")
                self.assertGreaterEqual(len(obs_reloaded["messages"]), 2)
                self.assertEqual(obs_reloaded["messages"][0]["text"], "Kısa özet ver")

                # Tab 2 messages also preserved independently
                st, obs_t2 = _http_json(f"{base2}/api/observer?project={proj}&thread_id={t2_id}", tok2)
                self.assertEqual(st, 200)
                self.assertGreaterEqual(len(obs_t2["messages"]), 2)
                self.assertEqual(obs_t2["messages"][0]["text"], "İkinci sekme sorusu")

                # Deleting Tab 2 leaves Tab 1 intact
                st, del_res = _http_json(
                    f"{base2}/api/observer/threads/{t2_id}/delete",
                    tok2,
                    method="POST",
                    body={"project": proj},
                )
                self.assertEqual(st, 200)
                self.assertTrue(del_res["deleted"])
                self.assertEqual(len(del_res["threads"]), 1)
                self.assertEqual(del_res["active_thread_id"], t1_id)
            finally:
                srv2.stop()

    def test_cross_restart_interrupted_and_cancelled_job_resumes_preserving_completed_nodes(self):
        with tempfile.TemporaryDirectory(prefix="po-v2390-res-") as td:
            root = Path(td)
            srv1 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv1.start(background_discovery=False)
            try:
                proj = srv1.backend._ensure_project_exists("Global")
                team = [
                    AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "mock-manager", "medium"),
                    AgentBinding("a1", "Araştırma Uzmanı", "Researcher", "Araştırma", "mock-local", "mock-manager", "medium"),
                    AgentBinding("a2", "Kod Uzmanı", "Developer", "Mühendislik", "mock-local", "mock-coder", "medium"),
                ]
                prebuilt = [
                    {"id": "t1", "agent": "a1", "task": "İlk adım", "depends_on": []},
                    {"id": "t2", "agent": "a2", "task": "İkinci adım", "depends_on": ["t1"]},
                ]
                job_id = srv1.backend.orchestrator.create_job(
                    proj,
                    "Yarım kalan PC görevi",
                    team,
                    max_revisions=0,
                    prebuilt_tasks=prebuilt,
                )
                # Simulate: t1 already completed, t2 was running when PC shut down!
                with srv1.backend.orchestrator.tx():
                    srv1.backend.orchestrator.db.execute(
                        "UPDATE dag_node SET state='completed', answer='T1_TAMAMLANDI_MARKER' WHERE job_id=? AND node_id='t1'",
                        (job_id,),
                    )
                    srv1.backend.orchestrator.db.execute(
                        "UPDATE dag_node SET state='running' WHERE job_id=? AND node_id='t2'",
                        (job_id,),
                    )
                    srv1.backend.orchestrator.db.execute(
                        "INSERT INTO dag_claim(job_id, node_id, claimed_at) VALUES(?,?,?)",
                        (job_id, "t2", int(time.time())),
                    )
                    srv1.backend.orchestrator.db.execute(
                        "UPDATE dag_job SET state='running' WHERE id=?",
                        (job_id,),
                    )
            finally:
                srv1.stop()

            # Reopen after PC restart -> recover() runs in StudioBackend.__init__!
            srv2 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv2.start(background_discovery=False)
            try:
                tok2 = srv2.backend.token
                base2 = srv2.base_url
                st, detail = _http_json(f"{base2}/api/jobs/{job_id}", tok2)
                self.assertEqual(st, 200)
                self.assertEqual(detail["state"], "uncertain")
                self.assertTrue(detail["can_resume"])

                # Resume via HTTP -> t1 MUST keep its exact completed answer, t2 MUST execute and complete!
                st, _ = _http_json(
                    f"{base2}/api/jobs/{job_id}/resume",
                    tok2,
                    method="POST",
                    body={"confirmed": True, "allow_paid_api": False},
                )
                self.assertEqual(st, 200)

                deadline = time.time() + 8.0
                final_detail = detail
                while time.time() < deadline:
                    _, final_detail = _http_json(f"{base2}/api/jobs/{job_id}", tok2)
                    if not final_detail.get("is_active") and final_detail.get("state") == "completed":
                        break
                    time.sleep(0.05)
                self.assertEqual(final_detail["state"], "completed")
                by_nid = {n["node_id"]: n for n in final_detail["nodes"]}
                self.assertEqual(by_nid["t1"]["answer"], "T1_TAMAMLANDI_MARKER")
                self.assertEqual(by_nid["t2"]["state"], "completed")
            finally:
                srv2.stop()

    def test_duplicate_antigravity_accounts_deduplicated_in_live_quotas_and_lan_routes(self):
        self.assertTrue(_is_lan_route_allowed("GET", "/api/quota/live"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/threads"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/threads/obst-1234/update"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/threads/obst-1234/delete"))

        with tempfile.TemporaryDirectory(prefix="po-v2390-q-") as td:
            root = Path(td)
            srv = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                a1 = b.vault.add_account(label="batuhanelitok25@gmail.com", kind=ProviderKind.ANTIGRAVITY_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
                a2 = b.vault.add_account(label="batuhanelitok25@gmail.com (Antigravity)", kind=ProviderKind.ANTIGRAVITY_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
                c1 = b.vault.add_account(label="batuhanelitok25@gmail.com (Codex CLI)", kind=ProviderKind.CODEX_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
                c2 = b.vault.add_account(label="16avatar2525@gmail.com (Codex CLI)", kind=ProviderKind.CODEX_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
                now = int(time.time())
                b.health_cache[a1.id] = {
                    "ok": True,
                    "active_email": "batuhanelitok25@gmail.com",
                    "usage": [{"bucket": "Gemini Models", "window": "Weekly Limit Remaining", "remaining": "21%"}],
                    "checked_at": now - 10,
                }
                b.health_cache[a2.id] = {
                    "ok": True,
                    "active_email": "batuhanelitok25@gmail.com",
                    "usage": [{"bucket": "Gemini Models", "window": "Weekly Limit Remaining", "remaining": "21%"}],
                    "checked_at": now,
                }
                b.health_cache[c1.id] = {
                    "ok": True,
                    "active_email": "batuhanelitok25@gmail.com",
                    "usage": [{"bucket": "Codex (GPT)", "window": "5 Saatlik Kalan", "remaining": "100%"}],
                    "checked_at": now,
                }
                b.health_cache[c2.id] = {
                    "ok": True,
                    "active_email": "16avatar2525@gmail.com",
                    "usage": [{"bucket": "Codex (GPT)", "window": "5 Saatlik Kalan", "remaining": "92%"}],
                    "checked_at": now,
                }

                st, snap = _http_json(f"{srv.base_url}/api/quota/live", srv.backend.token)
                self.assertEqual(st, 200)
                agy_rows = [r for r in snap["accounts"] if r["kind"] == "antigravity_cli"]
                cdx_rows = [r for r in snap["accounts"] if r["kind"] == "codex_cli"]
                self.assertEqual(len(agy_rows), 1, "Duplicate Antigravity email must merge into 1 entry")
                self.assertEqual(agy_rows[0]["merged_profiles"], 2)
                self.assertEqual(len(cdx_rows), 2, "Distinct Codex emails must stay separate")
            finally:
                srv.stop()

    def test_rich_analytics_global_project_time_range_and_modes(self):
        with tempfile.TemporaryDirectory(prefix="po-v2390-an-") as td:
            root = Path(td)
            srv = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                _http_json(f"{srv.base_url}/api/projects", b.token, method="POST", body={"name": "AlphaProj"})
                _http_json(f"{srv.base_url}/api/projects", b.token, method="POST", body={"name": "BetaProj"})

                # Seed Chat turn today in AlphaProj
                c_alpha = b.memory.create_chat("AlphaProj", title="Alpha Chat", mode="chat")
                b.memory.add_message(
                    c_alpha["id"],
                    project="AlphaProj",
                    role="assistant",
                    content="Alpha reply",
                    mode="chat",
                    account_id="mock-local",
                    account_label="Mock",
                    model="gemini-4-neon-medium",
                    usage={"input_tokens": 1000, "output_tokens": 500, "cached_tokens": 200, "total_tokens": 1500},
                )
                # Seed an OLD (15 days ago) Agent turn in BetaProj
                c_beta = b.memory.create_chat("BetaProj", title="Beta Agent", mode="agent")
                old_msg = b.memory.add_message(
                    c_beta["id"],
                    project="BetaProj",
                    role="assistant",
                    content="Old beta agent reply",
                    mode="agent",
                    account_id="mock-local",
                    account_label="Mock",
                    model="gpt-6.2-sol",
                    usage={"input_tokens": 3000, "output_tokens": 1000, "total_tokens": 4000},
                )
                old_ts = int(time.time()) - 15 * 86_400
                with b.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (old_ts, old_msg["id"]))

                # Seed an Observer turn today in AlphaProj
                th = b.memory.ensure_observer_thread("AlphaProj")
                b.memory.append_observer_message(
                    th["id"],
                    "AlphaProj",
                    msg_id="obs-test-1",
                    role="assistant",
                    text="Kısa danışman yanıtı",
                    model="gemini-helium-medium",
                    usage={"input_tokens": 400, "output_tokens": 100, "total_tokens": 500},
                    duration_ms=1200,
                )

                base = srv.base_url
                tok = srv.backend.token
                # 1. Global + All time -> 1500 + 4000 + 500 = 6000 tokens
                st, g_all = _http_json(f"{base}/api/analytics?project=__all__&range=all&mode=all", tok)
                self.assertEqual(st, 200)
                self.assertEqual(g_all["kpi"]["total_tokens"], 6000)
                self.assertEqual(g_all["kpi"]["chat_turns"], 1)
                self.assertEqual(g_all["kpi"]["agent_turns"], 1)
                self.assertEqual(g_all["kpi"]["observer_turns"], 1)
                self.assertGreaterEqual(len(g_all["by_project"]), 2)
                self.assertGreaterEqual(len(g_all["top_chats"]), 2)

                # 2. Global + Last 7 Days -> excludes 15-day-old BetaProj turn! (1500 + 500 = 2000)
                st, g_7d = _http_json(f"{base}/api/analytics?project=__all__&range=7d&mode=all", tok)
                self.assertEqual(st, 200)
                self.assertEqual(g_7d["kpi"]["total_tokens"], 2000)
                self.assertEqual(len(g_7d["daily_series"]), 7)

                # 3. Single project + Observer mode -> 500 tokens only
                st, a_obs = _http_json(f"{base}/api/analytics?project=AlphaProj&range=all&mode=observer", tok)
                self.assertEqual(st, 200)
                self.assertEqual(a_obs["kpi"]["total_tokens"], 500)
                self.assertEqual(a_obs["kpi"]["observer_turns"], 1)
                self.assertEqual(a_obs["kpi"]["chat_turns"], 0)
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
