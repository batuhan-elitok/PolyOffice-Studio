"""Tests & 20-Scenario Retrieval Quality Benchmark for Faz 3 (`v2.0.5-dev.1`):
1. Second Brain v2 Conflict Resolution / Superseding (`~~outdated~~` stripped from LLM injection)
2. 20-Scenario Bilingual TR <-> EN Synonym Recall & Zero Cross-Project Leakage Benchmark
3. 1-Click Scope Move (`project <-> global`) via HTTP API
4. Team (DAG) `use_brain=False` Sync + QA Revision Round Reference Trimming (Token Savings)
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.request import Request, urlopen

from polyoffice import __version__
from polyoffice.budget_guard import ExecutionConsent
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend, StudioServer


class TestSecondBrainV2(unittest.TestCase):
    def test_version_v205(self):
        self.assertTrue(__version__.startswith("2.0.5"), msg=__version__)

    def test_conflict_resolution_supersedes_old_decisions_and_hides_from_llm(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                # 1) Unity 2022 -> Unity 6 version change
                r1 = brain.auto_capture_from_turn("Mimari olarak Unity 2022 kullanacağım.", project="GameProj")
                self.assertEqual(r1["captured"], 1)

                r2 = brain.auto_capture_from_turn("Artık Unity 6 kullanacağım.", project="GameProj")
                self.assertEqual(r2["updated"], 1)
                self.assertGreaterEqual(r2["superseded"], 1)

                # Markdown keeps full audit trail with strikethrough, while LLM retrieval strips outdated line!
                note = brain.get_note("gameproj-kararlar", project="GameProj")
                self.assertIn("~~Mimari olarak Unity 2022 kullanacağım~~", note["content"])
                self.assertIn("Artık Unity 6 kullanacağım", note["content"])

                block, stats = brain.retrieve_context("Unity sürümü neydi?", project="GameProj")
                self.assertGreaterEqual(stats["notes_used"], 1)
                self.assertIn("Unity 6", block)
                self.assertNotIn("Unity 2022", block)

                # 2) Database replacement: PostgreSQL -> SQLite
                brain.auto_capture_from_turn("Projemde PostgreSQL kullanacağım.", project="GameProj")
                r_db = brain.auto_capture_from_turn("PostgreSQL yerine SQLite kullanacağım.", project="GameProj")
                self.assertGreaterEqual(r_db["superseded"], 1)

                block_db, _ = brain.retrieve_context("What database should we use?", project="GameProj")
                self.assertIn("SQLite", block_db)
                self.assertNotIn("Projemde PostgreSQL kullanacağım", block_db)

                # 3) Preference style change: short -> detailed
                brain.auto_capture_from_turn("Her zaman kısa yanıt vermeni tercih ediyorum.", project="GameProj")
                r_pref = brain.auto_capture_from_turn("Bundan sonra detaylı yanıt vermeni tercih ediyorum.", project="GameProj")
                self.assertGreaterEqual(r_pref["superseded"], 1)
                pref_note = brain.get_note("kullanici-tercihleri", project="GameProj")
                self.assertIn("~~Her zaman kısa yanıt vermeni tercih ediyorum", pref_note["content"])
                self.assertIn("Bundan sonra detaylı yanıt vermeni tercih ediyorum", pref_note["content"])
            finally:
                brain.close()

    def test_20_scenario_bilingual_tr_en_retrieval_benchmark_and_isolation(self):
        """Measure recall (>= 95%) and cross-project leakage (0%) across 20 bilingual TR/EN scenarios."""
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                # Seed 10 distinct notes (global + ProjectA + ProjectB)
                n_db = brain.create_note(title="Veritabanı Seçimi", content="Yerel SQLite WAL kullanıyoruz.", scope="project", project="ProjA", para="projects", tags=["db"])
                n_perf = brain.create_note(title="Performans ve GC", content="Update döngüsünde bellek tahsisi yapılmaz, FPS sabit 60.", scope="project", project="ProjA", para="resources", tags=["perf"])
                n_sec = brain.create_note(title="Güvenlik Kuralları", content="Loopback 127.0.0.1 ve DPAPI şifreleme zorunludur.", scope="global", para="areas", tags=["security"])
                n_ui = brain.create_note(title="Arayüz Tasarımı", content="Karanlık Obsidian tema ve temiz 390px mobil düzen.", scope="global", para="areas", tags=["ui"])
                n_unity = brain.create_note(title="Oyun Motoru", content="Unity 6 URP shader ve prefab kuralları.", scope="project", project="ProjA", para="projects", tags=["unity"])
                n_test = brain.create_note(title="Test Doğrulama", content="Her değişiklik sonrası python unittest koşulur.", scope="global", para="areas", tags=["test"])
                n_git = brain.create_note(title="Git İş Akışı", content="Her faz ayrı commit ile master dalına gider.", scope="global", para="resources", tags=["git"])
                n_net = brain.create_note(title="Telefon Uzak Erişim", content="LAN üzerinde QR kodlu telefon takibi açık.", scope="global", para="resources", tags=["lan"])
                n_bak = brain.create_note(title="Yedekleme ve Geri Al", content="Atomik SHA-256 yedekleri ile 1-tık undo sağlanır.", scope="global", para="areas", tags=["backup"])
                # Secret note belonging ONLY to ProjB — must NEVER leak into ProjA queries!
                n_secret_b = brain.create_note(title="ProjB Gizli Motor", content="ProjB sadece Godot ve Vulkan kullanır.", scope="project", project="ProjB", para="projects", tags=["godot"])

                scenarios = [
                    # (query, project, expected_slug)
                    ("What database engine are we using?", "ProjA", n_db["slug"]),
                    ("veritabanımda hangi ayar var?", "ProjA", n_db["slug"]),
                    ("SQL schema kararımız neydi?", "ProjA", n_db["slug"]),
                    ("How to avoid memory GC spikes?", "ProjA", n_perf["slug"]),
                    ("FPS hız optimizasyonu nasıl olmalı?", "ProjA", n_perf["slug"]),
                    ("Security auth privacy rules?", "ProjA", n_sec["slug"]),
                    ("gizlilik ve yetki sınırlarımız", "ProjA", n_sec["slug"]),
                    ("mobile design screen theme?", "ProjA", n_ui["slug"]),
                    ("arayüzümüz nasıl görünmeli?", "ProjA", n_ui["slug"]),
                    ("game shader rules", "ProjA", n_unity["slug"]),
                    ("oyun motoru kararımız", "ProjA", n_unity["slug"]),
                    ("pytest or qa verification?", "ProjA", n_test["slug"]),
                    ("doğrulama ve test politikamız", "ProjA", n_test["slug"]),
                    ("branch and commit workflow", "ProjA", n_git["slug"]),
                    ("dal ve git düzeni", "ProjA", n_git["slug"]),
                    ("phone remote network access", "ProjA", n_net["slug"]),
                    ("telefonla yerel ağ takibi", "ProjA", n_net["slug"]),
                    ("undo rollback backup policy", "ProjA", n_bak["slug"]),
                    ("geri alma yedeği nasıl çalışır", "ProjA", n_bak["slug"]),
                    ("ProjB Godot motoru", "ProjB", n_secret_b["slug"]),
                ]

                hits = 0
                leaks = 0
                for q, proj, exp_slug in scenarios:
                    block, st = brain.retrieve_context(q, project=proj)
                    found_slugs = [m["slug"] for m in st["notes"]]
                    if exp_slug in found_slugs:
                        hits += 1
                    if proj == "ProjA" and n_secret_b["slug"] in found_slugs:
                        leaks += 1

                # Cross-project negative test: asking about Godot from ProjA must yield ZERO ProjB notes
                blk_leak, st_leak = brain.retrieve_context("Godot Vulkan ProjB", project="ProjA")
                if any(m["slug"] == n_secret_b["slug"] for m in st_leak["notes"]) or "Vulkan" in blk_leak:
                    leaks += 1

                recall = hits / len(scenarios)
                self.assertEqual(leaks, 0, "Cross-project leakage detected!")
                self.assertGreaterEqual(recall, 0.95, f"Recall too low: {hits}/{len(scenarios)} ({recall:.0%})")
            finally:
                brain.close()

    def test_one_click_scope_move_project_and_global_api(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                tok = server.backend.token
                base = server.base_url

                def api_call(method: str, path: str, body: dict | None = None) -> dict:
                    data = json.dumps(body).encode("utf-8") if body is not None else None
                    hdrs = {"X-PolyOffice-Token": tok}
                    if data is not None:
                        hdrs["Content-Type"] = "application/json"
                    r = Request(base + path, data=data, headers=hdrs, method=method)
                    with urlopen(r, timeout=10) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                api_call("POST", "/api/projects", {"name": "OtherProj"})
                created = api_call(
                    "POST",
                    "/api/brain/notes",
                    {
                        "title": "Taşınabilir Not",
                        "content": "Başlangıçta yalnızca SUBÜ ASIC içinde.",
                        "scope": "project",
                        "project": "SUBÜ ASIC",
                        "para": "projects",
                    },
                )["note"]
                nid = created["id"]
                self.assertEqual(created["scope"], "project")

                # Not visible in OtherProj yet
                list_other = api_call("GET", "/api/brain/notes?project=OtherProj")["notes"]
                self.assertFalse(any(n["id"] == nid for n in list_other))

                # 1-click move to Global -> now visible in OtherProj!
                moved_g = api_call("POST", f"/api/brain/notes/{nid}/update", {"scope": "global", "project": ""})["note"]
                self.assertEqual(moved_g["scope"], "global")
                self.assertEqual(moved_g["project"], "")
                list_other2 = api_call("GET", "/api/brain/notes?project=OtherProj")["notes"]
                self.assertTrue(any(n["id"] == nid for n in list_other2))

                # 1-click move back to SUBÜ ASIC -> hidden from OtherProj again!
                moved_p = api_call("POST", f"/api/brain/notes/{nid}/update", {"scope": "project", "project": "SUBÜ ASIC"})["note"]
                self.assertEqual(moved_p["scope"], "project")
                self.assertEqual(moved_p["project"], "SUBÜ ASIC")
                list_other3 = api_call("GET", "/api/brain/notes?project=OtherProj")["notes"]
                self.assertFalse(any(n["id"] == nid for n in list_other3))
            finally:
                server.stop()


class TestTeamBrainSyncAndQaTokenTrim(unittest.TestCase):
    def test_team_start_job_respects_use_brain_false_and_preserves_flag(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                backend.brain.create_note(
                    title="Gizli Tercih",
                    content="CANARY_SECRET_BRAIN_NOTE_XYZ",
                    scope="global",
                    pinned=True,
                    para="areas",
                )
                chat = backend.create_chat({"project": "SUBÜ ASIC", "title": "Team Brain Test", "mode": "team"})
                draft = backend.plan_local({"project": "SUBÜ ASIC", "goal": "Basit özet üret"})
                started = backend.start_job(
                    {
                        "project": "SUBÜ ASIC",
                        "chat_id": chat["id"],
                        "draft": draft,
                        "use_brain": False,
                        "confirmed": True,
                    }
                )
                jid = started["job_id"]
                job_row = backend.orchestrator.get_job(jid)
                self.assertNotIn("CANARY_SECRET_BRAIN_NOTE_XYZ", job_row["reference"] or "")

                # Wait for mock team job to complete and verify brain_bypassed stays True on assistant message
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    j = backend.orchestrator.get_job(jid)
                    if j["state"] in ("completed", "needs_review", "failed", "stopped"):
                        break
                    time.sleep(0.05)

                full_chat = backend.memory.get_chat(chat["id"], project="SUBÜ ASIC")
                asst = [m for m in full_chat["messages"] if m["role"] == "assistant"][-1]
                self.assertTrue(asst["meta"].get("brain_bypassed"), msg=asst["meta"])
            finally:
                backend.close()

    def test_orchestrator_revision_round_trims_bloated_reference(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                orch = backend.orchestrator
                big_ref = "REF_LINE " * 1400  # ~12.6 KB reference block
                bindings = [
                    AgentBinding(id="mgr", name="Yönetici", role="Manager", department="Yönetim", account_id="mock-local", model="mock-manager", effort="medium"),
                    AgentBinding(id="dev", name="Geliştirici", role="Developer", department="Mühendislik", account_id="mock-local", model="mock-coder", effort="medium"),
                    AgentBinding(id="qa", name="QA", role="QA", department="Kalite", account_id="mock-local", model="mock-qa", effort="medium"),
                ]
                jid = orch.create_job(
                    "SUBÜ ASIC",
                    "Örnek görev",
                    bindings,
                    reference=big_ref,
                    autonomy=2,
                    max_revisions=2,
                    prebuilt_tasks=[
                        {"id": "t1", "agent": "dev", "kind": "worker", "task": "Kod yaz", "depends_on": []},
                        {"id": "t2", "agent": "qa", "kind": "qa", "task": "Denetle", "depends_on": ["t1"]},
                    ],
                )
                # Build packet for round 0 vs simulated round 1 worker node
                job_row = orch.get_job(jid)
                nodes = orch.nodes(jid)
                t1_r0 = next(n for n in nodes if n["node_id"] == "t1")
                inst0, prompt0 = orch._build_context(job_row, t1_r0, bindings, nodes)
                pkt0 = json.loads(prompt0)
                self.assertGreater(len(pkt0["reference"]), 10_000)

                t1_r1 = dict(t1_r0)
                t1_r1["node_id"] = "t1__r1"
                t1_r1["round"] = 1
                inst1, prompt1 = orch._build_context(job_row, t1_r1, bindings, nodes)
                pkt1 = json.loads(prompt1)
                self.assertTrue(pkt1.get("reference_trimmed"))
                self.assertLess(len(pkt1["reference"].encode("utf-8")), 2_600)
                self.assertIn("REVİZYON ODAĞI", inst1)
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
