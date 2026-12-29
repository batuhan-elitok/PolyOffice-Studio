"""Persistent, bounded offline missions. Evidence is explicitly synthetic.

The production provider is not connected to this scheduler. Every planned turn
has a durable id, pinned binding, and ordered dependency. Revision rounds are
created transactionally after independent fixture evidence, never by free text.
"""
import json
import time
from uuid import uuid4

from .conversations import Blocked
from .dispatch_context import digest, serialize

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS demo_mission(id TEXT PRIMARY KEY,
        project TEXT NOT NULL REFERENCES demo_project(name), goal TEXT NOT NULL,
        criteria TEXT NOT NULL, state TEXT NOT NULL, created INTEGER NOT NULL,
        updated INTEGER NOT NULL, autonomy INTEGER NOT NULL, round INTEGER NOT NULL,
        max_revisions INTEGER NOT NULL, max_turns INTEGER NOT NULL,
        max_tokens INTEGER NOT NULL, max_active_seconds INTEGER NOT NULL,
        fixture TEXT NOT NULL, pins TEXT NOT NULL, reason TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_mission_step(turn TEXT PRIMARY KEY REFERENCES chat_turn(id),
        mission TEXT NOT NULL REFERENCES demo_mission(id), round INTEGER NOT NULL,
        ordinal INTEGER NOT NULL, role TEXT NOT NULL, UNIQUE(mission,round,ordinal))""",
    """CREATE TABLE IF NOT EXISTS demo_mission_permit(turn TEXT PRIMARY KEY REFERENCES demo_mission_step(turn),
        cost INTEGER NOT NULL CHECK(cost>=0), started INTEGER NOT NULL, elapsed_ms INTEGER)""",
    """CREATE TABLE IF NOT EXISTS demo_mission_evidence(turn TEXT PRIMARY KEY REFERENCES demo_mission_step(turn),
        verdict TEXT NOT NULL, finding TEXT NOT NULL, answer_digest TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS demo_mission_checkpoint(seq INTEGER PRIMARY KEY,
        mission TEXT NOT NULL REFERENCES demo_mission(id), at INTEGER NOT NULL,
        event TEXT NOT NULL, detail TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS demo_mission_project_idx ON demo_mission(project,created)",
)
TERMINAL = ('succeeded', 'review', 'failed', 'cancelled', 'exhausted')
OPEN_TURNS = ('ready', 'quota_paused', 'dispatching', 'uncertain')
FIXTURES = ('pass', 'repair', 'stalled')


def mission_plan(office, project, goal):
    """Offline role selection plus mandatory independent review for missions."""
    plan = office.preview_team(project, goal)
    # Even a small mission must have an independent QA and critic; direct chat
    # stays available for tasks that do not justify this overhead.
    roles = [x['role'] for x in plan]
    agents = office.agents(project)
    for role in ('QA', 'Critic'):
        if role in roles:
            continue
        a = next((x for x in agents if x['role'] == role), None)
        item = {'role': role, 'action': 'reuse' if a else 'create',
                'skills': office._recommended_skills(project, role, goal, a)}
        if a:
            item['agent'] = {k:a[k] for k in ('id','name','session','locked','effort')}
            item['assigned'] = office.assigned(a['id'])
        plan.append(item)
    # Review stages always follow implementation and other specialists.
    return [x for x in plan if x['role'] not in ('QA','Critic')] + [
        next(x for x in plan if x['role']==role) for role in ('QA','Critic')]


class MissionEngine:
    def __init__(self, office):
        self.office = office
        self.db = office.db
        with office.office.transaction():
            for sql in SCHEMA:
                self.db.execute(sql)

    def _get(self, project, mission):
        row = self.db.execute('SELECT * FROM demo_mission WHERE project=? AND id=?', (project, mission)).fetchone()
        if not row:
            raise LookupError('Misyon bu projede bulunamadı.')
        return row

    def preview(self, project, goal):
        return mission_plan(self.office, project, goal)

    def create(self, project, goal, criteria, *, max_turns=24, max_tokens=25000,
               max_revisions=2, max_active_seconds=3600, fixture='pass', expected=None, confirmed=False):
        if confirmed is not True:
            raise Blocked('Misyon planı için açık onay gerekli.')
        for value, lo, hi in ((max_turns, 3, 100), (max_tokens, 100, 1000000),
                              (max_revisions, 0, 10), (max_active_seconds, 1, 86400)):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError('Geçersiz misyon bütçesi.')
        if fixture not in FIXTURES:
            raise ValueError('Geçersiz simülasyon senaryosu.')
        if not isinstance(criteria, str) or not criteria.strip() or len(criteria.encode('utf-8')) > 1500:
            raise ValueError('Kabul ölçütü gerekli (en fazla 1500 bayt).')
        if not isinstance(goal, str) or not goal.strip() or len(goal.encode('utf-8')) > 8000:
            raise ValueError('Misyon hedefi gerekli (en fazla 8000 bayt).')
        now = int(time.time())
        with self.office.office.transaction():
            plan = self.preview(project, goal)
            if expected is None or expected != plan:
                raise Blocked('Ekip planı değişti veya önizleme eksik.')
            if len(plan) > max_turns:
                raise ValueError('İlk tur için çağrı bütçesi yetersiz.')
            pins = []
            for item in plan:
                if item.get('agent'):
                    a = self.office.agent(project,item['agent']['id'])
                    self.office._idle(a['session'])
                    aid = a['id']
                else:
                    aid = self.office._add_role(project,item['role'])
                for skill in item['skills']:
                    self.office._activate_skill(project,skill['id'])
                    self.office._assign_skill(project,aid,skill['id'],by_manager=True)
                a = self.office.agent(project,aid)
                pins.append({'agent':aid,'session':a['session'],'role':a['role'],
                             'skills':self.office.assigned(aid)})
            autonomy = self.db.execute('SELECT autonomy FROM demo_project WHERE name=?',(project,)).fetchone()[0]
            mid = str(uuid4())
            self.db.execute('INSERT INTO demo_mission VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (mid,project,goal,criteria,'active',now,now,autonomy,0,max_revisions,max_turns,
                 max_tokens,max_active_seconds,fixture,serialize(pins),'Başlatıldı.'))
            self._queue_round(self._get(project,mid), pins, 0)
            self._checkpoint(mid,'created','Simülasyon; gerçek yapay zekâ/ürün doğrulaması değil.')
            return mid

    def _checkpoint(self, mid, event, detail):
        self.db.execute('INSERT INTO demo_mission_checkpoint(mission,at,event,detail) VALUES(?,?,?,?)',
                        (mid,int(time.time()),event,detail))
        self.office.audit('mission.'+event,mid+' · '+detail)

    def _steps(self, mid, round_no=None):
        sql = '''SELECT ms.*,t.state,t.answer,t.session,t.usage,p.cost,p.elapsed_ms,
                        e.verdict,e.finding,e.answer_digest,r.answer AS receipt_answer
                 FROM demo_mission_step ms JOIN chat_turn t ON t.id=ms.turn
                 LEFT JOIN demo_mission_permit p ON p.turn=ms.turn
                 LEFT JOIN demo_mission_evidence e ON e.turn=ms.turn
                 LEFT JOIN demo_receipt r ON r.operation=ms.turn WHERE ms.mission=?'''
        args = (mid,)
        if round_no is not None:
            sql += ' AND ms.round=?';args += (round_no,)
        return self.db.execute(sql+' ORDER BY ms.round,ms.ordinal',args).fetchall()

    def _queue_round(self, m, pins, round_no):
        # Validate all bindings before creating anything; user changes are not
        # silently overwritten by a long-running mission.
        for pin in pins:
            a = self.office.agent(m['project'],pin['agent'])
            if a['session']!=pin['session'] or a['role']!=pin['role'] or self.office.assigned(a['id'])!=pin['skills']:
                raise Blocked('Sabit ajan/Skill ayarı değişti; yeni plan gerekli.')
            self.office._idle(a['session'])
        prior = self.db.execute('SELECT turn FROM demo_mission_step WHERE mission=? ORDER BY round DESC,ordinal DESC LIMIT 1',(m['id'],)).fetchone()
        prev = prior[0] if prior else None
        for i,pin in enumerate(pins):
            turn = self.office._queue(m['project'],pin['agent'],m['goal'],m['id'])
            self.db.execute('UPDATE demo_snapshot SET autonomy=? WHERE turn=?',(m['autonomy'],turn))
            self.db.execute('INSERT INTO demo_mission_step VALUES(?,?,?,?,?)',(turn,m['id'],round_no,i,pin['role']))
            if prev:
                self.db.execute('INSERT INTO demo_dependency VALUES(?,?)',(turn,prev))
            prev = turn
        self.db.execute('UPDATE demo_mission SET round=?,updated=? WHERE id=?',(round_no,int(time.time()),m['id']))

    def _set(self,m,state,reason,*,cancel_pending=False):
        self.db.execute('UPDATE demo_mission SET state=?,reason=?,updated=? WHERE id=?',
                        (state,reason,int(time.time()),m['id']))
        if cancel_pending:
            self.db.execute("UPDATE chat_turn SET state='cancelled' WHERE state IN ('ready','quota_paused') AND id IN (SELECT turn FROM demo_mission_step WHERE mission=?)",(m['id'],))
        self._checkpoint(m['id'],state,reason)

    def control(self, project, mid, action):
        with self.office.office.transaction():
            m=self._get(project,mid)
            if action=='pause' and m['state']=='active':
                self._set(m,'paused','Kullanıcı duraklattı; yeni işlem başlatılmaz.')
            elif action=='resume' and m['state']=='paused':
                self._set(m,'active','Kullanıcı devam ettirdi.')
            elif action=='cancel' and m['state'] in ('active','paused'):
                if any(s['state'] in ('dispatching','uncertain') for s in self._steps(mid)):
                    self._set(m,'review','Belirsiz işlem var; otomatik iptal/tekrar yok.',cancel_pending=True)
                else:
                    self._set(m,'cancelled','Kullanıcı iptal etti.',cancel_pending=True)
            else:
                raise Blocked('Bu durumda işlem uygulanamaz.')

    def _spent(self, mid):
        row=self.db.execute('''SELECT count(*),coalesce(sum(p.cost),0),coalesce(sum(p.elapsed_ms),0),
                         coalesce(sum(p.elapsed_ms IS NULL),0) FROM demo_mission_permit p
                         JOIN demo_mission_step s ON s.turn=p.turn WHERE s.mission=?''',(mid,)).fetchone()
        return tuple(row)

    def claim(self, turn, cost, now):
        """Called inside Office's atomic dispatch transaction; no I/O."""
        step=self.db.execute('SELECT m.* FROM demo_mission_step s JOIN demo_mission m ON m.id=s.mission WHERE s.turn=?',(turn,)).fetchone()
        if not step:return True
        if step['state']!='active':return False
        # A quota rejection with no acknowledgement may reuse its permit. An
        # ambiguous operation never gets dispatched again by Office.step.
        permit=self.db.execute('SELECT cost FROM demo_mission_permit WHERE turn=?',(turn,)).fetchone()
        if permit:
            if permit[0]!=cost:
                self._set(step,'review','Sabit simülasyon tüketimi değişti.',cancel_pending=True);return False
            return True
        calls,tokens,ms,unknown=self._spent(step['id'])
        if unknown:
            self._set(step,'review','Önceki işlemin süre kaydı eksik.',cancel_pending=True);return False
        if calls+1>step['max_turns'] or tokens+cost>step['max_tokens'] or ms>=step['max_active_seconds']*1000:
            self._set(step,'exhausted','Çağrı / sentetik token / etkin süre bütçesi doldu.',cancel_pending=True);return False
        self.db.execute('INSERT INTO demo_mission_permit VALUES(?,?,?,NULL)',(turn,cost,now))
        return True

    def fixture_evidence(self, turn):
        s=self.db.execute('''SELECT s.role,s.round,m.fixture FROM demo_mission_step s
                 JOIN demo_mission m ON m.id=s.mission WHERE s.turn=?''',(turn,)).fetchone()
        if not s:return None
        if s['role'] not in ('QA','Critic'):return ('work','fixture_work')
        if s['role']=='QA' and (s['fixture']=='stalled' or (s['fixture']=='repair' and s['round']==0)):
            return ('fail','fixture_missing_edge_case')
        return ('pass','fixture_check_pass')

    def advance(self):
        """Only deterministic checks; no model calls, no program/file edits."""
        with self.office.office.transaction():
            for m in self.db.execute("SELECT * FROM demo_mission WHERE state='active' ORDER BY created,id").fetchall():
                steps=self._steps(m['id'],m['round'])
                if not steps:
                    self._set(m,'review','Misyon adımları eksik.',cancel_pending=True);continue
                if any(s['state'] in ('uncertain','dispatching') for s in steps):
                    # Another process may currently be executing dispatching;
                    # wait for receipt/reconciliation, do not enqueue new work.
                    if any(s['state']=='uncertain' for s in steps):
                        self._set(m,'review','Belirsiz işlem; otomatik tekrar yok.',cancel_pending=True)
                    continue
                if any(s['state'] in ('failed','interrupted','cancelled') for s in steps):
                    self._set(m,'failed','Alt görev tamamlanmadı.',cancel_pending=True);continue
                if any(s['state']!='completed' for s in steps):continue
                # A completed chat alone is not a pass; fixture evidence must
                # agree with the receipt and the locally persisted answer.
                valid=all(s['answer'] is not None and s['receipt_answer']==s['answer']
                          and s['answer_digest']==digest(s['answer']) and s['cost'] is not None
                          and s['elapsed_ms'] is not None and (s['verdict'],s['finding'])==self.fixture_evidence(s['turn']) for s in steps)
                reviews=[s for s in steps if s['role'] in ('QA','Critic')]
                if not valid or {s['role'] for s in reviews}!={'QA','Critic'} or any(s['verdict'] not in ('pass','fail') for s in reviews):
                    self._set(m,'review','Bağımsız simülasyon kanıtı eksik veya tutarsız.',cancel_pending=True);continue
                findings=sorted(s['finding'] for s in reviews if s['verdict']=='fail')
                calls,tokens,ms,unknown=self._spent(m['id'])
                if not findings:
                    self._set(m,'succeeded','Simülasyon kalite kapısı geçti; gerçek ürün testi değil.');continue
                if m['round']:
                    old=sorted(s['finding'] for s in self._steps(m['id'],m['round']-1) if s['verdict']=='fail')
                    if old==findings:
                        self._set(m,'review','Aynı hata tekrarlandı; ilerleme yok, döngü durdu.',cancel_pending=True);continue
                if m['round']>=m['max_revisions'] or m['autonomy']<2:
                    self._set(m,'review','Revizyon sınırı veya inisiyatif ayarı; kullanıcı kararı gerekli.',cancel_pending=True);continue
                pins=json.loads(m['pins'])
                if calls+len(pins)>m['max_turns'] or tokens>=m['max_tokens'] or ms>=m['max_active_seconds']*1000 or unknown:
                    self._set(m,'exhausted','Sonraki revizyon için bütçe yok.',cancel_pending=True);continue
                self.db.execute('SAVEPOINT next_round')
                try:
                    self._queue_round(m,pins,m['round']+1)
                except (Blocked,LookupError,ValueError):
                    self.db.execute('ROLLBACK TO next_round');self.db.execute('RELEASE next_round')
                    self._set(m,'review','Ajan/Skill ayarı veya görev uygunluğu değişti.',cancel_pending=True)
                else:
                    self.db.execute('RELEASE next_round')
                    self._checkpoint(m['id'],'revision',serialize(findings))

    def list(self, project):
        result=[]
        for m in self.db.execute('SELECT * FROM demo_mission WHERE project=? ORDER BY created DESC,rowid DESC',(project,)).fetchall():
            item=dict(m);steps=self._steps(m['id']);calls,tokens,ms,unknown=self._spent(m['id'])
            item.update(calls=calls,tokens=tokens,active_ms=ms,unknown_time=unknown,
                        done=sum(s['state']=='completed' for s in steps),total=len(steps),
                        display_state=('recovery' if any(s['state']=='dispatching' for s in steps) else
                                       'quota_wait' if any(s['state']=='quota_paused' for s in steps) else 'active')
                                       if m['state']=='active' else m['state'])
            result.append(item)
        return result

    def detail(self, project, mid):
        m=self._get(project,mid)
        return {'mission':dict(m),'steps':[dict(s) for s in self._steps(mid)],
                'checkpoints':[dict(r) for r in self.db.execute('SELECT * FROM demo_mission_checkpoint WHERE mission=? ORDER BY seq',(mid,))]}
