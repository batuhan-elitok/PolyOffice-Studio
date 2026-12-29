"""Local account commands. 'connect' opens the official consent flow only."""
import argparse
import json
import os
from pathlib import Path

from .conversations import Blocked
from .codex_probe import RpcFault
from .oauth import AuthError, DIRECT, connect, credentials
from .plan import SubscriptionProvider
from .vault import Vault


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["connect", "list", "status", "models", "options", "limits"])
    parser.add_argument("--account", help="Saved registration UUID for renewed sign-in")
    args = parser.parse_args()
    if os.name != "nt":
        parser.exit(2, "Windows secure storage required.\n")
    root = Path(os.environ["LOCALAPPDATA"]) / "PolyOffice"
    vault = Vault(root)
    try:
        if args.action == "connect":
            print("Continue with ChatGPT", flush=True)
            print("Active registration:", connect(vault, args.account))
        else:
            with vault.locked() as state:
                active = state["active"]
                refs = list(state["accounts"])
            if args.action == "list":
                print(json.dumps({"registrations": refs, "active": active}))
            elif args.action == "models":
                print(json.dumps(sorted(SubscriptionProvider(vault, root).models(active))))
            elif args.action in ("limits", "options"):
                print(json.dumps(SubscriptionProvider(vault, root).metadata(active, limits=args.action == "limits")))
            else:
                permission = bool(active and DIRECT in credentials(vault, active)["scope"].split())
                print(json.dumps({"active": active, "plan_scope": permission,
                                  "credit_policy": "unverified", "inference": "blocked"}))
        return 0
    except (AuthError, Blocked, RpcFault) as error:
        print(str(error))
    except (OSError, ValueError, KeyError, ImportError) as error:
        print(type(error).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
