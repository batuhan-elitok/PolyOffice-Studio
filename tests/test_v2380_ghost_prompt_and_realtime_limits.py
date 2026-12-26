"""v2.38.0 Verification Suite:
1. Context-grounded, user-style-matched 0-token Ghost Next-Prompt Predictor (`next_prompt_predictor.py`)
   + `/api/chats/<id>/suggest-next` endpoint.
2. Real-time fast quota refresh (`AntigravityCliAdapter.refresh_usage_only`, `StudioBackend.get_live_quotas`,
   `StudioBackend.refresh_live_quotas`, `quota_updated` SSE, `/api/quota/live`, `/api/quota/refresh`).
3. Topbar Limits Popover + Ghost Overlay UI wiring & `TRUST_ROOT` parity.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from polyoffice import selfdev
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.next_prompt_predictor import predict_next_user_prompt
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2380GhostPromptAndRealtimeLimits(unittest.TestCase):
    def test_next_prompt_predictor_mirrors_user_style_and_blocks_small_talk_nonsense(self) -> None:
        warmup_prefix = [
            {"role": "user", "content": "abi projeyi incele"},
            {"role": "assistant", "content": "Proje yapısını inceledim, ana modüller hazır."},
            {"role": "user", "content": "mimariyi özetle"},
            {"role": "assistant", "content": "Backend ve arayüz ayrılmış durumda."},
            {"role": "user", "content": "eksikleri çıkar"},
            {"role": "assistant", "content": "3 ana alan tespit ettim."},
            {"role": "user", "content": "önceliklendir"},
            {"role": "assistant", "content": "Öncelik sırası belirlendi."},
        ]

        # 0) First 5 user messages -> MUST stay completely silent while learning context!
        early_msgs = [
            {"role": "user", "content": "klasör adlarını listele ve tahminde bulun"},
            {
                "role": "assistant",
                "content": (
                    "Toplam 24 klasör bulunuyor.\n"
                    "İçlerinden herhangi birinin detayına inmemi istersen klasör adını söylemen yeterli."
                ),
            },
        ]
        res_early = predict_next_user_prompt(early_msgs, work_mode="agent", language="tr")
        self.assertEqual(res_early["suggestion"], "")
        self.assertEqual(res_early["reason"], "warmup_first_5_messages")

        # 0b) Open-ended exploratory ending MUST stay silent even AFTER 5+ messages (zero generic filler!)
        res_open = predict_next_user_prompt(warmup_prefix + early_msgs, work_mode="agent", language="tr")
        self.assertEqual(res_open["suggestion"], "")
        self.assertEqual(res_open["reason"], "open_ended_reply")

        # 1) Recommended choices scenario after 5+ user messages (matches real SUBÜ ASIC PQC conversation)
        msgs = warmup_prefix + [
            {"role": "user", "content": "abi bana kriptoloji çip tasarım alanında kuantum dirençli proje çıkar"},
            {
                "role": "assistant",
                "content": (
                    "Faz 0'a geçmek için tek satırda (ör. 1A 2A 3A) yazarak şu 3 kararı seçebilirsin:\n"
                    "1. **1A (Önerilen):** ML-KEM-768\n"
                    "2. **2A (Önerilen):** Verilog-2001 RTL\n"
                    "3. **3A (Önerilen):** Platform-bağımsız RTL\n"
                    "Onayını aldığım anda Faz 0 ile başlayalım."
                ),
            },
        ]
        res = predict_next_user_prompt(msgs, work_mode="team", language="tr")
        self.assertEqual(res["reason"], "recommended_choices")
        self.assertIn("1A 2A 3A", res["suggestion"])
        self.assertIn("Faz 0", res["suggestion"])

        # 2) Small talk ("naber") -> MUST return empty suggestion even after 5+ turns!
        small_msgs = warmup_prefix + [
            {"role": "user", "content": "naber"},
            {"role": "assistant", "content": "İyidir abi, 5 saatlik sayaç başladı! Hazır bekliyorum."},
        ]
        res_small = predict_next_user_prompt(small_msgs, work_mode="chat", language="tr")
        self.assertEqual(res_small["suggestion"], "")

        # 3) Error report with concrete file after 5+ turns -> targets that exact file in user's lowercase style
        err_msgs = warmup_prefix + [
            {"role": "user", "content": "abi şunu bi test et bakalım"},
            {
                "role": "assistant",
                "content": "Test sonucunda keccak_f1600_core.v içinde 2 sentaks hatası ve 1 eksik port bağlantısı tespit edildi; simülasyon başarısız oldu.",
            },
        ]
        res_err = predict_next_user_prompt(err_msgs, work_mode="agent", language="tr")
        self.assertIn("keccak_f1600_core.v", res_err["suggestion"])
        self.assertTrue(res_err["suggestion"][0].islower())

    def test_fast_usage_only_probe_and_realtime_quota_refresh_endpoints(self) -> None:
        calls: list[tuple[str, ...]] = []

        def fake_subcmd(cmd, *args):
            calls.append(tuple(args))
            if args == ("usage",):
                return 0, "Gemini\tFive Hour Limit Remaining\t84%\tResets in 4h 15m\nClaude\tFive Hour Limit Remaining\t100%\tResets in 5h 00m\n"
            return 1, ""

        adapter = AntigravityCliAdapter(subcmd_runner=fake_subcmd)
        prof = AccountProfile(
            id="agy-live",
            label="batuhanelitok25@gmail.com (Antigravity)",
            kind=ProviderKind.ANTIGRAVITY_CLI,
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
            default_model="gemini-4-neon-medium",
        )
        with patch("polyoffice.providers.antigravity_cli.resolve_cli_command", return_value=["agy"]):
            rows = adapter.refresh_usage_only(prof)
        self.assertIsNotNone(rows)
        self.assertEqual(calls, [("usage",)], "Fast quota refresh must run ONLY `agy usage`")
        self.assertEqual(rows[0]["bucket"], "Gemini")
        self.assertEqual(rows[0]["remaining"], "84%")

        # End-to-end HTTP test for /api/quota/live, /api/quota/refresh, and /api/chats/<id>/suggest-next
        with tempfile.TemporaryDirectory() as td:
            srv = StudioServer(Path(td) / "data", port=0, enabled=True, vault_dir=Path(td) / "vault")
            srv.start(background_discovery=False)
            try:
                srv.backend.registry._adapters[ProviderKind.ANTIGRAVITY_CLI] = adapter
                acc = srv.backend.vault.add_account(
                    label="Antigravity Test",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    default_model="gemini-4-neon-medium",
                )
                sse_q = srv.backend.sse.subscribe()
                hdr = {"X-PolyOffice-Token": srv.backend.token, "Content-Type": "application/json"}

                with patch("polyoffice.providers.antigravity_cli.resolve_cli_command", return_value=["agy"]):
                    req_ref = Request(
                        srv.base_url + "/api/quota/refresh",
                        data=json.dumps({"force": True}).encode("utf-8"),
                        headers=hdr,
                        method="POST",
                    )
                    with urlopen(req_ref, timeout=10) as r:
                        ref_data = json.loads(r.read().decode("utf-8"))
                matched = [a for a in ref_data["accounts"] if a["account_id"] == acc.id]
                self.assertEqual(len(matched), 1)
                self.assertEqual(matched[0]["usage"][0]["remaining"], "84%")

                # Confirm SSE `quota_updated` event was published immediately
                events = []
                while not sse_q.empty():
                    events.append(sse_q.get_nowait())
                self.assertTrue(any(ev.get("type") == "quota_updated" for ev in events))
                srv.backend.sse.unsubscribe(sse_q)

                # GET /api/quota/live returns cached fresh snapshot
                with urlopen(Request(srv.base_url + "/api/quota/live", headers=hdr), timeout=10) as r:
                    live_data = json.loads(r.read().decode("utf-8"))
                self.assertGreater(live_data["checked_at"], 0)

                # POST /api/chats/<id>/suggest-next stays silent during first 5 user turns, then returns contextual suggestion
                boot = srv.backend.bootstrap()
                proj = boot["active_project"]
                cid = boot["chats"][0]["id"]
                for idx in range(1, 5):
                    srv.backend.memory.add_message(cid, project=proj, role="user", content=f"abi adım {idx} kontrol")
                    srv.backend.memory.add_message(cid, project=proj, role="assistant", content=f"Adım {idx} tamamlandı, sonraki aşamaya hazırız.", model="mock-pro")
                req_early = Request(
                    f"{srv.base_url}/api/chats/{cid}/suggest-next",
                    data=json.dumps({"project": proj, "work_mode": "agent", "language": "tr"}).encode("utf-8"),
                    headers=hdr,
                    method="POST",
                )
                with urlopen(req_early, timeout=10) as re_s:
                    early_data = json.loads(re_s.read().decode("utf-8"))
                self.assertEqual(early_data["suggestion"], "")

                srv.backend.memory.add_message(cid, project=proj, role="user", content="abi planı çıkar")
                srv.backend.memory.add_message(
                    cid,
                    project=proj,
                    role="assistant",
                    content="Onayını aldığım anda Faz 1 ile başlayıp app.js üzerinde testleri çalıştırabiliriz.",
                    model="mock-pro",
                )
                req_sug = Request(
                    f"{srv.base_url}/api/chats/{cid}/suggest-next",
                    data=json.dumps({"project": proj, "work_mode": "agent", "language": "tr"}).encode("utf-8"),
                    headers=hdr,
                    method="POST",
                )
                with urlopen(req_sug, timeout=10) as rs:
                    sug_data = json.loads(rs.read().decode("utf-8"))
                self.assertIn("Faz 1", sug_data["suggestion"])
            finally:
                srv.stop()

    def test_frontend_limits_popover_ghost_ui_and_trust_root(self) -> None:
        self.assertIn("next_prompt_predictor.py", selfdev.TRUST_ROOT)
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        css = "\n".join((WEB_UI / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        app = (WEB_UI / "app.js").read_text(encoding="utf-8")
        mod = (WEB_UI / "limits_and_ghost.js").read_text(encoding="utf-8")

        self.assertIn('id="btnTopbarLimits"', html)
        self.assertIn('id="topbarLimitsMenu"', html)
        self.assertIn('id="btnRefreshLimitsNow"', html)
        self.assertIn('id="composerGhostOverlay"', html)
        self.assertIn('/assets/limits_and_ghost.js', html)
        self.assertIn("quota_updated", app)
        self.assertIn("acceptGhostPrompt", app)
        self.assertIn("topbar-limits-menu", css)
        self.assertIn("composer-ghost-overlay", css)
        self.assertIn("/api/quota/refresh", mod)


if __name__ == "__main__":
    unittest.main()
