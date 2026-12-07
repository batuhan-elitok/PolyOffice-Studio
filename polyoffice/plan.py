"""SIWC App Server adapter. Policy is evaluated at the last dispatch boundary."""
import json
import os
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from queue import Empty
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from .codex_probe import Client, RpcFault, child_environment, read_limits, stdio_server
from .conversations import BeforeSend, Blocked, MissingThread, Result, METRICS
from .oauth import AuthError, DIRECT, RESOURCE, credentials, request_json
from .provider import Availability, QuotaReached


from .spending import PlanIdentity, PlanPolicy, PolicySource, PublishedPolicy, require_bound_policy, require_policy


def _loopback_fixture(resource):
    """Only the bundled HTTP fixture may exercise inference in this build."""
    try:
        url = urlsplit(resource)
        return (url.scheme == "http" and url.hostname == "127.0.0.1" and
                url.port is not None and url.netloc == f"127.0.0.1:{url.port}" and
                url.path == "/v1" and not url.query and not url.fragment)
    except (TypeError, ValueError):
        return False


class PlanRPC(Client):
    methods = frozenset({"initialize", "model/list", "account/rateLimits/read", "thread/start", "thread/resume", "thread/read",
                         "turn/start", "turn/interrupt"})

    def __init__(self, process):
        super().__init__(process)
        self.pending = deque()
        self.resource = None

    def call(self, method, params):
        if method == "turn/start" and not _loopback_fixture(self.resource):
            raise BeforeSend("plan_live_dispatch_locked")
        return super().call(method, params)

    def notification(self, message):
        self.pending.append(message)

    def fault(self, error):
        if isinstance(error.get("data"), dict) and error["data"].get("codexErrorInfo") == "usageLimitExceeded":
            return AdmissionRefused("quota")
        msg = str(error.get("message", "")).lower()
        if error.get("code") == -32600 and ("no rollout found for thread" in msg or
                                             "thread not found" in msg):
            return MissingThread("thread_missing")
        return super().fault(error)

    def events(self, seconds=60):
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            if self.pending:
                yield self.pending.popleft()
                continue
            try:
                line = self.lines.get(timeout=remaining)
            except Empty:
                break
            if line is None:
                raise RpcFault("server_closed")
            msg = json.loads(line)
            if "method" in msg:
                if "id" in msg:
                    self.send({"id": msg["id"], "error": {"code": -32601, "message": "Denied"}})
                else:
                    yield msg
        raise TimeoutError("turn_deadline")


class AdmissionRefused(RpcFault):
    """Structured quota error in the RPC response, before a turn ID was accepted."""


def effort_catalog(rpc):
    models, seen = {}, set()
    cursor = None
    while True:
        page = rpc.call("model/list", {"limit": 100, "cursor": cursor})
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            raise Blocked("invalid_model_catalog")
        for model in page["data"]:
            if not isinstance(model, dict) or not isinstance(model.get("id"), str) or not model["id"] or model["id"] in models:
                raise Blocked("invalid_model_catalog")
            efforts = model.get("supportedReasoningEfforts", [])
            if not isinstance(efforts, list) or any(not isinstance(x, dict) or not isinstance(x.get("reasoningEffort"), str) for x in efforts):
                raise Blocked("invalid_model_catalog")
            models[model["id"]] = {x["reasoningEffort"] for x in efforts}
        cursor = page.get("nextCursor")
        if cursor is not None and not isinstance(cursor, str):
            raise Blocked("invalid_model_catalog")
        if not cursor:
            return models
        if cursor in seen or len(seen) >= 20:
            raise Blocked("invalid_model_catalog")
        seen.add(cursor)


@contextmanager
def subscription_server(root, session, token, *, resource=None):
    resource = RESOURCE if resource is None else resource
    from .cli_runtime import executable
    from .live_runtime import LiveBlocked
    try:
        exe = executable()
    except LiveBlocked:
        raise Blocked("codex_unavailable") from None
    directory = root / str(UUID(session["account"])) / str(UUID(session["id"]))
    home, cwd = directory / "codex", directory / "empty"
    env = child_environment(home)
    from .workspace import _check
    _check(cwd)
    cwd.mkdir(exist_ok=True)
    env["ACCESS_TOKEN"] = token
    config = {
        "model_provider": "polyoffice_plan",
        "model_providers.polyoffice_plan.name": "ChatGPT plan",
        "model_providers.polyoffice_plan.base_url": resource,
        "model_providers.polyoffice_plan.env_key": "ACCESS_TOKEN",
        "model_providers.polyoffice_plan.wire_api": "responses",
        "model_providers.polyoffice_plan.requires_openai_auth": False,
        "model_providers.polyoffice_plan.supports_websockets": False,
        "model_providers.polyoffice_plan.request_max_retries": 0,
        "model_providers.polyoffice_plan.stream_max_retries": 0,
        "analytics.enabled": False, "sandbox_mode": "read-only", "approval_policy": "never",
        "cli_auth_credentials_store": "file",
        "shell_environment_policy.inherit": "none", "features.shell_tool": False,
        "features.multi_agent": False, "web_search": "disabled",
    }
    args = [exe, "app-server", "--listen", "stdio://"]
    for key, value in config.items():
        args.extend(["-c", key + "=" + json.dumps(value)])
    with stdio_server(args, cwd, env, PlanRPC) as rpc:
        rpc.resource = resource
        yield rpc


class SubscriptionProvider:
    name = "chatgpt-plan"

    def __init__(self, vault, root: Path, policies=None):
        self.vault, self.root = vault, root
        self.policies = policies if policies is not None else PublishedPolicy()
        self.connection = None
        self.rpc = None
        self.binding = None

    def _policy(self, session):
        account = session["account"]
        try:
            record = credentials(self.vault, account)
        except AuthError as error:
            raise Blocked(str(error)) from None
        if not {DIRECT, "resource.invoke"}.issubset(record["scope"].split()):
            raise Blocked("plan_permission_missing")
        try:
            proof = require_policy(self.policies, account, record["client"])
        except PermissionError as error:
            raise Blocked(str(error)) from None
        return record, proof

    def available(self, session):
        _, proof = self._policy(session)
        return proof.capacity

    def preflight(self, session, operation):
        record, proof = self._policy(session)
        if proof.capacity.available is not True:
            raise Blocked("capacity_unverified")
        if not operation["approved_until"] or time.time() >= operation["approved_until"]:
            raise Blocked("user_approval_required")
        return record

    def approve_trial(self, office, operation):
        session = office.context(operation)
        if session["provider"] != self.name or self.available(session).available is not True:
            raise Blocked("trial_unavailable")
        office.db.execute("UPDATE chat_turn SET approved_until=? WHERE id=? AND state IN ('ready','quota_paused')",
                          (int(time.time()) + 120, operation))

    def models(self, account, *, record=None, resource=None):
        if record is None:
            record = credentials(self.vault, account)
        if not {DIRECT, "resource.invoke"}.issubset(record["scope"].split()):
            raise Blocked("plan_permission_missing")
        return {m["slug"] for m in request_json((RESOURCE if resource is None else resource) + "/models", bearer=record["access"])["models"]
                if m.get("visibility") == "list"}

    def metadata(self, account, *, limits=False):
        record = credentials(self.vault, account)
        session = {"id": str(uuid4()), "account": account}
        allowed = set() if limits else self.models(account, record=record)
        with tempfile.TemporaryDirectory(prefix="polyoffice-catalog-") as tmp:
            with subscription_server(Path(tmp), session, record["access"]) as rpc:
                if limits:
                    return read_limits(rpc)
                catalog = effort_catalog(rpc)
                return {m: sorted(catalog[m]) for m in sorted(allowed.intersection(catalog))}

    def open_thread(self, session, resume):
        resource = RESOURCE
        if not _loopback_fixture(resource):
            raise Blocked("plan_live_dispatch_locked")
        record, _ = self._policy(session)
        try:
            identity = PlanIdentity.from_record(session["account"], record)
        except PermissionError as error:
            raise Blocked(str(error)) from None
        if session["model"] not in self.models(session["account"], record=record, resource=resource):
            raise Blocked("model_not_granted")
        self.close()
        self.connection = subscription_server(self.root, session, record["access"], resource=resource)
        self.rpc = self.connection.__enter__()
        try:
            if session["effort"] not in effort_catalog(self.rpc).get(session["model"], set()):
                raise Blocked("unsupported_effort")
            params = {"model": session["model"], "modelProvider": "polyoffice_plan",
                      "sandbox": "read-only", "approvalPolicy": "never"}
            if resume:
                params["threadId"] = session["thread"]
            result = self.rpc.call("thread/resume" if resume else "thread/start", params)
            if result.get("modelProvider") != "polyoffice_plan" or result.get("model") != session["model"]:
                raise Blocked("provider_or_model_changed")
            self.binding = (session["id"], identity, result["thread"]["id"], session["model"], session["effort"], resource)
            return result["thread"]["id"]
        except BaseException:
            self.close()
            raise

    def read_turn(self, session, remote_turn):
        record = credentials(self.vault, session["account"])
        with subscription_server(self.root, session, record["access"]) as rpc:
            thread = rpc.call("thread/read", {"threadId": session["thread"], "includeTurns": True})["thread"]
        if thread["id"] != session["thread"]:
            raise Blocked("resumed_thread_mismatch")
        for turn in thread.get("turns", []):
            if turn["id"] == remote_turn:
                text = "\n".join(i["text"] for i in turn["items"] if i["type"] == "agentMessage")
                return Result(remote_turn, turn["status"], text, {})
        return None

    def run(self, session, operation, thread, prompt, on_started):
        try:
            try:
                resource = RESOURCE
                if not _loopback_fixture(resource):
                    raise Blocked("plan_live_dispatch_locked")
                record = self.preflight(session, operation)
                identity = PlanIdentity.from_record(session["account"], record)
                binding = (session["id"], identity, thread, session["model"], session["effort"], resource)
                if (not self.rpc or self.rpc.resource != resource or operation["session"] != session["id"]
                        or self.binding != binding):
                    raise Blocked("session_binding_changed")
                require_bound_policy(self.policies, identity, resource, record.get("expires"), operation["approved_until"])
            except (Blocked, PermissionError) as error:
                raise BeforeSend(str(error)) from None
            try:
                turn = self.rpc.call("turn/start", {"threadId": thread, "model": session["model"],
                    "effort": session["effort"], "input": [{"type": "text", "text": prompt}]})["turn"]["id"]
            except AdmissionRefused:
                raise QuotaReached(None) from None
            on_started(turn)
            return collect_turn(self.rpc, thread, turn)
        finally:
            self.close()

    def close(self):
        if self.connection is not None and self.rpc is not None:
            self.connection.__exit__(None, None, None)
        self.rpc = self.connection = None
        self.binding = None


def collect_turn(rpc, thread, turn):
    output = {}
    cumulative = {}
    for event in rpc.events():
        p = event.get("params") or {}
        if p.get("threadId") != thread:
            continue
        method = event.get("method")
        if method == "turn/completed" and p["turn"]["id"] == turn:
            end = p["turn"]
            error = (end.get("error") or {}).get("codexErrorInfo")
            quota = Availability(False) if error == "usageLimitExceeded" else None
            return Result(turn, end["status"], "\n".join(output.values()), cumulative, quota)
        if p.get("turnId") != turn:
            continue
        if method == "item/completed":
            item = p["item"]
            if item.get("type") == "agentMessage":
                output[item["id"]] = item["text"]
        elif method == "model/rerouted":
            rpc.call("turn/interrupt", {"threadId": thread, "turnId": turn})
            raise Blocked("unexpected_model_reroute")
        elif method == "thread/tokenUsage/updated":
            total = (p.get("tokenUsage") or {}).get("total") or {}
            cumulative = {k: v for k, v in total.items() if k in METRICS and type(v) is int and v >= 0}
    raise RpcFault("terminal_event_missing")
