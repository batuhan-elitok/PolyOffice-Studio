"""Non-inference diagnostics for the installed Codex App Server. Run as a module."""
import argparse
import json
import os
from .workspace import _check, _check_ancestors
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic


METHODS = frozenset({
    "initialize", "account/read", "account/rateLimits/read",
    "model/list", "thread/start", "thread/resume",
})


class RpcFault(Exception):
    """Only sanitized, bounded error codes may reach the report."""


class Client:
    methods = METHODS

    def __init__(self, process):
        self.process = process
        self.sequence = 0
        self.lines = Queue()
        self.reader = Thread(target=self._read_lines, daemon=True)
        self.reader.start()

    def _read_lines(self):
        try:
            for line in self.process.stdout:
                self.lines.put(line)
        finally:
            self.lines.put(None)

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def call(self, method, params):
        if method not in self.methods:
            raise ValueError("method outside probe scope")
        self.sequence += 1
        self.send({"id": self.sequence, "method": method, "params": params})
        deadline = monotonic() + 20
        while (remaining := deadline - monotonic()) > 0:
            try:
                line = self.lines.get(timeout=remaining)
            except Empty:
                break
            if line is None:
                raise RpcFault("server_closed")
            message = json.loads(line)
            if "method" in message:
                if "id" in message:
                    self.send({"id": message["id"], "error": {
                        "code": -32601, "message": "Unsupported client request"}})
                else:
                    self.notification(message)
                continue
            if message.get("id") == self.sequence:
                if "error" in message:
                    raise self.fault(message["error"])
                return message["result"]
        raise TimeoutError

    def notification(self, message):
        pass

    def fault(self, error):
        code = error.get("code")
        return RpcFault(str(code) if type(code) is int else "rpc_error")


def child_environment(home, codex_home=None):
    # Keep API credentials and unrelated application settings out of the child.
    keep = {"systemroot", "windir", "path", "pathext", "temp", "tmp", "userprofile",
            "home", "localappdata", "appdata", "programdata", "programfiles", "comspec"}
    env = {k: v for k, v in os.environ.items() if k.lower() in keep}
    if home is not None:
        home = Path(home).absolute()
        _check_ancestors(home)
        _check(home)
        home.mkdir(parents=True, exist_ok=True)
        roots = {
            'CODEX_HOME': home, 'CODEX_SQLITE_HOME': home / 'database',
            'HOME': home / 'profile', 'USERPROFILE': home / 'profile',
            'APPDATA': home / 'roaming', 'LOCALAPPDATA': home / 'local',
            'TEMP': home / 'temp', 'TMP': home / 'temp', 'TMPDIR': home / 'temp',
            'SQLITE_TMPDIR': home / 'temp',
            'XDG_CONFIG_HOME': home / 'config', 'XDG_DATA_HOME': home / 'data',
            'XDG_STATE_HOME': home / 'state', 'XDG_CACHE_HOME': home / 'cache',
        }
        # Replace keys case-insensitively because Windows treats environment names that way.
        env = {k: v for k, v in env.items() if k.upper() not in roots}
        for path in set(roots.values()):
            _check(path)
            path.mkdir(exist_ok=True)
        env.update({k: str(v) for k, v in roots.items()})
    elif codex_home:
        ch = Path(codex_home).expanduser().resolve()
        ch.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in env.items() if k.upper() != "CODEX_HOME"}
        env["CODEX_HOME"] = str(ch)
    elif "CODEX_HOME" in os.environ:
        env["CODEX_HOME"] = os.environ["CODEX_HOME"]
    return env


@contextmanager
def server(exe, cwd, home, codex_home=None):
    args = [
        exe,
        "app-server",
        "--listen",
        "stdio://",
        "-c",
        "analytics.enabled=false",
        "-c",
        "features.plugins=false",
        "-c",
        "features.apps=false",
        "-c",
        "mcp_servers={}",
        "-c",
        "notify=[]",
    ]
    if home:
        args.extend(["-c", 'cli_auth_credentials_store="file"'])
    with stdio_server(args, cwd, child_environment(home, codex_home=codex_home), Client) as client:
        yield client


def _silent_win_kwargs():
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        "startupinfo": si,
    }


@contextmanager
def stdio_server(args, cwd, env, client_type, *, stderr=subprocess.DEVNULL):
    proc = subprocess.Popen(
        args,
        env=env,
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr,
        **_silent_win_kwargs(),
    )
    client = client_type(proc)
    try:
        client.call("initialize", {"clientInfo": {
            "name": "polyoffice", "title": "PolyOffice", "version": "0.1.0"}})
        client.send({"method": "initialized"})
        yield client
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        client.reader.join(timeout=2)
        proc.stdout.close()


def catalog(client):
    result = client.call("model/list", {"limit": 100})
    models = [row["id"] for row in result["data"]
              if isinstance(row.get("id"), str) and re.fullmatch(r"[\w./:-]{1,100}", row["id"])]
    return {"models": models, "another_page": bool(result.get("nextCursor"))}


def limit_fields(result):
    windows = {}
    for key in ("primary", "secondary"):
        window = (result.get("rateLimits") or {}).get(key) or {}
        windows[key] = {field: window.get(field) if type(window.get(field)) in (int, float)
                        else None for field in ("usedPercent", "windowDurationMins", "resetsAt")}
    return windows


def read_limits(client):
    return limit_fields(client.call("account/rateLimits/read", {}))


PROBE_ERRORS = (RpcFault, TimeoutError, OSError, ValueError, KeyError, TypeError, AttributeError)


def unavailable(error):
    return {"status": "UNAVAILABLE", "reason": str(error) if isinstance(error, RpcFault)
            else type(error).__name__}


def observe(report, key, function, *args):
    try:
        report[key] = {"status": "PASS", "data": function(*args)}
    except PROBE_ERRORS as error:
        report[key] = unavailable(error)


def probe(existing):
    from .cli_runtime import executable
    from .live_runtime import LiveBlocked
    try:
        exe = executable()
    except LiveBlocked:
        return {"initialize": {"status": "UNAVAILABLE", "reason": "codex_missing"}}
    report = {}
    with tempfile.TemporaryDirectory(prefix="polyoffice-") as temp:
        root = Path(temp)
        cwd, home = root / "empty-project", root / "codex-home"
        cwd.mkdir()
        home.mkdir()
        params = {"cwd": str(cwd), "sandbox": "read-only", "approvalPolicy": "never"}
        threads = []
        try:
            with server(exe, cwd, home) as client:
                report["initialize"] = {"status": "PASS"}
                observe(report, "local_catalog", catalog, client)
                try:
                    for _ in range(2):
                        row = client.call("thread/start", params)
                        thread_id = row["thread"]["id"]
                        if not isinstance(thread_id, str) or not thread_id:
                            raise RpcFault("invalid_thread_id")
                        threads.append(thread_id)
                    report["two_empty_threads"] = {
                        "status": "PASS" if threads[0] != threads[1] else "FAIL"}
                except PROBE_ERRORS as error:
                    report["two_empty_threads"] = unavailable(error)
            if threads:
                with server(exe, cwd, home) as client:
                    try:
                        resumed = client.call("thread/resume", {**params, "threadId": threads[0]})
                    except RpcFault as error:
                        report["resume_empty_after_restart"] = {"status": "FAIL", "reason": str(error)}
                    else:
                        report["resume_empty_after_restart"] = {
                            "status": "PASS" if resumed["thread"]["id"] == threads[0] else "FAIL"}
        except PROBE_ERRORS as error:
            report["resume_empty_after_restart" if "initialize" in report else "initialize"] = unavailable(error)
        if existing:
            try:
                with server(exe, cwd, None) as client:
                    account = client.call("account/read", {"refreshToken": False})["account"]
                    mode = (account or {}).get("type")
                    report["existing_chatgpt_login"] = {
                        "status": "PASS" if mode == "chatgpt" else "UNAVAILABLE"}
                    if mode == "chatgpt":
                        observe(report, "account_limits", read_limits, client)
            except PROBE_ERRORS as error:
                report["existing_chatgpt_login"] = unavailable(error)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--existing-account", action="store_true",
                        help="Also query the existing CLI account type and rate-limit windows.")
    report = probe(parser.parse_args().existing_account)
    print(json.dumps(report, indent=2))
    return int(any(row["status"] == "FAIL" for row in report.values())
               or report.get("initialize", {}).get("status") != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
