"""Operator CLI for account-bound agent sessions and fixed, minimal test turns."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import time
from uuid import UUID

from .codex_probe import RpcFault
from .conversations import Blocked, DIMENSIONS, Office
from .oauth import AuthError
from .plan import SubscriptionProvider
from .vault import Vault


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    new = commands.add_parser("new")
    for name in ("project", "department", "agent", "model", "effort"):
        new.add_argument("--" + name, required=True)
    trial = commands.add_parser("queue-trial")
    trial.add_argument("session", type=UUID)
    trial.add_argument("--task", required=True)
    commands.add_parser("history").add_argument("session", type=UUID)
    commands.add_parser("usage").add_argument("dimension", choices=DIMENSIONS)
    commands.add_parser("approve-trial").add_argument("operation", type=UUID)
    commands.add_parser("reconcile").add_argument("operation", type=UUID)
    commands.add_parser("tick")
    commands.add_parser("watch")
    return parser.parse_args()


def execute(args, office, provider, vault):
    if args.action == "usage":
        return office.totals(args.dimension)
    if args.action == "history":
        return office.history(str(args.session))
    with vault.locked() as state:
        active = state["active"]
    if not active:
        raise Blocked("account_connection_required")
    if args.action == "new":
        if args.effort not in provider.metadata(active).get(args.model, []):
            raise Blocked("model_or_effort_unavailable")
        return office.new_session(provider.name, active, args.project, args.department,
                                  args.agent, args.model, args.effort)
    if args.action == "queue-trial":
        session = str(args.session)
        binding = office.db.execute("SELECT account FROM chat_session WHERE id=?", (session,)).fetchone()
        if not binding or binding["account"] != active:
            raise Blocked("inactive_session")
        prompt = ("Repeat the previous one-word answer." if office.history(session)
                  else "Reply with exactly BLUE.")
        return office.queue(session, args.task, prompt)
    if args.action == "reconcile":
        return office.reconcile(str(args.operation), provider)
    if args.action == "approve-trial":
        op = str(args.operation)
        session = office.context(op)
        if provider.available(session).available is not True:
            raise Blocked("capacity_unverified")
        if input(f"One model turn, account {active}, model {session['model']}, "
                 f"effort {session['effort']}, operation {op}. Type APPROVE: ") != "APPROVE":
            raise Blocked("approval_declined")
        provider.approve_trial(office, op)
        return {"approved_seconds": 120}
    if args.action == "tick":
        return office.tick(provider)
    try:
        while True:
            results = office.tick(provider)
            if results:
                print(json.dumps(results), flush=True)
            time.sleep(30)
    except KeyboardInterrupt:
        return {"watch": "stopped"}


def main():
    args = arguments()
    if os.name != "nt":
        print("Windows secure storage required")
        return 1
    root = Path(os.environ["LOCALAPPDATA"]) / "PolyOffice"
    root.mkdir(parents=True, exist_ok=True)
    try:
        vault = Vault(root)
        with closing(Office(root / "conversations.sqlite")) as office, closing(
                SubscriptionProvider(vault, root / "sessions")) as provider:
            print(json.dumps(execute(args, office, provider, vault), ensure_ascii=True))
        return 0
    except (Blocked, AuthError, RpcFault) as error:
        print(str(error))
    except (OSError, ValueError, LookupError) as error:
        print(type(error).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
