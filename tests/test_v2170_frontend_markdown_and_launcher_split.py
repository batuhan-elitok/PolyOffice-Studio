"""Faz 3 Modular Frontend & Launcher Verification Suite (v2.17.0-dev.1):
1. `polyoffice.desktop_launcher` re-export parity & `?launch=` secret scrubbing.
2. Node.js direct security & rendering tests for `polyoffice/web_ui/markdown.js` (XSS, SVG allowlist, tables, files).
3. HTTP serving verification for `/assets/markdown.js` + `index.html` script order.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import urllib.request

from polyoffice import __version__, desktop_launcher, web_server
from polyoffice.remote_access import qr_svg
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI_DIR = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2170FrontendMarkdownAndLauncherSplit(unittest.TestCase):
    def test_version_and_desktop_launcher_reexport_parity(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 17, 0), msg=__version__)
        self.assertIs(web_server.launch_desktop_window, desktop_launcher.launch_desktop_window)
        self.assertIs(web_server._find_chromium_app_browser, desktop_launcher._find_chromium_app_browser)
        self.assertIs(web_server._report_startup_error, desktop_launcher._report_startup_error)
        self.assertIs(web_server._scrub_startup_secret, desktop_launcher._scrub_startup_secret)
        # Must scrub token=, pair=, AND new single-use launch= parameters!
        scrubbed = desktop_launcher._scrub_startup_secret(
            "Error opening http://127.0.0.1:18765/?launch=SECRET_LAUNCH_99&token=SECRET_TOK&pair=SECRET_PAIR"
        )
        self.assertNotIn("SECRET_LAUNCH_99", scrubbed)
        self.assertNotIn("SECRET_TOK", scrubbed)
        self.assertNotIn("SECRET_PAIR", scrubbed)
        self.assertIn("launch=[REDACTED]", scrubbed)

    @unittest.skipUnless(shutil.which("node"), "Node.js not available on host")
    def test_markdown_js_xss_sanitization_and_qr_svg_allowlist_in_node(self):
        real_qr = qr_svg("https://192.168.1.50:18766/?pair=abc123456")
        md_js = str((WEB_UI_DIR / "markdown.js").resolve())
        script = r"""
const assert = require('assert');
const md = require(process.argv[1]);
const realQr = process.argv[2];

// 1. HTML / Script XSS strictly escaped
const xss1 = md.formatRichText('<script>alert(1)</script><img src=x onerror=alert(2)>');
assert(!xss1.includes('<script>'), 'raw <script> must be escaped');
assert(!xss1.includes('<img '), 'raw <img> must be escaped');
assert(xss1.includes('&lt;script&gt;'));

// 2. javascript: & data: Markdown links MUST NOT render as clickable <a href>
const xss2 = md.formatInlineMd('[click](javascript:alert(1)) and [ok](https://example.com/a)');
assert(!xss2.includes('href="javascript:'), 'javascript: href must never be rendered');
assert(xss2.includes('href="https://example.com/a"'));

// 3. Pipe tables, folded <<<FILE:...>>> cards, and unclosed code fences render cleanly
const rich = md.formatRichText('### Başlık\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n<<<FILE: src/x.py>>>\nprint("<b>ok</b>")\n<<<END_FILE>>>\n\n```python\nx = 1');
assert(rich.includes('<table class="md-table">'));
assert(rich.includes('<details class="md-file-card">'));
assert(rich.includes('&lt;b&gt;ok&lt;/b&gt;'));
assert(rich.includes('<div class="code-block-wrap">'));

// 4. Local QR SVG allowlist: allows genuine QR SVG, strips ALL malicious SVG variants
assert(md.sanitizeLocalQrSvg(realQr).startsWith('<svg'));
for (const badSvg of [
  '<svg onload="alert(1)"><rect width="1" height="1"/></svg>',
  '<svg><script>alert(1)</script></svg>',
  '<svg><foreignObject><body>hi</body></foreignObject></svg>',
  '<svg><use href="javascript:alert(1)"/></svg>',
  '<div>not svg</div>',
]) {
  assert.strictEqual(md.sanitizeLocalQrSvg(badSvg), '', 'Must reject malicious SVG: ' + badSvg);
}
console.log('MARKDOWN_NODE_OK');
"""
        proc = subprocess.run(
            ["node", "-e", script, md_js, real_qr],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node markdown.js check failed:\n{proc.stderr}\n{proc.stdout}")
        self.assertIn("MARKDOWN_NODE_OK", proc.stdout)

    def test_server_serves_markdown_js_and_index_loads_it_before_app_js(self):
        html = (WEB_UI_DIR / "index.html").read_text(encoding="utf-8")
        idx_md = html.find('/assets/markdown.js')
        idx_app = html.find('/assets/app.js')
        self.assertGreater(idx_md, 0)
        self.assertGreater(idx_app, idx_md, "markdown.js must load BEFORE app.js")

        with tempfile.TemporaryDirectory(prefix="po-v2170-") as td:
            srv = StudioServer(Path(td), port=0, enabled=False)
            srv.start(background_discovery=False)
            try:
                req = urllib.request.Request(
                    f"{srv.base_url}/assets/markdown.js",
                    headers={"X-PolyOffice-Token": srv.backend.token},
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("javascript", (resp.headers.get("Content-Type") or "").lower())
                    body = resp.read().decode("utf-8")
                    self.assertIn("PolyOfficeMd", body)
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
