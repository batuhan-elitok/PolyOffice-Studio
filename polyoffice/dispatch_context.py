"""Bounded, durable handoff packets for the local orchestration harness.

Packets are data, never executed. The demo consumes them for synthetic usage
only. A future live adapter must independently enforce security and budgets.
"""
import hashlib
import json
from .conversations import Blocked

MAX_CONTEXT_BYTES = 24000
MAX_SKILL_BYTES = 5500
MAX_HANDOFF_BYTES = 3500

ROLE_INSTRUCTIONS = {
    'Prompt Architect':'Hedefi, kısıtları ve kabul ölçütlerini ayrıştır; kapsamı koru.',
    'Manager':'Gereksinimleri böl, gerekli uzmanları seç, teslim ölçütlerini belirle.',
    'Developer':'Görevi uygula; değişiklikleri ve doğrulanmamış noktaları bildir.',
    'QA':'Bağımsız test ve hata raporu hazırla; kanıtsız başarı bildirme.',
    'Critic':'Mimariyi, riskleri ve eksikleri bağımsız incele.',
    'UX':'Kullanılabilirlik ve erişilebilirliği değerlendir.',
    'Researcher':'Kaynakları doğrula; bulgu ve belirsizlikleri ayır.',
}

class ContextInvalid(Blocked):
    pass


def serialize(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def context_for(db, session, operation):
    ref=operation['id']
    existing=db.execute('SELECT packet,digest FROM demo_dispatch_context WHERE turn=?',(ref,)).fetchone()
    if existing:
        if digest(existing['packet'])!=existing['digest']:raise ContextInvalid('Bağlam kaydı bütünlük kontrolünden geçmedi.')
        value=json.loads(existing['packet'])
        if value['turn']!=ref or value['project']!=session['project']:raise ContextInvalid('Bağlam kimliği uyuşmuyor.')
        return value
    snap=db.execute('SELECT * FROM demo_snapshot WHERE turn=?',(ref,)).fetchone()
    if not snap:raise ContextInvalid('Görev anlık görüntüsü yok.')
    role=snap['role']
    packet={'turn':ref,'project':session['project'],'role':role,'goal':operation['prompt'],
            'instruction':ROLE_INSTRUCTIONS.get(role,'Verilen görevi uygula.'),'autonomy':snap['autonomy'],
            'skills':[],'handoff':None,'references':[],'omitted':[],'mode':'offline-simulation'}
    mission=db.execute("""SELECT m.id,m.criteria,s.round FROM demo_mission_step s
        JOIN demo_mission m ON m.id=s.mission WHERE s.turn=? AND m.project=?""",(ref,session['project'])).fetchone()
    if mission:
        feedback=[]
        if mission['round']:
            feedback=[{'role':r['role'],'finding':r['finding']} for r in db.execute("""SELECT s.role,e.finding FROM demo_mission_step s
                JOIN demo_mission_evidence e ON e.turn=s.turn WHERE s.mission=? AND s.round=? AND e.verdict='fail' ORDER BY s.ordinal""",(mission['id'],mission['round']-1))]
        packet['mission']={'id':mission['id'],'criteria':mission['criteria'],'round':mission['round'],'feedback':feedback}
    previous=db.execute('''SELECT prior.id,prior.answer,prior.state,s.project,prior.task
            FROM demo_dependency d JOIN chat_turn prior ON prior.id=d.prerequisite
            JOIN chat_session s ON s.id=prior.session WHERE d.turn=?''',(ref,)).fetchone()
    if previous:
        if previous['project']!=session['project'] or previous['task']!=operation['task'] or previous['state']!='completed':
            raise ContextInvalid('Önceki görevin kapsamı veya durumu geçersiz.')
        ans=previous['answer'] or ''; raw=ans.encode('utf-8')
        packet['handoff']={'turn':previous['id'],'digest':digest(ans),'answer':raw[:MAX_HANDOFF_BYTES].decode('utf-8','ignore'),'truncated':len(raw)>MAX_HANDOFF_BYTES}
    # QA and review need implementation evidence even when a UX step preceded them.
    relevant={'Developer':('Manager','Researcher'),'QA':('Developer','Manager'),
              'Critic':('Developer','QA'),'UX':('Developer',),'Manager':('Prompt Architect',)}.get(role,())
    for related in relevant:
        prior=db.execute("""SELECT t.id,t.answer FROM chat_turn t JOIN chat_session s ON s.id=t.session
            JOIN demo_snapshot p ON p.turn=t.id WHERE s.project=? AND t.task=? AND t.state='completed'
            AND p.role=? AND t.rowid<(SELECT rowid FROM chat_turn WHERE id=?) ORDER BY t.rowid DESC LIMIT 1""",
            (session['project'],operation['task'],related,ref)).fetchone()
        if prior and (not packet['handoff'] or prior['id']!=packet['handoff']['turn']):
            ans=prior['answer'] or '';raw=ans.encode('utf-8')
            packet['references'].append({'role':related,'turn':prior['id'],'digest':digest(ans),
                'answer':raw[:1800].decode('utf-8','ignore'),'truncated':len(raw)>1800})
            if len(serialize(packet).encode('utf-8'))>MAX_CONTEXT_BYTES:packet['references'].pop()
    try:pins=json.loads(snap['skills'])
    except (ValueError,TypeError):raise ContextInvalid('Skill anlık görüntüsü okunamadı.') from None
    if not isinstance(pins,list) or any(not isinstance(x,dict) or not {'id','name','digest'}.issubset(x) for x in pins):
        raise ContextInvalid('Skill anlık görüntüsü geçersiz.')
    for pin in pins:
        skill=db.execute('SELECT * FROM demo_skill WHERE id=?',(pin['id'],)).fetchone()
        if not skill or skill['state']!='approved' or skill['digest']!=pin['digest'] or digest(skill['content'])!=pin['digest']:
            raise ContextInvalid('Sabit Skill sürümü doğrulanamadı: '+pin['name'])
        item={'name':pin['name'],'digest':pin['digest'],'content':skill['content']}
        if len(skill['content'].encode('utf-8'))>MAX_SKILL_BYTES:
            packet['omitted'].append({'name':pin['name'],'reason':'skill_size'});continue
        packet['skills'].append(item)
        if len(serialize(packet).encode('utf-8'))>MAX_CONTEXT_BYTES:
            packet['skills'].pop();packet['omitted'].append({'name':pin['name'],'reason':'context_budget'})
    text=serialize(packet)
    if len(text.encode('utf-8'))>MAX_CONTEXT_BYTES:
        raise ContextInvalid('Görev bağlamı yerel bütçeyi aşıyor; isteği küçült.')
    db.execute('INSERT OR IGNORE INTO demo_dispatch_context VALUES(?,?,?)',(ref,text,digest(text)))
    saved=db.execute('SELECT packet,digest FROM demo_dispatch_context WHERE turn=?',(ref,)).fetchone()
    if digest(saved['packet'])!=saved['digest']:raise ContextInvalid('Bağlam kaydı bütünlük kontrolünden geçmedi.')
    return json.loads(saved['packet'])
