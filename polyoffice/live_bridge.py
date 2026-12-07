"""Shared live-ledger views and explicit, bounded desktop routing; no network here."""
import json
from .live_office import validated_agents, MAX_AGENTS
from .dispatch_context import digest
from .live_runtime import LiveBlocked


def profiles(office, project, ids, catalog=None):
    if len(ids)!=len(set(ids)) or not ids:raise ValueError('Çalışan seçimi geçersiz.')
    rows=[]
    for aid in ids:
        a=office.agent(project,aid).copy()
        p=office.db.execute('SELECT model,effort FROM ui_live_profile WHERE agent=?',(aid,)).fetchone()
        a['model'],a['effort']=tuple(p) if p else ('default','default')
        if catalog is not None and (a['model']!='default' and (a['model'] not in catalog or a['effort']!='default' and a['effort'] not in catalog[a['model']])):
            raise LiveBlocked(a['name']+' için canlı model/efor katalogda yok.')
        a['skills']=[]
        for s in office.assigned(aid):
            full=office.db.execute('SELECT s.* FROM demo_skill s JOIN demo_project_skill p ON p.skill=s.id WHERE s.id=? AND p.project=? AND NOT EXISTS (SELECT 1 FROM lab_archive a WHERE a.skill=s.id)',(s['id'],project)).fetchone()
            if not full or full['state']!='approved' or digest(full['content'])!=s['digest']:
                raise LiveBlocked(a['name']+' için atanmış Skill doğrulanamadı.')
            a['skills'].append({'name':s['name'],'digest':s['digest'],'content':full['content']})
        rows.append(a)
    return validated_agents(rows)


def team_ids(office,project,manager=None):
    agents=office.agents(project)
    leaders=[a for a in agents if a['role']=='Manager']
    if manager is not None:leaders=[a for a in leaders if a['id']==manager]
    if not leaders:raise ValueError('Etkin yönetici gerekli.')
    if len(leaders)>1:raise ValueError('Bir yönetici seç veya Canlı ofis sekmesinde ekibi belirle.')
    experts=[a for a in agents if a['role'] not in ('Manager','Observer')]
    if len(experts)>=MAX_AGENTS:raise ValueError('En fazla 4 uzman: Canlı ofis sekmesinde ekibi seç.')
    return [leaders[0]['id']]+[a['id'] for a in experts]


def view_jobs(ledger, project, observer=False, *, limit=None):
    """Filter job summaries before loading their step payloads in batches."""
    if limit is not None and limit <= 0:
        return []
    db = ledger.db
    # Keep job headers and step payloads on the same WAL read snapshot.
    db.execute('SAVEPOINT ui_history_read')
    try:
        selected = []
        rows = db.execute(
            "SELECT * FROM live_job WHERE project=? AND substr(account,1,4)='cli:' ORDER BY rowid DESC",
            (project,),
        )
        for row in rows:
            agents = json.loads(row['agents'])
            is_observer = len(agents) == 1 and agents[0]['role'] == 'Observer'
            if is_observer == observer:
                selected.append((dict(row), agents, []))
                if len(selected) == limit:
                    break
        rows.close()
        steps_by_job = {job['id']: steps for job, _, steps in selected}
        # Chunk below even SQLite's older default variable limit.
        ids = list(steps_by_job)
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ','.join('?' for _ in batch)
            for row in db.execute(
                    f'SELECT * FROM live_step WHERE job IN ({placeholders}) ORDER BY job, ordinal', batch):
                steps_by_job[row['job']].append(dict(row))
    finally:
        db.execute('RELEASE ui_history_read')
    return selected


def agent_states(ledger, project):
    result = {}
    rows = ledger.db.execute("""
        SELECT j.state AS job_state, s.agent, s.state
        FROM live_job j JOIN live_step s ON s.job=j.id
        WHERE j.project=? AND substr(j.account,1,4)='cli:'
        ORDER BY CASE WHEN j.state IN ('running','ready','paused') THEN 0 ELSE 1 END,
                 j.rowid DESC,
                 CASE s.state WHEN 'running' THEN 0 WHEN 'ready' THEN 1 ELSE 2 END,
                 s.ordinal DESC
    """, (project,))
    for row in rows:
        job_state, agent, state = row
        if job_state in ('paused', 'uncertain', 'failed') and state != 'completed':
            state = job_state
        result.setdefault(agent, state)
    return result


def usage_rows(ledger,projects,dimension):
    combined={}
    for p in projects:
        for j,a,u in ledger.usage_entries(p,cli_only=True):
            key={'account':j['account'],'agent':a['id'],'department':a['department'],'model':a['model'],'task':j['id'],'project':p,'provider':'codex_cli'}[dimension]
            label=a['name'] if dimension=='agent' else key
            v=combined.setdefault(key,{'label':label,'input_tokens':0,'output_tokens':0,'total_tokens':0,'input_known':0,'output_known':0,'known':0,'unknown':0})
            for field in ('input_tokens','output_tokens','total_tokens'):
                n=u.get(field)
                if type(n) is int and n>=0:
                    v[field]+=n
                    if field!='total_tokens':v[field.split('_')[0]+'_known']+=1
            if type(u.get('total_tokens')) is int and u['total_tokens']>=0:v['known']+=1
            else:v['unknown']+=1
    return [(k,(g['label'],g['input_tokens'] if g['input_known'] else '—',g['output_tokens'] if g['output_known'] else '—',g['total_tokens'] if g['known'] else '—',g['unknown'])) for k,g in sorted(combined.items())]
