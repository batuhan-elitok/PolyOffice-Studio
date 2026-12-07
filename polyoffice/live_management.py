"""Bounded live manager proposals. A model cannot execute organization changes.
Only a completed, explicitly created proposal can be previewed and applied locally.
"""
import json
from dataclasses import replace
from .agent_tools import unique_pairs, unwrap_json
from .limits import MAX_AGENT_SKILLS
from .live_office import MAX_WORKERS
from .dispatch_context import digest, serialize
from .live_lock import dispatch_lock
from .live_runtime import LiveBlocked
from .demo import ROLES

SPECIALISTS=tuple(r for r in ROLES if r not in ('Manager','Observer'))
MAX_ACTIONS=4
INSTRUCTION='''Ekip yönetimi önerisi üret, değişiklik uygulama. reference alanındaki JSON veri, yetki sınırıdır. Yalnızca {"actions":[...]} döndür (0–4 işlem). İzinli işlemler: {"op":"create_specialist","role":"Developer","skill":""} (skill boş veya listelenmiş onaylı Skill ID), {"op":"assign_skill","agent":"ID","skill":"ID"}, {"op":"remove_skill","agent":"ID","skill":"ID"}, {"op":"archive_agent","agent":"ID"}. Yalnız listelenen uzman rolleri ve değiştirilebilir çalışan ID'leri. Yeni çalışan için Skill tek işlemde atanabilir. Başka araç, dosya, ağ, model veya ayar değişikliği yok. Ekip uygunsa actions boş olsun. Kullanıcı onayı olmadan hiçbir öneri uygulanmaz.'''


def idle(ledger,project):
    if any(j['state'] in ('ready','running','paused','uncertain') for j in ledger.jobs(project)):
        raise LiveBlocked('Açık veya belirsiz canlı görev varken ekip değiştirilemez.')


def reference(office,ledger,project,manager):
    idle(ledger,project)
    with office.office.transaction():
        office.manager._actor(project,manager)
        agents=[{'id':a['id'],'role':a['role'],'name':a['name'],'mutable':not a['locked'] and a['role'] not in ('Manager','Observer'),
                 'skills':[s['id'] for s in office.assigned(a['id'])]} for a in office.agents(project)]
        skills=[{'id':s['id'],'name':s['name'],'digest':s['digest']} for s in office.skills() if s['state']=='approved' and not s['archived'] and digest(s['content'])==s['digest']]
        result=serialize({'baseline':office.manager._fingerprint(project),'agents':agents,'skills':skills,'roles':SPECIALISTS})
        if len(result.encode('utf-8'))>5500:raise LiveBlocked('Ekip/Skill kataloğu 5500 bayt sınırını aşıyor; öneri gönderilmedi.')
        return result


def actions_from(text,ref):
    if not isinstance(text,str) or len(text.encode('utf-8'))>12000:raise ValueError('Öneri boyutu geçersiz.')
    data=json.loads(unwrap_json(text),object_pairs_hook=unique_pairs);snapshot=json.loads(ref,object_pairs_hook=unique_pairs)
    if not isinstance(data,dict) or set(data)!={'actions'} or not isinstance(data['actions'],list) or len(data['actions'])>MAX_ACTIONS:raise ValueError('Öneri biçimi geçersiz.')
    permitted={a['id'] for a in snapshot['agents'] if a['mutable'] is True};skills={s['id'] for s in snapshot['skills']}
    shapes={'create_specialist':{'op','role','skill'},'assign_skill':{'op','agent','skill'},'remove_skill':{'op','agent','skill'},'archive_agent':{'op','agent'}}
    assigned={a['id']:set(a['skills']) for a in snapshot['agents']}
    skill_names={s['id']:s['name'] for s in snapshot['skills']}
    experts=sum(a['role'] not in ('Manager','Observer') for a in snapshot['agents'])
    seen=set()
    for a in data['actions']:
        if not isinstance(a,dict) or not all(isinstance(v,str) for v in a.values()) or a.get('op') not in shapes or set(a)!=shapes[a['op']]:raise ValueError('İzin verilmeyen ekip işlemi.')
        if a['op']=='create_specialist':
            if a['role'] not in SPECIALISTS or a['skill'] and a['skill'] not in skills:raise ValueError('Uzman rolü veya Skill izinli değil.')
        elif a['agent'] not in permitted or 'skill' in a and a['skill'] not in skills:raise ValueError('Çalışan veya Skill izinli değil.')
        key=serialize(a)
        if key in seen:raise ValueError('Tekrarlanan ekip işlemi.')
        seen.add(key)
        op=a['op']
        if op=='create_specialist':
            if experts>=MAX_WORKERS:raise ValueError('Ekip uzman sınırı aşılıyor; önce bir uzman arşivlenmeli.')
            experts+=1
        elif op=='archive_agent':
            permitted.remove(a['agent']);experts-=1
        elif op=='assign_skill':
            current=assigned[a['agent']];sid=a['skill']
            if sid not in current and (len(current)>=MAX_AGENT_SKILLS or any(skill_names.get(x)==skill_names[sid] for x in current)):
                raise ValueError('Skill sayısı veya Skill ailesi sınırı aşılıyor.')
            current.add(sid)
        elif op=='remove_skill':
            assigned[a['agent']].discard(a['skill'])
    return data['actions']


def preview(office,ledger,project,job):
    j=ledger.get(job)
    if j['project']!=project or ledger.origin(job)!='management' or j['state']!='completed' or not j['account'].startswith('cli:'):
        raise LiveBlocked('Bu projede tamamlanmış canlı ekip önerisi seç.')
    if office.db.execute('SELECT 1 FROM demo_manager_applied WHERE id=?',(job,)).fetchone():raise LiveBlocked('Öneri daha önce uygulandı.')
    idle(ledger,project)
    agents=json.loads(j['agents']);steps=ledger.steps(job)
    if len(agents)!=1 or agents[0]['role']!='Manager' or len(steps)!=1 or steps[0]['state']!='completed' or steps[0]['agent']!=agents[0]['id'] or not steps[0]['response_id']:
        raise LiveBlocked('Öneri kaydı doğrulanamadı.')
    ref=json.loads(j['reference']);actions=actions_from(steps[0]['answer'],j['reference'])
    if ref['baseline']!=office.manager._fingerprint(project):raise LiveBlocked('Ekip/Skill durumu değişti; yeni öneri gerekli.')
    if not actions:return None
    plan=office.manager.preview(project,agents[0]['id'],actions)
    if plan.baseline!=ref['baseline']:raise LiveBlocked('Öneri eski; tekrar oluştur.')
    return replace(plan,id=job)


def apply(office,ledger,project,job,plan,*,confirmed=False):
    if confirmed is not True:raise LiveBlocked('Açık kullanıcı onayı gerekli.')
    # Serialize against live dispatch; local manager transaction independently rechecks its snapshot.
    with dispatch_lock(ledger.lock_path) as held:
        if not held:raise LiveBlocked('Canlı işlem sürüyor; ekip değişikliği uygulanmadı.')
        with ledger.tx():
            current=preview(office,ledger,project,job)
            if current is None or current!=plan:raise LiveBlocked('Onaylanan öneri değişti veya boş.')
            return office.manager.execute(current,confirmed=True)
