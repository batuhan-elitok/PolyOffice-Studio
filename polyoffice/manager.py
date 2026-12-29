"""Validated, user-approved local organization actions. No model execution.

A future provider may *propose* these actions, but must not obtain the UI's
approval capability. All changes run in one SQLite transaction.
"""
from dataclasses import dataclass
from uuid import uuid4
import json
from .conversations import Blocked
from .dispatch_context import serialize, digest


@dataclass(frozen=True)
class ChangePlan:
    id: str
    project: str
    manager: str
    actions: str
    baseline: str
    summary: tuple


class ManagerTools:
    def __init__(self, office):self.office=office;self.db=office.db

    def _actor(self, project, manager):
        a=self.office.agent(project,manager)
        if a['role']!='Manager':raise Blocked('Bu araçlar yalnız etkin yöneticiye açık.')
        return a

    def _fingerprint(self, project):
        d=self.office
        active=d.agents(project);archived=d.agents(project,True)
        return digest(serialize({'agents':active+archived,'departments':d.departments(project),
            'assignments':{a['id']:d.assigned(a['id']) for a in active+archived},
            'skills':[(s['id'],s['name'],s['digest'],s['state'],s['archived'],digest(s['content'])) for s in d.skills()],
            'active_skills':[r[0] for r in self.db.execute('SELECT skill FROM demo_project_skill WHERE project=? ORDER BY skill',(project,))],
            'open':[(t['id'],t['session'],t['state']) for t in d.tasks(project) if t['state'] in ('ready','quota_paused','dispatching','uncertain')]}))

    def _target(self, project, manager, aid):
        a=self.office.agent(project,aid)
        if a['locked'] or a['role']=='Observer':raise Blocked('Kilitli veya bağımsız çalışanı yönetici değiştiremez.')
        self.office._idle(a['session'])
        return a

    def _apply(self, project, manager, actions):
        from .demo import label, ROLES, EFFORTS, MODEL, ACCOUNT, DemoProvider
        d=self.office;self._actor(project,manager)
        if not isinstance(actions,list) or not 1<=len(actions)<=20:raise ValueError('1–20 yönetim işlemi gerekli.')
        summary=[]
        fields={'create_agent':{'op','role'},'create_specialist':{'op','role','skill'},'create_department':{'op','name'},'archive_agent':{'op','agent'},
            'set_effort':{'op','agent','effort'},'move_agent':{'op','agent','department'},'rename_agent':{'op','agent','name'},
            'activate_skill':{'op','skill'},'assign_skill':{'op','agent','skill'},'remove_skill':{'op','agent','skill'}}
        for action in actions:
            if not isinstance(action,dict) or not all(isinstance(v,str) for v in action.values()) or action.get('op') not in fields or set(action)!=fields[action['op']]:
                raise ValueError('Geçersiz yönetici işlemi veya parametreleri.')
            op=action['op']
            if op=='create_specialist':
                if action['role'] not in ROLES or action['role'] in ('Manager','Observer'):raise Blocked('Yalnız uzman oluşturulabilir.')
                aid=d._add_role(project,action['role']);name=d.agent(project,aid)['name']
                summary.append('Uzman ekle: '+name)
                if action['skill']:
                    d._activate_skill(project,action['skill']);d._assign_skill(project,aid,action['skill'],by_manager=True)
                    summary.append(name+': Skill ata · '+self.db.execute('SELECT name FROM demo_skill WHERE id=?',(action['skill'],)).fetchone()[0])
                continue
            if op=='create_agent':
                if action['role'] not in ROLES or action['role']=='Observer':raise Blocked('Gözlemciyi yalnız kullanıcı yönetir.')
                aid=d._add_role(project,action['role']);summary.append('Çalışan ekle: '+d.agent(project,aid)['name']);continue
            if op=='create_department':
                name=label(action['name']);self.db.execute('INSERT INTO demo_department VALUES(?,?)',(project,name));d.audit('department.create',f'{project}: {name}');summary.append('Departman ekle: '+name);continue
            if op=='activate_skill':
                d._activate_skill(project,action['skill']);summary.append('Skill etkinleştir: '+self.db.execute('SELECT name FROM demo_skill WHERE id=?',(action['skill'],)).fetchone()[0]);continue
            a=self._target(project,manager,action['agent']);name=a['name'];aid=a['id']
            if op=='archive_agent':
                if aid==manager:raise Blocked('Yönetici kendisini arşivleyemez.')
                d._live_idle(project,aid)
                self.db.execute('UPDATE demo_employee SET archived=1 WHERE id=?',(aid,));d.audit('agent.archive',name);summary.append('Arşivle: '+name)
            elif op in ('set_effort','move_agent'):
                effort=action.get('effort',a['effort']);department=action.get('department',a['department'])
                if effort not in EFFORTS or department not in d.departments(project) or department=='Danışmanlık':raise ValueError('Geçersiz efor veya departman.')
                if (effort,department)!=(a['effort'],a['department']):
                    session=str(uuid4());self.db.execute('INSERT INTO chat_session VALUES(?,?,?,?,?,?,?,?,NULL,NULL)',(session,DemoProvider.name,ACCOUNT,project,department,aid,MODEL,effort));self.db.execute('UPDATE demo_employee SET session=? WHERE id=?',(session,aid))
                summary.append(f'{name}: {department} / {effort}');d.audit('agent.configure',name)
            elif op=='rename_agent':
                new=label(action['name']);self.db.execute('UPDATE agent_profile SET name=? WHERE id=?',(new,aid));d.audit('agent.rename',name+' → '+new);summary.append(name+' → '+new)
            else:
                sid=action['skill']
                if op=='assign_skill':d._activate_skill(project,sid)
                d._assign_skill(project,aid,sid,remove=op=='remove_skill',by_manager=True)
                title=self.db.execute('SELECT name FROM demo_skill WHERE id=?',(sid,)).fetchone()[0]
                summary.append(f'{name}: '+('Skill ata · ' if op=='assign_skill' else 'Skill kaldır · ')+title)
        return tuple(summary)

    def preview(self, project, manager, actions):
        """Dry-run in a savepoint. No changes, IDs or audit records survive."""
        text=serialize(actions)
        if len(text.encode('utf-8'))>12000:raise ValueError('Yönetim planı çok büyük.')
        with self.office.office.transaction():
            self._actor(project,manager);baseline=self._fingerprint(project)
            self.db.execute('SAVEPOINT manager_preview')
            try:summary=self._apply(project,manager,json.loads(text))
            finally:self.db.execute('ROLLBACK TO manager_preview');self.db.execute('RELEASE manager_preview')
        return ChangePlan(str(uuid4()),project,manager,text,baseline,summary)

    def execute(self, plan, *, confirmed=False):
        if confirmed is not True or not isinstance(plan,ChangePlan):raise Blocked('Açık kullanıcı onayı gerekli.')
        with self.office.office.transaction():
            self._actor(plan.project,plan.manager)
            if self.db.execute('SELECT 1 FROM demo_manager_applied WHERE id=?',(plan.id,)).fetchone():raise Blocked('Bu plan daha önce uygulandı.')
            if self._fingerprint(plan.project)!=plan.baseline:raise Blocked('Ekip veya Skill durumu değişti; planı yeniden oluştur.')
            summary=self._apply(plan.project,plan.manager,json.loads(plan.actions))
            if summary!=plan.summary:raise Blocked('Uygulanacak plan önizlemeyle uyuşmuyor.')
            self.db.execute('INSERT INTO demo_manager_applied VALUES(?,?)',(plan.id,plan.project));self.office.audit('manager.apply',plan.id+' · '+'; '.join(summary))
            return summary
