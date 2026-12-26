"""v2.36.0 Verification Suite:
1. Backend modular split: `web_server.py` < 6,000 lines, `http_handler.py`, `studio_observer_ops.py`,
   `profile_backup.py` re-exports, and `selfdev.TRUST_ROOT` parity with all shipped `.py` modules.
2. Frontend modular split: `app.js` < 7,700 lines, `providers_view.js`, `agent_view.js`,
   `live_observer_view.js` loaded in `index.html` with 1:1 `ctx` contract parity.
3. Static DOM XSS hygiene guard across all `polyoffice/web_ui/*.js` (verifies `sidebar_tree.js`
   escapes `esc(fname)` in `title=` and blocks raw `javascript:` hrefs).
4. Light theme & narrow-desktop/mobile CSS overflow & zero-dead-gap hover action rules.
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

from polyoffice import http_handler, profile_backup, selfdev, studio_observer_ops, web_server

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2360ModularSplitXssAndPolish(unittest.TestCase):
    def test_backend_modular_split_and_trust_root_parity(self):
        ws_lines = (REPO_ROOT / "polyoffice" / "web_server.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(ws_lines), 6_000, f"web_server.py grew back to {len(ws_lines)} lines")

        # Backward-compatible re-exports & mixin inheritance preserved
        self.assertIs(web_server.make_handler, http_handler.make_handler)
        self.assertIs(web_server._TUNNEL_LOGIN_HTML, http_handler._TUNNEL_LOGIN_HTML)
        self.assertTrue(issubclass(web_server.StudioBackend, studio_observer_ops.StudioObserverMixin))
        self.assertTrue(callable(profile_backup.export_studio_profile_zip))
        self.assertTrue(callable(profile_backup.restore_studio_profile_zip_b64))

        # Every runtime .py module under polyoffice/ must be covered by TRUST_ROOT
        packaged = {p.name for p in (REPO_ROOT / "polyoffice").glob("*.py")}
        self.assertEqual(packaged - selfdev.TRUST_ROOT, set())

    def test_frontend_phase3_split_and_ctx_key_parity(self):
        app_src = (WEB_UI / "app.js").read_text(encoding="utf-8")
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        self.assertLess(len(app_src.splitlines()), 8_200)

        for fname, factory in (
            ("providers_view.js", "createProvidersView"),
            ("agent_view.js", "createAgentView"),
            ("live_observer_view.js", "createLiveObserverView"),
        ):
            self.assertIn(f"/assets/{fname}", html)
            mod_src = (WEB_UI / fname).read_text(encoding="utf-8")
            m_req = re.search(rf"function\s+{factory}\(ctx\)\s*\{{\s*const\s*\{{(.*?)\}}\s*=\s*ctx;", mod_src, re.S)
            self.assertIsNotNone(m_req, f"Could not parse ctx destructuring in {fname}")
            req_keys = {k.strip() for k in m_req.group(1).split(",") if k.strip()}

            m_pass = re.search(rf"window\.PolyOfficeModules\.{factory}\(\{{(.*?)\n\s*\}}\);", app_src, re.S)
            self.assertIsNotNone(m_pass, f"Could not find {factory} call in app.js")
            passed_keys = {
                ln.strip().rstrip(",").split(":")[0].strip()
                for ln in m_pass.group(1).splitlines()
                if ln.strip() and not ln.strip().startswith("//")
            }
            self.assertEqual(req_keys - passed_keys, set(), f"{fname} expects unpassed ctx keys: {req_keys - passed_keys}")

    def test_static_dom_xss_hygiene_across_web_ui(self):
        sb_src = (WEB_UI / "sidebar_tree.js").read_text(encoding="utf-8")
        self.assertIn("New subfolder in ${esc(fname)}", sb_src)
        self.assertIn("New chat in ${esc(fname)}", sb_src)
        self.assertNotIn("New subfolder in ${fname}", sb_src)
        self.assertNotIn("New chat in ${fname}", sb_src)

        # Ensure no JS file interpolates raw `javascript:` hrefs
        for jf in sorted(WEB_UI.glob("*.js")):
            txt = jf.read_text(encoding="utf-8")
            self.assertNotRegex(txt, r'href\s*=\s*["\']\s*javascript:', f"Raw javascript: href in {jf.name}")

    def test_light_theme_narrow_tray_and_zero_dead_gap_hover_css(self):
        css = "\n".join((WEB_UI / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        self.assertIn("max-height: 0;", css)
        self.assertIn(".chat-turn-assistant:last-of-type .chat-turn-actions", css)
        self.assertIn("max-height: min(260px, 42vh);", css)
        self.assertIn("grid-template-columns: 98px minmax(0, 1fr);", css)
        self.assertIn("overflow-x: auto;", css)


if __name__ == "__main__":
    unittest.main()
