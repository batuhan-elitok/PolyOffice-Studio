"""Wave 1 Sprint 1 Suite (v2.18.0-dev.1):
1. Chat Fork (branching up to exact message ID) & Portable Markdown Export (`GET /api/chats/<id>/export`).
2. Unified Ctrl+K Search (`GET /api/search`) across projects, chats, Second Brain, skills & workspace files
   + strict LAN `allowed_projects` isolation.
3. Side-by-Side Parallel Model Compare (`POST /api/compare`) + Adopt Winner into Chat (`POST /api/chats/<id>/adopt-compare`).
4. Node.js unit test for modular `polyoffice/web_ui/palette.js` + HTTP `/assets/palette.js` serving verification.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice.web_server import StudioServer

REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_UI_DIR = REPO_ROOT / "polyoffice" / "web_ui"


def _http_req(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict | None = None,
) -> tuple[int, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=15) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        hmap = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        exc.close()
        return int(exc.code), hmap, raw


class TestV2180Wave1ForkExportSearchCompare(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2180-")
        self.base_dir = Path(self._tmp.name)
        self.server = StudioServer(self.base_dir, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.hdrs = {
            "X-PolyOffice-Token": self.server.backend.token,
            "Origin": self.server.base_url,
            "Content-Type": "application/json",
        }

    def tearDown(self):
        try:
            self.server.stop()
        finally:
            self._tmp.cleanup()

    def test_version_v2180(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 18, 0), msg=__version__)

    # 1) Chat Fork + Markdown Export
    def test_chat_fork_and_markdown_export(self):
        b = self.server.backend
        ch = b.create_chat({"project": "SUBÜ ASIC", "title": "Mimari Tartışması", "skills": ["unity-test-runner"]})
        m1 = b.memory.add_message(ch["id"], project="SUBÜ ASIC", role="user", content="İlk soru: SQLite mı Postgres mi?")
        m2 = b.memory.add_message(ch["id"], project="SUBÜ ASIC", role="assistant", content="PostgreSQL önerilir.", model="mock-pro", account_label="Mock")
        b.memory.add_message(ch["id"], project="SUBÜ ASIC", role="user", content="İkinci soru: bu kopyalanmamalı")
        b.memory.add_message(ch["id"], project="SUBÜ ASIC", role="assistant", content="İkinci yanıt", model="mock-pro")

        # Fork up to m2 -> new branch has exact first 2 messages & preserves skills, leaves original untouched
        st_f, _, raw_f = _http_req(
            f"{self.server.base_url}/api/chats/{ch['id']}/fork",
            method="POST",
            headers=self.hdrs,
            body={"project": "SUBÜ ASIC", "up_to_message_id": m2["id"], "title": "Postgres Dalı"},
        )
        self.assertEqual(st_f, 200)
        forked = json.loads(raw_f.decode("utf-8"))["chat"]
        self.assertNotEqual(forked["id"], ch["id"])
        self.assertEqual(forked["title"], "Postgres Dalı")
        self.assertEqual(len(forked["messages"]), 2)
        self.assertEqual(forked["messages"][0]["content"], m1["content"])
        self.assertEqual(forked["messages"][1]["meta"].get("forked_from"), ch["id"])
        self.assertEqual(len(b.get_chat(ch["id"], "SUBÜ ASIC")["messages"]), 4)

        # Export Markdown (both raw download and JSON mode)
        st_md, hdr_md, raw_md = _http_req(
            f"{self.server.base_url}/api/chats/{forked['id']}/export?project=SUB%C3%9C%20ASIC",
            headers=self.hdrs,
        )
        self.assertEqual(st_md, 200)
        self.assertIn("text/markdown", hdr_md.get("content-type", ""))
        md_txt = raw_md.decode("utf-8")
        self.assertIn("# Postgres Dalı", md_txt)
        self.assertIn("PostgreSQL önerilir.", md_txt)
        self.assertNotIn("bu kopyalanmamalı", md_txt)

    # 2) Unified Ctrl+K Search + LAN Project Scope Isolation
    def test_unified_search_and_lan_project_scope_isolation(self):
        b = self.server.backend
        b.office_actor.call(lambda o: (o.create_project("AlphaProj", 2), o.seed_base("AlphaProj")))
        b.office_actor.call(lambda o: (o.create_project("SecretProj", 2), o.seed_base("SecretProj")))
        ch_a = b.create_chat({"project": "AlphaProj", "title": "Quartz Engine Plan"})
        b.memory.add_message(ch_a["id"], project="AlphaProj", role="user", content="QuartzRenderer shader pipeline")
        ch_s = b.create_chat({"project": "SecretProj", "title": "Quartz Secret Plan"})
        b.memory.add_message(ch_s["id"], project="SecretProj", role="user", content="QuartzSecretPayload")
        b.brain.create_note(title="Quartz Bellek Notu", content="Quartz bellek optimizasyonu", scope="project", project="AlphaProj")
        b.brain.create_note(title="Quartz Gizli Proje Notu", content="QuartzSecretBrain", scope="project", project="SecretProj")
        b.workspace.create("AlphaProj", "quartz_core.py", directory=False)

        # Desktop unified search hits chat, brain note, and workspace file!
        st, _, raw = _http_req(
            f"{self.server.base_url}/api/search?q=Quartz&project=AlphaProj",
            headers=self.hdrs,
        )
        self.assertEqual(st, 200)
        res = json.loads(raw.decode("utf-8"))
        self.assertTrue(any(c["chat_id"] == ch_a["id"] for c in res["chats"]))
        self.assertTrue(any("Quartz Bellek Notu" in n["title"] for n in res["brain"]))
        self.assertTrue(any(f["path"] == "quartz_core.py" for f in res["files"]))

        # LAN phone scoped ONLY to AlphaProj MUST NOT see SecretProj in search or export!
        rst = self.server.remote.enable(port=0, tls=False)
        lan_base = f"http://127.0.0.1:{rst['port']}"
        code, _ = self.server.remote.create_pairing_code(ttl_sec=120, allowed_projects=["AlphaProj"])
        # Redeem pairing code manually without redirect
        class _NoRedir(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        op = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedir())
        try:
            op.open(urllib.request.Request(f"{lan_base}/?pair={code}"), timeout=5)
            ck = ""
        except urllib.error.HTTPError as e:
            ck = (e.headers.get("Set-Cookie") or "").split(";", 1)[0]
            e.close()
        lan_hdrs = {"Cookie": ck, "Origin": lan_base, "X-PolyOffice-Client": "studio-ui"}

        # Searching without project filter MUST filter out SecretProj completely
        st_l, _, raw_l = _http_req(f"{lan_base}/api/search?q=Quartz", headers=lan_hdrs)
        self.assertEqual(st_l, 200)
        l_res = json.loads(raw_l.decode("utf-8"))
        self.assertFalse(any(c["project"] == "SecretProj" for c in l_res["chats"]))
        self.assertFalse(any(n["project"] == "SecretProj" for n in l_res["brain"]))
        # Explicitly requesting SecretProj returns 403
        st_deny, _, _ = _http_req(f"{lan_base}/api/search?q=Quartz&project=SecretProj", headers=lan_hdrs)
        self.assertEqual(st_deny, 403)
        st_exp_deny, _, _ = _http_req(f"{lan_base}/api/chats/{ch_s['id']}/export", headers=lan_hdrs)
        self.assertEqual(st_exp_deny, 403)

    # 3) Side-by-Side Parallel Model Compare + Adopt Winner into Chat
    def test_parallel_model_compare_and_adopt_into_chat(self):
        b = self.server.backend
        ch = b.create_chat({"project": "SUBÜ ASIC", "title": "Karşılaştırma Testi"})
        st, _, raw = _http_req(
            f"{self.server.base_url}/api/compare",
            method="POST",
            headers=self.hdrs,
            body={
                "project": "SUBÜ ASIC",
                "prompt": "Kısa bir Python hash tablosu mimarisi öner.",
                "left": {"account_id": "mock-local", "model": "mock-pro", "effort": "medium"},
                "right": {"account_id": "mock-local", "model": "mock-coder", "effort": "low"},
                "use_brain": True,
                "token_mode": "saver",
            },
        )
        self.assertEqual(st, 200, raw.decode("utf-8", errors="replace"))
        cmp_res = json.loads(raw.decode("utf-8"))
        self.assertTrue(cmp_res["left"]["ok"])
        self.assertTrue(cmp_res["right"]["ok"])
        self.assertTrue(len(cmp_res["left"]["text"]) > 10)
        self.assertTrue(len(cmp_res["right"]["text"]) > 10)
        self.assertGreaterEqual(cmp_res["left"]["duration_ms"], 0)

        # Adopt Left winner cleanly into the active chat
        st_ad, _, raw_ad = _http_req(
            f"{self.server.base_url}/api/chats/{ch['id']}/adopt-compare",
            method="POST",
            headers=self.hdrs,
            body={
                "project": "SUBÜ ASIC",
                "prompt": cmp_res["prompt"],
                "answer": cmp_res["left"]["text"],
                "account_id": cmp_res["left"]["account_id"],
                "account_label": cmp_res["left"]["account_label"],
                "model": cmp_res["left"]["model"],
                "effort": cmp_res["left"]["effort"],
                "usage": cmp_res["left"]["usage"],
                "winner_side": "left",
                "compared_with": cmp_res["right"]["model"],
            },
        )
        self.assertEqual(st_ad, 200)
        adopted = json.loads(raw_ad.decode("utf-8"))
        msgs = adopted["chat"]["messages"]
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0]["role"], "user")
        self.assertEqual(msgs[1]["role"], "assistant")
        self.assertTrue(msgs[1]["meta"].get("adopted_from_compare"))
        self.assertEqual(msgs[1]["meta"].get("winner_side"), "left")

    # 4) Node.js palette.js Unit Tests + HTTP Asset Serving
    @unittest.skipUnless(shutil.which("node"), "Node.js not available on host")
    def test_palette_js_logic_and_asset_serving(self):
        pal_js = str((WEB_UI_DIR / "palette.js").resolve())
        script = r"""
const assert = require('assert');
const pal = require(process.argv[1]);
const cmds = [
  { title: 'Yan-Yana 2 Model Karşılaştır', subtitle: 'Arena', keywords: 'compare karsilastir' },
  { title: 'Yeni Sohbet Aç', subtitle: 'Chat', keywords: 'new chat' },
  { title: 'Tanılama Raporu', subtitle: 'DB', keywords: 'diagnostics' },
];
const f1 = pal.filterLocalCommands(cmds, 'arena');
assert.strictEqual(f1.length, 1);
assert(f1[0].title.includes('Karşılaştır'));
const flat = pal.flattenSearchResults({
  chats: [{ chat_id: 'c1', title: 'TestChat', project: 'P1', snippet: 'abc' }],
  brain: [{ id: 'n1', title: 'Note1', scope: 'global', snippet: 'xyz' }],
  files: [{ project: 'P1', path: 'main.py' }],
  skills: [{ id: 's1', name: 'qa-review', description: 'QA' }],
  projects: [{ name: 'P1' }],
}, false);
assert.strictEqual(flat.length, 5);
console.log('PALETTE_NODE_OK');
"""
        proc = subprocess.run(["node", "-e", script, pal_js], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("PALETTE_NODE_OK", proc.stdout)

        st, hdrs, raw = _http_req(f"{self.server.base_url}/assets/palette.js", headers=self.hdrs)
        self.assertEqual(st, 200)
        self.assertIn("javascript", hdrs.get("content-type", ""))
        self.assertIn(b"PolyOfficePalette", raw)


if __name__ == "__main__":
    unittest.main()
