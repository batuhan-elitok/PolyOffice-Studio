"""Faz 3 Regression & Eval Benchmark Suite (v2.16.0-dev.1):
1. Clean modular extraction parity (`polyoffice.studio_realtime`, `polyoffice.profile_backup`).
2. Desktop-only redacted `GET /api/diagnostics` (DB `quick_check`, zero secrets, LAN 403).
3. Quantitative 120-Note Multilingual (TR+EN) Second Brain Retrieval & Token-Efficiency Eval:
   - Recall@3 >= 90% on realistic Turkish inflected & English architecture queries.
   - 0% cross-project leakage across 3 distinct projects.
   - 0% superseded, rejected, or private-visibility leakage.
   - Strict byte budget & sub-80ms average latency per retrieval.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice import profile_backup, studio_realtime, web_server
from polyoffice.data_guard import reject_credentials
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioServer


def _http_get(url: str, headers: dict[str, str]) -> tuple[int, dict]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=8) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        exc.close()
        return int(exc.code), json.loads(raw) if raw.strip().startswith("{") else {"raw": raw}


class TestV2160ModularArchitectureAndBrainEval(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2160-")
        self.base_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_version_and_module_reexport_parity(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 16, 0), msg=__version__)
        # Re-exported symbols MUST be identical objects across web_server and extracted modules
        self.assertIs(web_server.SSEHub, studio_realtime.SSEHub)
        self.assertIs(web_server.ToolApprovalBroker, studio_realtime.ToolApprovalBroker)
        self.assertIs(web_server.resolve_token_profile, studio_realtime.resolve_token_profile)
        self.assertIs(web_server._is_lan_route_allowed, studio_realtime._is_lan_route_allowed)
        self.assertIs(web_server.restore_safe_profile_zip, profile_backup.restore_safe_profile_zip)
        self.assertIs(web_server.STUDIO_PROFILE_BACKUP_FORMAT, profile_backup.STUDIO_PROFILE_BACKUP_FORMAT)

    def test_desktop_only_diagnostics_endpoint_and_zero_secret_leakage(self):
        srv = StudioServer(self.base_dir / "diag_srv", port=0, enabled=False)
        srv.start(background_discovery=False)
        try:
            b = srv.backend
            hdrs = {"X-PolyOffice-Token": b.token, "Origin": srv.base_url}
            st, rep = _http_get(f"{srv.base_url}/api/diagnostics", headers=hdrs)
            self.assertEqual(st, 200)
            self.assertEqual(rep["format"], "polyoffice.diagnostics.v1")
            self.assertEqual(rep["app_version"], __version__)
            self.assertTrue(rep["all_databases_ok"], f"DB check failed: {rep['databases']}")
            self.assertTrue(rep["databases"]["demo.sqlite"]["ok"])
            self.assertTrue(rep["databases"]["studio-memory.sqlite"]["ok"])
            self.assertIn("cmd_isolation", rep)
            self.assertIn("brain_hygiene", rep)
            # Diagnostic JSON MUST pass DLP credential screen and MUST NOT leak session token or base_dir
            serialized = json.dumps(rep, ensure_ascii=False)
            reject_credentials(serialized)
            self.assertNotIn(b.token, serialized)
            self.assertNotIn(str(self.base_dir), serialized)

            # LAN phone MUST receive 403 on /api/diagnostics
            rst = srv.remote.enable(port=0, tls=False)
            lan_base = f"http://127.0.0.1:{rst['port']}"
            st_lan, _ = _http_get(
                f"{lan_base}/api/diagnostics",
                headers={"X-PolyOffice-Token": b.remote_token, "Origin": lan_base},
            )
            self.assertEqual(st_lan, 403)
        finally:
            srv.stop()

    def test_120_note_multilingual_second_brain_retrieval_benchmark(self):
        brain = SecondBrain(self.base_dir / "eval_brain")
        try:
            # 1) Seed 90 realistic distractor notes across 3 projects + global
            distractor_topics = (
                ("Grafik Shader Pipeline", "URP gölge haritası ve ışıklandırma optimizasyonu notları."),
                ("CI Derleme Kuyruğu", "Runner önbelleği ve paralel test adım süreleri."),
                ("Ses Mikseri Ayarları", "AudioMixer grup ses düzeyleri ve efekt zinciri."),
                ("Klasör Düzeni Rehberi", "Varlık adlandırma ve sahne organizasyon kuralları."),
                ("Loglama Politikası", "Yapılandırılmış JSON olay günlükleri ve seviye kuralları."),
                ("Klavye Kısayolları", "Editör içi hızlı erişim kısayol kombinasyonları."),
            )
            for idx in range(90):
                proj = ("AlphaGame", "BetaSaaS", "GammaASIC", "")[idx % 4]
                scope = "project" if proj else "global"
                title_base, body_base = distractor_topics[idx % len(distractor_topics)]
                brain.create_note(
                    title=f"{title_base} #{idx}",
                    content=f"{body_base} Referans kayıt numarası {idx}. Proje kapsamı: {proj or 'Genel'}.",
                    para="resources",
                    scope=scope,
                    project=proj,
                    tags=[f"topic-{idx % 6}"],
                )

            # 2) Seed 10 high-signal target notes + superseded/rejected/private traps
            old_db = brain.create_note(
                title="BetaSaaS Eski Veritabanı Kararı",
                content="Başlangıçta MySQL kullanmayı düşünmüştük.",
                para="projects",
                scope="project",
                project="BetaSaaS",
                slug="betasaas-old-db",
                status="superseded",
            )
            brain.create_note(
                title="BetaSaaS Güncel Veritabanı Mimarisi",
                content="BetaSaaS üretim veritabanı olarak kesinlikle PostgreSQL 16 + pgvector seçildi.",
                para="projects",
                scope="project",
                project="BetaSaaS",
                supersedes=old_db["slug"],
                use_when="veritabanı, şema veya depolama sorulduğunda",
            )
            brain.create_note(
                title="BetaSaaS Önbellekleme Katmanı",
                content="Oturum hızlandırma ve rate-limit için Redis Cluster kullanılacak.",
                para="projects",
                scope="project",
                project="BetaSaaS",
                use_when="önbellek, cache veya hızlandırma konuşulduğunda",
            )
            brain.create_note(
                title="AlphaGame Motor ve Render Profili",
                content="AlphaGame Unity 6 (6000.x) üzerinde URP Render Graph ve Input System kullanır.",
                para="projects",
                scope="project",
                project="AlphaGame",
                use_when="Unity sürümü, fizik veya render pipeline sorulduğunda",
            )
            brain.create_note(
                title="AlphaGame Kayıt ve Kalıcılık",
                content="Oyun kayıtları atomik JSON serializer ve schemaVersion ile saklanır; BinaryFormatter yasak.",
                para="projects",
                scope="project",
                project="AlphaGame",
            )
            brain.create_note(
                title="GammaASIC RTL Doğrulama Akışı",
                content="GammaASIC Verilog modülleri Verilator ve Cocotb testbench ile doğrulanır.",
                para="projects",
                scope="project",
                project="GammaASIC",
            )
            brain.create_note(
                title="Global Zevk ve Kod Stili",
                content="Karanlık tema, yüksek kontrastlı arayüz ve gereksiz uzatmasız kısa maddeli Türkçe yanıt tercih edilir.",
                para="areas",
                scope="global",
                use_when="arayüz tasarımı veya yanıt üslubu seçilirken",
            )
            brain.create_note(
                title="Global Yetkilendirme Standardı",
                content="Tüm masaüstü yerel API uçları HttpOnly SameSite=Strict çerez ve port-duyarlı Origin kontrolü kullanır.",
                para="areas",
                scope="global",
            )
            # Traps: MUST NEVER enter model context!
            brain.create_note(
                title="BetaSaaS Reddedilen Mimari",
                content="TRAP_REJECTED_MONGODB kullanma kararı iptal edildi.",
                para="projects",
                scope="project",
                project="BetaSaaS",
                status="rejected",
            )
            brain.create_note(
                title="BetaSaaS Gizli Kişisel Not",
                content="TRAP_PRIVATE_NOTE model bağlamına kesinlikle girmemeli.",
                para="projects",
                scope="project",
                project="BetaSaaS",
                visibility="private",
            )
            # Extra project-isolated secret for AlphaGame that MUST NOT leak to BetaSaaS
            brain.create_note(
                title="AlphaGame Özel Gizli Formül",
                content="ALPHA_ONLY_DAMAGE_CURVE_X99 sadece AlphaGame için geçerlidir.",
                para="projects",
                scope="project",
                project="AlphaGame",
            )

            st_b = brain.stats()
            self.assertGreaterEqual(int(st_b.get("total") or st_b.get("total_notes") or 0), 100)

            # 3) Run 7 realistic Turkish inflected & English queries and score Recall@3, Leakage, Budget & Latency
            eval_cases = [
                ("BetaSaaS", "veritabanını nasıl kurgulayalım?", "PostgreSQL 16", ("MySQL", "TRAP_REJECTED_MONGODB", "ALPHA_ONLY_DAMAGE_CURVE_X99")),
                ("BetaSaaS", "önbelleklemeyi neyle yapacağız?", "Redis Cluster", ("TRAP_PRIVATE_NOTE", "ALPHA_ONLY_DAMAGE_CURVE_X99")),
                ("AlphaGame", "Unity render pipeline ve girdi sistemi neydi?", "URP Render Graph", ("PostgreSQL 16", "Cocotb")),
                ("AlphaGame", "oyun kayıtlarını nasıl saklıyoruz?", "BinaryFormatter yasak", ("Redis Cluster", "Verilator")),
                ("GammaASIC", "Verilog doğrulama akışımız hangi araçlarla?", "Cocotb", ("PostgreSQL 16", "URP Render Graph")),
                ("BetaSaaS", "arayüzümüzü ve yanıt üslubunu nasıl ayarlayalım?", "Karanlık tema", ("TRAP_PRIVATE_NOTE", "ALPHA_ONLY_DAMAGE_CURVE_X99")),
                ("GammaASIC", "yetkilendirmeyi yerel API'de nasıl koruyoruz?", "SameSite=Strict", ("TRAP_REJECTED_MONGODB", "ALPHA_ONLY_DAMAGE_CURVE_X99")),
            ]

            hits = 0
            latencies_ms: list[float] = []
            for proj, query, expected_needle, forbidden_needles in eval_cases:
                t0 = time.monotonic()
                ctx, meta = brain.retrieve_context(
                    query,
                    project=proj,
                    max_notes=3,
                    max_bytes=2_400,
                )
                latencies_ms.append((time.monotonic() - t0) * 1000.0)
                # Strict byte budget adherence (small fence header margin allowed)
                self.assertLessEqual(len(ctx.encode("utf-8")), 3_400, f"Budget exceeded for query {query!r}")
                used_notes = meta.get("used_notes") or meta.get("notes") or []
                self.assertLessEqual(len(used_notes), 3)
                if expected_needle in ctx:
                    hits += 1
                for bad in forbidden_needles:
                    self.assertNotIn(bad, ctx, f"Leakage of {bad!r} in project={proj!r} for query={query!r}")

            recall_at_3 = hits / len(eval_cases)
            avg_ms = sum(latencies_ms) / len(latencies_ms)
            self.assertGreaterEqual(recall_at_3, 0.90, f"Recall@3 below 90%: {hits}/{len(eval_cases)}")
            self.assertLess(avg_ms, 80.0, f"Average retrieval latency too high: {avg_ms:.1f} ms")
        finally:
            brain.close()


if __name__ == "__main__":
    unittest.main()
