"""Fixed synthetic six-turn team pilot; never publishes real project files."""
import argparse
import json
import tempfile
import time
from pathlib import Path
from .cli_runtime import executable,metadata,CliRuntime,CliConsent,exhausted,console_progress,LIVE_DISPATCH_BLOCK
from .quota_wait import can_dispatch
from .live_runtime import LiveBlocked,LiveUncertain,LiveQuota
from .live_office import LiveOffice


def team_profiles(model,effort):
    return [dict(id=id,name=name,role=role,department=department,model=model,effort=effort) for id,name,role,department in [('manager','Manager','Manager','Management'),('dev','Developer','Developer','Engineering'),('qa','QA','QA','Quality')]]


def team_run(runtime,consent,model='default',effort='default',*,compact=False):
    """Synthetic data only; independent safe AST check; no general Python execution."""
    with tempfile.TemporaryDirectory(prefix='polyoffice-team-') as d:
        office=LiveOffice(Path(d)/'live.sqlite')
        try:
            goal='Use both dev and qa, in this exact order. Developer must create add.py containing only def add(a,b): return a+b (no annotations or other statements), then finish. QA must read add.py using the read action, then return qa_review with explicit approve or reject and summary. Manager: use the two listed agent IDs, then summarize. Limit each specialist to two turns. Do not use native CLI tools.'
            if compact:goal+=' Developer: prefer write_finish for the final write if valid. QA must still read independently.'
            j=office.create('synthetic-pilot',consent.account,goal,team_profiles(model,effort),tool_files={},max_turns=6,compact_tools=compact)
            state='ready'
            for turn in range(6):
                step=next((s for s in office.steps(j) if s['state']=='ready'),None)
                if step is None:break
                runtime.notify({'phase':'team_step','turn':turn+1,'max_turns':6,'agent':step['agent'],'kind':step['kind']})
                state=office.step(j,runtime,consent)
                runtime.notify({'phase':'team_step_end','turn':turn+1,'state':state})
                if state!='ready':break
            steps=office.steps(j);complete=[s for s in steps if s['state']=='completed']
            sessions={a:sorted({s['response_id'] for s in complete if s['agent']==a}) for a in ('manager','dev','qa')}
            receipts=office.stage.receipts(j)
            def proved(agent,actions,sha256):
                return [r['ordinal'] for r in receipts if r['agent']==agent and r['action'] in actions and json.loads(r['result']).get('ok') is True and json.loads(r['result']).get('path')=='add.py' and json.loads(r['result']).get('sha256')==sha256] if sha256 else []
            try:check=office.stage.functional_cases(j,'add.py','add',[{'args':[2,3],'expected':5},{'args':[-4,2],'expected':-2},{'args':[0,0],'expected':0},{'args':[-7,-8],'expected':-15}])
            except ValueError:check={'ok':False,'passed':0,'total':4}
            independent=all(len(v)==1 for v in sessions.values()) and len({v[0] for v in sessions.values() if v})==3
            writes=proved('dev',('write','write_finish'),check.get('sha256'));reads=proved('qa',('read',),check.get('sha256'))
            write=bool(writes);read=bool(writes and reads and max(reads)>max(writes))
            qa=office.stage.qa_status(j)
            success=state=='completed' and independent and write and read and qa['approved'] and check['ok']
            totals={a:office.usage('synthetic-pilot').get(('agent',a),{}) for a in sessions}
            return {'status':'PASS' if success else 'NOT_VERIFIED','job_state':state,'detail':office.get(j)['detail'],'remaining_calls':consent.calls,'completed_turns':len(complete),'sessions':sessions,'independent_sessions':independent,'candidate_written':write,'qa_read':read,'qa_review':qa,'functional_check':{'kind':'bounded_integer_ast_cases','passed':check['passed'],'total':check['total'],'ok':check['ok']},'usage':totals,'optimization':office.context_report(j),'published':False,'retry':'manual_only'}
        finally:office.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--model',default='default');parser.add_argument('--effort',default='default');parser.add_argument('--compact',action='store_true',help='Optional combined final write; independent QA retained.');a=parser.parse_args()
    try:
        raise LiveBlocked(LIVE_DISPATCH_BLOCK)
    except KeyboardInterrupt:
        print(json.dumps({'status':'INTERRUPTED','retry':'manual_only','request_state':'unknown'}),flush=True);return 130
    except (LiveBlocked,LiveUncertain,LiveQuota,ValueError,OSError) as e:
        print(json.dumps({'status':type(e).__name__,'detail':str(e),'diagnostics':getattr(e,'diagnostics',{}),'retry':'manual_only'},ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
