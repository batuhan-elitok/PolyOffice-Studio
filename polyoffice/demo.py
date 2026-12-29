"""Offline office MVP. No network, execution of imported skills, or real model calls."""
import hashlib
from contextlib import closing
import json
import re
import sqlite3
import stat
import os
import time
from pathlib import Path
from uuid import uuid4

from .conversations import Office, Blocked, Result, METRICS
from .provider import Availability, QuotaReached
from .team import ROLE_DEPARTMENTS, plan_roles, suggested_skill_names
from .dispatch_context import context_for, serialize, digest, ContextInvalid
from .manager import ManagerTools
from .missions import MissionEngine
from .skill_lab import SkillLab, analyze
from .limits import MAX_AGENT_SKILLS
from .workspace import _check, _check_ancestors
from .migrations import initialize_indexes

ACCOUNT = 'offline-demo'
MODEL = 'mock-local'
ROLES = ('Manager', 'Prompt Architect', 'Developer', 'QA', 'Critic', 'UX', 'Researcher', 'Observer')
EFFORTS = ('low', 'medium', 'high')
TITLES = {'Manager': 'Yönetici', 'Prompt Architect': 'İstek Mimarı', 'Developer': 'Geliştirici',
          'QA': 'Test Uzmanı', 'Critic': 'Eleştirmen', 'UX': 'Kullanıcı Deneyimi',
          'Researcher': 'Araştırmacı', 'Observer': 'Gözlemci'}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS demo_project(name TEXT PRIMARY KEY,
        autonomy INTEGER NOT NULL CHECK(autonomy BETWEEN 0 AND 5))""",
    """CREATE TABLE IF NOT EXISTS demo_department(project TEXT REFERENCES demo_project(name),
        name TEXT, PRIMARY KEY(project,name))""",
    """CREATE TABLE IF NOT EXISTS demo_employee(id TEXT PRIMARY KEY REFERENCES agent_profile(id),
        session TEXT NOT NULL UNIQUE REFERENCES chat_session(id), role TEXT NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS demo_skill(id TEXT PRIMARY KEY, name TEXT NOT NULL,
        source TEXT NOT NULL, content TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('lab','approved','rejected')), report TEXT)""",
    """CREATE TABLE IF NOT EXISTS demo_project_skill(project TEXT REFERENCES demo_project(name),
        skill TEXT REFERENCES demo_skill(id), PRIMARY KEY(project,skill))""",
    """CREATE TABLE IF NOT EXISTS demo_assignment(agent TEXT REFERENCES demo_employee(id),
        skill TEXT REFERENCES demo_skill(id), PRIMARY KEY(agent,skill))""",
    """CREATE TABLE IF NOT EXISTS demo_snapshot(turn TEXT PRIMARY KEY REFERENCES chat_turn(id),
        role TEXT NOT NULL, autonomy INTEGER NOT NULL, skills TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_dependency(turn TEXT PRIMARY KEY REFERENCES chat_turn(id),
        prerequisite TEXT NOT NULL REFERENCES chat_turn(id), CHECK(turn<>prerequisite))""",
    """CREATE TABLE IF NOT EXISTS demo_manager_applied(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES demo_project(name))""",
    """CREATE TABLE IF NOT EXISTS demo_dispatch_context(turn TEXT PRIMARY KEY REFERENCES chat_turn(id),
        packet TEXT NOT NULL, digest TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_quota(account TEXT PRIMARY KEY, reset_at INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_receipt(operation TEXT PRIMARY KEY, thread TEXT NOT NULL,
        answer TEXT NOT NULL, usage TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_control(id INTEGER PRIMARY KEY CHECK(id=1), stopped INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_audit(seq INTEGER PRIMARY KEY, at INTEGER NOT NULL,
        action TEXT NOT NULL, detail TEXT NOT NULL)""",
)


def label(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 80 or any(ord(c)<32 for c in value):
        raise ValueError('Ad 1–80 karakter olmalı.')
    return value.strip()


class DemoProvider:
    name = 'demo-offline'

    def __init__(self, db, missions):
        self.db = db
        self.missions = missions
        self.now = int(time.time())

    def available(self, session):
        row = self.db.execute('SELECT reset_at FROM demo_quota WHERE account=?', (session['account'],)).fetchone()
        return Availability(not row or row[0] <= self.now, row[0] if row else None)

    def _binding(self, session, operation):
        if session['provider'] != self.name or session['model'] != MODEL or session['account'] != ACCOUNT:
            raise Blocked('demo_binding_invalid')
        context_for(self.db, session, operation)

    def preflight(self, session, operation):
        if self.db.execute('SELECT stopped FROM demo_control WHERE id=1').fetchone()[0]:
            raise Blocked('demo_stopped')
        self._binding(session, operation)

    def open_thread(self, session, resume):
        return session['thread'] if resume else str(uuid4())

    def _fixture(self, session, operation):
        ref = operation['id']
        snap = self.db.execute('SELECT * FROM demo_snapshot WHERE turn=?', (ref,)).fetchone()
        role = snap['role'] if snap else 'Developer'
        packet = context_for(self.db, session, operation)
        evidence = self.missions.fixture_evidence(ref)
        answer = ('[SİMÜLASYON • YZ yanıtı değil]\n' + TITLES.get(role, role) +
                  ' rolüne görev ulaştı.\n' + 'Girdi: ' + operation['prompt'][:400] +
                  '\nSkill bağlamı: '+(', '.join(x['name'] for x in packet['skills']) or '—')+
                  ('\nÖnceki görev bağlamı alındı.' if packet['handoff'] else '')+
                  '\nBu test yalnızca görev, geçmiş ve kuyruk akışını doğrular.')
        if evidence:
            answer += '\nMisyon senaryosu: '+evidence[0]+' / '+evidence[1]
        # Synthetic counts; deterministic for the same pinned packet.
        inp, out = max(1,len(serialize(packet).encode('utf-8'))//4),max(1,len(answer.encode('utf-8'))//4)
        return answer, dict(zip(METRICS,(inp,0,out,0,inp+out))), evidence

    def claim_guard(self, session, operation, now):
        # Called inside the same writer transaction that claims the turn.
        if self.db.execute('SELECT stopped FROM demo_control WHERE id=1').fetchone()[0]:
            return False
        if not self.db.execute('SELECT 1 FROM demo_mission_step WHERE turn=?',(operation['id'],)).fetchone():
            return True
        _,delta,_=self._fixture(session,operation)
        return self.missions.claim(operation['id'],delta['totalTokens'],now)

    def run(self, session, operation, thread, prompt, on_started):
        started_ns=time.monotonic_ns()
        # A previously admitted bounded step may finish after a pause.
        self._binding(session, operation)
        capacity = self.available(session)
        if not capacity.available:
            raise QuotaReached(capacity.reset_at)
        ref = operation['id']
        # Persist the synthetic receipt, evidence and measured execution time
        # in one transaction before returning an acknowledgement.
        with self.missions.office.office.transaction():
            prior = self.db.execute('SELECT * FROM demo_receipt WHERE operation=?', (ref,)).fetchone()
            if prior:
                if prior['thread'] != thread:
                    raise Blocked('demo_receipt_thread_mismatch')
                result = self._result(prior)
            else:
                answer, delta, evidence = self._fixture(session,operation)
                old = self.db.execute('SELECT usage FROM demo_receipt WHERE thread=? ORDER BY rowid DESC LIMIT 1',
                                      (thread,)).fetchone()
                baseline = json.loads(old[0]) if old else {}
                usage = {k: baseline.get(k,0)+v for k,v in delta.items()}
                if evidence:
                    permit=self.db.execute('SELECT cost FROM demo_mission_permit WHERE turn=?',(ref,)).fetchone()
                    if not permit or permit[0]!=delta['totalTokens']:
                        raise Blocked('Misyon tüketim rezervasyonu doğrulanamadı.')
                    self.db.execute('INSERT INTO demo_mission_evidence VALUES(?,?,?,?)',(ref,*evidence,digest(answer)))
                    self.db.execute('UPDATE demo_mission_permit SET elapsed_ms=? WHERE turn=?',
                                    (max(1,(time.monotonic_ns()-started_ns)//1000000),ref))
                    mid=self.db.execute('SELECT mission FROM demo_mission_step WHERE turn=?',(ref,)).fetchone()[0]
                    self.missions._checkpoint(mid,'receipt',ref+' · '+evidence[0])
                self.db.execute('INSERT INTO demo_receipt VALUES(?,?,?,?)', (ref, thread, answer, json.dumps(usage)))
                result = Result(ref, 'completed', answer, usage)
        on_started(ref)
        return result

    def _result(self, row):
        return Result(row['operation'], 'completed', row['answer'], json.loads(row['usage']))

    def read_turn(self, session, remote_turn):
        row = self.db.execute('SELECT * FROM demo_receipt WHERE operation=? AND thread=?',
                              (remote_turn, session['thread'])).fetchone()
        return self._result(row) if row else None


class DemoOffice:
    def __init__(self, path: Path):
        def fresh_schema(db):
            for sql in SCHEMA:
                db.execute(sql)
            db.execute('INSERT OR IGNORE INTO demo_control VALUES(1,0)')
            initialize_indexes(db, 'demo.sqlite')

        self.office = Office(path, on_create=fresh_schema)
        self.db = self.office.db
        try:
            with self.office.transaction():
                # Never mix test data with production conversations.
                if self.db.execute('SELECT 1 FROM chat_session WHERE provider<>? OR account<>?',
                                   (DemoProvider.name, ACCOUNT)).fetchone():
                    raise ValueError('Demo gerçek hesap veritabanını açamaz.')
                for sql in SCHEMA:
                    self.db.execute(sql)
                self.db.execute('INSERT OR IGNORE INTO demo_control VALUES(1,0)')
            self.missions = MissionEngine(self)
            self.provider = DemoProvider(self.db,self.missions)
            self.manager = ManagerTools(self)
            self.lab = SkillLab(self)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.office.close()

    def audit(self, action, detail):
        self.db.execute('INSERT INTO demo_audit(at,action,detail) VALUES(?,?,?)',
                        (int(time.time()), action, detail))

    def projects(self):
        return [dict(r) for r in self.db.execute('SELECT * FROM demo_project ORDER BY name')]

    def create_project(self, name, autonomy=2):
        name = label(name)
        if type(autonomy) is not int or not 0 <= autonomy <= 5:
            raise ValueError('İnisiyatif 0–5 olmalı.')
        with self.office.transaction():
            self.db.execute('INSERT INTO demo_project VALUES(?,?)', (name, autonomy))
            self.db.executemany('INSERT INTO demo_department VALUES(?,?)',
                                [(name, d) for d in ('Yönetim', 'Mühendislik', 'Kalite', 'Danışmanlık')])
            self.audit('project.create', name)
        return name

    def rename_project(self, old_name, new_name):
        old_clean = label(old_name)
        new_clean = label(new_name)
        if old_clean == new_clean:
            return new_clean
        with self.office.transaction():
            row = self.db.execute('SELECT autonomy FROM demo_project WHERE name=?', (old_clean,)).fetchone()
            if not row:
                raise LookupError('Proje bulunamadı.')
            if self.db.execute('SELECT 1 FROM demo_project WHERE name=?', (new_clean,)).fetchone():
                raise ValueError('Bu isimde bir klasör zaten mevcut.')
            self.db.execute('INSERT INTO demo_project VALUES(?,?)', (new_clean, int(row['autonomy'])))
            self.db.execute('UPDATE demo_department SET project=? WHERE project=?', (new_clean, old_clean))
            self.db.execute('UPDATE demo_project_skill SET project=? WHERE project=?', (new_clean, old_clean))
            self.db.execute('UPDATE demo_manager_applied SET project=? WHERE project=?', (new_clean, old_clean))
            self.db.execute('UPDATE agent_profile SET project=? WHERE project=?', (new_clean, old_clean))
            self.db.execute('UPDATE chat_session SET project=? WHERE project=?', (new_clean, old_clean))
            self.db.execute('DELETE FROM demo_project WHERE name=?', (old_clean,))
            self.audit('project.rename', f'{old_clean} -> {new_clean}')
        return new_clean

    def delete_project(self, name):
        clean = label(name)
        with self.office.transaction():
            if not self.db.execute('SELECT 1 FROM demo_project WHERE name=?', (clean,)).fetchone():
                raise LookupError('Proje bulunamadı.')
            sess_ids = [r[0] for r in self.db.execute('SELECT id FROM chat_session WHERE project=?', (clean,)).fetchall()]
            agent_ids = [r[0] for r in self.db.execute('SELECT id FROM agent_profile WHERE project=?', (clean,)).fetchall()]
            for sid in sess_ids:
                turn_ids = [r[0] for r in self.db.execute('SELECT id FROM chat_turn WHERE session=?', (sid,)).fetchall()]
                for tid in turn_ids:
                    self.db.execute('DELETE FROM demo_dependency WHERE turn=? OR prerequisite=?', (tid, tid))
                    self.db.execute('DELETE FROM demo_snapshot WHERE turn=?', (tid,))
                    self.db.execute('DELETE FROM demo_dispatch_context WHERE turn=?', (tid,))
                    self.db.execute('DELETE FROM demo_receipt WHERE operation=?', (tid,))
                    for tbl in ('demo_mission_evidence', 'demo_mission_permit', 'demo_mission_step'):
                        try:
                            self.db.execute(f'DELETE FROM {tbl} WHERE turn=?', (tid,))
                        except sqlite3.OperationalError:
                            pass
                self.db.execute('DELETE FROM chat_turn WHERE session=?', (sid,))
            for aid in agent_ids:
                self.db.execute('DELETE FROM demo_assignment WHERE agent=?', (aid,))
                self.db.execute('DELETE FROM demo_employee WHERE id=?', (aid,))
            self.db.execute('DELETE FROM chat_session WHERE project=?', (clean,))
            self.db.execute('DELETE FROM agent_profile WHERE project=?', (clean,))
            self.db.execute('DELETE FROM demo_project_skill WHERE project=?', (clean,))
            self.db.execute('DELETE FROM demo_manager_applied WHERE project=?', (clean,))
            self.db.execute('DELETE FROM demo_department WHERE project=?', (clean,))
            self.db.execute('DELETE FROM demo_project WHERE name=?', (clean,))
            self.audit('project.delete', clean)
        return True

    def set_autonomy(self, project, value):
        if type(value) is not int or not 0 <= value <= 5:
            raise ValueError('İnisiyatif 0–5 olmalı.')
        with self.office.transaction():
            if not self.db.execute('UPDATE demo_project SET autonomy=? WHERE name=?', (value, project)).rowcount:
                raise LookupError('Proje yok.')
            self.audit('project.autonomy', f'{project}: {value}')

    def departments(self, project):
        return [r[0] for r in self.db.execute('SELECT name FROM demo_department WHERE project=? ORDER BY name', (project,))]

    def add_department(self, project, name):
        with self.office.transaction():
            self.db.execute('INSERT INTO demo_department VALUES(?,?)', (project, label(name)))
            self.audit('department.create', f'{project}: {name}')

    def agents(self, project, archived=False):
        return [dict(r) for r in self.db.execute('''SELECT e.*,a.name,s.department,s.project,s.model,s.effort
          FROM demo_employee e JOIN agent_profile a ON a.id=e.id JOIN chat_session s ON s.id=e.session
          WHERE s.project=? AND e.archived=? ORDER BY a.name''', (project,int(archived)))]

    def graph_skill_counts(self, project):
        return dict(self.db.execute("""SELECT e.id,COUNT(k.id) FROM demo_employee e
            JOIN chat_session s ON s.id=e.session LEFT JOIN demo_assignment a ON a.agent=e.id
            LEFT JOIN demo_skill k ON k.id=a.skill WHERE s.project=? AND e.archived=0 GROUP BY e.id""", (project,)))

    def graph_task_states(self, project):
        return dict(self.db.execute("""SELECT s.id,t.state FROM chat_session s JOIN chat_turn t
            ON t.rowid=(SELECT MAX(rowid) FROM chat_turn WHERE session=s.id) WHERE s.project=?""", (project,)))

    def agent(self, project, agent):
        row = next((r for r in self.agents(project) if r['id']==agent), None)
        if not row:
            raise LookupError('Etkin çalışan bu projede bulunamadı.')
        return row

    def add_agent(self, project, department, name, role, effort='medium'):
        with self.office.transaction():
            return self._add_agent(project, department, name, role, effort)

    def _add_agent(self, project, department, name, role, effort='medium'):
        name = label(name)
        if role not in ROLES or effort not in EFFORTS or department not in self.departments(project):
            raise ValueError('Geçersiz rol, departman veya efor.')
        if (role == 'Observer') != (department == 'Danışmanlık'):
            raise ValueError('Gözlemci yalnızca bağımsız Danışmanlık bölümünde olmalı.')
        agent, session = str(uuid4()), str(uuid4())
        self.db.execute('INSERT INTO agent_profile VALUES(?,?,?)', (agent,project,name))
        self.db.execute('INSERT INTO chat_session VALUES(?,?,?,?,?,?,?,?,NULL,NULL)',
                        (session,DemoProvider.name,ACCOUNT,project,department,agent,MODEL,effort))
        self.db.execute('INSERT INTO demo_employee(id,session,role) VALUES(?,?,?)', (agent,session,role))
        self.audit('agent.create', f'{project}: {name}')
        return agent

    def _add_role(self, project, role):
        if role not in ROLES or not self.departments(project):
            raise ValueError('Geçersiz rol veya proje.')
        dep=ROLE_DEPARTMENTS[role]
        if dep not in self.departments(project):
            self.db.execute('INSERT INTO demo_department VALUES(?,?)',(project,dep))
            self.audit('department.create',f'{project}: {dep}')
        used={r[0] for r in self.db.execute('SELECT name FROM agent_profile WHERE project=?',(project,))}
        base=TITLES[role]; name=base; i=2
        while name in used:
            name=f'{base} {i}';i+=1
        return self._add_agent(project,dep,name,role)

    def add_role(self, project, role):
        """Manual palette action. A new agent gets a distinct identity and session."""
        with self.office.transaction():
            return self._add_role(project,role)

    def seed_base(self, project):
        """Fresh projects start lean; existing installations are not modified."""
        with self.office.transaction():
            existing={a['role'] for a in self.agents(project)+self.agents(project,True)}
            for role in ('Manager','Prompt Architect','Observer'):
                if role not in existing:self._add_role(project,role)

    def _recommended_skills(self, project, role, prompt, agent=None):
        if agent and agent['locked']:return []
        assigned={s['name'] for s in self.assigned(agent['id'])} if agent else set()
        remaining = MAX_AGENT_SKILLS - len(self.assigned(agent['id'])) if agent else MAX_AGENT_SKILLS
        result=[]
        for name in suggested_skill_names(role,prompt):
            if len(result) >= remaining:break
            if name in assigned:continue
            # Prefer an already activated version; otherwise the latest approved one.
            row=self.db.execute("""SELECT s.id,s.name,s.digest,s.content FROM demo_skill s
                LEFT JOIN demo_project_skill p ON p.skill=s.id AND p.project=?
                WHERE s.name=? AND s.state='approved' AND NOT EXISTS (SELECT 1 FROM lab_archive ar WHERE ar.skill=s.id)
                ORDER BY (p.skill IS NOT NULL) DESC,s.rowid DESC LIMIT 1""",(project,name)).fetchone()
            if row and digest(row['content'])==row['digest']:
                result.append({k:row[k] for k in ('id','name','digest')})
        return result

    def preview_team(self, project, prompt):
        if not self.departments(project):raise LookupError('Proje yok.')
        agents=self.agents(project);plan=[]
        for role in plan_roles(prompt):
            a=next((a for a in agents if a['role']==role),None)
            item={'role':role,'action':'reuse' if a else 'create'}
            if a:item['agent']={k:a[k] for k in ('id','name','session','locked','effort')}
            item['skills']=self._recommended_skills(project,role,prompt,a)
            if a:item['assigned']=self.assigned(a['id'])
            plan.append(item)
        return plan

    def queue_planned(self, project, prompt, expected=None):
        """Atomic, user-approved simulated plan; approved Skills only."""
        with self.office.transaction():
            plan=self.preview_team(project,prompt)
            if expected is not None and plan!=expected:raise Blocked('Ekip veya Skill planı değişti; yeniden incele.')
            group=str(uuid4());prev=None;refs=[]
            for item in plan:
                if item.get('agent'):
                    a=self.agent(project,item['agent']['id']);self._idle(a['session']);aid=a['id']
                else:aid=self._add_role(project,item['role'])
                for skill in item['skills']:
                    self._activate_skill(project,skill['id'])
                    self._assign_skill(project,aid,skill['id'],by_manager=True)
                ref=self._queue(project,aid,prompt,group)
                if prev:self.db.execute('INSERT INTO demo_dependency VALUES(?,?)',(ref,prev))
                prev=ref;refs.append(ref)
            self.audit('team.plan.demo',group)
            return refs

    def seed_team(self, project):
        with self.office.transaction():
            if not self.departments(project):
                raise LookupError('Proje yok.')
            existing = {a['role'] for a in self.agents(project)+self.agents(project, True)}
            for role in ('Manager','Prompt Architect','Developer','QA','Critic','UX','Observer'):
                if role not in existing:
                    self._add_role(project, role)

    def _idle(self, session):
        if self.db.execute("SELECT 1 FROM chat_turn WHERE session=? AND state IN ('ready','quota_paused','dispatching','uncertain')", (session,)).fetchone():
            raise Blocked('Açık görev varken ayar değiştirilemez.')

    def configure(self, project, agent, effort, locked):
        if effort not in EFFORTS:
            raise ValueError('Geçersiz efor.')
        with self.office.transaction():
            a = self.agent(project, agent)
            self._idle(a['session'])
            # Only the explicit local operator can call this. Start a new session when settings change.
            if effort != a['effort']:
                new = str(uuid4())
                self.db.execute('INSERT INTO chat_session VALUES(?,?,?,?,?,?,?,?,NULL,NULL)',
                                (new,DemoProvider.name,ACCOUNT,project,a['department'],agent,MODEL,effort))
                self.db.execute('UPDATE demo_employee SET session=? WHERE id=?', (new,agent))
            self.db.execute('UPDATE demo_employee SET locked=? WHERE id=?', (int(bool(locked)),agent))
            self.audit('agent.configure', a['name'])

    def _live_idle(self, project, agent):
        location=self.db.execute('PRAGMA database_list').fetchone()[2]
        if not location:return  # in-memory database has no associated live ledger
        path=Path(location).parent/'live-office.sqlite'
        if not path.exists():return
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as ledger:
                for (raw,) in ledger.execute("SELECT agents FROM live_job WHERE project=? AND state IN ('ready','running','paused','uncertain')",(project,)):
                    if any(a['id']==agent for a in json.loads(raw)):
                        raise Blocked('Çalışanın açık veya belirsiz canlı görevi var; arşivlenemez.')
        except (sqlite3.Error,ValueError,KeyError,TypeError) as exc:
            raise Blocked('Canlı görev kaydı doğrulanamadı; arşivleme engellendi.') from exc

    def archive(self, project, agent, restore=False):
        with self.office.transaction():
            a = next((a for a in self.agents(project, archived=restore) if a['id']==agent),None)
            if not a:
                raise LookupError('Çalışan bulunamadı.')
            self._idle(a['session'])
            if not restore:self._live_idle(project,agent)
            self.db.execute('UPDATE demo_employee SET archived=? WHERE id=?', (int(not restore),agent))
            self.audit('agent.restore' if restore else 'agent.archive', a['name'])

    def skills(self):
        return [dict(r) for r in self.db.execute('SELECT s.*, EXISTS(SELECT 1 FROM lab_archive a WHERE a.skill=s.id) AS archived FROM demo_skill s ORDER BY name,s.rowid DESC')]

    def import_skill(self, path: Path):
        path = Path(path).absolute()
        _check_ancestors(path)
        info = _check(path)
        if (path.name.lower() != 'skill.md' or info is None or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_size > 65536):
            raise ValueError('Yalnızca en fazla 64 KiB tek bağlantılı SKILL.md alınır.')
        with path.open('rb') as f:
            opened = os.fstat(f.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or opened.st_nlink != 1:
                raise ValueError('Skill dosyası değişti.')
            raw = f.read(65537)
        if len(raw)>65536:
            raise ValueError('Skill çok büyük.')
        return self.import_text(raw.decode('utf-8-sig'), str(path.name))

    def import_text(self, content, source):
        if not isinstance(content,str) or len(content.encode('utf-8')) > 65536 or '\x00' in content:
            raise ValueError('Geçersiz Skill metni.')
        digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
        with self.office.transaction():
            old = self.db.execute('SELECT id FROM demo_skill WHERE digest=?', (digest,)).fetchone()
            if old:
                return old[0]
            lines=content.splitlines(); end=next((i for i,line in enumerate(lines[1:],1) if line.strip()=='---'),0)
            header='\n'.join(lines[1:end]) if lines and lines[0].strip()=='---' and end else ''
            name = re.search(r'^name:[ \t]*([a-z0-9-]+)[ \t]*$', header, re.M)
            ref = str(uuid4())
            self.db.execute('INSERT INTO demo_skill VALUES(?,?,?,?,?,?,NULL)',
                            (ref,name.group(1) if name else 'invalid-skill',source,content,digest,'lab'))
            self.audit('skill.import', ref)
        return ref

    def inspect_skill(self, ref):
        row = self.db.execute('SELECT * FROM demo_skill WHERE id=?', (ref,)).fetchone()
        if not row:
            raise LookupError('Skill bulunamadı.')
        if row['state'] != 'lab':
            raise Blocked('Yalnızca Lab sürümü test edilebilir.')
        report = analyze(row)
        with self.office.transaction():
            self.db.execute('UPDATE demo_skill SET report=? WHERE id=? AND state=\'lab\'', (json.dumps(report),ref))
            self.audit('skill.inspect', ref)
        return report

    def decide_skill(self, ref, approve, confirmed=False):
        with self.office.transaction():
            row = self.db.execute('SELECT * FROM demo_skill WHERE id=? AND state=\'lab\'',(ref,)).fetchone()
            if not row:
                raise LookupError('Lab sürümü bulunamadı.')
            if approve and (not confirmed or not row['report'] or not json.loads(row['report'])['passed']
                            or not analyze(row)['passed']):
                raise Blocked('Geçen statik kontrol ve açık kullanıcı onayı gerekli.')
            self.db.execute('UPDATE demo_skill SET state=? WHERE id=?', ('approved' if approve else 'rejected',ref))
            self.audit('skill.approve' if approve else 'skill.reject',ref)

    def _activate_skill(self, project, skill):
        row=self.db.execute("SELECT * FROM demo_skill WHERE id=? AND state='approved' AND NOT EXISTS(SELECT 1 FROM lab_archive a WHERE a.skill=demo_skill.id)",(skill,)).fetchone()
        if not row or digest(row['content'])!=row['digest']:
            raise Blocked('Yalnızca bütünlüğü doğrulanmış, onaylı Skill kullanılabilir.')
        if self.db.execute('''SELECT 1 FROM demo_project_skill p JOIN demo_skill s ON s.id=p.skill
            WHERE p.project=? AND s.name=? AND s.id<>?''',(project,row['name'],skill)).fetchone():
            raise Blocked('Bu Skill ailesinin etkin sürümü var; Sürüm değiştir kullan.')
        self.db.execute('INSERT OR IGNORE INTO demo_project_skill VALUES(?,?)',(project,skill))
        self.audit('skill.activate',f'{project}: {skill}')

    def activate_skill(self, project, skill):
        with self.office.transaction():self._activate_skill(project,skill)

    def _assign_skill(self, project, agent, skill, remove=False, by_manager=False):
        a=self.agent(project,agent)
        if by_manager:
            if a['locked'] or a['role']=='Observer':raise Blocked('Yönetici kilitli veya bağımsız çalışanı değiştiremez.')
            self._idle(a['session'])
        if remove:
            self.db.execute('DELETE FROM demo_assignment WHERE agent=? AND skill=?',(agent,skill))
            self.audit('skill.unassign',f'{a["name"]}: {skill}')
            return
        row=self.db.execute("""SELECT s.* FROM demo_project_skill p JOIN demo_skill s ON s.id=p.skill
                WHERE p.project=? AND p.skill=? AND s.state='approved' AND NOT EXISTS(SELECT 1 FROM lab_archive a WHERE a.skill=s.id)""",(project,skill)).fetchone()
        if not row or digest(row['content'])!=row['digest']:
            raise Blocked('Skill önce bu projede etkinleştirilmeli ve bütünlüğü doğrulanmalı.')
        if not remove and self.db.execute('''SELECT 1 FROM demo_assignment a JOIN demo_skill s ON s.id=a.skill
            WHERE a.agent=? AND s.name=? AND s.id<>?''',(agent,row['name'],skill)).fetchone():
            raise Blocked('Aynı Skill ailesinden bir sürüm atanmış.')
        if not remove and not self.db.execute('SELECT 1 FROM demo_assignment WHERE agent=? AND skill=?',(agent,skill)).fetchone():
            if self.db.execute('SELECT count(*) FROM demo_assignment WHERE agent=?',(agent,)).fetchone()[0] >= MAX_AGENT_SKILLS:
                raise Blocked('Çalışan başına en fazla 3 Skill; önce birini kaldır.')
        self.db.execute('DELETE FROM demo_assignment WHERE agent=? AND skill=?' if remove else
                        'INSERT OR IGNORE INTO demo_assignment VALUES(?,?)',(agent,skill))
        self.audit('skill.unassign' if remove else 'skill.assign',f'{a["name"]}: {skill}')

    def assign_skill(self, project, agent, skill, remove=False, by_manager=False):
        with self.office.transaction():self._assign_skill(project,agent,skill,remove,by_manager)

    def assigned(self, agent):
        return [dict(r) for r in self.db.execute('SELECT s.id,s.name,s.digest FROM demo_skill s JOIN demo_assignment a ON a.skill=s.id WHERE a.agent=? ORDER BY s.name',(agent,))]

    def _queue(self, project, agent, prompt, task=None):
        if not isinstance(prompt,str) or not 0<len(prompt.strip())<=8192 or len(prompt)>8192:
            raise ValueError('Görev 1–8192 karakter olmalı.')
        a = self.agent(project,agent)
        if a['role']=='Observer':
            raise Blocked('Gözlemci görev yürütmez.')
        autonomy = self.db.execute('SELECT autonomy FROM demo_project WHERE name=?',(project,)).fetchone()[0]
        ref = self.office.queue(a['session'], task or str(uuid4()), prompt)
        self.db.execute('INSERT INTO demo_snapshot VALUES(?,?,?,?)', (ref,a['role'],autonomy,json.dumps(self.assigned(agent))))
        self.audit('task.queue',ref)
        return ref

    def queue(self, project, agent, prompt, task=None):
        with self.office.transaction():
            return self._queue(project,agent,prompt,task)

    def queue_team(self, project, prompt):
        """Fixed, explicit test pipeline, not an AI-generated plan."""
        roles=('Prompt Architect','Manager','Developer','QA','Critic')
        with self.office.transaction():
            agents=self.agents(project)
            chosen=[next((a for a in agents if a['role']==r),None) for r in roles]
            if not all(chosen):
                raise Blocked('Ekip testi için İstek Mimarı, Yönetici, Geliştirici, QA ve Eleştirmen gerekli.')
            for a in chosen:
                self._idle(a['session'])
            group=str(uuid4()); prev=None; refs=[]
            for a in chosen:
                ref=self._queue(project,a['id'],prompt,group)
                if prev:
                    self.db.execute('INSERT INTO demo_dependency VALUES(?,?)',(ref,prev))
                prev=ref; refs.append(ref)
            self.audit('team.queue',group)
            return refs

    def tasks(self, project):
        return [dict(r) for r in self.db.execute('''SELECT t.*,a.name,s.model,s.effort,s.department,d.role,d.autonomy,d.skills,pr.state AS prerequisite_state
            FROM chat_turn t JOIN chat_session s ON s.id=t.session JOIN agent_profile a ON a.id=s.agent
            LEFT JOIN demo_snapshot d ON d.turn=t.id LEFT JOIN demo_dependency dep ON dep.turn=t.id
            LEFT JOIN chat_turn pr ON pr.id=dep.prerequisite WHERE s.project=? ORDER BY t.rowid DESC''',(project,))]

    def cancel(self, project, operation):
        with self.office.transaction():
            if not self.db.execute("""UPDATE chat_turn SET state='cancelled' WHERE id=? AND state IN ('ready','quota_paused')
                AND session IN (SELECT id FROM chat_session WHERE project=?)""",(operation,project)).rowcount:
                raise Blocked('Yalnız bekleyen görev iptal edilebilir.')
            self.audit('task.cancel',operation)
            descendants=self.db.execute("""WITH RECURSIVE downstream(id) AS (
              SELECT turn FROM demo_dependency WHERE prerequisite=? UNION
              SELECT d.turn FROM demo_dependency d JOIN downstream p ON d.prerequisite=p.id)
              SELECT id FROM downstream""",(operation,)).fetchall()
            for child in descendants:
                if self.db.execute("UPDATE chat_turn SET state='cancelled' WHERE id=? AND state IN ('ready','quota_paused')",(child[0],)).rowcount:
                    self.audit('task.cancel_dependency',child[0])

    def stop(self, stopped=True):
        with self.office.transaction():
            self.db.execute('UPDATE demo_control SET stopped=? WHERE id=1',(int(bool(stopped)),))
            self.audit('queue.stop' if stopped else 'queue.resume','demo')

    def stopped(self):
        return bool(self.db.execute('SELECT stopped FROM demo_control WHERE id=1').fetchone()[0])

    def simulate_quota(self, seconds=20, now=None):
        if type(seconds) is not int or not 1<=seconds<=3600:
            raise ValueError('Demo kota süresi 1–3600 sn.')
        now=int(time.time()) if now is None else now
        self.db.execute('INSERT OR REPLACE INTO demo_quota VALUES(?,?)',(ACCOUNT,now+seconds))
        self.audit('quota.simulate',str(seconds))

    def quota(self, now=None):
        now=int(time.time()) if now is None else now
        row=self.db.execute('SELECT reset_at FROM demo_quota WHERE account=?',(ACCOUNT,)).fetchone()
        return max(0,row[0]-now) if row else 0

    def _block_failed_dependencies(self):
        with self.office.transaction():
            while True:
                rows=self.db.execute("""SELECT t.id,p.id AS prior FROM chat_turn t JOIN demo_dependency d ON d.turn=t.id
                    JOIN chat_turn p ON p.id=d.prerequisite WHERE t.state IN ('ready','quota_paused')
                    AND p.state IN ('failed','cancelled','interrupted')""").fetchall()
                if not rows:break
                for row in rows:
                    self.db.execute("UPDATE chat_turn SET state='failed',answer=? WHERE id=?",('Önceki görev tamamlanmadı: '+row['prior'],row['id']))
                    self.audit('task.dependency_block',row['id'])

    def tick(self, now=None):
        if self.stopped():
            return {}
        self.recover(only_uncertain=True)
        self.missions.advance()
        self._block_failed_dependencies()
        self.provider.now = int(time.time()) if now is None else now
        now=self.provider.now
        # One eligible turn per iteration; deterministic, no model needed for routing.
        row=self.db.execute("""SELECT t.id FROM chat_turn t JOIN chat_session s ON s.id=t.session
            LEFT JOIN chat_pause p ON p.provider=s.provider AND p.account=s.account
            LEFT JOIN demo_dependency d ON d.turn=t.id LEFT JOIN chat_turn prior ON prior.id=d.prerequisite
            LEFT JOIN demo_mission_step ms ON ms.turn=t.id LEFT JOIN demo_mission m ON m.id=ms.mission
            WHERE s.provider=? AND t.state IN ('ready','quota_paused')
            AND (ms.turn IS NULL OR m.state='active')
            AND (p.next_probe IS NULL OR p.next_probe<=?)
            AND (d.turn IS NULL OR prior.state='completed') ORDER BY t.rowid LIMIT 1""",
            (self.provider.name,now)).fetchone()
        if not row:
            return {}
        try:
            state=self.office.step(row[0],self.provider,now)
            if state=='uncertain':
                self.recover(only_uncertain=True)
                state=self.db.execute('SELECT state FROM chat_turn WHERE id=?',(row[0],)).fetchone()[0]
            self.missions.advance()
            return {row[0]:state}
        except ContextInvalid as e:
            with self.office.transaction():
                if self.db.execute("UPDATE chat_turn SET state='failed',answer=? WHERE id=? AND state IN ('ready','quota_paused')",(str(e),row[0])).rowcount:self.audit('task.context_block',row[0])
            self.missions.advance()
            return {row[0]:self.db.execute('SELECT state FROM chat_turn WHERE id=?',(row[0],)).fetchone()[0]}
        except Blocked as e:
            return {row[0]:str(e)}

    def recover(self, *, only_uncertain=False):
        # Local receipts are stronger than an unacknowledged turn. Reconcile
        # atomically, restoring synthetic deltas as well as the answer. No
        # provider call or automatic replay. Unknown receipts remain unknown.
        with self.office.transaction():
            states="('uncertain')" if only_uncertain else "('dispatching','uncertain')"
            rows=self.db.execute(f"""SELECT t.id,t.session,r.rowid AS receipt_row,r.thread,r.answer,r.usage
                     FROM chat_turn t JOIN demo_receipt r ON r.operation=t.id
                     WHERE t.state IN {states}""").fetchall()
            for row in rows:
                session=self.office.context(row['id'])
                if session['thread'] not in (None,row['thread']):continue
                prev=self.db.execute("""SELECT r.usage,t.session FROM demo_receipt r JOIN chat_turn t ON t.id=r.operation
                    WHERE r.thread=? AND r.rowid<? ORDER BY r.rowid DESC LIMIT 1""",(row['thread'],row['receipt_row'])).fetchone()
                if prev and prev['session']!=row['session']:continue
                try:
                    end=json.loads(row['usage']);base=json.loads(prev['usage']) if prev else {}
                    delta={k:end[k]-base.get(k,0) for k in METRICS
                           if type(end.get(k)) is int and type(base.get(k,0)) is int and 0<=base.get(k,0)<=end[k]}
                except (ValueError,TypeError,KeyError,AttributeError):continue
                if set(delta)!=set(METRICS):continue
                self.db.execute("UPDATE chat_turn SET state='completed',remote_turn=?,answer=?,usage=? WHERE id=?",
                                (row['id'],row['answer'],json.dumps(delta),row['id']))
                self.db.execute('UPDATE chat_session SET thread=?,baseline=? WHERE id=?',(row['thread'],row['usage'],row['session']))
                self.audit('task.receipt_recovered',row['id'])

    def backup(self, path: Path):
        # Exclusive creation; do not overwrite the active database or a prior backup.
        with path.open('xb'):
            pass
        try:
            target=sqlite3.connect(path)
            try:
                self.db.backup(target)
                if target.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                    raise ValueError('Yedek doğrulanamadı.')
            finally:
                target.close()
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        self.audit('backup.create',path.name)

    def observer(self, project, question=''):
        agents=self.agents(project)
        tasks=self.tasks(project)
        counts={state:sum(t['state']==state for t in tasks) for state in ('ready','quota_paused','completed','uncertain')}
        roles=', '.join(TITLES[a['role']] for a in agents) or 'yok'
        return (f'[YEREL ÖZET • YZ danışmanı değil]\nProje: {project}\nEkip: {roles}\n'
                f'Bekleyen: {counts["ready"]} | Kota: {counts["quota_paused"]} | Tamamlanan: {counts["completed"]} | Belirsiz: {counts["uncertain"]}\n'
                f'Gerçek model bağlantısı kapalı. Sorunuz: {question[:500]}')

    def draft_prompt(self, project, question):
        # Preview only; caller explicitly queues if desired.
        if not question.strip():
            raise ValueError('Önce isteğini yaz.')
        return (f'Proje: {project}\nAmaç: {question.strip()}\nKısıtlar: Mevcut kararları koru; gereksiz model çağrısı yapma.\n'
                'Çıktı: Yapılan işleri, test kanıtlarını ve açık engelleri raporla.')
