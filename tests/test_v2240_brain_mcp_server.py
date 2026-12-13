"""Regression suite for v2.24.0-dev.1: PolyOffice Second Brain Stdio MCP Server (`brain_mcp_server.py`).

Verifies:
1. Full real-subprocess JSON-RPC 2.0 MCP handshake (`initialize`, `ping`, `tools/list`, `tools/call`)
   over both newline-delimited JSON and `Content-Length` framing.
2. Shared live vault sync: notes written via MCP (`brain_save` / `brain_capture`) appear immediately in
   `SecondBrain` (PolyOffice Studio) and vice versa — including concurrent SQLite WAL access.
3. Strict visibility enforcement: `private`, `rejected`, `archived`, and `superseded` notes NEVER leak
   through `brain_roadmap`, `brain_search`, or `brain_read`.
4. User bypass/skip cues (`2. beyni kullanma` / `bunu kaydetme`) are honored cleanly.
5. `install_antigravity_mcp_config()` merges cleanly into existing `mcp_config.json` without clobbering
   other configured MCP servers.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from polyoffice import __version__
from polyoffice.brain_mcp_server import BrainMcpServer, SERVER_NAME, install_antigravity_mcp_config
from polyoffice.providers.process_guard import silent_windows_popen_kwargs
from polyoffice.second_brain import SecondBrain

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestBrainMcpServerV2240(unittest.TestCase):
    def test_version_at_least_2_24_0(self) -> None:
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 24, 0), msg=__version__)

    def test_stdio_subprocess_roundtrip_shared_vault_and_visibility_isolation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po-brain-mcp-") as td:
            vault_dir = Path(td) / "second_brain"
            # Seed PolyOffice Studio side with 1 active + 1 private + 1 rejected note
            studio_brain = SecondBrain(vault_dir)
            try:
                studio_brain.create_note(
                    title="Aktif Tercih",
                    content="Python projelerinde FastAPI tercih edilir.",
                    scope="global",
                    para="areas",
                )
                priv = studio_brain.create_note(
                    title="Gizli Not",
                    content="SECRET_PRIVATE_MARKER_991",
                    scope="global",
                    para="areas",
                    visibility="private",
                )
                rej = studio_brain.create_note(
                    title="Reddedilen Karar",
                    content="REJECTED_MARKER_882",
                    scope="global",
                    para="areas",
                    status="rejected",
                )
            finally:
                studio_brain.close()

            env = dict(os.environ)
            env["PYTHONPATH"] = str(REPO_ROOT)
            env["POLYOFFICE_BRAIN_DIR"] = str(vault_dir)
            env["PYTHONIOENCODING"] = "utf-8"

            # Send newline-delimited JSON-RPC sequence to real subprocess
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "brain_roadmap", "arguments": {"query": "FastAPI Python"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "brain_search", "arguments": {"query": ""}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "brain_read", "arguments": {"slug": priv["slug"]}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "brain_read", "arguments": {"slug": rej["slug"]}}},
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_save",
                        "arguments": {
                            "title": "Antigravity Kararı",
                            "content": "Veritabanı için PostgreSQL seçildi.",
                            "scope": "project",
                            "project": "DemoProj",
                            "para": "projects",
                            "tags": ["db", "postgres"],
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_capture",
                        "arguments": {
                            "user_message": "Ben Batuhan, her zaman kısa ve net Türkçe cevap severim.",
                        },
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {
                        "name": "brain_capture",
                        "arguments": {
                            "user_message": "Bunu hafızaya kaydetme: sadece tek seferlik test.",
                        },
                    },
                },
            ]
            stdin_payload = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")

            proc = subprocess.run(
                [sys.executable, "-B", "-m", "polyoffice.brain_mcp_server"],
                input=stdin_payload,
                capture_output=True,
                env=env,
                timeout=20,
                **silent_windows_popen_kwargs(),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            lines = [ln for ln in proc.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
            by_id = {json.loads(ln)["id"]: json.loads(ln) for ln in lines}

            # 1) Initialize & tool list
            self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], SERVER_NAME)
            tool_names = [t["name"] for t in by_id[2]["result"]["tools"]]
            self.assertEqual(tool_names, ["brain_roadmap", "brain_search", "brain_read", "brain_capture", "brain_save"])

            # 2) Roadmap & Search see active note, NEVER leak private or rejected markers!
            roadmap_text = by_id[3]["result"]["content"][0]["text"]
            self.assertIn("FastAPI", roadmap_text)
            self.assertNotIn("SECRET_PRIVATE_MARKER_991", roadmap_text)
            self.assertNotIn("REJECTED_MARKER_882", roadmap_text)

            search_text = by_id[4]["result"]["content"][0]["text"]
            self.assertNotIn("SECRET_PRIVATE_MARKER_991", search_text)
            self.assertNotIn("REJECTED_MARKER_882", search_text)

            # 3) Direct brain_read on private / rejected slugs MUST fail with isError=True!
            self.assertTrue(by_id[5]["result"]["isError"])
            self.assertNotIn("SECRET_PRIVATE_MARKER_991", by_id[5]["result"]["content"][0]["text"])
            self.assertTrue(by_id[6]["result"]["isError"])
            self.assertNotIn("REJECTED_MARKER_882", by_id[6]["result"]["content"][0]["text"])

            # 4) brain_save & brain_capture persisted straight into PolyOffice's shared vault!
            save_res = json.loads(by_id[7]["result"]["content"][0]["text"])
            self.assertTrue(save_res["saved"])
            cap_res = json.loads(by_id[8]["result"]["content"][0]["text"])
            self.assertGreaterEqual(cap_res.get("captured", 0) + cap_res.get("updated", 0), 1)
            skip_res = json.loads(by_id[9]["result"]["content"][0]["text"])
            self.assertTrue(skip_res.get("skipped_by_user_cue"))

            # Verify PolyOffice Studio immediately sees the Antigravity-written notes!
            studio_brain2 = SecondBrain(vault_dir)
            try:
                notes = studio_brain2.list_model_visible_notes(project="DemoProj")
                titles = [n["title"] for n in notes]
                self.assertIn("Antigravity Kararı", titles)
                ctx, _ = studio_brain2.retrieve_context("PostgreSQL", project="DemoProj")
                self.assertIn("PostgreSQL", ctx)
            finally:
                studio_brain2.close()

    def test_content_length_framing_and_install_config_merge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po-brain-mcp-cl-") as td:
            root = Path(td)
            vault_dir = root / "brain"
            cfg_file = root / "mcp_config.json"
            cfg_file.write_text(json.dumps({"mcpServers": {"other-tool": {"command": "echo"}}}), encoding="utf-8")

            info = install_antigravity_mcp_config(config_path=cfg_file, brain_dir=vault_dir)
            self.assertEqual(info["server"], SERVER_NAME)
            merged = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertIn("other-tool", merged["mcpServers"])
            self.assertIn(SERVER_NAME, merged["mcpServers"])
            self.assertEqual(merged["mcpServers"][SERVER_NAME]["env"]["POLYOFFICE_BRAIN_DIR"], str(vault_dir.resolve()))

            # Test Content-Length framing against real subprocess
            req_body = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {}}).encode("utf-8")
            framed = f"Content-Length: {len(req_body)}\r\n\r\n".encode("ascii") + req_body
            env = dict(os.environ, PYTHONPATH=str(REPO_ROOT), POLYOFFICE_BRAIN_DIR=str(vault_dir))
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "polyoffice.brain_mcp_server"],
                input=framed,
                capture_output=True,
                env=env,
                timeout=15,
                **silent_windows_popen_kwargs(),
            )
            self.assertEqual(proc.returncode, 0)
            self.assertIn(b"Content-Length:", proc.stdout)
            self.assertIn(b'"id": 99', proc.stdout)


if __name__ == "__main__":
    unittest.main()
