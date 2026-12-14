"""End-to-end tests for the standalone shareable Second Brain ZIP package.

Verifies:
1. ZIP contains ONLY the 4 pure-Python Second Brain runtime files + installer/docs (zero personal data, zero Studio code).
2. 1-click `install.py` safely merges into pre-existing Codex (`config.toml` + `AGENTS.md`) and
   Antigravity (`mcp_config.json` + `GEMINI.md`) configs without losing existing servers/settings.
3. Deleting the extracted ZIP folder afterwards does NOT break installed MCP servers.
4. Real cross-tool sync: a preference captured via Codex (`--codex`) stdio MCP is immediately
   searchable via Antigravity stdio MCP on the shared vault.
5. Idempotent reinstall + clean `--uninstall` that removes only our MCP entries/rules while keeping vault notes safe.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_standalone_second_brain import PACKAGE_FOLDER, build_standalone_zip


def _mcp_exchange(cmd: list[str], env: dict[str, str], cwd: Path, messages: list[dict]) -> dict[int, dict]:
    payload = ("\n".join(json.dumps(m) for m in messages) + "\n").encode("utf-8")
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    proc = subprocess.run(cmd, input=payload, capture_output=True, timeout=15, env=env, cwd=str(cwd), **kwargs)
    if proc.returncode != 0:
        raise AssertionError(f"MCP exit {proc.returncode}: {proc.stderr.decode('utf-8', errors='replace')}")
    out = {}
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict) and "id" in obj:
            out[int(obj["id"])] = obj
    return out


class TestStandaloneSecondBrainPackage(unittest.TestCase):
    def test_build_install_cross_sync_and_uninstall(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            zip_path = build_standalone_zip(root / "PolyOffice-Second-Brain-Standalone.zip")
            self.assertTrue(zip_path.is_file())

            # 1. Verify clean contents and zero personal/Studio leakage
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = sorted(zf.namelist())
                expected = sorted(
                    [
                        f"{PACKAGE_FOLDER}/AGENTS.md",
                        f"{PACKAGE_FOLDER}/KALDIR.bat",
                        f"{PACKAGE_FOLDER}/KURULUM.bat",
                        f"{PACKAGE_FOLDER}/README.md",
                        f"{PACKAGE_FOLDER}/install.py",
                        f"{PACKAGE_FOLDER}/polyoffice/__init__.py",
                        f"{PACKAGE_FOLDER}/polyoffice/brain_mcp_server.py",
                        f"{PACKAGE_FOLDER}/polyoffice/data_guard.py",
                        f"{PACKAGE_FOLDER}/polyoffice/second_brain.py",
                    ]
                )
                self.assertEqual(names, expected)
                for n in names:
                    txt = zf.read(n).decode("utf-8", errors="replace").lower()
                    for secret_marker in ("batuhanelitok", "16avatar2525", "subu-asic", "second_brain\\20_areas"):
                        self.assertNotIn(secret_marker, txt, f"Personal data leaked into {n}")

                extract_dir = root / "extracted"
                zf.extractall(extract_dir)

            pkg_dir = extract_dir / PACKAGE_FOLDER
            installer = pkg_dir / "install.py"

            # 2. Seed realistic pre-existing Codex & Antigravity user configs
            fake_home = root / "friend_home"
            (fake_home / ".codex").mkdir(parents=True)
            (fake_home / ".gemini" / "config").mkdir(parents=True)
            codex_cfg = fake_home / ".codex" / "config.toml"
            codex_agents = fake_home / ".codex" / "AGENTS.md"
            agy_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
            agy_rules = fake_home / ".gemini" / "GEMINI.md"

            codex_cfg.write_text(
                'model = "gpt-5"\n\n[mcp_servers.node_repl]\ncommand = "node.exe"\nargs = []\n',
                encoding="utf-8",
            )
            codex_agents.write_text("# Friend custom rules\n- Keep functions short.\n", encoding="utf-8")
            agy_cfg.write_text(
                json.dumps({"mcpServers": {"existing-tool": {"command": "echo", "args": ["ok"]}}}, indent=2),
                encoding="utf-8",
            )
            agy_rules.write_text("---\ndescription: Custom\n---\n\n# Existing Rule\n- Prefer TypeScript.\n", encoding="utf-8")

            install_dir = root / "installed_app"
            run_kwargs: dict = {}
            if os.name == "nt":
                run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

            # 3. Run 1-click installer
            res = subprocess.run(
                [
                    sys.executable,
                    str(installer),
                    "--target",
                    "all",
                    "--home-dir",
                    str(fake_home),
                    "--install-dir",
                    str(install_dir),
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                **run_kwargs,
            )
            self.assertEqual(res.returncode, 0, f"Install failed: {res.stderr}\n{res.stdout}")
            data = json.loads(res.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue(data["verified"]["codex"]["ok"])
            self.assertTrue(data["verified"]["antigravity"]["ok"])
            self.assertTrue(Path(data["vault"]["vault_dir"]).joinpath("index.sqlite").is_file())

            # Re-run installer to confirm idempotency (no duplicate TOML keys or markdown blocks)
            res2 = subprocess.run(
                [
                    sys.executable,
                    str(installer),
                    "--target",
                    "all",
                    "--home-dir",
                    str(fake_home),
                    "--install-dir",
                    str(install_dir),
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                **run_kwargs,
            )
            self.assertEqual(res2.returncode, 0, res2.stderr)

            # Validate Codex TOML & preserved settings
            toml_text = codex_cfg.read_text(encoding="utf-8")
            self.assertEqual(toml_text.count("[mcp_servers.polyoffice_brain]"), 1)
            if tomllib is not None:
                parsed_toml = tomllib.loads(toml_text)
                self.assertEqual(parsed_toml["model"], "gpt-5")
                self.assertIn("node_repl", parsed_toml["mcp_servers"])
                self.assertIn("polyoffice_brain", parsed_toml["mcp_servers"])
                codex_mcp = parsed_toml["mcp_servers"]["polyoffice_brain"]
            else:
                codex_mcp = None

            # Validate Antigravity JSON & preserved settings
            agy_parsed = json.loads(agy_cfg.read_text(encoding="utf-8"))
            self.assertIn("existing-tool", agy_parsed["mcpServers"])
            self.assertIn("polyoffice-second-brain", agy_parsed["mcpServers"])
            agy_mcp = agy_parsed["mcpServers"]["polyoffice-second-brain"]

            self.assertIn("Keep functions short.", codex_agents.read_text(encoding="utf-8"))
            self.assertIn("Prefer TypeScript.", agy_rules.read_text(encoding="utf-8"))
            self.assertEqual(codex_agents.read_text(encoding="utf-8").count("POLYOFFICE-SECOND-BRAIN:START"), 1)
            self.assertEqual(agy_rules.read_text(encoding="utf-8").count("POLYOFFICE-SECOND-BRAIN:START"), 1)

            # 4. Delete extracted ZIP folder completely, then verify live Codex -> Antigravity memory sync!
            installer_copy = root / "install_copy.py"
            shutil.copy2(installer, installer_copy)
            shutil.rmtree(extract_dir)
            self.assertFalse(extract_dir.exists())

            friend_proj = root / "SampleGame"
            friend_proj.mkdir()

            # Capture a global preference via Codex MCP config
            assert codex_mcp is not None
            codex_env = {**os.environ, **codex_mcp["env"]}
            codex_out = _mcp_exchange(
                [codex_mcp["command"], *codex_mcp["args"]],
                codex_env,
                friend_proj,
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_capture",
                            "arguments": {
                                "scope": "global",
                                "user_message": "Koyu minimalist arayüz ve kısa maddeli teknik yanıtları tercih ediyorum.",
                            },
                        },
                    },
                ],
            )
            cap_res = json.loads(codex_out[2]["result"]["content"][0]["text"])
            self.assertGreaterEqual(int(cap_res.get("captured", 0)) + int(cap_res.get("updated", 0)), 1)

            # Immediately read it back via Antigravity MCP config!
            agy_env = {**os.environ, **agy_mcp["env"]}
            agy_out = _mcp_exchange(
                [agy_mcp["command"], *agy_mcp["args"]],
                agy_env,
                friend_proj,
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "brain_search",
                            "arguments": {"query": "minimalist"},
                        },
                    },
                ],
            )
            search_res = json.loads(agy_out[2]["result"]["content"][0]["text"])
            self.assertGreaterEqual(int(search_res.get("count", 0)), 1)
            self.assertIn("minimalist", json.dumps(search_res, ensure_ascii=False).lower())

            # 5. Clean uninstall preserves pre-existing configs AND saved vault notes
            un_res = subprocess.run(
                [
                    sys.executable,
                    str(installer_copy),
                    "--uninstall",
                    "--target",
                    "all",
                    "--home-dir",
                    str(fake_home),
                    "--json",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                **run_kwargs,
            )
            self.assertEqual(un_res.returncode, 0, un_res.stderr)
            if tomllib is not None:
                after_toml = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
                self.assertEqual(after_toml["model"], "gpt-5")
                self.assertIn("node_repl", after_toml["mcp_servers"])
                self.assertNotIn("polyoffice_brain", after_toml["mcp_servers"])
            after_agy = json.loads(agy_cfg.read_text(encoding="utf-8"))
            self.assertIn("existing-tool", after_agy["mcpServers"])
            self.assertNotIn("polyoffice-second-brain", after_agy["mcpServers"])
            self.assertIn("Keep functions short.", codex_agents.read_text(encoding="utf-8"))
            self.assertNotIn("POLYOFFICE-SECOND-BRAIN:START", codex_agents.read_text(encoding="utf-8"))
            self.assertIn("Prefer TypeScript.", agy_rules.read_text(encoding="utf-8"))
            self.assertNotIn("POLYOFFICE-SECOND-BRAIN:START", agy_rules.read_text(encoding="utf-8"))
            # Vault markdown notes must still exist untouched
            md_files = list(Path(data["vault"]["vault_dir"]).rglob("*.md"))
            self.assertGreaterEqual(len(md_files), 1)


if __name__ == "__main__":
    unittest.main()
