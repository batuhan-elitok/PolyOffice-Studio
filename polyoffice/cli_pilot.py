"""Explicit one-turn CLI smoke test. No model calls unless consent is typed."""
import argparse
import json
import time
from .cli_runtime import executable,metadata,CliRuntime,CliConsent,exhausted,console_progress,LIVE_DISPATCH_BLOCK
from .quota_wait import can_dispatch
from .live_runtime import LiveBlocked,LiveUncertain,LiveQuota


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--metadata-only',action='store_true');p.add_argument('--model',default='default');p.add_argument('--effort',default='default');args=p.parse_args()
    try:
        if not args.metadata_only:raise LiveBlocked(LIVE_DISPATCH_BLOCK)
        exe=executable();info=metadata(exe)
        print(json.dumps({'status':'CLI_CONNECTED','account_suffix':info['account'][-8:],'catalog':info['catalog'],'limits':info['limits']},ensure_ascii=False),flush=True)
        return 0
    except KeyboardInterrupt:
        print(json.dumps({'status':'INTERRUPTED','retry':'manual_only','request_state':'unknown'}),flush=True);return 130
    except (LiveBlocked,LiveUncertain,LiveQuota,ValueError,OSError) as e:
        print(json.dumps({'status':type(e).__name__,'detail':str(e),'diagnostics':getattr(e,'diagnostics',{}),'retry':'manual_only'},ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
