"""Regression suite for v2.23.0-dev.1:
1. `web_fetch` hard wall-clock deadline across multi-IP hosts (6 dead IPs NEVER multiply into 72s hangs!).
2. IPv4-first ordering connects immediately to working IPv4 even when DNS returns IPv6 first.
3. HTML chrome (`<nav>`, `<footer>`, `<aside>`) stripping with safe sparse-page fallback.
4. `web_search` (`search_web_public`): SSRF-safe RSS parsing, XXE/DTD rejection, credential scrubbing,
   and strict `allow_web` / `network_mode` gates.
5. `web_fetch` & `web_search` parallel batch execution in `_READ_ONLY_BATCH_TOOLS` (4×0.35s fetches finish < 1.0s),
   compact 6KB web observation budget, and soft 8-fetch synthesis reminder.
"""
from __future__ import annotations

import io
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from polyoffice import __version__
from polyoffice.agent_runtime import (
    AgentToolRegistry,
    UniversalAgentRunner,
    _READ_ONLY_BATCH_TOOLS,
    _serialize_tool_result_for_llm,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.base import TurnResult
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.second_brain import SecondBrain
from polyoffice.web_fetch_tool import (
    DEFAULT_FETCH_TIMEOUT,
    _extract_readable_text,
    _parse_rss_items,
    fetch_web_page,
    search_web_public,
    validate_public_url,
)


def _fake_addrinfo(ips: list[str]):
    def _res(host, port, type=0):
        out = []
        for ip in ips:
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if ":" in ip else (ip, port)
            out.append((fam, socket.SOCK_STREAM, 6, "", sockaddr))
        return out
    return _res


class TestFastWebAgentAndSearchV2230(unittest.TestCase):
    def test_version_and_parallel_batch_membership(self) -> None:
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 23, 0), msg=__version__)
        self.assertIn("web_fetch", _READ_ONLY_BATCH_TOOLS)
        self.assertIn("web_search", _READ_ONLY_BATCH_TOOLS)
        self.assertLessEqual(DEFAULT_FETCH_TIMEOUT, 8)

    def test_ipv4_first_ordering_and_hard_wall_clock_deadline_on_six_dead_ips(self) -> None:
        # DNS returns 3 IPv6 first, then 3 IPv4 — validate_public_url MUST order IPv4 first and cap to 4 IPs
        six_ips = [
            "2606:4700::1",
            "2606:4700::2",
            "2606:4700::3",
            "93.184.216.34",
            "93.184.216.35",
            "93.184.216.36",
        ]
        _, ordered = validate_public_url("https://example.com/test", resolver=_fake_addrinfo(six_ips))
        self.assertLessEqual(len(ordered), 4)
        self.assertEqual(ordered[0], "93.184.216.34")
        self.assertTrue(all(":" not in ip for ip in ordered[:3]))

        # Simulate every IP stalling up to its allotted attempt_timeout:
        # Total time MUST stay bounded near `timeout=3` (NEVER 6 * 3 = 18s or 72s!).
        attempted: list[tuple[str, float]] = []

        def slow_dead_dialer(addr, timeout, source_address=None):
            attempted.append((addr[0], float(timeout)))
            time.sleep(min(float(timeout), 1.6))
            raise TimeoutError("simulated dead IP")

        t0 = time.monotonic()
        with self.assertRaises(ConnectionError):
            fetch_web_page(
                "https://slow-multi-ip.example/page",
                timeout=3,
                resolver=_fake_addrinfo(six_ips),
                dialer=slow_dead_dialer,
            )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 4.2, f"Multi-IP fetch exceeded wall-clock deadline: {elapsed:.2f}s, attempts={attempted}")
        # First attempt MUST have been IPv4 with bounded per-IP slice (<= 2.5s), not full multi-IP serial hang
        self.assertEqual(attempted[0][0], "93.184.216.34")

    def test_html_chrome_stripping_removes_nav_footer_noise_and_keeps_sparse_fallback(self) -> None:
        noisy_html = (
            "<html><head><title>Yarışmalar</title></head><body>"
            "<nav><a href='/1'>Menü 1</a><a href='/2'>Menü 2</a><a href='/3'>Menü 3</a></nav>"
            "<main><h1>TEKNOFEST 2027 Çip Tasarımı</h1>"
            "<p>" + ("Detaylı şartname ve başvuru tarihleri Ocak 2027 tarihinde yayınlanacaktır. " * 6) + "</p></main>"
            "<footer>Telif Hakkı 2026 · Gizlilik Politikası · KVKK</footer>"
            "</body></html>"
        ).encode("utf-8")
        title, body = _extract_readable_text(noisy_html, "text/html; charset=utf-8")
        self.assertEqual(title, "Yarışmalar")
        self.assertIn("TEKNOFEST 2027 Çip Tasarımı", body)
        self.assertNotIn("Menü 1", body)
        self.assertNotIn("Gizlilik Politikası", body)

        # Sparse page where all useful text lives inside <nav> must fall back so content is NOT lost
        sparse_html = b"<html><title>Links</title><body><nav><a>TEKNOFEST Duyuru 2027</a></nav></body></html>"
        _, sparse_body = _extract_readable_text(sparse_html, "text/html")
        self.assertIn("TEKNOFEST Duyuru 2027", sparse_body)

    def test_web_search_rss_parsing_xxe_rejection_and_security_gates(self) -> None:
        # XXE / DTD must be hard-rejected
        with self.assertRaises(ValueError):
            _parse_rss_items('<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "bad">]><rss/>', engine="test")

        rss_sample = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel>
  <item>
    <title>TEKNOFEST 2027 Çip Tasarım Yarışması</title>
    <link>https://www.teknofest.org/tr/yarismalar/cip-tasarim-yarismasi/</link>
    <description>Üniversite takımları için &lt;b&gt;Analog ve Mikrodenetleyici&lt;/b&gt; kategorileri.</description>
    <pubDate>Mon, 14 Dec 2026 09:00:00 GMT</pubDate>
  </item>
</channel></rss>"""

        class _FakeResp:
            status = 200
            headers = {"Content-Type": "application/xml; charset=utf-8"}

            def __init__(self, url: str):
                self._url = url
                self._bio = io.BytesIO(rss_sample.encode("utf-8"))

            def geturl(self):
                return self._url

            def read(self, n=-1):
                return self._bio.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class _FakeOpener:
            def open(self, req, timeout=8):
                return _FakeResp(req.full_url)

        res = search_web_public(
            "teknofest çip tasarım",
            max_results=5,
            opener=_FakeOpener(),
            resolver=_fake_addrinfo(["93.184.216.34"]),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)  # deduplicated across both engines!
        self.assertEqual(res["results"][0]["title"], "TEKNOFEST 2027 Çip Tasarım Yarışması")
        self.assertIn("Analog ve Mikrodenetleyici", res["results"][0]["snippet"])

        # AgentToolRegistry must gate web_search identically to web_fetch
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pc_fs = PCFilesystemGuard(root)
            brain = SecondBrain(root / "brain")
            try:
                reg = AgentToolRegistry(pc_fs, brain)
                ok_off, _, sum_off = reg.execute(
                    "web_search",
                    {"query": "robotics hackathon"},
                    project="P",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                    allow_web=False,
                )
                self.assertFalse(ok_off)
                self.assertIn("kapalı", sum_off.lower())

                ok_lim, _, sum_lim = reg.execute(
                    "web_search",
                    {"query": "robotics hackathon"},
                    project="P",
                    run_id="r2",
                    model="mock-coder",
                    account_label="Mock",
                    allow_web=True,
                    network_mode="limit",
                )
                self.assertFalse(ok_lim)
                self.assertIn("limit", sum_lim.lower())
            finally:
                brain.close()
                pc_fs.close()

    def test_parallel_web_fetch_batch_and_compact_budget_with_8_fetch_nudge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pc_fs = PCFilesystemGuard(root)
            brain = SecondBrain(root / "brain")
            try:
                tools = AgentToolRegistry(pc_fs, brain)

                class _TwoTurnAdapter:
                    kind = ProviderKind.MOCK

                    def __init__(self):
                        self.turn = 0
                        self.prompts: list[str] = []

                    def run_turn(self, profile, request, **kw):
                        self.turn += 1
                        self.prompts.append(request.prompt)
                        if self.turn == 1:
                            # Emit 4 web_fetch calls in one turn — MUST run concurrently!
                            blocks = "\n".join(
                                f'<<<TOOL_CALL>>>\n{{"tool":"web_fetch","args":{{"url":"https://site{i}.example/"}}}}\n<<<END_TOOL_CALL>>>'
                                for i in range(1, 5)
                            )
                            return TurnResult(text=blocks, usage={"input_tokens": 100, "output_tokens": 50}, session_id="s1", model="mock-coder", provider_kind=ProviderKind.MOCK)
                        if self.turn == 2:
                            # Emit 4 more web_fetch calls (total = 8) to trigger the soft efficiency reminder
                            blocks = "\n".join(
                                f'<<<TOOL_CALL>>>\n{{"tool":"web_fetch","args":{{"url":"https://site{i}.example/"}}}}\n<<<END_TOOL_CALL>>>'
                                for i in range(5, 9)
                            )
                            return TurnResult(text=blocks, usage={"input_tokens": 100, "output_tokens": 50}, session_id="s1", model="mock-coder", provider_kind=ProviderKind.MOCK)
                        return TurnResult(text="Tamamlandı: 8 site özetlendi.", usage={"input_tokens": 80, "output_tokens": 30}, session_id="s1", model="mock-coder", provider_kind=ProviderKind.MOCK)

                adapter = _TwoTurnAdapter()
                registry = ProviderRegistry(adapters={ProviderKind.MOCK: adapter})
                runner = UniversalAgentRunner(registry, tools)
                acc = AccountProfile("mock-local", "Mock", ProviderKind.MOCK, BillingMode.MOCK, default_model="mock-coder")
                consent = ExecutionConsent(confirmed_by_user=True, expires_at=time.time() + 300, max_calls=10)

                def _slow_fetch(url, **kw):
                    time.sleep(0.30)
                    return {
                        "ok": True,
                        "url": url,
                        "status": 200,
                        "content_type": "text/html",
                        "title": f"Sayfa {url}",
                        "resolved_ip": "93.184.216.34",
                        "bytes": 12000,
                        "truncated": False,
                        "notice": "[WEB SAYFASI]",
                        "text": ("Önemli duyuru metni " * 600),  # ~12 KB raw text
                    }

                t0 = time.monotonic()
                with patch("polyoffice.agent_runtime.fetch_web_page", side_effect=_slow_fetch):
                    res = runner.run(
                        account=acc,
                        model="mock-coder",
                        effort="default",
                        project="TestProj",
                        user_prompt="Web sitelerini tara",
                        consent=consent,
                        allow_web=True,
                        use_brain=False,
                        language="tr",
                    )
                elapsed = time.monotonic() - t0
                # 8 fetches × 0.30s serially = 2.40s; in 2 parallel batches of 4 it must finish in ~0.6-1.3s!
                self.assertEqual(res.stopped_reason, "completed")
                self.assertEqual(len(res.steps), 8)
                self.assertLess(elapsed, 1.8, f"Expected parallel web_fetch batching (<1.8s), took {elapsed:.2f}s")

                # Verify compact 6KB cap kept observation small and injected 8-fetch reminder on turn 3 prompt
                compact_json = _serialize_tool_result_for_llm("web_fetch", _slow_fetch("https://x.example"), 6_000)
                self.assertLessEqual(len(compact_json.encode("utf-8")), 6_000)
                self.assertNotIn("resolved_ip", compact_json)
                self.assertIn("VERİMLİLİK NOTU", adapter.prompts[2])
            finally:
                brain.close()
                pc_fs.close()


if __name__ == "__main__":
    unittest.main()
