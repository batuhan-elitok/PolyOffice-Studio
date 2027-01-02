"""v2.46.0 verification: modular UI split, zero silent catches, Tkinter-free portable ZIP, and E2E benchmark."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile

from polyoffice.web_server import StudioServer

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"
LEGACY_TK = {
    "appearance.py",
    "desktop.py",
    "live_panel.py",
    "maintenance_ui.py",
    "mission_panel.py",
    "multimodel_panel.py",
    "provider_panel.py",
    "skill_panel.py",
    "tabs.py",
    "ui_widgets.py",
}


class TestV2460ModularUiDiagPackagingAndE2E(unittest.TestCase):
    def test_zero_silent_catches_in_active_python_and_js(self) -> None:
        py_silent = []
        pat_inline = re.compile(r"except\s+Exception\s*:\s*pass\b")
        pat_multi = re.compile(r"^[ \t]*except\s+Exception\s*:\s*\r?\n[ \t]+pass\b[ \t]*$", re.MULTILINE)
        for p in sorted((REPO_ROOT / "polyoffice").rglob("*.py")):
            if p.name in LEGACY_TK or "__pycache__" in p.parts:
                continue
            txt = p.read_text(encoding="utf-8")
            n = len(pat_inline.findall(txt)) + len(pat_multi.findall(txt))
            if n:
                py_silent.append((p.relative_to(REPO_ROOT).as_posix(), n))
        self.assertEqual(py_silent, [], f"Silent except Exception: pass found: {py_silent}")

        js_silent = []
        pat_js = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")
        for p in sorted(WEB_UI.glob("*.js")):
            txt = p.read_text(encoding="utf-8")
            n = len(pat_js.findall(txt))
            if n:
                js_silent.append((p.name, n))
        self.assertEqual(js_silent, [], f"Empty JS catch blocks found: {js_silent}")

    def test_modular_css_and_js_size_budgets_and_index_wiring(self) -> None:
        css_main = len((WEB_UI / "styles.css").read_text(encoding="utf-8").splitlines())
        css_views = len((WEB_UI / "styles_views.css").read_text(encoding="utf-8").splitlines())
        css_enh = len((WEB_UI / "styles_enhancements.css").read_text(encoding="utf-8").splitlines())
        app_js = len((WEB_UI / "app.js").read_text(encoding="utf-8").splitlines())
        self.assertLess(css_main, 5000)
        self.assertGreater(css_views, 1500)
        self.assertGreater(css_enh, 1500)
        self.assertLess(app_js, 7300)

        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        for asset in (
            "/assets/styles.css",
            "/assets/styles_views.css",
            "/assets/styles_enhancements.css",
            "/assets/po_diag.js",
            "/assets/model_picker.js",
            "/assets/live_stream_cards.js",
            "/assets/app.js",
        ):
            self.assertIn(asset, html)

    def test_portable_zip_excludes_all_legacy_tkinter_modules(self) -> None:
        from polyoffice.providers.process_guard import silent_windows_popen_kwargs
        script = REPO_ROOT / "scripts" / "build_portable_zip.ps1"
        with tempfile.TemporaryDirectory(prefix="po_zip_test_") as td:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                    "-OutDir",
                    td,
                ],
                capture_output=True,
                text=True,
                timeout=120,
                **silent_windows_popen_kwargs(),
            )
            self.assertEqual(proc.returncode, 0, f"build_portable_zip failed: {proc.stderr}\n{proc.stdout}")
            zips = list(pathlib.Path(td).glob("PolyOffice-Studio-*-portable.zip"))
            self.assertEqual(len(zips), 1)
            with zipfile.ZipFile(zips[0], "r") as zf:
                names = zf.namelist()
                tk_hits = []
                for name in names:
                    if not name.endswith(".py"):
                        continue
                    base = pathlib.Path(name).name
                    if base in LEGACY_TK:
                        tk_hits.append(name)
                        continue
                    body = zf.read(name).decode("utf-8", errors="replace")
                    if re.search(r"\bimport\s+tkinter\b|\bfrom\s+tkinter\b", body):
                        tk_hits.append(name)
                self.assertEqual(tk_hits, [], f"Legacy Tkinter shipped in portable ZIP: {tk_hits}")

    def test_live_http_e2e_assets_chat_brain_and_latency_benchmark(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po_e2e_") as td:
            server = StudioServer(pathlib.Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            base = server.base_url
            token = server.backend.token
            headers = {
                "X-PolyOffice-Token": token,
                "Origin": base,
                "Content-Type": "application/json",
            }
            try:
                t0 = time.perf_counter()
                # 1. Verify all split CSS/JS assets return 200 + ETag + 304
                for asset in ("styles.css", "styles_views.css", "styles_enhancements.css", "po_diag.js", "model_picker.js", "live_stream_cards.js"):
                    req = urllib.request.Request(f"{base}/assets/{asset}", headers={"X-PolyOffice-Token": token})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        etag = resp.headers.get("ETag")
                        self.assertTrue(etag)
                    req304 = urllib.request.Request(
                        f"{base}/assets/{asset}",
                        headers={"X-PolyOffice-Token": token, "If-None-Match": etag},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx304:
                        urllib.request.urlopen(req304, timeout=5)
                    self.assertEqual(ctx304.exception.code, 304)
                assets_ms = (time.perf_counter() - t0) * 1000.0

                # 2. Bootstrap + 2nd Brain save + Mock direct chat E2E
                t1 = time.perf_counter()
                req_boot = urllib.request.Request(f"{base}/api/bootstrap", headers={"X-PolyOffice-Token": token})
                with urllib.request.urlopen(req_boot, timeout=5) as resp:
                    boot = json.loads(resp.read().decode("utf-8"))
                self.assertIn("projects", boot)
                boot_ms = (time.perf_counter() - t1) * 1000.0

                note_payload = json.dumps({
                    "title": "E2E Karar Notu",
                    "content": "E2E testinde modüler CSS/JS ve teşhis katmanı doğrulandı.",
                    "scope": "global",
                    "para": "areas",
                    "tags": ["e2e"],
                }).encode("utf-8")
                req_note = urllib.request.Request(f"{base}/api/brain/notes", data=note_payload, headers=headers, method="POST")
                with urllib.request.urlopen(req_note, timeout=5) as resp:
                    saved = json.loads(resp.read().decode("utf-8"))
                self.assertTrue((saved.get("note") or saved).get("slug"))

                proj_name = boot.get("active_project") or (boot.get("projects") or ["Genel"])[0]
                req_create_chat = urllib.request.Request(
                    f"{base}/api/chats",
                    data=json.dumps({"project": proj_name, "title": "E2E Bench"}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req_create_chat, timeout=5) as resp:
                    created_chat = json.loads(resp.read().decode("utf-8"))
                cid = (created_chat.get("chat") or created_chat).get("id")
                self.assertTrue(cid)

                t2 = time.perf_counter()
                chat_payload = json.dumps({
                    "project": proj_name,
                    "content": "E2E benchmark testi",
                    "account_id": "mock-local",
                    "model": "mock-manager",
                    "use_brain": True,
                }).encode("utf-8")
                req_chat = urllib.request.Request(f"{base}/api/chats/{cid}/send", data=chat_payload, headers=headers, method="POST")
                with urllib.request.urlopen(req_chat, timeout=15) as resp:
                    chat_res = json.loads(resp.read().decode("utf-8"))
                chat_ms = (time.perf_counter() - t2) * 1000.0
                self.assertTrue(chat_res.get("ask_id"))
                self.assertEqual(chat_res.get("chat_id"), cid)
                self.assertIn("brain_stats", chat_res)
                self.assertLess(boot_ms, 5000.0)
                self.assertLess(assets_ms, 5000.0)
                self.assertLess(chat_ms, 15000.0)
                print(f"[v2.46 BENCHMARK] assets_etag_6x={assets_ms:.1f}ms bootstrap={boot_ms:.1f}ms mock_chat_brain={chat_ms:.1f}ms")
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main()
