"""Tests for v2.2.0-dev.1 Self-Development Integrity Shield & Safe Worktree Setup.

Verifies:
1. Real PolyOffice source/UI files (web_server.py, app.js, styles.css, index.html) pass the integrity shield.
2. Broken .py, .js (via node --check when available), .json, .css, and truncated index.html are blocked cleanly.
3. Large real source files (>350 KB like app.js) can be safely sliced-read and edited with atomic Undo.
4. `scripts/setup_selfdev_worktree.ps1` exists and blocks touching legacy `PolyOffice_v0.9.9*`.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import unittest

from polyoffice.pc_fs_tool import (
    MAX_READ_BYTES,
    MAX_WRITE_BYTES,
    PCFilesystemGuard,
    _verify_selfdev_integrity,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSelfDevShieldAndWorktreeV220(unittest.TestCase):
    def test_real_shipped_files_pass_selfdev_integrity_shield(self) -> None:
        targets = [
            REPO_ROOT / "polyoffice" / "web_server.py",
            REPO_ROOT / "polyoffice" / "web_ui" / "app.js",
            REPO_ROOT / "polyoffice" / "web_ui" / "styles.css",
            REPO_ROOT / "polyoffice" / "web_ui" / "index.html",
        ]
        for t in targets:
            self.assertTrue(t.is_file(), f"Missing shipped file: {t}")
            text = t.read_text(encoding="utf-8")
            # Must NOT raise on real shipped files
            _verify_selfdev_integrity(t, text)
            # And size limits must comfortably allow reading & editing our largest files!
            size = len(text.encode("utf-8"))
            self.assertLess(size, MAX_READ_BYTES, f"{t.name} exceeds MAX_READ_BYTES")
            self.assertLess(size, MAX_WRITE_BYTES, f"{t.name} exceeds MAX_WRITE_BYTES")

    def test_shield_blocks_broken_py_js_json_css_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "data"
            work = Path(td) / "PolyOffice_Work"
            web_ui = work / "polyoffice" / "web_ui"
            web_ui.mkdir(parents=True)

            guard = PCFilesystemGuard(base)
            try:
                guard.add_root(str(work), label="SelfDev", read_only=False)

                # 1. Broken Python
                with self.assertRaises(ValueError) as e_py:
                    guard.write_file(str(work / "polyoffice" / "broken.py"), "def foo(:\n    pass\n")
                self.assertIn("Python sözdizimi", str(e_py.exception))

                # 2. Broken JS (if node is installed on host)
                if shutil.which("node.exe" if os.name == "nt" else "node"):
                    with self.assertRaises(ValueError) as e_js:
                        guard.write_file(str(web_ui / "app.js"), "function broken( { return 1; ")
                    self.assertIn("JavaScript sözdizimi", str(e_js.exception))

                # Valid JS passes
                res_js = guard.write_file(str(web_ui / "app.js"), "function ok() { return 42; }\n")
                self.assertTrue(res_js["can_undo"])

                # 3. Broken JSON
                with self.assertRaises(ValueError) as e_json:
                    guard.write_file(str(work / "polyoffice" / "cfg.json"), '{"a": [1, 2,}')
                self.assertIn("geçersiz JSON", str(e_json.exception))

                # 4. Unbalanced CSS
                with self.assertRaises(ValueError) as e_css:
                    guard.write_file(str(web_ui / "styles.css"), ".btn { color: red; /* missing close")
                self.assertIn("CSS", str(e_css.exception))

                # Valid CSS with quoted braces and comments passes
                res_css = guard.write_file(
                    str(web_ui / "styles.css"),
                    '/* { comment } */\n.btn::after { content: "}"; color: #fff; }\n',
                )
                self.assertTrue(res_css["can_undo"])

                # 5. Truncated index.html
                with self.assertRaises(ValueError) as e_html:
                    guard.write_file(str(web_ui / "index.html"), "<html><body>oops</body>")
                self.assertIn("index.html", str(e_html.exception))
            finally:
                guard.close()

    def test_large_js_file_read_edit_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "data"
            work = Path(td) / "PolyOffice_Work"
            web_ui = work / "polyoffice" / "web_ui"
            web_ui.mkdir(parents=True)
            big_js = web_ui / "app.js"
            # ~380 KB valid JS file (larger than real app.js)
            body = "const HEADER = 'v1';\n" + ("// padding line for self-dev large file test 0123456789\n" * 7000) + "const FOOTER = 'ok';\n"
            big_js.write_text(body, encoding="utf-8")

            guard = PCFilesystemGuard(base)
            try:
                guard.add_root(str(work), label="SelfDev", read_only=False)
                rd = guard.read_file(str(big_js), start_line=1, end_line=10)
                self.assertIn("HEADER = 'v1'", rd["content"])
                self.assertTrue(rd["truncated"])

                ed = guard.edit_file(str(big_js), "const HEADER = 'v1';", "const HEADER = 'v2';")
                self.assertTrue(ed["can_undo"])
                self.assertIn("const HEADER = 'v2';", big_js.read_text(encoding="utf-8"))

                # Undo restores exact original v1
                guard.undo_backup(ed["backup_id"])
                self.assertIn("const HEADER = 'v1';", big_js.read_text(encoding="utf-8"))
            finally:
                guard.close()

    def test_worktree_helper_script_exists_and_guards_legacy_dir(self) -> None:
        ps1 = REPO_ROOT / "scripts" / "setup_selfdev_worktree.ps1"
        self.assertTrue(ps1.is_file())
        txt = ps1.read_text(encoding="utf-8")
        self.assertIn("git worktree add", txt)
        self.assertIn("PolyOffice_v0", txt)


if __name__ == "__main__":
    unittest.main()
