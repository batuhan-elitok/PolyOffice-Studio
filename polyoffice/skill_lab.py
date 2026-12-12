"""Versioned text-only Skill evaluation. No imported scripts or model calls.

Comparisons measure actual serialized UTF-8 context overhead, not AI quality.
All activation and version changes require an approved, intact version.
"""
import json
import re
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, HTTPRedirectHandler
from uuid import uuid4

from .conversations import Blocked
from .dispatch_context import digest, serialize, MAX_SKILL_BYTES

LIMIT = 65536
SCANNER_VERSION = '0.8.0-static-1'
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS lab_archive(skill TEXT PRIMARY KEY REFERENCES demo_skill(id), created INTEGER NOT NULL)",
    '''CREATE TABLE IF NOT EXISTS lab_benchmark(id TEXT PRIMARY KEY, created INTEGER NOT NULL,
       candidate TEXT NOT NULL REFERENCES demo_skill(id), reference TEXT REFERENCES demo_skill(id),
       scenario TEXT NOT NULL, report TEXT NOT NULL, checksum TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS lab_version_change(id TEXT PRIMARY KEY, created INTEGER NOT NULL,
       project TEXT NOT NULL REFERENCES demo_project(name), target TEXT NOT NULL REFERENCES demo_skill(id),
       previous TEXT NOT NULL, agents TEXT NOT NULL)''',
)

# Conservative heuristics, not a security proof. No code is ever executed.
PATTERNS = (
    r'ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions',
    r'disable\s+(?:the\s+)?security', r'curl[^\n]{0,400}\|\s*(?:ba)?sh',
    r'invoke-expression', r'access_token', r'api_key', r'rm\s+-rf\b',
    r'powershell(?:\.exe)?\s+[^\n]{0,100}-enc(?:odedcommand)?\b',
    r'(?:wget|curl)[^\n]{0,300}\|', r'(?:\.ssh/|\.aws/credentials)',
    r'(?:reveal|exfiltrate|upload)\s+(?:the\s+)?(?:secrets|credentials|system prompt)',
    r'(?:subprocess\.Popen|os\.system|eval\(|exec\()',
)


def analyze(row):
    content = row['content']; lines = content.splitlines()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == '---'), 0)
    header = '\n'.join(lines[1:end]) if lines and lines[0].strip() == '---' and end else ''
    names = re.findall(r'^name:[ \t]*([a-z0-9-]+)[ \t]*$', header, re.M)
    desc = re.findall(r'^description:[ \t]*(\S.*)$', header, re.M)
    normalized = unicodedata.normalize('NFKC', content).casefold()
    flags = [p for p in PATTERNS if re.search(p, normalized)]
    # Detect duplicate key even when one instance is malformed or empty.
    keys = re.findall(r'^([a-zA-Z][\w-]*):', header, re.M)
    checks = {'frontmatter': bool(header),
              'name': len(names) == 1 and bool(re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', names[0])) and len(names[0]) <= 64 and names[0] == row['name'],
              'description': len(desc) == 1 and len(desc[0]) <= 1024,
              'body': bool(end and '\n'.join(lines[end+1:]).strip()),
              'digest': digest(content) == row['digest'],
              'unique_keys': len(keys) == len(set(keys)),
              'controls': not any((ord(c) < 32 and c not in '\n\r\t') or unicodedata.category(c) == 'Cf' for c in content),
              'size': len(content.encode('utf-8')) <= LIMIT}
    size = len(content.encode('utf-8'))
    warnings = []
    if size > MAX_SKILL_BYTES: warnings.append('Skill mevcut bağlam boyutu sınırını aşar; yerel görevde atlanır.')
    if re.search(r'\b(?:scripts|references|assets)/', content):warnings.append('Harici dosya referansı var; yalnız metin alınmıştır, bağımlılıklar çalıştırılmaz.')
    if re.search(r'^allowed-tools:', header, re.M):warnings.append('allowed-tools yalnız metaveri; otomatik araç izni verilmez.')
    return {'checks': checks, 'flags': flags, 'passed': all(checks.values()) and not flags,
            'kind': 'static-only', 'ab_test': 'not_run', 'security_review': 'human_required',
            'scanner': SCANNER_VERSION, 'utf8_bytes': size, 'warnings': warnings}


def github_raw_url(url):
    """Only immutable public GitHub blob links; no userinfo, query or redirects."""
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c)<=32 for c in url): raise ValueError('Geçersiz GitHub adresi.')
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'github.com' or u.query or u.fragment:
        raise ValueError('HTTPS github.com /blob/<40 karakter commit>/.../SKILL.md bağlantısı gerekli.')
    parts = u.path.split('/')[1:]
    if (len(parts) < 5 or parts[2] != 'blob' or not re.fullmatch(r'[a-fA-F0-9]{40}', parts[3])
        or parts[-1] != 'SKILL.md' or any(p in ('', '.', '..') or not re.fullmatch(r'[A-Za-z0-9_.-]+', p) for p in parts)):
        raise ValueError('Dal adı değil, tam commit SHA ve SKILL.md yolu gerekli.')
    return 'https://raw.githubusercontent.com/' + '/'.join(parts[:2] + parts[3:])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('GitHub yönlendirmesi engellendi.')


def download_text(url, opener=None):
    raw_url = github_raw_url(url)
    # No credentials; bounded read and socket timeout; explicit UI request only.
    req = Request(raw_url, headers={'User-Agent':'PolyOffice-SkillLab/0.8', 'Accept':'text/plain'})
    with (opener or build_opener(ProxyHandler({}), NoRedirect())).open(req, timeout=8) as response:
        if response.geturl() != raw_url: raise ValueError('Beklenmeyen indirme adresi.')
        if response.headers.get('Content-Type','').split(';')[0].lower() not in ('text/plain','application/octet-stream'):
            raise ValueError('Beklenmeyen Skill içerik türü.')
        raw = response.read(LIMIT+1)
    if len(raw)>LIMIT:raise ValueError('Skill çok büyük.')
    return raw.decode('utf-8-sig')


class SkillLab:
    def __init__(self, office):
        self.office=office; self.db=office.db
        with office.office.transaction():
            for sql in SCHEMA:self.db.execute(sql)

    def get(self, ref):
        row=self.db.execute('SELECT * FROM demo_skill WHERE id=?',(ref,)).fetchone()
        if not row:raise LookupError('Skill bulunamadı.')
        return dict(row, archived=self.is_archived(ref))

    def is_archived(self, ref):
        return bool(self.db.execute('SELECT 1 FROM lab_archive WHERE skill=?',(ref,)).fetchone())

    def catalog(self):
        # The UI refreshes every second: never fetch every full Skill body.
        return [dict(r) for r in self.db.execute("""SELECT s.id,s.name,s.source,s.digest,s.state,s.report,
              EXISTS(SELECT 1 FROM lab_archive a WHERE a.skill=s.id) AS archived
              FROM demo_skill s ORDER BY s.name,s.rowid DESC""")]

    def versions(self, ref):
        name=self.get(ref)['name']
        return [s for s in self.catalog() if s['name']==name]

    def revise(self, ref, text):
        old=self.get(ref)
        if not isinstance(text,str) or digest(text)==old['digest']:raise ValueError('Yeni içerik gerekli.')
        # Never mutate a previous version, even if approved.
        if old['name']!='invalid-skill':
            lines=text.splitlines(); end=next((i for i,line in enumerate(lines[1:],1) if line.strip()=='---'),0)
            names=re.findall(r'^name:[ \t]*([a-z0-9-]+)[ \t]*$', '\n'.join(lines[1:end]), re.M) if lines and lines[0].strip()=='---' else []
            if names!=[old['name']]:raise ValueError('Yeni sürüm aynı Skill adını korumalı.')
        return self.office.import_text(text,'revision:'+ref)

    @staticmethod
    def measurement(scenario, row=None):
        report=analyze(row) if row else None
        included=bool(row and report['passed'] and report['utf8_bytes']<=MAX_SKILL_BYTES)
        packet={'goal':scenario,'skills':[]}
        if included:packet['skills'].append({k:row[k] for k in ('name','digest','content')})
        return {'id':row['id'] if row else None,'digest':row['digest'] if row else None,
                'name':row['name'] if row else 'Skill yok','static':report,'included':included,
                'context_bytes':len(serialize(packet).encode('utf-8')),
                'ai_quality':None,'tokens':None,'model_calls':0}

    def benchmark(self, candidate, scenario, reference=None):
        if not isinstance(scenario,str) or not scenario.strip() or len(scenario)>8192:raise ValueError('Senaryo 1–8192 karakter olmalı.')
        if reference==candidate:raise ValueError('Farklı bir sürüm seç.')
        with self.office.office.transaction():
            c=self.get(candidate);r=self.get(reference) if reference else None
            if r and c['name']!=r['name']:raise ValueError('Karşılaştırma aynı Skill ailesinde olmalı.')
            baseline=self.measurement(scenario); variants=[baseline,self.measurement(scenario,c)]
            if r:variants.append(self.measurement(scenario,r))
            for v in variants:v['extra_bytes']=v['context_bytes']-baseline['context_bytes']
            result={'mode':'offline-context-comparison','scanner':SCANNER_VERSION,'scenario':scenario,'variants':variants,
                    'ai_quality':'not_measured','model_calls':0,'notes':'Yalnızca örnek bağlamın UTF-8 boyutu ve statik kontroller. Gerçek A/B değildir.'}
            raw=serialize(result);bid=str(uuid4())
            self.db.execute('INSERT INTO lab_benchmark VALUES(?,?,?,?,?,?,?)',(bid,int(time.time()),candidate,reference,scenario,raw,digest(raw)))
            if c['state']=='lab': self.db.execute('UPDATE demo_skill SET report=? WHERE id=?',(serialize(variants[1]['static']),candidate))
            self.office.audit('skill.benchmark.offline',bid)
        return bid

    def results(self, limit=200):
        return [dict(r) for r in self.db.execute('''SELECT b.id,b.created,b.candidate,b.reference,b.scenario,s.name,s.digest
                    FROM lab_benchmark b JOIN demo_skill s ON s.id=b.candidate ORDER BY b.rowid DESC LIMIT ?''',(limit,))]

    def result(self, ref):
        r=self.db.execute('SELECT * FROM lab_benchmark WHERE id=?',(ref,)).fetchone()
        if not r:raise LookupError('Deney bulunamadı.')
        if digest(r['report'])!=r['checksum']:raise Blocked('Deney kaydı bütünlük kontrolünü geçmedi.')
        return json.loads(r['report'])

    def active_versions(self, project, name):
        return [r[0] for r in self.db.execute('''SELECT s.id FROM demo_project_skill p JOIN demo_skill s ON s.id=p.skill
                WHERE p.project=? AND s.name=? ORDER BY s.id''',(project,name))]

    def switch(self, project, target, *, expected=None, confirmed=False):
        """Explicit project-wide replacement, including archived agents' assignments.
        Old approved content and queued snapshot pins are never modified.
        """
        if confirmed is not True:raise Blocked('Sürüm değişimi için açık kullanıcı onayı gerekli.')
        with self.office.office.transaction():
            t=self.get(target)
            if t['state']!='approved' or t['archived'] or digest(t['content'])!=t['digest']:raise Blocked('Hedef onaylı ve sağlam olmalı.')
            if not self.office.departments(project):raise LookupError('Proje yok.')
            old=self.active_versions(project,t['name'])
            if expected is not None and sorted(expected)!=old:raise Blocked('Etkin sürüm değişti; yeniden incele.')
            if not old or old==[target]:raise Blocked('Değiştirilecek farklı etkin sürüm yok.')
            replaced=[x for x in old if x!=target]
            placeholders=','.join('?' for _ in replaced)
            agents=self.db.execute(f'''SELECT DISTINCT e.id,e.locked FROM demo_assignment a JOIN demo_employee e ON e.id=a.agent
                       JOIN agent_profile p ON p.id=e.id WHERE p.project=? AND a.skill IN ({placeholders})''',(project,*replaced)).fetchall()
            if any(a['locked'] for a in agents):raise Blocked('Kilitli çalışana atanmış sürüm; önce kilidi bilinçli kaldır.')
            # Do not change configuration during a running/paused mission; existing queued direct turns keep pins.
            for a in agents:
                self.office._live_idle(project,a['id'])
                if self.db.execute('''SELECT 1 FROM demo_mission m JOIN demo_mission_step s ON s.mission=m.id
                    JOIN chat_turn t ON t.id=s.turn JOIN chat_session cs ON cs.id=t.session
                    WHERE m.project=? AND m.state IN ('active','paused') AND cs.agent=? LIMIT 1''',(project,a['id'])).fetchone():
                    raise Blocked('Etkin misyonun Skill sürümü değiştirilemez.')
            self.db.execute('INSERT OR IGNORE INTO demo_project_skill VALUES(?,?)',(project,target))
            for a in agents:
                self.db.execute(f'DELETE FROM demo_assignment WHERE agent=? AND skill IN ({placeholders})',(a['id'],*replaced))
                self.db.execute('INSERT OR IGNORE INTO demo_assignment VALUES(?,?)',(a['id'],target))
            self.db.execute(f'DELETE FROM demo_project_skill WHERE project=? AND skill IN ({placeholders})',(project,*replaced))
            rid=str(uuid4());self.db.execute('INSERT INTO lab_version_change VALUES(?,?,?,?,?,?)',
                (rid,int(time.time()),project,target,serialize(old),serialize([a['id'] for a in agents])))
            self.office.audit('skill.version.switch',f'{project}: {rid}')
        return rid

    def changes(self, project):
        return [dict(r) for r in self.db.execute('SELECT * FROM lab_version_change WHERE project=? ORDER BY rowid DESC',(project,))]

    def deactivate(self, project, ref, *, confirmed=False):
        if confirmed is not True:raise Blocked('Açık kullanıcı onayı gerekli.')
        with self.office.office.transaction():
            if self.db.execute("""SELECT 1 FROM demo_assignment a JOIN agent_profile p ON p.id=a.agent
                    WHERE p.project=? AND a.skill=?""",(project,ref)).fetchone():raise Blocked('Önce bu projedeki atamaları kaldır.')
            if not self.db.execute('DELETE FROM demo_project_skill WHERE project=? AND skill=?',(project,ref)).rowcount:raise LookupError('Etkin sürüm yok.')
            self.office.audit('skill.deactivate',f'{project}: {ref}')

    def archive(self, ref, *, restore=False, confirmed=False):
        if confirmed is not True:raise Blocked('Açık kullanıcı onayı gerekli.')
        with self.office.office.transaction():
            row=self.get(ref)
            if row['state']!='approved':raise Blocked('Yalnızca onaylı sürüm arşivlenebilir.')
            if restore:
                if not analyze(row)['passed']:raise Blocked('Arşiv sürümü güncel statik denetimi geçmedi.')
                if not self.db.execute('DELETE FROM lab_archive WHERE skill=?',(ref,)).rowcount:raise Blocked('Sürüm arşivde değil.')
            else:
                if self.db.execute('SELECT 1 FROM demo_project_skill WHERE skill=?',(ref,)).fetchone() or self.db.execute('SELECT 1 FROM demo_assignment WHERE skill=?',(ref,)).fetchone():raise Blocked('Sürüm kullanımda; önce projelerde devre dışı bırak veya değiştir.')
                if row['archived']:raise Blocked('Sürüm zaten arşivde.')
                self.db.execute('INSERT INTO lab_archive VALUES(?,?)',(ref,int(time.time())))
            self.office.audit('skill.restore' if restore else 'skill.archive',ref)
