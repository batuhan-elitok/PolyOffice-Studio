"""Regression suite for v2.19.2-dev.1:
1. Instant (~50ms) cancellation of silent/stalled REST & SSE API calls (both pre-header and mid-stream)
   raising ProviderCancelledError instead of waiting for socket timeout / ProviderNetworkError.
2. Connection-independent Observer (Danisman) status endpoint `GET /api/observer/<ask_id>` capturing
   running, done, error, and cancelled states even when SSE is disconnected + LAN allowed_projects scoping.
3. Auto-launch Team plan race-condition guard & Observer disconnect reconciliation verified in app.js.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
import tempfile
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.api_adapters import OpenAiCompatAdapter
from polyoffice.providers.base import ProviderCancelledError, TurnRequest
from polyoffice.studio_realtime import _is_lan_route_allowed
from polyoffice.web_server import StudioServer, WEB_UI_DIR


def _http_call(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=8) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        exc.close()
        return int(exc.code), raw


class TestV2192HangRecoveryAndApiCancel(unittest.TestCase):
    def test_version_v2192(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 19, 2), msg=__version__)

    def test_stalled_api_stream_and_preheader_cancel_fast_as_cancelled(self):
        release_ev = threading.Event()
        mode = {"kind": "sse_silent"}

        class SilentApiHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                if length:
                    self.rfile.read(length)
                if mode["kind"] == "preheader_silent":
                    # Stall BEFORE sending HTTP headers
                    release_ev.wait(8.0)
                    return
                # Send valid SSE headers, then stay completely silent mid-stream
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(b'data: {"id":"c1","choices":[{"delta":{"content":"merhaba "}}]}\n\n')
                    self.wfile.flush()
                except OSError:
                    return
                release_ev.wait(8.0)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), SilentApiHandler)
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        try:
            port = srv.server_address[1]
            profile = AccountProfile(
                id="compat-local-test",
                kind=ProviderKind.OPENAI_COMPAT,
                label="Local Silent API",
                billing_mode=BillingMode.LOCAL_ZERO_COST,
                default_model="local-test",
                base_url=f"http://127.0.0.1:{port}/v1",
            )
            adapter = OpenAiCompatAdapter()

            for scenario in ("sse_silent", "preheader_silent"):
                mode["kind"] = scenario
                cancel_ev = threading.Event()
                timer = threading.Timer(0.12, cancel_ev.set)
                req = TurnRequest(
                    account_id=profile.id,
                    model="local-test",
                    instruction="test",
                    prompt="merhaba",
                    timeout_seconds=10,
                )
                t0 = time.monotonic()
                timer.start()
                try:
                    with self.assertRaises(ProviderCancelledError) as ctx:
                        adapter.run_turn(profile, req, secret=None, cancel_event=cancel_ev)
                finally:
                    timer.cancel()
                elapsed = time.monotonic() - t0
                self.assertEqual(ctx.exception.reason, "user_cancelled", scenario)
                self.assertLess(
                    elapsed,
                    1.2,
                    f"Scenario {scenario} took {elapsed:.3f}s to cancel (should abort immediately, not hit 10s timeout)",
                )
        finally:
            release_ev.set()
            srv.shutdown()
            srv.server_close()

    def test_observer_status_persists_error_and_cancel_without_sse(self):
        tmp = tempfile.TemporaryDirectory(prefix="po-v2192-")
        server = StudioServer(Path(tmp.name), port=0, enabled=False)
        server.start(background_discovery=False)
        try:
            hdrs = {
                "X-PolyOffice-Token": server.backend.token,
                "Origin": server.base_url,
                "Content-Type": "application/json",
            }
            active_proj = server.backend.bootstrap()["active_project"]
            mock_adapter = server.backend.registry.adapter_for(ProviderKind.MOCK)

            # 1) Simulate model failure while NO SSE client is listening -> GET /api/observer/<id> MUST report error!
            def fail_responder(_profile, _req):
                raise RuntimeError("Simulated silent model crash during disconnect")

            orig_resp = mock_adapter._responder
            mock_adapter._responder = fail_responder
            try:
                st, raw = _http_call(
                    f"{server.base_url}/api/observer/ask",
                    method="POST",
                    headers=hdrs,
                    body={
                        "project": active_proj,
                        "prompt": "Hata testi",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "medium",
                        "confirmed": True,
                    },
                )
                self.assertEqual(st, 200, raw)
                ask_id = json.loads(raw.decode("utf-8"))["ask_id"]
                final = {}
                for _ in range(40):
                    st_q, raw_q = _http_call(f"{server.base_url}/api/observer/{ask_id}", headers=hdrs)
                    self.assertEqual(st_q, 200)
                    final = json.loads(raw_q.decode("utf-8"))
                    if final.get("status") != "running":
                        break
                    time.sleep(0.05)
                self.assertEqual(final.get("status"), "error", final)
                self.assertIn("Simulated silent model crash", final.get("error", ""))
                self.assertFalse(final.get("cancelled"))

                # 2) Simulate user cancel while running -> GET /api/observer/<id> MUST report cancelled!
                started_ev = threading.Event()
                release_ev = threading.Event()

                def slow_responder(_profile, _req):
                    started_ev.set()
                    release_ev.wait(5.0)
                    return "late answer"

                mock_adapter._responder = slow_responder
                mock_adapter._chunk_delay = 0.02
                st2, raw2 = _http_call(
                    f"{server.base_url}/api/observer/ask",
                    method="POST",
                    headers=hdrs,
                    body={
                        "project": active_proj,
                        "prompt": "İptal testi",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "effort": "medium",
                        "confirmed": True,
                    },
                )
                self.assertEqual(st2, 200, raw2)
                ask_id2 = json.loads(raw2.decode("utf-8"))["ask_id"]
                self.assertTrue(started_ev.wait(2.0))
                st_c, raw_c = _http_call(
                    f"{server.base_url}/api/observer/{ask_id2}/cancel",
                    method="POST",
                    headers=hdrs,
                    body={},
                )
                self.assertEqual(st_c, 200, raw_c)
                self.assertTrue(json.loads(raw_c.decode("utf-8")).get("cancelled"))
                release_ev.set()
                final2 = {}
                for _ in range(40):
                    st_q2, raw_q2 = _http_call(f"{server.base_url}/api/observer/{ask_id2}", headers=hdrs)
                    self.assertEqual(st_q2, 200)
                    final2 = json.loads(raw_q2.decode("utf-8"))
                    if final2.get("status") in ("cancelled", "error", "done"):
                        break
                    time.sleep(0.05)
                self.assertEqual(final2.get("status"), "cancelled", final2)
                self.assertTrue(final2.get("cancelled"))
            finally:
                mock_adapter._responder = orig_resp
                mock_adapter._chunk_delay = 0.0

            # LAN allowlist permits status & cancel for companion phone
            self.assertTrue(_is_lan_route_allowed("GET", f"/api/observer/{ask_id}"))
            self.assertTrue(_is_lan_route_allowed("POST", f"/api/observer/{ask_id}/cancel"))
        finally:
            server.stop()
            tmp.cleanup()

    def test_frontend_auto_launch_race_and_observer_reconcile_guards(self):
        app_js = (WEB_UI_DIR / "app.js").read_text(encoding="utf-8")
        obs_js = (WEB_UI_DIR / "live_observer_view.js").read_text(encoding="utf-8")
        combined_js = app_js + "\n" + obs_js
        # Auto-launch intent captured BEFORE POST /api/plan/ai & correlated via POAsyncOps
        self.assertIn("const wantAutoLaunch = state.execMode === 'auto';", app_js)
        self.assertIn("autoLaunch: wantAutoLaunch", app_js)
        self.assertIn("POAsyncOps", app_js)
        self.assertIn("ops.bindServerId('plan'", app_js)
        # Observer reconcile wired on SSE reconnect & safety timer via /api/observer/<id>
        self.assertIn("async function reconcileActiveObserver(askId)", combined_js)
        self.assertIn("reconcileActiveObserver(state.observerStreamingId)", combined_js)
        self.assertIn("api(`/api/observer/${encodeURIComponent(askId)}`)", combined_js)


if __name__ == "__main__":
    unittest.main()
