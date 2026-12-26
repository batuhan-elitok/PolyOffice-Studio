"""v2.35.0 Verification Suite:
1. Calm 5+3 Left Activity Rail (5 primary top + 3 utility bottom, all views preserved)
2. Structured Grouped Composer Settings Tray (Budget / Context / Team) + click-outside/Esc close
3. ChatGPT/Antigravity Hover-Reveal Message Actions (older turns calm, hover/last-child visible)
4. Empty `Ekip & Mimari` box overflow fix (`box-sizing: border-box` + flex-wrap) + `↻ Yeniden Planla` button
5. 1-click Close (`#btnCloseObserverPane`) in Advisor pane header
"""
from __future__ import annotations

from pathlib import Path
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2350UIPolish(unittest.TestCase):
    def test_5_plus_3_rail_grouped_settings_and_advisor_close(self):
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        css = "\n".join((WEB_UI / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        app = (WEB_UI / "app.js").read_text(encoding="utf-8")
        arch = (WEB_UI / "arch_canvas.js").read_text(encoding="utf-8")

        # 5+3 left rail groups present & all 8 data-view targets preserved
        self.assertIn("act-group-primary", html)
        self.assertIn("act-group-util", html)
        for view in ("planner", "files", "brain", "skills", "providers", "live", "agent", "analytics"):
            self.assertIn(f'data-view="{view}"', html)

        # Structured grouped Settings tray + click-outside/Esc close
        self.assertIn("composer-tray-section", html)
        self.assertIn("Model &amp; Bütçe", html)
        self.assertIn("Bağlam &amp; İzinler", html)
        self.assertIn("Ekip Akışı", html)
        self.assertIn("closeComposerTray", app)

        # Hover-reveal message actions CSS rule (covers .chat-turn-assistant & .chat-turn-user)
        self.assertIn(".chat-turn-assistant .chat-turn-actions", css)
        self.assertIn(".chat-turn-assistant:hover .chat-turn-actions", css)
        self.assertIn(".chat-turn-assistant:last-child .chat-turn-actions", css)

        # Empty arch card overflow fix + 1-click Re-plan resets draft badges & teamTabBadge via renderDraft()
        self.assertIn("box-sizing: border-box", css)
        self.assertIn('id="btnArchReplanQuick"', html)
        self.assertIn("btnArchReplanQuick", arch)
        self.assertIn("renderDraft()", arch)
        # renderDraft(!d) must clear inlinePlanReadyCard & teamTabBadge too
        rd_idx = app.index("function renderDraft()")
        rd_head = app[rd_idx : rd_idx + 520]
        self.assertIn("renderInlinePlanReadyCard()", rd_head)

        # 1-click Advisor pane close button
        self.assertIn('id="btnCloseObserverPane"', html)
        self.assertIn("btnCloseObserverPane", app)


if __name__ == "__main__":
    unittest.main()
