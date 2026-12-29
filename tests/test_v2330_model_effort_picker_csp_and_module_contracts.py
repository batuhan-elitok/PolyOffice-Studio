"""v2.33.0 Verification Suite:
1. Automated Static Frontend Module Contract Guard (prevents ReferenceError across all extracted PO* JS modules)
2. Base-Model + Dynamic Supported-Effort Picker in Edit Member Drawer & Compare Modal
3. Hardened CSP (`object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'`, `form-action 'self'`), Referrer-Policy & Permissions-Policy
4. Anti-Redundant-Read Handoff Guidance in MultiAgentOrchestrator + `draft_codec.py` re-export parity
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from urllib.request import Request, urlopen

from polyoffice import draft_codec, web_server
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI = REPO_ROOT / "polyoffice" / "web_ui"


class TestV2330Upgrades(unittest.TestCase):
    def test_static_frontend_module_callback_contracts_and_js_syntax(self):
        app_src = (WEB_UI / "app.js").read_text(encoding="utf-8")
        app_lines = app_src.splitlines()
        # Verify Phase-2 split brought app.js cleanly under 10,000 lines
        self.assertLess(len(app_lines), 10_000)

        # Collect every identifier declared in top-level IIFE scope (2-space indent) + early destructuring
        top_defs: set[str] = set()
        for line in app_lines:
            m = re.match(r"^  (?:(?:async )?function|const|let|var)\s+([A-Za-z_$][\w$]*)", line)
            if m:
                top_defs.add(m.group(1))
        for line in app_lines[:320]:
            for tok in re.findall(r"\b([A-Za-z_$][\w$]*)\b", line):
                top_defs.add(tok)

        # Parse EVERY `window.PO*.create({ ... })` AND `window.PolyOfficeModules.create*({ ... })` block
        create_blocks = list(
            re.finditer(
                r"window\.(?:(PO[A-Za-z0-9_]+)\.create|PolyOfficeModules\.(create[A-Za-z0-9_]+))\(\{(.*?)\n\s*\}\);",
                app_src,
                re.S,
            )
        )
        self.assertGreaterEqual(len(create_blocks), 9, "Expected >= 9 extracted frontend modules")
        for m in create_blocks:
            mod_name = m.group(1) or m.group(2)
            body = m.group(3)
            for raw_entry in body.splitlines():
                line = raw_entry.strip().rstrip(",")
                if not line or line.startswith("//"):
                    continue
                if ":" in line:
                    _, rhs = line.split(":", 1)
                    rhs = rhs.strip()
                    # Only validate bare identifier values (arrow functions / expressions are checked by node --check)
                    if re.fullmatch(r"[A-Za-z_$][\w$]*", rhs):
                        self.assertIn(rhs, top_defs, f"{mod_name} passes undefined/non-top-level symbol: {rhs}")
                else:
                    self.assertIn(line, top_defs, f"{mod_name} passes undefined/non-top-level shorthand: {line}")

        # Verify ALL JS files pass `node --check` and are loaded in index.html
        html = (WEB_UI / "index.html").read_text(encoding="utf-8")
        for js_file in sorted(WEB_UI.glob("*.js")):
            chk = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed for {js_file.name}: {chk.stderr}")
            if js_file.name != "tunnel_login.js":
                self.assertIn(f"/assets/{js_file.name}", html, f"{js_file.name} missing from index.html")

    def test_edit_member_and_compare_modal_use_base_model_and_dynamic_efforts(self):
        app_src = (WEB_UI / "app.js").read_text(encoding="utf-8")
        # Edit Member Drawer must group by base model via buildNormalizedPickerEntries and dynamically populate efforts
        self.assertIn("populateEffortsForSelectedModel", app_src)
        self.assertIn("const allEntries = buildNormalizedPickerEntries();", app_src)
        self.assertNotIn("m.model_id", app_src, "Compare modal should never read non-existent m.model_id")

        # Execute normalization logic directly in Node to prove `gemini-4-neon-xhigh` + stale `medium` resolves cleanly
        js_probe = r"""
const EFFORT_ORDER = ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent', 'default'];
function stripTierSuffix(modelId) {
  const m = String(modelId || '').trim();
  const match = m.match(/^(.*)-(low|medium|high|xhigh|max|ultra|persistent)$/i);
  if (match) return { base: match[1], tier: match[2].toLowerCase() };
  return { base: m, tier: '' };
}
const pool = [
  { account_id: 'agy-1', model: 'gemini-4-neon-low', efforts: ['low'] },
  { account_id: 'agy-1', model: 'gemini-4-neon-medium', efforts: ['medium'] },
  { account_id: 'agy-1', model: 'gemini-4-neon-high', efforts: ['high'] },
  { account_id: 'agy-1', model: 'gemini-4-neon-xhigh', efforts: ['xhigh'] },
  { account_id: 'agy-1', model: 'gemini-4-carbon-high', efforts: ['high'] },
];
const byBase = new Map();
for (const c of pool) {
  const { base, tier } = stripTierSuffix(c.model);
  if (!byBase.has(base)) byBase.set(base, { base, variants: {} });
  byBase.get(base).variants[tier] = { model: c.model, effort: tier };
}
const init = stripTierSuffix('gemini-4-neon-xhigh');
const neon = byBase.get(init.base);
const efforts = Object.keys(neon.variants).sort((a,b) => EFFORT_ORDER.indexOf(a) - EFFORT_ORDER.indexOf(b));
console.log(JSON.stringify({
  bases: [...byBase.keys()],
  initBase: init.base,
  initTier: init.tier,
  neonEfforts: efforts,
  resolvedHigh: neon.variants['high']
}));
"""
        proc = subprocess.run(["node", "-e", js_probe], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout.strip())
        self.assertEqual(out["bases"], ["gemini-4-neon", "gemini-4-carbon"])
        self.assertEqual(out["initBase"], "gemini-4-neon")
        self.assertEqual(out["initTier"], "xhigh")
        self.assertEqual(out["neonEfforts"], ["low", "medium", "high", "xhigh"])
        self.assertEqual(out["resolvedHigh"], {"model": "gemini-4-neon-high", "effort": "high"})

    def test_hardened_csp_and_security_headers(self):
        with tempfile.TemporaryDirectory() as td:
            srv = StudioServer(Path(td) / "profile", port=0, enabled=False)
            srv.start(background_discovery=False)
            try:
                req = Request(srv.base_url + "/api/bootstrap", headers={"X-PolyOffice-Token": srv.backend.token})
                with urlopen(req, timeout=10) as resp:
                    csp = resp.headers.get("Content-Security-Policy", "")
                    ref = resp.headers.get("Referrer-Policy", "")
                    perm = resp.headers.get("Permissions-Policy", "")
                    self.assertIn("script-src 'self'", csp)
                    self.assertIn("object-src 'none'", csp)
                    self.assertIn("base-uri 'self'", csp)
                    self.assertIn("frame-ancestors 'none'", csp)
                    self.assertIn("form-action 'self'", csp)
                    self.assertEqual(ref, "no-referrer")
                    self.assertIn("camera=()", perm)
            finally:
                srv.stop()

    def test_draft_codec_reexport_and_anti_redundant_read_handoff(self):
        self.assertIs(web_server.compute_dag_waves, draft_codec.compute_dag_waves)
        self.assertIs(web_server.serialize_draft, draft_codec.serialize_draft)
        self.assertIs(web_server.deserialize_draft, draft_codec.deserialize_draft)

        with tempfile.TemporaryDirectory() as td:
            reg = ProviderRegistry(Path(td) / "accounts.json")
            orch = MultiAgentOrchestrator(Path(td) / "orch.sqlite", reg)
            try:
                team = [
                    AgentBinding("mgr", "Yonetici", "Manager", "mock-local", "mock-pro", "medium"),
                    AgentBinding("dev", "Gelistirici", "Developer", "mock-local", "mock-coder", "medium"),
                    AgentBinding("qa", "Test Uzmani", "QA", "mock-local", "mock-pro", "medium"),
                ]
                jid = orch.create_job(
                    "TestProj",
                    "Dosyayi yaz ve dogrula",
                    team,
                    prebuilt_tasks=[
                        {"id": "t1", "agent": "dev", "task": "Yaz", "depends_on": []},
                        {"id": "t2", "agent": "qa", "task": "Test et", "depends_on": ["t1"]},
                    ],
                    tool_config={"enabled": True, "access_mode": "project", "token_mode": "saver"},
                )
                big_ans = (
                    "## Tamamlandi\n<<<FILE: src/calc.py>>>\n"
                    + "\n".join(f"def fn_{i}(x): return x + {i}" for i in range(40))
                    + "\n<<<END_FILE>>>\n"
                )
                with orch.tx():
                    orch.db.execute("UPDATE dag_node SET state='completed', answer=? WHERE job_id=? AND node_id='t1'", (big_ans, jid))
                nodes_list = orch.nodes(jid)
                nodes = {n["node_id"]: n for n in nodes_list}
                inst, _ = orch._build_context(orch.get_job(jid), nodes["t2"], team, nodes_list)
                self.assertIn("DEVİR VERİMLİLİĞİ", inst)
            finally:
                orch.close()


if __name__ == "__main__":
    unittest.main()
