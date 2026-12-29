"""Persistent, bounded, staged project tools. No shell or execution of generated code.
All model actions are untrusted JSON. Actions and their receipts commit with the
model turn in the same SQLite transaction. Publishing is a separate human action.
"""
import difflib
import hashlib
import io
import zipfile
import json
import os
import re
import stat
import time
from pathlib import Path
from .fs_atomic import publish_no_overwrite as _place_candidate
from .workspace import components, _check

MAX_FILES = 16
MAX_FILE_BYTES = 6000
MAX_TURNS_TOOL = 18
MAX_ACTION_BYTES = 40000
EXTENSIONS = {'.py', '.v', '.sv', '.vh', '.svh', '.vhd', '.vhdl', '.c', '.h', '.cpp', '.hpp', '.js', '.ts', '.html', '.css', '.json', '.md', '.txt', '.tcl', '.xdc', '.csv', '.yaml', '.yml'}
WRITE_ROLES = {'Developer'}
SENSITIVE = re.compile(r'(^|[._-])(secret[s]?|credential[s]?|password[s]?|passwd|token[s]?|api[_-]?key[s]?|private[_-]?key[s]?|auth)([._-]|$)', re.I)


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def safe_path(path):
    parts = components(path)
    if any(p.startswith('.') or SENSITIVE.search(p) for p in parts) or Path(parts[-1]).suffix.lower() not in EXTENSIONS:
        raise ValueError('Dosya adı/uzantısı araç kapsamı dışında.')
    return path


def check_text(text):
    if not isinstance(text, str) or any(ord(c)<32 and c not in '\t\r\n' for c in text):
        raise ValueError('UTF-8 metin gerekli.')
    if len(text.encode('utf-8')) > MAX_FILE_BYTES:
        raise ValueError('Dosya 6000 bayt sınırını aşıyor.')
    return text


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Tekrarlanan JSON anahtarı.')
        result[key] = value
    return result


def unwrap_json(text):
    """Accept a single optional JSON fence, never surrounding prose."""
    raw = text.strip()
    if raw.startswith('```') and raw.endswith('```'):
        body = raw[3:-3].strip()
        if body[:4].lower() == 'json' and (len(body) == 4 or body[4].isspace() or body[4] == '{'):
            body = body[4:].strip()
        return body
    return raw


def parse_action(text):
    raw = text.strip()
    if len(raw.encode('utf-8')) > MAX_ACTION_BYTES:
        raise ValueError('Araç isteği çok büyük.')
    data = json.loads(unwrap_json(raw), object_pairs_hook=unique_pairs)
    if not isinstance(data, dict):
        raise ValueError('Tek JSON nesnesi gerekli.')
    schemas = {'list': {'action'}, 'read': {'action', 'path'}, 'write': {'action', 'path', 'expected', 'text'},
               'check': {'action', 'path'}, 'finish': {'action', 'summary'},
               'qa_review': {'action', 'decision', 'summary'},
               'write_finish': {'action', 'path', 'expected', 'text', 'summary'}}
    action = data.get('action')
    if not isinstance(action, str) or action not in schemas or set(data) != schemas[action]:
        raise ValueError('Araç/alanlar izinli değil.')
    if 'path' in data:
        safe_path(data['path'])
    if action in ('write','write_finish'):
        check_text(data['text'])
        expected = data['expected']
        if expected is not None and (not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected)):
            raise ValueError('Beklenen dosya özeti geçersiz.')
    if action == 'qa_review' and data['decision'] not in ('approve','reject'):
        raise ValueError('QA kararı approve veya reject olmalı.')
    if action in ('finish','write_finish','qa_review') and (not isinstance(data['summary'], str) or not 1 <= len(data['summary'].strip()) <= 2500 or len(data['summary'].encode('utf-8'))>6000):
        raise ValueError('Özet geçersiz.')
    return data


def snapshot(workspace, project, paths):
    """Only explicitly chosen files; never recursively copy a project or a credential store."""
    if len(paths) > MAX_FILES or len({p.casefold() for p in paths}) != len(paths):
        raise ValueError('En çok 16 farklı dosya seç.')
    result = {}
    for path in paths:
        safe_path(path)
        info = _check(workspace.path(project, path))
        if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES:
            raise ValueError('Normal, tek bağlantılı ve en çok 6000 bayt dosya gerekli.')
        text, digest = workspace.read(project, path)
        check_text(text)
        if sha(text) != digest:
            raise ValueError('Dosya özeti uyuşmuyor.')
        result[path] = text
    return result


def _file_identity(info):
    if not info.st_ino:
        raise ValueError('Dosya kimliği doğrulanamadı.')
    return (str(info.st_dev), str(info.st_ino))


class Stage:
    """SQLite-backed isolated candidate. Caller owns write transactions."""
    def __init__(self, db):
        self.db = db
        schema = '''CREATE TABLE IF NOT EXISTS live_tool_policy(job TEXT PRIMARY KEY REFERENCES live_job(id), max_turns INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS live_tool_file(job TEXT NOT NULL REFERENCES live_job(id), path TEXT NOT NULL, original TEXT, content TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(job,path));
        CREATE TABLE IF NOT EXISTS live_tool_receipt(job TEXT NOT NULL REFERENCES live_job(id), ordinal INTEGER NOT NULL, agent TEXT NOT NULL, action TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(job,ordinal));
        CREATE TABLE IF NOT EXISTS live_tool_compact(job TEXT PRIMARY KEY REFERENCES live_job(id));
        CREATE TABLE IF NOT EXISTS live_tool_publish(job TEXT NOT NULL REFERENCES live_job(id), path TEXT NOT NULL, target TEXT NOT NULL, state TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(job,path));
        CREATE TABLE IF NOT EXISTS live_tool_publish_identity(job TEXT NOT NULL REFERENCES live_job(id), path TEXT NOT NULL, target TEXT NOT NULL, device TEXT NOT NULL, inode TEXT NOT NULL, PRIMARY KEY(job,path));'''
        for sql in schema.split(';'):
            if sql.strip():
                db.execute(sql)

    def configure(self, job, files, max_turns, *, compact=False):
        if type(compact) is not bool:raise ValueError('Araç optimizasyonu geçersiz.')
        if type(max_turns) is not int or not 2 <= max_turns <= MAX_TURNS_TOOL:
            raise ValueError('Araçlı görev çağrı sınırı 2–18 olmalı.')
        if not isinstance(files, dict) or len(files) > MAX_FILES:
            raise ValueError('Dosya sınırı aşıldı.')
        seen = set()
        for path, text in files.items():
            safe_path(path); check_text(text)
            if path.casefold() in seen:
                raise ValueError('Dosya adları çakışıyor.')
            seen.add(path.casefold())
        self.db.execute('INSERT INTO live_tool_policy VALUES(?,?)', (job, max_turns))
        if compact:self.db.execute('INSERT INTO live_tool_compact VALUES(?)',(job,))
        self.db.executemany('INSERT INTO live_tool_file(job,path,original,content) VALUES(?,?,?,?)', [(job,p,t,t) for p,t in files.items()])

    def functional_cases(self,job,path,function,cases):
        from .functional_check import run_cases
        safe_path(path)
        row=next((f for f in self.files(job) if f['path']==path),None)
        if not row or not path.lower().endswith('.py'):raise ValueError('Aday Python dosyası seç.')
        return dict(run_cases(row['content'],function,cases),sha256=sha(row['content']),path=path)

    def policy(self, job):
        row = self.db.execute('SELECT max_turns FROM live_tool_policy WHERE job=?', (job,)).fetchone()
        return row[0] if row else None

    def compact(self,job):
        return self.db.execute('SELECT 1 FROM live_tool_compact WHERE job=?',(job,)).fetchone() is not None

    def files(self, job):
        return [dict(r) for r in self.db.execute('SELECT * FROM live_tool_file WHERE job=? ORDER BY path', (job,))]

    def manifest(self, job):
        return [{'path':f['path'], 'sha256':sha(f['content']), 'bytes':len(f['content'].encode('utf-8')), 'changed':f['original']!=f['content']} for f in self.files(job)]

    def receipts(self, job):
        return [dict(r) for r in self.db.execute('SELECT * FROM live_tool_receipt WHERE job=? ORDER BY ordinal', (job,))]

    def _review_snapshot(self,job):
        # Bind the entire candidate, including unchanged reference files. Successful
        # writes also invalidate old approval even if the original digest returns.
        writes={}
        for r in self.receipts(job):
            result=json.loads(r['result'])
            if r['action'] in ('write','write_finish') and result.get('ok') is True:
                writes[result['path']]=r['ordinal']
        return [dict(f,last_write=writes.get(f['path'],-1)) for f in self.manifest(job)]

    def _qa_roles(self,job):
        row=self.db.execute('SELECT agents FROM live_job WHERE id=?',(job,)).fetchone()
        return {a['id'] for a in json.loads(row[0]) if a['role']=='QA'} if row else set()

    def _qa_missing(self,job,agent,ordinal,snapshot):
        reads=[(r['ordinal'],json.loads(r['result'])) for r in self.receipts(job)
               if r['agent']==agent and r['action']=='read' and r['ordinal']<ordinal]
        return [f['path'] for f in snapshot if f['changed'] and not any(
            n>f['last_write'] and x.get('ok') is True and x.get('path')==f['path'] and x.get('sha256')==f['sha256'] for n,x in reads)]

    def qa_status(self,job):
        snapshot=self._review_snapshot(job);roles=self._qa_roles(job)
        reviews=[r for r in self.receipts(job) if r['agent'] in roles and r['action']=='qa_review']
        if not reviews:return {'approved':False,'state':'missing'}
        # A rejection is terminal; a later receipt cannot erase it.
        for r in reviews:
            if json.loads(r['result']).get('decision')=='reject':return {'approved':False,'state':'rejected','agent':r['agent']}
        latest=reviews[-1];result=json.loads(latest['result'])
        ok=(result.get('ok') is True and result.get('decision')=='approve' and result.get('snapshot')==snapshot
            and not self._qa_missing(job,latest['agent'],latest['ordinal'],snapshot))
        return {'approved':ok,'state':'approved' if ok else 'stale_or_incomplete','agent':latest['agent']}

    def perform(self, job, ordinal, agent, role, data):
        """All effects confined to SQLite. Strictly validate even internal callers."""
        data = parse_action(json.dumps(data, ensure_ascii=False))
        action = data['action']
        if role == 'Observer' or self.policy(job) is None:
            raise ValueError('Araç yetkisi yok.')
        path = data.get('path')
        files = self.files(job)
        row = next((f for f in files if f['path']==path), None)
        if action == 'list':
            result = {'ok':True, 'files':self.manifest(job)}
        elif action == 'read':
            result = {'ok':True,'path':path,'text':row['content'],'sha256':sha(row['content'])} if row else {'ok':False,'error':'Dosya aday kapsamına alınmamış.'}
        elif action in ('write','write_finish'):
            if action=='write_finish' and not self.compact(job):
                result = {'ok':False,'error':'Birleşik araç bu görevde etkin değil.'}
            elif role not in WRITE_ROLES:
                result = {'ok':False,'error':'Bu rol salt okunur.'}
            elif row and (row['published'] or sha(row['content']) != data['expected']):
                result = {'ok':False,'error':'Eski özet uyuşmuyor veya dosya yayınlandı.'}
            elif not row and (data['expected'] is not None or len(files)>=MAX_FILES or any(f['path'].casefold()==path.casefold() for f in files)):
                result = {'ok':False,'error':'Yeni dosya koşulları sağlanmadı.'}
            elif not row and '/' in path and not any(f['path'].rsplit('/',1)[0]==path.rsplit('/',1)[0] for f in files if '/' in f['path']):
                result = {'ok':False,'error':'Yeni dosya kökte veya seçili mevcut klasörde olmalı.'}
            else:
                changed=not row or row['content']!=data['text']
                if row:
                    self.db.execute('UPDATE live_tool_file SET content=? WHERE job=? AND path=?', (data['text'],job,path))
                else:
                    self.db.execute('INSERT INTO live_tool_file(job,path,original,content) VALUES(?,?,NULL,?)',(job,path,data['text']))
                result = {'ok':True,'path':path,'sha256':sha(data['text']),'staged':True,'changed':changed,'syntax':static_check(path,data['text'])}
            if action=='write_finish':
                # Do not skip a repair turn on a rejected write, invalid syntax,
                # or an unsupported language. The summary is only an agent report.
                result['finished']=result.get('ok') is True and result.get('syntax',{}).get('ok') is True
                if result['finished']:
                    result['summary']=data['summary']
                    result['note']='Ajan bildirimi; yalnızca sözdizimi doğrulandı, işlevsel kabul değil.'
        elif action == 'qa_review':
            if role!='QA' or agent not in self._qa_roles(job):
                result={'ok':False,'error':'Yalnızca kayıtlı QA karar verebilir.'}
            else:
                manifest=self._review_snapshot(job)
                missing=self._qa_missing(job,agent,ordinal,manifest)
                result={'ok':data['decision']=='reject' or not missing,'decision':data['decision'],
                        'summary':data['summary'],'snapshot':manifest,'missing_reads':missing,
                        'note':'QA kararı; bağımsız işlevsel test veya yayın onayı değildir.'}
        elif action == 'check':
            if row:
                result = static_check(path,row['content'])
            else:
                result = {'ok':False,'error':'Dosya aday kapsamına alınmamış.'}
        else:
            result = {'ok':True,'summary':data['summary'],'note':'Ajan bildirimi; tek başına test kanıtı değildir.'}
        self.db.execute('INSERT INTO live_tool_receipt VALUES(?,?,?,?,?)',(job,ordinal,agent,action,json.dumps(result,ensure_ascii=False)))
        return result

    def verification(self,job):
        return [dict(static_check(f['path'],f['content']),changed=f['original']!=f['content']) for f in self.files(job)]

    def diff(self, job, path):
        f=next((r for r in self.files(job) if r['path']==path),None)
        if not f:
            raise LookupError('Aday dosya yok.')
        lines=difflib.unified_diff((f['original'] or '').splitlines(keepends=True),f['content'].splitlines(keepends=True),fromfile='önce/'+path,tofile='aday/'+path)
        return ''.join(line if line.endswith('\n') else line+'\n\\ Son satırda LF yok\n' for line in lines)

    def _check_publication_references(self, job, project, workspace, *, direct=True):
        # Direct publication is deliberately limited to a single changed file.
        # A multi-file candidate remains staged; independent replace operations
        # cannot provide atomic publication on an ordinary filesystem.
        files = self.files(job)
        if direct and sum(f['original'] != f['content'] for f in files) != 1:
            raise ValueError('Çok dosyalı aday doğrudan yayımlanamaz; tüm aday korunuyor.')
        for f in files:
            if f['original'] != f['content']:
                continue
            path = f['path']
            info = _check(workspace.path(project, path))
            if (info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_size > MAX_FILE_BYTES or workspace.read(project, path)[1] != sha(f['original'])):
                raise ValueError('QA referansı değişti veya erişilemiyor; yeni görev ve inceleme gerekli: '+path)

    def export_candidate(self, job, project, workspace):
        """Return an inert, reviewable changes-only ZIP; never modify the project.

        Hashes describe the selected review scope, not all project files. The
        recipient must check the manifest and use an independent release process.
        """
        self.db.execute('BEGIN')
        try:
            j=self.db.execute('SELECT project,state FROM live_job WHERE id=?',(job,)).fetchone()
            if not j or j['project']!=project or j['state']!='completed' or not self.qa_status(job)['approved']:
                raise ValueError('Tamamlanan görev ve güncel QA onayı gerekli.')
            self._check_publication_references(job,project,workspace,direct=False)
            files=self.files(job);changed=[f for f in files if f['original']!=f['content']]
            if not changed:raise ValueError('Dışa aktarılacak aday değişikliği yok.')
            for f in changed:
                safe_path(f['path']);check_text(f['content'])
                if f['published']:raise ValueError('Kısmen veya tamamen yayımlanmış aday; yeni görev gerekli.')
                info=_check(workspace.path(project,f['path']))
                if f['original'] is None:
                    if info is not None:raise ValueError('Yeni dosya hedefi zaten var: '+f['path'])
                elif (info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                      or info.st_size>MAX_FILE_BYTES or workspace.read(project,f['path'])[1]!=sha(f['original'])):
                    raise ValueError('Adayın orijinali değişti: '+f['path'])
                check=static_check(f['path'],f['content'])
                if check['kind']=='syntax' and not check['ok']:raise ValueError('Sözdizimi hatası: '+f['path'])
            manifest={'format':'polyoffice-candidate-v1','job':job,'project':project,
                      'published':False,'scope':'selected_files_only','qa':self.qa_status(job),
                      'note':'Aday değişiklik paketi; kurulum, yayın veya işlevsel kabul değildir.',
                      'files':[{'path':f['path'],'original_sha256':None if f['original'] is None else sha(f['original']),
                                'candidate_sha256':sha(f['content']),'changed':f['original']!=f['content']} for f in files]}
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
                for f in changed:archive.writestr('candidate/'+f['path'],f['content'].encode('utf-8'))
            self.db.commit();return buffer.getvalue()
        except BaseException:
            self.db.rollback();raise

    def publish(self, job, project, path, expected_target, workspace):
        from .live_lock import dispatch_lock
        database = self.db.execute('PRAGMA database_list').fetchone()[2]
        if not database:
            return self._publish(job, project, path, expected_target, workspace)
        with dispatch_lock(Path(database).with_suffix('.publish.lock')) as held:
            if not held:
                raise ValueError('Bu kayıt defterinde başka bir yayın sürüyor.')
            return self._publish(job, project, path, expected_target, workspace)

    def _publish(self, job, project, path, expected_target, workspace):
        """Human-only, one file at a time. Durable intent + digest reconciliation.
        If interrupted, compare current contents to both old and new digests.
        Does not pretend multi-file changes are atomic.
        """
        safe_path(path)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            j=self.db.execute('SELECT project,state FROM live_job WHERE id=?',(job,)).fetchone()
            if not j or j['project']!=project or j['state'] not in ('completed','failed','uncertain'):
                raise ValueError('Görev kapsamı veya yayın durumu uygun değil.')
            f=next((r for r in self.files(job) if r['path']==path),None)
            if not f or f['original']==f['content'] or sha(f['content'])!=expected_target:
                raise ValueError('Aday değişti veya değişiklik yok.')
            check=static_check(path,f['content'])
            if check['kind']=='syntax' and not check['ok']:raise ValueError('Bilinen sözdizimi hatası nedeniyle yayın engellendi.')
            if j['state']!='completed' or not self.qa_status(job)['approved']:
                raise ValueError('Güncel aday için bağımsız QA onayı ve tamamlanan görev gerekli; yayın engellendi.')
            self._check_publication_references(job,project,workspace)
            prior=self.db.execute('SELECT target,state FROM live_tool_publish WHERE job=? AND path=?',(job,path)).fetchone()
            recoverable=bool(prior and prior['target']==expected_target and prior['state'] in ('intent','published'))
            stored=self.db.execute('SELECT device,inode FROM live_tool_publish_identity WHERE job=? AND path=? AND target=?',(job,path,expected_target)).fetchone() if recoverable else None
            prepared_id=tuple(stored) if stored else None
            if not recoverable:
                self.db.execute('DELETE FROM live_tool_publish_identity WHERE job=? AND path=?',(job,path))
            self.db.execute('INSERT OR REPLACE INTO live_tool_publish VALUES(?,?,?,?,?)',(job,path,expected_target,'intent',int(time.time())))
            self.db.commit()
        except BaseException:
            self.db.rollback();raise
        try:
            self._check_publication_references(job,project,workspace)
            dest=workspace.path(project,path);info=_check(dest)
            # Same-volume staging supports recovery after placement but before the receipt.
            temp=dest.parent/('.polyoffice-candidate-'+sha(job+'\n'+path)[:40])
            ti=_check(temp) if f['original'] is None else None
            if ti is not None:
                if not recoverable:raise ValueError('Onaylı yayın kaydı olmayan geçici dosya; dokunulmadı.')
                if not stat.S_ISREG(ti.st_mode) or ti.st_size>MAX_FILE_BYTES:
                    raise ValueError('Aday geçici dosya çakışması.')
                with temp.open('rb') as stream:raw=stream.read(MAX_FILE_BYTES+1)
                if hashlib.sha256(raw).hexdigest()!=expected_target:
                    raise ValueError('Yarım kalmış geçici dosya; otomatik silinmedi.')
                if prepared_id is not None and _file_identity(ti)!=prepared_id:
                    raise ValueError('Hazırlanan dosya kimliği değişti.')
                if info is not None:
                    # Reconcile interrupted POSIX placements and old Windows hardlinks.
                    if not stat.S_ISREG(info.st_mode) or not os.path.samefile(temp,dest) or ti.st_nlink!=2:
                        raise ValueError('Geçici dosya ile hedef bağlantısı doğrulanamadı.')
                    prepared_id=_file_identity(ti)
                    self.db.execute('INSERT OR REPLACE INTO live_tool_publish_identity VALUES(?,?,?,?,?)',(job,path,expected_target,*prepared_id))
                    temp.unlink();info=_check(dest);ti=None
                elif ti.st_nlink!=1:
                    raise ValueError('Geçici dosya bağlantı sayısı geçersiz.')
            if info is not None:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                    raise ValueError('Hedef normal tek bağlantılı dosya değil.')
                _,current=workspace.read(project,path)
                if current==expected_target and not f['published']:
                    if f['original'] is None:
                        if prepared_id is None or _file_identity(info)!=prepared_id:
                            raise ValueError('Hedef adayla aynı olsa da önceki yayın kanıtı yok; dokunulmadı.')
                    elif not recoverable:
                        raise ValueError('Hedef adayla aynı olsa da önceki yayın kanıtı yok; dokunulmadı.')
                if current!=expected_target:
                    if f['published']:raise ValueError('Önceden uygulanmış dosya değişti; tekrar yazılmadı.')
                    if f['original'] is None or current!=sha(f['original']):
                        raise ValueError('Proje dosyası değişmiş; üzerine yazılmadı.')
                    self._check_publication_references(job,project,workspace)
                    workspace.save(project,path,f['content'],current)
            elif f['original'] is not None or f['published']:
                raise ValueError('Orijinal dosya silinmiş; üzerine yazılmadı.')
            else:
                # Commit the staged identity before the no-overwrite filesystem effect.
                created_id = None
                try:
                    if ti is None:
                        with temp.open('xb') as out:
                            created_id = _file_identity(os.fstat(out.fileno()))
                            out.write(f['content'].encode('utf-8'));out.flush();os.fsync(out.fileno())
                    workspace.path(project,path)
                    self._check_publication_references(job,project,workspace)
                    staged=_check(temp)
                    if staged is None or not stat.S_ISREG(staged.st_mode) or staged.st_nlink!=1:
                        raise ValueError('Aday geçici dosyası doğrulanamadı.')
                    if created_id is not None and _file_identity(staged)!=created_id:
                        raise ValueError('Aday geçici dosya kimliği değişti.')
                    prepared_id=_file_identity(staged)
                    self.db.execute('INSERT OR REPLACE INTO live_tool_publish_identity VALUES(?,?,?,?,?)',(job,path,expected_target,*prepared_id))
                    _place_candidate(temp,dest)
                finally:
                    leftover=_check(temp)
                    owned_id = created_id if created_id is not None else prepared_id
                    if leftover is not None and owned_id is not None and _file_identity(leftover)==owned_id:
                        temp.unlink()
            if workspace.read(project,path)[1]!=expected_target:
                raise ValueError('Yayın özeti doğrulanamadı.')
        except Exception:
            if prepared_id is None:
                self.db.execute("UPDATE live_tool_publish SET state='conflict' WHERE job=? AND path=?",(job,path))
            raise
        self.db.execute('BEGIN IMMEDIATE')
        try:
            self.db.execute('UPDATE live_tool_file SET published=1 WHERE job=? AND path=?',(job,path))
            self.db.execute("UPDATE live_tool_publish SET state='published' WHERE job=? AND path=?",(job,path))
            self.db.commit()
        except BaseException:
            self.db.rollback();raise
        return expected_target


def static_check(path,text):
    """Actual syntax parse only; never import/eval/exec the generated content."""
    safe_path(path);check_text(text)
    suffix=Path(path).suffix.lower()
    if suffix not in ('.py','.json'):
        return {'ok':False,'kind':'unsupported','path':path,'sha256':sha(text),'note':'Bu tür için derleyici/test motoru yok.'}
    try:
        if suffix=='.py':compile(text,path,'exec',dont_inherit=True)
        else:json.loads(text,object_pairs_hook=unique_pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Geçersiz JSON sabiti')))
    except (SyntaxError,ValueError,RecursionError,OverflowError) as e:
        return {'ok':False,'kind':'syntax','path':path,'sha256':sha(text),'error':str(e)[:400],'note':'Yalnızca sözdizimi; işlevsel test değil.'}
    return {'ok':True,'kind':'syntax','path':path,'sha256':sha(text),'note':'Sözdizimi geçti; kod yürütülmedi, işlevsel test yapılmadı.'}
