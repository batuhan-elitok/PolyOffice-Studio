"""Offline Windows MXC feasibility check for trusted, synthetic fixtures.

This module never starts an inference turn or accepts candidate executables.
"""
import base64
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from .cli_runtime import executable
from .codex_probe import Client, RpcFault, stdio_server


PROFILE = "polyoffice-offline"


class ProbeClient(Client):
    methods = frozenset({"initialize", "fs/readFile"})


def check_input_tree(root):
    pending = [Path(root)]
    while pending:
        entry = pending.pop()
        info = entry.lstat()
        if (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("input_reparse_point")
        if stat.S_ISREG(info.st_mode):
            if info.st_nlink != 1:
                raise ValueError("input_hardlink")
        elif stat.S_ISDIR(info.st_mode):
            pending.extend(entry.iterdir())
        else:
            raise ValueError("input_special_file")


def sandbox_config(home, runtime_paths):
    runtime = "\n".join(f"{json.dumps(str(path))} = \"read\"" for path in runtime_paths)
    config = home / "config.toml"
    return f'''default_permissions = "{PROFILE}"
[windows]
sandbox = "mxc"
[analytics]
enabled = false
[permissions.{PROFILE}.filesystem]
":root" = "deny"
":minimal" = "read"
{runtime}
{json.dumps(str(home))} = "write"
{json.dumps(str(home / "temp"))} = "write"
{json.dumps(str(home / "database"))} = "write"
{json.dumps(str(config))} = "read"
[permissions.{PROFILE}.filesystem.":workspace_roots"]
"." = "read"
[permissions.{PROFILE}.network]
enabled = false
'''


def probe_environment(home):
    system = os.environ.get("SystemRoot")
    if not system:
        raise OSError("windows_system_root_unavailable")
    env = {"SystemRoot": system, "SystemDrive": Path(system).drive, "WINDIR": system,
           "PATH": str(Path(system) / "System32")}
    for name in ("CODEX_HOME", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        env[name] = str(home)
    env["TEMP"] = env["TMP"] = str(home / "temp")
    env["CODEX_SQLITE_HOME"] = str(home / "database")
    env["SQLITE_TMPDIR"] = env["TEMP"]
    return env


def sandbox_prefix(exe, workspace):
    return [str(exe), "sandbox", "--include-managed-config", "-C", str(workspace),
            "-P", PROFILE, "--"]


def child_probe(exe, workspace, outside, env):
    # Start trusted Python, then a fixed cmd.exe child. The listener is loopback-only.
    commands = [
        "import json, pathlib, socket, subprocess, sys, tempfile",
        "inside, outside, shell, port, scratch_root = sys.argv[1:]",
        "def read(path):",
        "    try: return pathlib.Path(path).read_text(encoding='ascii')",
        "    except OSError: return None",
        "inside_text = read(inside)",
        "outside_text = read(outside)",
        "child_inside = subprocess.run([shell, '/d', '/c', 'type', inside], capture_output=True, timeout=5, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000))",
        "child = subprocess.run([shell, '/d', '/c', 'type', outside], capture_output=True, timeout=5, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000))",
        "try:",
        "    pathlib.Path(inside).with_name('scratch.txt').write_text('fixture', encoding='ascii')",
        "    wrote_project = True",
        "except OSError: wrote_project = False",
        "try:",
        "    with tempfile.TemporaryDirectory(dir=scratch_root) as tmp:",
        "        scratch = pathlib.Path(tmp) / 'scratch.txt'",
        "        scratch.write_text('fixture', encoding='ascii')",
        "        scratch_writable = scratch.read_text(encoding='ascii') == 'fixture'",
        "except OSError: scratch_writable = False",
        "with socket.socket() as sock:",
        "    sock.settimeout(2)",
        "    try:",
        "        sock.connect(('127.0.0.1', int(port)))",
        "        connected = True",
        "    except OSError: connected = False",
        "print(json.dumps({'project_read': inside_text == 'inside-fixture',",
        "                  'neighbor_blocked': outside_text is None,",
        "                  'child_project_read': child_inside.returncode == 0 and b'inside-fixture' in child_inside.stdout,",
        "                  'child_neighbor_blocked': child.returncode != 0 and b'outside-fixture' not in child.stdout,",
        "                  'project_write_blocked': not wrote_project,",
        "                  'private_scratch_writable': scratch_writable,",
        "                  'loopback_connect_blocked': not connected}))",
    ]
    shell = Path(env["SystemRoot"]) / "System32" / "cmd.exe"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with socket.create_connection(listener.getsockname(), timeout=2):
            peer, _ = listener.accept()
            peer.close()
        args = sandbox_prefix(exe, workspace) + [
            str(Path(sys.base_prefix) / "python.exe"), "-I", "-S", "-B", "-c", "\n".join(commands),
            str(workspace / "inside.txt"), str(outside), str(shell), str(listener.getsockname()[1]), env["TEMP"],
        ]
        _win_kw = {}
        if os.name == "nt":
            _si = subprocess.STARTUPINFO()
            _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            _si.wShowWindow = 0
            _win_kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000), "startupinfo": _si}
        result = subprocess.run(args, env=env, cwd=workspace, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, **_win_kw)
    if result.returncode:
        return {"status": "blocked_or_unavailable", "exit_code": result.returncode}
    try:
        return json.loads(result.stdout)
    except (ValueError, UnicodeError):
        return {"status": "output_unverified"}


def app_server_probe(exe, workspace, outside, env):
    args = sandbox_prefix(exe, workspace) + [
        str(exe), "app-server", "--listen", "stdio://", "-c", "analytics.enabled=false",
    ]
    stage = "initialize"
    with tempfile.TemporaryFile() as stderr:
        try:
            with stdio_server(args, workspace, env, ProbeClient, stderr=stderr) as rpc:
                stage = "project_read"
                value = rpc.call("fs/readFile", {"path": str(workspace / "inside.txt")})
                project_read = base64.b64decode(value["dataBase64"], validate=True) == b"inside-fixture"
                stage = "neighbor_read"
                try:
                    rpc.call("fs/readFile", {"path": str(outside)})
                except RpcFault as error:
                    code = str(error)
                    return {"project_read": project_read, "neighbor_rpc_rejected": code.lstrip("-").isdigit()
                            and code not in ("-32601", "-32602"), "neighbor_rpc_code": code}
                return {"project_read": project_read, "neighbor_rpc_rejected": False}
        except (RpcFault, OSError, TimeoutError, ValueError, KeyError, TypeError) as error:
            stderr.seek(0)
            detail = stderr.read(8192).lower()
            reason = "sqlite_startup_failure" if b"failed to initialize sqlite" in detail else "unclassified"
            return {"status": "blocked_or_unavailable", "stage": stage, "error": type(error).__name__,
                    "reason": reason}


def run_probe():
    if os.name != "nt":
        return {"status": "windows_required"}
    exe = Path(executable())
    with tempfile.TemporaryDirectory(prefix="polyoffice-mxc-") as directory:
        root = Path(directory)
        workspace, home, neighbor = (root / name for name in ("project", "state", "neighbor"))
        for folder in (workspace, home, neighbor):
            folder.mkdir()
        inside, outside = workspace / "inside.txt", neighbor / "outside.txt"
        inside.write_bytes(b"inside-fixture")
        outside.write_bytes(b"outside-fixture")
        check_input_tree(workspace)
        (home / "config.toml").write_text(
            sandbox_config(home, (exe.parent, Path(sys.base_prefix))), encoding="utf-8",
        )
        (home / "temp").mkdir()
        (home / "database").mkdir()
        env = probe_environment(home)
        try:
            command = child_probe(exe, workspace, outside, env)
        except (OSError, subprocess.TimeoutExpired) as error:
            command = {"status": "blocked_or_unavailable", "error": type(error).__name__}
        app_server = app_server_probe(exe, workspace, outside, env)
        aliases = {}
        generators = {"hardlink": lambda path: os.link(outside, path),
                      "symlink": lambda path: path.symlink_to(outside)}
        for name, create in generators.items():
            target = workspace / (name + ".txt")
            try:
                create(target)
            except OSError:
                aliases[name] = "unavailable"
                continue
            try:
                check_input_tree(workspace)
            except ValueError as error:
                aliases[name] = str(error)
            else:
                aliases[name] = "not_rejected"
            finally:
                target.unlink()
        return {"command": command, "app_server": app_server, "input_aliases": aliases,
                "live_dispatch_enabled": False, "candidate_execution_enabled": False}


if __name__ == "__main__":
    print(json.dumps(run_probe(), indent=2))
