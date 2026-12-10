"""Tests for v1.9.0-dev.1 (Faz 1):
1. Safe Allowlisted Command & Test Runner (`cmd_run`) + security blocklist
2. Built-in Read-Only Git Awareness (`git_status`, `git_diff`, `git_log` + Observer snapshot)
3. Secure Chat & Agent File/Image Attachments (`AttachmentStore`, HTTP upload/serve, multimodal payloads)
"""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from polyoffice import __version__
from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.attachments import AttachmentStore, MAX_IMAGE_BYTES
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.process_guard import silent_windows_popen_kwargs
from polyoffice.providers.api_adapters import (
    AnthropicApiAdapter,
    GeminiApiAdapter,
    OpenAiApiAdapter,
    OpenAiCompatAdapter,
)
from polyoffice.providers.base import TurnRequest
from polyoffice.providers.ollama_adapter import OllamaLocalAdapter
from polyoffice.safe_cmd_tool import run_git_readonly, validate_safe_command
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend, StudioServer
from polyoffice.workspace import Workspace


# Minimal valid 1x1 transparent PNG
VALID_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _DummyResp:
    def __init__(self, body: bytes, content_type: str = "text/event-stream"):
        self._buf = io.BytesIO(body)
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def readline(self, *args):
        return self._buf.readline(*args)

    def read(self, *args):
        return self._buf.read(*args)


class TestSafeCmdAndGit(unittest.TestCase):
    def test_version_bumped(self):
        self.assertTrue(__version__.startswith(("1.9.", "2.")), msg=__version__)

    def test_validate_safe_command_allows_expected_and_blocks_dangerous(self):
        # Allowed commands
        argv_py = validate_safe_command("python -B -m unittest discover")
        self.assertIn("-m", argv_py)
        self.assertIn("unittest", argv_py)

        argv_pyc = validate_safe_command("python -m py_compile app.py")
        self.assertIn("py_compile", argv_pyc)

        if shutil.which("git"):
            argv_git = validate_safe_command("git status --short --branch")
            self.assertEqual(argv_git[1], "status")

        if shutil.which("node"):
            argv_node = validate_safe_command("node --check app.js")
            self.assertEqual(argv_node[1], "--check")

        # Strictly blocked commands
        blocked = [
            "powershell -Command Get-Process",
            "cmd /c dir",
            "rm -rf /tmp/x",
            "curl https://example.com",
            "python -c \"print('hi')\"",
            "node -e \"console.log(1)\"",
            "npm install left-pad",
            "git push origin master",
            "git reset --hard HEAD~1",
            "git branch -D main",
            "git -c core.sshCommand=evil status",
            "python -m unittest && echo pwned",
            "python -m unittest | more",
            "python -m black .",
        ]
        for bad in blocked:
            with self.assertRaises((PermissionError, ValueError), msg=f"Should have blocked: {bad}"):
                validate_safe_command(bad)

    def test_agent_cmd_run_in_workspace_and_out_of_bounds_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = Workspace(base / "workspaces", lambda p: p == "Demo")
            pc_fs = PCFilesystemGuard(base, workspace_base=ws.base)
            brain = SecondBrain(base / "brain")
            try:
                tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
                # Write a clean Python module + passing unit test via ws_write
                ok1, _, _ = tools.execute(
                    "ws_write",
                    {"path": "calc.py", "content": "def add(a, b):\n    return a + b\n"},
                    project="Demo",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertTrue(ok1)
                ok2, _, _ = tools.execute(
                    "ws_write",
                    {
                        "path": "test_calc.py",
                        "content": (
                            "import unittest\n"
                            "from calc import add\n"
                            "class T(unittest.TestCase):\n"
                            "    def test_add(self):\n"
                            "        self.assertEqual(add(2, 3), 5)\n"
                        ),
                    },
                    project="Demo",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                )
                self.assertTrue(ok2)

                # Run unittest via cmd_run inside workspace (requires explicit allow_cmd=True + OS isolation)
                from polyoffice.safe_cmd_tool import probe_cmd_isolation

                ok_run, res_run, _ = tools.execute(
                    "cmd_run",
                    {"command": "python -B -m unittest -v test_calc.py", "cwd": "workspace"},
                    project="Demo",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                    allow_cmd=True,
                )
                if probe_cmd_isolation()["available"]:
                    self.assertTrue(ok_run, msg=res_run)
                    self.assertTrue(res_run.get("isolated"), msg=res_run)
                    self.assertEqual(res_run["returncode"], 0)
                    self.assertIn("OK", res_run["stderr"] + res_run["stdout"])
                    audits = pc_fs.list_audit()
                    self.assertTrue(any(a["tool"] == "cmd_run" and a["status"] == "ok" for a in audits))
                else:
                    # Fail-closed when OS sandbox driver is absent on host (e.g. CI runner)
                    self.assertFalse(ok_run)
                    self.assertEqual(res_run.get("isolation_backend"), "unavailable")

                # Out-of-bounds cwd must fail cleanly
                outside = Path(td).parent
                ok_bad, res_bad, _ = tools.execute(
                    "cmd_run",
                    {"command": "python --version", "cwd": str(outside)},
                    project="Demo",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                    allow_cmd=True,
                )
                self.assertFalse(ok_bad)
                self.assertIn("error", res_bad)
            finally:
                brain.close()
                pc_fs.close()

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_agent_git_readonly_and_observer_git_summary(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "app"
            repo = Path(td) / "sample_repo"
            repo.mkdir(parents=True)
            git_env = {
                **os.environ,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
            }
            win_kw = silent_windows_popen_kwargs() if os.name == "nt" else {}
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            subprocess.run(["git", "config", "user.email", "qa@example.com"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            subprocess.run(["git", "config", "user.name", "QA Bot"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            (repo / "hello.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "hello.py"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo, env=git_env, check=True, capture_output=True, **win_kw)
            (repo / "hello.py").write_text("x = 2\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                backend.pc_fs.add_root(str(repo), label="SampleRepo", read_only=True)
                ok_st, res_st, _ = backend.agent_tools.execute(
                    "git_status", {"path": str(repo)}, project="SUBÜ ASIC", run_id="r1", model="mock-coder", account_label="Mock"
                )
                self.assertTrue(ok_st, msg=res_st)
                self.assertIn("hello.py", res_st["stdout"])

                ok_df, res_df, _ = backend.agent_tools.execute(
                    "git_diff", {"path": str(repo), "file": "hello.py"}, project="SUBÜ ASIC", run_id="r1", model="mock-coder", account_label="Mock"
                )
                self.assertTrue(ok_df, msg=res_df)
                self.assertIn("-x = 1", res_df["stdout"])
                self.assertIn("+x = 2", res_df["stdout"])

                ok_lg, res_lg, _ = backend.agent_tools.execute(
                    "git_log", {"path": str(repo), "limit": 5}, project="SUBÜ ASIC", run_id="r1", model="mock-coder", account_label="Mock"
                )
                self.assertTrue(ok_lg, msg=res_lg)
                self.assertIn("initial commit", res_lg["stdout"])

                # Observer snapshot includes Git summary ONLY when include_files=True
                snap_with = backend._build_observer_project_snapshot("SUBÜ ASIC", include_files=True, use_brain=False)
                self.assertIn("Git Durumu (Salt Okunur)", snap_with)
                self.assertIn("SampleRepo", snap_with)
                self.assertIn("1 değişiklik", snap_with)

                snap_without = backend._build_observer_project_snapshot("SUBÜ ASIC", include_files=False, use_brain=False)
                self.assertNotIn("Git Durumu (Salt Okunur)", snap_without)
                self.assertNotIn("SampleRepo", snap_without)

                # Non-readonly git subcommand blocked
                with self.assertRaises(PermissionError):
                    run_git_readonly(repo, "push")
            finally:
                backend.close()


class TestAttachmentsAndMultimodal(unittest.TestCase):
    def test_attachment_store_validation_and_scoping(self):
        with tempfile.TemporaryDirectory() as td:
            store = AttachmentStore(Path(td))
            # 1. Valid PNG via data URL
            data_url = "data:image/png;base64," + base64.b64encode(VALID_PNG_BYTES).decode("ascii")
            img_meta = store.save_upload(project="ProjA", filename="screen.png", data_b64=data_url)
            self.assertEqual(img_meta["kind"], "image")
            self.assertEqual(img_meta["mime"], "image/png")
            self.assertTrue(img_meta["url"].startswith("/api/attachments/att-"))

            # 2. Valid UTF-8 Python snippet
            py_b64 = base64.b64encode(b"def hello():\n    return 'world'\n").decode("ascii")
            txt_meta = store.save_upload(project="ProjA", filename="helper.py", data_b64=py_b64)
            self.assertEqual(txt_meta["kind"], "text")

            # 3. Spoofed PNG (binary junk with null bytes) rejected
            fake_b64 = base64.b64encode(b"\x00\x01\x02\x03not-a-png-at-all").decode("ascii")
            with self.assertRaises(ValueError):
                store.save_upload(project="ProjA", filename="fake.png", data_b64=fake_b64)

            # 4. Disallowed extension (.exe) rejected
            exe_b64 = base64.b64encode(b"echo hi").decode("ascii")
            with self.assertRaises(ValueError):
                store.save_upload(project="ProjA", filename="dropper.exe", data_b64=exe_b64)

            # 5. Credential inside text attachment rejected
            secret_b64 = base64.b64encode(b"OPENAI_API_KEY = 'sk-proj-1234567890abcdef1234567890abcdef'\n").decode("ascii")
            with self.assertRaises(ValueError):
                store.save_upload(project="ProjA", filename="config.py", data_b64=secret_b64)

            # 6. Resolve for ProjA returns both; ProjB returns empty (cross-project isolation)
            pub_a, block_a, imgs_a = store.resolve_for_turn([img_meta["id"], txt_meta["id"]], project="ProjA")
            self.assertEqual(len(pub_a), 2)
            self.assertEqual(len(imgs_a), 1)
            self.assertIn("def hello():", block_a)
            self.assertIn("screen.png", block_a)

            pub_b, block_b, imgs_b = store.resolve_for_turn([img_meta["id"], txt_meta["id"]], project="ProjB")
            self.assertEqual(pub_b, [])
            self.assertEqual(block_b, "")
            self.assertEqual(imgs_b, ())

    def test_http_upload_authenticated_serve_and_chat_turn(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                tok = server.backend.token
                base = server.base_url

                def post_json(path: str, payload: dict) -> dict:
                    req = Request(
                        base + path,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-PolyOffice-Token": tok},
                        method="POST",
                    )
                    with urlopen(req, timeout=10) as r:
                        return json.loads(r.read().decode("utf-8"))

                # Upload PNG & .py file
                up_img = post_json(
                    "/api/attachments/upload",
                    {
                        "project": "SUBÜ ASIC",
                        "filename": "shot.png",
                        "data_b64": "data:image/png;base64," + base64.b64encode(VALID_PNG_BYTES).decode("ascii"),
                    },
                )
                att_img = up_img["attachment"]
                self.assertEqual(att_img["kind"], "image")

                up_py = post_json(
                    "/api/attachments/upload",
                    {
                        "project": "SUBÜ ASIC",
                        "filename": "notes.py",
                        "data_b64": base64.b64encode(b"VALUE = 42\n").decode("ascii"),
                    },
                )
                att_py = up_py["attachment"]

                # Unauthenticated GET must fail with 401
                with self.assertRaises(HTTPError) as ctx_err:
                    urlopen(base + att_img["url"], timeout=5)
                self.assertEqual(ctx_err.exception.code, 401)

                # Authenticated GET returns exact PNG bytes + nosniff
                req_get = Request(base + att_img["url"], headers={"X-PolyOffice-Token": tok})
                with urlopen(req_get, timeout=5) as r:
                    self.assertEqual(r.read(), VALID_PNG_BYTES)
                    self.assertEqual(r.headers.get("Content-Type"), "image/png")
                    self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")

                # Send chat message with attachments and verify TurnRequest receives image & text
                chat = post_json("/api/chats", {"project": "SUBÜ ASIC", "title": "Attach QA", "mode": "chat"})["chat"]
                captured: list[TurnRequest] = []
                orig_exec = server.backend.registry.execute_turn

                def spy_exec(request, *args, **kwargs):
                    captured.append(request)
                    return orig_exec(request, *args, **kwargs)

                with patch.object(server.backend.registry, "execute_turn", side_effect=spy_exec):
                    sent = post_json(
                        f"/api/chats/{chat['id']}/send",
                        {
                            "project": "SUBÜ ASIC",
                            "content": "Ekli görseli ve kodu incele",
                            "attachments": [att_img["id"], att_py["id"]],
                            "account_id": "mock-local",
                            "model": "mock-coder",
                            "effort": "medium",
                            "confirmed": True,
                        },
                    )
                    self.assertEqual(len(sent["user_message"]["meta"]["attachments"]), 2)
                    deadline = time.monotonic() + 5.0
                    while not captured and time.monotonic() < deadline:
                        time.sleep(0.05)

                self.assertEqual(len(captured), 1)
                self.assertEqual(len(captured[0].attachments), 1)
                self.assertEqual(captured[0].attachments[0]["mime"], "image/png")
                self.assertIn("VALUE = 42", captured[0].prompt)
            finally:
                server.stop()

    def test_multimodal_payload_formatting_across_all_api_and_ollama_adapters(self):
        img_b64 = base64.b64encode(VALID_PNG_BYTES).decode("ascii")
        att = ({"id": "att-1", "name": "s.png", "mime": "image/png", "data_b64": img_b64},)
        req = TurnRequest(
            account_id="acc",
            model="test-model",
            instruction="Be helpful",
            prompt="What is in this image?",
            attachments=att,
        )

        # 1. Gemini API
        seen_gem: list[dict] = []

        class _Opener:
            def __init__(self, sink: list[dict], sse_bytes: bytes):
                self.sink = sink
                self.sse = sse_bytes

            def open(self, r: Request, timeout=30):
                self.sink.append(json.loads(r.data.decode("utf-8")))
                return _DummyResp(self.sse)

        gem_sse = b'data: {"candidates":[{"content":{"parts":[{"text":"ok"}]},"finishReason":"STOP"}]}\n\n'
        gem = GeminiApiAdapter(opener=_Opener(seen_gem, gem_sse))
        gem_prof = AccountProfile(id="g1", label="Gem", kind=ProviderKind.GEMINI_API, billing_mode=BillingMode.API_BUDGETED)
        gem.run_turn(gem_prof, req, secret="dummy-key")
        parts = seen_gem[0]["contents"][0]["parts"]
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "image/png")
        self.assertEqual(parts[1]["inline_data"]["data"], img_b64)

        # 2. Anthropic API
        seen_ant: list[dict] = []
        ant_sse = (
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"ok"}}\n\n'
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
        )
        ant = AnthropicApiAdapter(opener=_Opener(seen_ant, ant_sse))
        ant_prof = AccountProfile(id="a1", label="Ant", kind=ProviderKind.ANTHROPIC_API, billing_mode=BillingMode.API_BUDGETED)
        ant.run_turn(ant_prof, req, secret="dummy-key")
        ant_content = seen_ant[0]["messages"][0]["content"]
        self.assertEqual(ant_content[0]["type"], "image")
        self.assertEqual(ant_content[0]["source"]["data"], img_b64)
        self.assertEqual(ant_content[1]["type"], "text")

        # 3. OpenAI Responses API
        seen_oai: list[dict] = []
        oai_sse = (
            b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"ok"}\n\n'
            b'event: response.completed\ndata: {"type":"response.completed","response":{"id":"r1","status":"completed","usage":{"input_tokens":5,"output_tokens":2}}}\n\n'
        )
        oai = OpenAiApiAdapter(opener=_Opener(seen_oai, oai_sse))
        oai_prof = AccountProfile(id="o1", label="OAI", kind=ProviderKind.OPENAI_API, billing_mode=BillingMode.API_BUDGETED)
        oai.run_turn(oai_prof, req, secret="dummy-key")
        oai_content = seen_oai[0]["input"][0]["content"]
        self.assertEqual(oai_content[0]["type"], "input_text")
        self.assertEqual(oai_content[1]["type"], "input_image")
        self.assertTrue(oai_content[1]["image_url"].startswith("data:image/png;base64,"))

        # 4. OpenAI-Compat API
        seen_cmp: list[dict] = []
        cmp_sse = b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        cmp_ad = OpenAiCompatAdapter(opener=_Opener(seen_cmp, cmp_sse))
        cmp_prof = AccountProfile(
            id="c1",
            label="Cmp",
            kind=ProviderKind.OPENAI_COMPAT,
            billing_mode=BillingMode.LOCAL_ZERO_COST,
            base_url="http://127.0.0.1:1234/v1",
        )
        cmp_ad.run_turn(cmp_prof, req, secret=None)
        cmp_user = [m for m in seen_cmp[0]["messages"] if m["role"] == "user"][0]["content"]
        self.assertEqual(cmp_user[0]["type"], "text")
        self.assertEqual(cmp_user[1]["type"], "image_url")
        self.assertTrue(cmp_user[1]["image_url"]["url"].startswith("data:image/png;base64,"))

        # 5. Ollama Local Adapter
        seen_oll: list[dict] = []

        class _FakeConn:
            sock = None

            def __init__(self, *args, **kwargs):
                pass

            def connect(self):
                pass

            def request(self, method, path, body=None, headers=None):
                seen_oll.append(json.loads(body.decode("utf-8")))

            def getresponse(self):
                line = json.dumps({"model": "llava:latest", "message": {"content": "ok"}, "done": True}).encode("utf-8") + b"\n"

                class _R:
                    status = 200
                    reason = "OK"

                    def __init__(self, b):
                        self._b = io.BytesIO(b)

                    def readline(self, *a):
                        return self._b.readline(*a)

                    def read(self, *a):
                        return self._b.read(*a)

                    def getheader(self, k, d=""):
                        return "application/x-ndjson" if k.lower() == "content-type" else d

                return _R(line)

            def close(self):
                pass

        oll = OllamaLocalAdapter()
        oll_prof = AccountProfile(
            id="ol1",
            label="Ollama",
            kind=ProviderKind.OLLAMA_LOCAL,
            billing_mode=BillingMode.LOCAL_ZERO_COST,
            base_url="http://127.0.0.1:11434",
            default_model="llava:latest",
        )
        from types import SimpleNamespace
        with patch.object(oll, "_get_tags", return_value={"llava:latest": SimpleNamespace(digest="abc")}), patch(
            "http.client.HTTPConnection", _FakeConn
        ):
            oll.run_turn(oll_prof, TurnRequest(account_id="ol1", model="llava:latest", prompt="See?", attachments=att))
        oll_user = [m for m in seen_oll[0]["messages"] if m["role"] == "user"][0]
        self.assertEqual(oll_user["images"], [img_b64])


if __name__ == "__main__":
    unittest.main()
