"""v2.40.0 Regression Tests:
1. Multi-Advisor personas (`observer_advisor`) + per-Advisor inner chats (`observer_thread`), surviving restarts
2. Native Windows 11 Aero Snap preservation in DesktopWindowController (keeps WS_CAPTION|WS_THICKFRAME|WS_MAXIMIZEBOX, WM_SYSCOMMAND SC_MOVE, snap_left/snap_right, 480px WebView2 min_size)
3. Overflow scroll arrows (`#btnObsTabsLeft`/`#btnObsTabsRight`), inner chats bar (`#observerChatsBar`) & multi-Advisor Architecture view (`arch-advisor-stack`)
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.request import Request, urlopen

from polyoffice.desktop_launcher import DesktopWindowController
from polyoffice.studio_realtime import _is_lan_route_allowed
from polyoffice.web_server import StudioServer


def _http_json(url: str, token: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-PolyOffice-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=12) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class TestV2400Suite(unittest.TestCase):
    def test_multi_advisor_personas_with_independent_inner_chats_survive_restart(self):
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/advisors"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/advisors/obsadv-1/update"))
        self.assertTrue(_is_lan_route_allowed("POST", "/api/observer/advisors/obsadv-1/delete"))

        with tempfile.TemporaryDirectory(prefix="po-v2400-adv-") as td:
            root = Path(td)
            srv1 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv1.start(background_discovery=False)
            try:
                tok = srv1.backend.token
                base = srv1.base_url
                proj = srv1.backend._ensure_project_exists("Global")

                # Default Advisor 1 with Sohbet 1
                st, obs0 = _http_json(f"{base}/api/observer?project={proj}", tok)
                self.assertEqual(st, 200)
                self.assertEqual(len(obs0["advisors"]), 1)
                adv1_id = obs0["active_advisor_id"]
                adv1_t1 = obs0["active_thread_id"]

                # Open a 2nd inner chat inside Advisor 1
                st, t2_res = _http_json(
                    f"{base}/api/observer/threads",
                    tok,
                    method="POST",
                    body={"project": proj, "advisor_id": adv1_id, "title": "Sohbet 2"},
                )
                self.assertEqual(st, 200)
                adv1_t2 = t2_res["active_thread_id"]
                self.assertEqual(len(t2_res["threads"]), 2)
                self.assertNotEqual(adv1_t1, adv1_t2)

                # Create Advisor 2 with a different model
                st, adv2_res = _http_json(
                    f"{base}/api/observer/advisors",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "name": "GPT Danışman",
                        "model_choice": "mock-local::mock-coder::high",
                        "include_files": False,
                    },
                )
                self.assertEqual(st, 200)
                adv2_id = adv2_res["active_advisor_id"]
                adv2_t1 = adv2_res["active_thread_id"]
                self.assertEqual(len(adv2_res["advisors"]), 2)
                self.assertEqual(len(adv2_res["threads"]), 1)

                # Ask Advisor 2 on its own chat
                st, ask_res = _http_json(
                    f"{base}/api/observer/ask",
                    tok,
                    method="POST",
                    body={
                        "project": proj,
                        "advisor_id": adv2_id,
                        "thread_id": adv2_t1,
                        "prompt": "Mimari kontrol",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "high",
                        "include_files": False,
                        "confirmed": True,
                    },
                )
                self.assertEqual(st, 200)
                deadline = time.time() + 6.0
                poll = {}
                while time.time() < deadline:
                    _, poll = _http_json(f"{base}/api/observer/{ask_res['ask_id']}", tok)
                    if poll.get("status") == "done":
                        break
                    time.sleep(0.05)
                self.assertEqual(poll.get("status"), "done")
            finally:
                srv1.stop()

            # Restart backend -> verify BOTH Advisors, Advisor 1's 2 inner chats, and Advisor 2's messages survive!
            srv2 = StudioServer(root / "data", port=0, enabled=False, vault_dir=root / "vault")
            srv2.start(background_discovery=False)
            try:
                tok2 = srv2.backend.token
                base2 = srv2.base_url
                st, state2 = _http_json(f"{base2}/api/observer?project={proj}&advisor_id={adv2_id}", tok2)
                self.assertEqual(st, 200)
                self.assertEqual(len(state2["advisors"]), 2)
                by_id = {a["id"]: a for a in state2["advisors"]}
                self.assertEqual(by_id[adv1_id]["thread_count"], 2)
                self.assertEqual(by_id[adv2_id]["name"], "GPT Danışman")
                self.assertEqual(by_id[adv2_id]["model_choice"], "mock-local::mock-coder::high")
                self.assertGreaterEqual(len(state2["messages"]), 2)
                self.assertEqual(state2["messages"][0]["text"], "Mimari kontrol")
            finally:
                srv2.stop()

    def test_windows_aero_snap_and_frontend_multi_advisor_contracts(self):
        root = Path(__file__).resolve().parents[1]
        launcher = (root / "polyoffice" / "desktop_launcher.py").read_text(encoding="utf-8")
        # Must preserve native Windows 11 Aero Snap styles (WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX)
        self.assertIn("_WS_CAPTION | _WS_THICKFRAME | _WS_MAXIMIZEBOX", launcher)
        self.assertIn("_SC_MOVE_CAPTION = 0xF012", launcher)
        self.assertIn('act in ("snap_left", "snap_right")', launcher)
        self.assertIn("min_size=(480, 500)", launcher)

        # Unattached controller reports drag_enabled=False cleanly
        ctrl = DesktopWindowController(proc=None)
        st = ctrl.status()
        self.assertFalse(st["frameless"])
        self.assertFalse(st.get("drag_enabled", False))

        # Frontend overflow scroll arrows, inner chats bar & multi-advisor Arch stack
        idx = (root / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
        arch = (root / "polyoffice" / "web_ui" / "arch_canvas.js").read_text(encoding="utf-8")
        self.assertIn('id="btnObsTabsLeft"', idx)
        self.assertIn('id="btnObsTabsRight"', idx)
        self.assertIn('id="btnNewObserverAdvisor"', idx)
        self.assertIn('id="observerChatsBar"', idx)
        self.assertIn('id="observerChatSelect"', idx)
        self.assertIn("arch-advisor-stack", arch)
        self.assertIn("_archAddAdvisorBtn", arch)


if __name__ == "__main__":
    unittest.main()
