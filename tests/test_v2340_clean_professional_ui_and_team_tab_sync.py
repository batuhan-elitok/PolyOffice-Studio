"""v2.34.0 Verification Suite:
1. Clean, professional placeholders across composer, advisor, modals, and i18n (zero amateur demo prompts or personal examples)
2. Minimal calm empty-chat welcome screen (no duplicate mode cards or demo starter prompt chips)
3. `Ekip & Mimari` sub-tab automatically syncs composer mode to `team` so planning actions are never hidden
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2340CleanProfessionalUI(unittest.TestCase):
    def test_clean_composer_welcome_and_zero_amateur_placeholders(self):
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        i18n = (WEB_UI / "i18n.js").read_text(encoding="utf-8")

        # Empty welcome screen must NOT contain redundant mode cards or amateur demo prompt chips
        self.assertNotIn("welcome-mode-grid", html)
        self.assertNotIn("starter-chip", html)
        self.assertNotIn("src/app.py", html)
        self.assertNotIn("src/app.py", i18n)

        # Composer & advisor default placeholders must be crisp and concise
        self.assertIn('id="goalInput"', html)
        self.assertIn('placeholder="Bir şey sor…"', html)
        self.assertIn('placeholder="Danışmana sor…"', html)
        self.assertIn("'composer.ph_chat': 'Bir şey sor…'", i18n)
        self.assertIn("'composer.ph_team': 'Ekip görevini yaz…'", i18n)
        self.assertIn("'obs.ph': 'Danışmana sor…'", i18n)

        # No personal/demo example strings in any HTML or JS placeholder attribute
        for fn in ("index.html", "app.js", "brain_view.js", "skills_view.js", "sidebar_tree.js", "files_view.js"):
            src = (WEB_UI / fn).read_text(encoding="utf-8")
            for m in re.finditer(r'placeholder="([^"]*)"', src):
                val = m.group(1).lower()
                for forbidden in ("unity", "unityoyunum", "polyoffice_v1", "ctrl+v", "shift+enter", "src/app.py"):
                    self.assertNotIn(
                        forbidden,
                        val,
                        f"Amateur/demo placeholder token '{forbidden}' found in {fn}: {m.group(1)}",
                    )

    def test_team_subtab_syncs_work_mode_to_team(self):
        app_src = (WEB_UI / "app.js").read_text(encoding="utf-8")
        self.assertIn("if (state.officeSubTab === 'team' && state.workMode !== 'team')", app_src)


if __name__ == "__main__":
    unittest.main()
