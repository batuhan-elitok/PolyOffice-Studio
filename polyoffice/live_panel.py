"""Explicit, bounded live text office pilot. Background I/O, local checkpoints."""
import json
import sqlite3
import os
import queue
import threading
import tempfile
import time
import tkinter as tk
from tkinter import ttk,messagebox,simpledialog,filedialog
from pathlib import Path
import webbrowser
from .live_office import LiveOffice, MAX_TURNS, bounded
from .live_runtime import Consent, PlanRuntime, LiveBlocked
from .vault import Vault
from .quota_wait import MAX_AUTO_SECONDS, can_dispatch, wait_eligible
from datetime import datetime
from .cli_runtime import CliRuntime, CliConsent, metadata as cli_metadata, executable as cli_executable, MAX_CALLS, exhausted, require_dispatch
from .appearance import SendButton, ComposerSurface
from .dispatch_context import digest
from .ui_refresh import revision
from .live_bridge import profiles
from .conversations import Blocked
from . import live_management
from .provider_panel import USAGE_URL
from .agent_tools import snapshot as snapshot_files, safe_path, sha, MAX_TURNS_TOOL


class LivePanel:
    def __init__(self,app,page,enabled):
        self.app=app;self.page=page;self.enabled=enabled;self.project=None
        self.path=Path(app.office.db.execute('PRAGMA database_list').fetchone()[2]).parent/'live-office.sqlite'
        self.registry_path=Path(app.office.db.execute('PRAGMA database_list').fetchone()[2]);self.ledger=LiveOffice(self.path,registry_path=self.registry_path);self.ledger.recover();self.thread=None;self.stop=threading.Event();self.messages=queue.Queue();self.closed=False
        self.cli_info=None;self.cli_loading=False;self.agent_map={};self.job_map={};self.signature=None;self.job_signature=None;self.display_signature=None;self._poll_revision=None
        app.office.db.execute('CREATE TABLE IF NOT EXISTS ui_live_profile(agent TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL)')
        header=ttk.Frame(page);header.pack(fill='x',pady=(0,5));ttk.Label(header,text='Canlı ofis',style='Heading.TLabel').pack(side='left');ttk.Label(header,text='CLI · GÖNDERİM KAPALI',style='Muted.TLabel').pack(side='right')
        self.state=tk.StringVar(value='Hesap metaverisi açık · güvenlik nedeniyle canlı gönderim kapalı' if enabled else 'İzole test modu · gerçek istek kapalı')
        ttk.Label(page,textvariable=self.state,wraplength=400).pack(anchor='w',pady=2)
        bar=ttk.Frame(page);bar.pack(fill='x');ttk.Button(bar,text='CLI hesabını kontrol et',command=lambda:self.guard(self.connect_cli)).pack(side='left',padx=(0,5));ttk.Button(bar,text='Kullanım ayarları ↗',command=lambda:webbrowser.open(USAGE_URL)).pack(side='left')
        treebox=ttk.Frame(page);treebox.pack(fill='x',pady=(4,2))
        self.agent_tree=ttk.Treeview(treebox,columns=('name','role','model'),show='headings',height=3,selectmode='extended')
        for k,t,w in [('name','Çalışan',105),('role','Rol',90),('model','Model / efor',175)]:self.agent_tree.heading(k,text=t);self.agent_tree.column(k,width=w,minwidth=55)
        self.agent_tree.pack(side='left',fill='x',expand=True);scroll=ttk.Scrollbar(treebox,command=self.agent_tree.yview);scroll.pack(side='right',fill='y');self.agent_tree.configure(yscrollcommand=scroll.set);self.agent_tree.bind('<Double-1>',lambda e:self.guard(self.configure))
        bar=ttk.Frame(page);bar.pack(fill='x',pady=2);ttk.Button(bar,text='Model / efor',command=lambda:self.guard(self.configure)).pack(side='left');ttk.Label(bar,text='Ctrl: ekip seç',style='Muted.TLabel').pack(side='right')
        self.mode=tk.StringVar(value='Tek çalışan');ttk.Combobox(bar,textvariable=self.mode,values=('Tek çalışan','Yönetici + uzmanlar','Ekip önerisi'),state='readonly',width=20).pack(side='left',padx=5)
        bottom=ComposerSurface(page,outer='#222326',inner='#2e3034',border='#37393e',px=app.px);bottom.pack(side='bottom',fill='x',pady=(5,0));inner=bottom.content
        self.goal=app.text(inner,2,expand=False);self.goal.bind('<Control-Return>',lambda e:(self.guard(self.submit),'break')[1]);row=tk.Frame(inner,bg='#2e3034');row.pack(fill='x')
        self.reference=tk.BooleanVar(value=False);self.tool_mode=tk.BooleanVar(value=False);self.reference_button=ttk.Checkbutton(row,text='Dosya ekle',variable=self.reference,style='Composer.TCheckbutton');self.reference_button.pack(side='left');ttk.Checkbutton(row,text='Araçlı görev',variable=self.tool_mode,command=self.toggle_tools,style='Composer.TCheckbutton').pack(side='left',padx=4);self.send=SendButton(row,lambda:self.guard(self.submit),px=app.px);self.send.pack(side='right');app.bind_send_state(self.goal,self.send)
        jobs=ttk.Frame(page);jobs.pack(fill='x',pady=3);self.job=tk.StringVar();self.job_box=ttk.Combobox(jobs,textvariable=self.job,state='readonly',width=18);self.job_box.pack(side='left',fill='x',expand=True);self.job_box.bind('<<ComboboxSelected>>',lambda e:self.render(True))
        ttk.Button(jobs,text='Devam',command=lambda:self.guard(self.resume)).pack(side='left',padx=3);ttk.Button(jobs,text='Dur',command=self.stop.set).pack(side='left')
        row=ttk.Frame(page);row.pack(fill='x',pady=2)
        ttk.Button(row,text='Kesilen tur',command=lambda:self.guard(self.abandon)).pack(side='left')
        self.auto_wait=tk.BooleanVar(value=False);ttk.Checkbutton(row,text='Kota bekle',variable=self.auto_wait).pack(side='left',padx=4)
        ttk.Button(row,text='Çıktıyı al',command=lambda:self.guard(self.export)).pack(side='right');self.review_button=ttk.Button(row,text='Aday dosyalar',command=lambda:self.guard(self.review_or_apply));self.review_button.pack(side='left',padx=4)
        ttk.Button(row,text='Test ZIP',command=lambda:self.guard(self.prepare_candidate_test)).pack(side='left',padx=2)
        self.log=app.text(page,3,True,bg='#222326');self.timer=app.root.after(250,self.poll)
        page.bind('<Configure>',self.resize,add='+')
    def resize(self,event):
        if event.widget is not self.page:return
        rows=1 if event.height<560 else 3 if event.height<730 else 4
        if int(self.agent_tree.cget('height'))!=rows:self.agent_tree.configure(height=rows)
        lines=1 if event.height<520 else 2
        if int(self.goal.cget('height'))!=lines:self.goal.configure(height=lines)
    def guard(self,fn):
        try:fn()
        except (ValueError,LookupError,Blocked,LiveBlocked,OSError,RuntimeError,sqlite3.Error) as e:messagebox.showwarning('Canlı ofis',str(e),parent=self.app.root)
    def refresh(self,project,*,render_jobs=True):
        changed=self.project!=project;self.project=project
        if changed:self.reference.set(False);self.tool_mode.set(False);self.toggle_tools()
        rows=self.app.office.agents(project);self.agent_map={a['id']:a for a in rows}
        profiles={r['agent']:(r['model'],r['effort']) for r in self.app.office.db.execute('SELECT * FROM ui_live_profile')}
        sig=(project,tuple((a['id'],a['name'],a['role'],profiles.get(a['id'])) for a in rows))
        if sig!=self.signature:
            selected=self.agent_tree.selection() if not changed else ();self.agent_tree.delete(*self.agent_tree.get_children())
            for a in rows:
                m,e=profiles.get(a['id'],('default','default'));self.agent_tree.insert('','end',iid=a['id'],values=(a['name'],a['role'],m+' / '+e))
            keep=[x for x in selected if x in self.agent_map];self.agent_tree.selection_set(keep);self.signature=sig
        if changed:
            self._poll_revision=None
            self.job_map={};self.job_signature=None
            self.job.set('');self.job_box.configure(values=[])
        if render_jobs:self.render(changed)
    def configure(self):
        ids=self.agent_tree.selection()
        if len(ids)!=1:raise ValueError('Model ayarlamak için bir çalışan seç.')
        a=self.app.office.agent(self.project,ids[0]);
        if a['locked']:raise LiveBlocked('Çalışan kilitli; önce Ofis ekranında kilidi kaldır.')
        r=self.app.office.db.execute('SELECT model,effort FROM ui_live_profile WHERE agent=?',(a['id'],)).fetchone();catalog=({'default':['default'],**self.cli_info['catalog']} if self.cli_info else getattr(self.app.provider_panel,'catalog',{}))
        models=tuple(catalog);model=r[0] if r else (models[0] if models else '')
        result=self.app.form(a['name']+' · canlı model',[('model','Model',model,models or None),('effort','Efor',r[1] if r else 'default',('default','none','minimal','low','medium','high','xhigh','max','ultra'))])
        if not result:return
        from .live_runtime import payload
        payload(result['model'],result['effort'],'','')
        if catalog and (result['model'] not in catalog or result['effort']!='default' and result['effort'] not in catalog[result['model']]):raise ValueError('Model bu eforu desteklemiyor; katalogdan seç.')
        with self.app.office.office.transaction():
            if self.app.office.agent(self.project,a['id'])['locked']:raise LiveBlocked('Çalışan kilitlendi; değişiklik reddedildi.')
            self.app.office.db.execute('INSERT OR REPLACE INTO ui_live_profile VALUES(?,?,?)',(a['id'],result['model'],result['effort']))
        self.refresh(self.project)
    def snapshot(self):
        selected=[self.agent_map[i].copy() for i in self.agent_tree.selection()]
        if self.mode.get() in ('Tek çalışan','Ekip önerisi') and len(selected)!=1:raise ValueError('Tek çalışan modunda bir çalışan seç.')
        if self.mode.get()=='Yönetici + uzmanlar':
            selected.sort(key=lambda a:a['role']!='Manager')
            if len(selected)<2:raise ValueError('Yönetici ve en az bir uzman seç.')
        return profiles(self.app.office,self.project,[a['id'] for a in selected],self.cli_info['catalog'] if self.cli_info else None)
    def toggle_tools(self):
        if self.tool_mode.get():self.reference.set(False);self.reference_button.state(['disabled'])
        else:self.reference_button.state(['!disabled'])

    def choose_scope(self):
        project=self.project
        entries=[]
        for path,is_dir in self.app.workspace.entries(project):
            if is_dir:continue
            try:
                safe_path(path)
                info=self.app.workspace.path(project,path).lstat()
                if info.st_size<=6000 and info.st_nlink==1:entries.append(path)
            except (ValueError,OSError):continue
        dialog,card=self.app.dialog_shell('Araçlı görev · kapsam')
        body=ttk.Frame(card,padding=14);body.pack(fill='both',expand=True)
        ttk.Label(body,text='Yalnızca açıkça seçtiğin dosyalar modele okunabilir.',wraplength=460).pack(anchor='w')
        ttk.Label(body,text='0 dosya: yeni dosya üret. En çok 16 dosya / 6000 bayt.\nGizli bilgi içeren dosya seçme. Adaylar otomatik uygulanmaz.',style='Muted.TLabel',wraplength=460).pack(anchor='w',pady=(4,8))
        box=ttk.Frame(body);box.pack(fill='both',expand=True)
        listing=tk.Listbox(box,selectmode='extended',exportselection=False,height=10,width=58,bg='#252629',fg='#ededed',selectbackground='#385955',relief='flat',highlightthickness=0)
        listing.pack(side='left',fill='both',expand=True);scroll=ttk.Scrollbar(box,command=listing.yview);scroll.pack(side='right',fill='y');listing.configure(yscrollcommand=scroll.set)
        pre=set(self.app.files.selection())
        for i,path in enumerate(entries):
            listing.insert('end',path)
            if path in pre:listing.selection_set(i)
        controls=ttk.Frame(body);controls.pack(fill='x',pady=(9,0));ttk.Label(controls,text='En fazla model turu').pack(side='left')
        limit=tk.StringVar(value='12');ttk.Combobox(controls,textvariable=limit,values=tuple(map(str,range(2,MAX_TURNS_TOOL+1))),state='readonly',width=5).pack(side='left',padx=8)
        ttk.Label(body,text=f'Görev toplam sınırı; her yeni onay en çok {MAX_CALLS} çağrı.',style='Muted.TLabel').pack(anchor='w')
        result=[]
        def accept():
            try:
                paths=[entries[i] for i in listing.curselection()]
                if any(self.app.file_tabs.get((project,p),{}).get('dirty') for p in paths):raise ValueError('Önce seçili açık dosyaları kaydet.')
                if project!=self.project:raise ValueError('Proje değişti.')
                files=snapshot_files(self.app.workspace,project,paths)
                result.append((files,int(limit.get())));dialog.destroy()
            except (ValueError,OSError,LookupError) as e:messagebox.showwarning('Dosya kapsamı',str(e),parent=dialog)
        footer=ttk.Frame(body);footer.pack(fill='x',pady=(10,0));ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Kapsamı onayla',style='Accent.TButton',command=accept).pack(side='right')
        self.app.show_dialog(dialog,listing)
        return result[0] if result else None

    def prepare_candidate_test(self):
        from .test_execution import stage_test_scope, export_stage_test
        job=self.chosen();project=self.project
        if not job or not project:raise ValueError('Önce araçlı bir görev seç.')
        scope,files=stage_test_scope(self.ledger,project,job)
        data=self.app.test_bundle_selection(project,candidate_paths=sorted(files))
        if not data:return
        path=filedialog.asksaveasfilename(parent=self.app.root,defaultextension='.zip',
            initialfile='candidate-test.zip',filetypes=[('Test ZIP','*.zip')],confirmoverwrite=False)
        if not path:return
        if not messagebox.askyesno('Aday test paketi',
                'Seçilen aday dosyalar şifrelenmemiş ZIP içine kopyalanacak. Proje değişmez; test çalıştırılmaz, QA veya yayın onayı verilmez.',parent=self.app.root):return
        if self.project!=project or self.chosen()!=job:raise ValueError('Görev veya proje değişti.')
        export_stage_test(self.ledger,project,job,data['paths'],data['kind'],data['image'],path,
                          expected_scope=scope,confirmed=True)
        recent=self.app.test_images[data['kind']];recent[:]=[data['image']]+[v for v in recent if v!=data['image']][:7]
        messagebox.showinfo('Aday test paketi','Hazır · yürütme kapalı. Yalnız seçilen aday dosyalar paketlendi.',parent=self.app.root)

    def review(self):
        job=self.chosen();project=self.project
        if not job or self.ledger.get(job)['project']!=project or self.ledger.stage.policy(job) is None:raise ValueError('Önce araçlı bir görev seç.')
        dialog,card=self.app.dialog_shell('Aday dosyalar · değişiklik inceleme')
        body=ttk.Frame(card,padding=14);body.pack(fill='both',expand=True)
        ttk.Label(body,text='İzole adaylar',style='Heading.TLabel').pack(anchor='w')
        ttk.Label(body,text='QA: '+self.ledger.stage.qa_status(job)['state']+' · Güncel QA ve referanslar gerekir. Çok dosyalı aday doğrudan uygulanmaz.',wraplength=620,style='Muted.TLabel').pack(anchor='w',pady=4)
        listing=ttk.Treeview(body,columns=('path','state'),show='headings',height=5,selectmode='browse');listing.heading('path',text='Dosya');listing.heading('state',text='Durum');listing.column('path',width=340);listing.column('state',width=150);listing.pack(fill='x')
        diff=self.app.text(body,13,True,bg='#191a1c',wrap='none',mono=True);diff.configure(width=72)
        rows={};selected={}
        def render():
            old=listing.selection();listing.delete(*listing.get_children());rows.clear()
            for i,f in enumerate(self.ledger.stage.files(job)):
                iid=str(i);rows[iid]=f;listing.insert('','end',iid=iid,values=(f['path'],'Uygulandı' if f['published'] else 'Yeni' if f['original'] is None else 'Değişti' if f['original']!=f['content'] else 'Değişmedi'))
            if old and old[0] in rows:listing.selection_set(old[0])
            elif rows:listing.selection_set(next(iter(rows)))
            show()
        def show(event=None):
            selected.clear();ids=listing.selection()
            if not ids or ids[0] not in rows:self.app.set_text(diff,'Aday dosya yok.');return
            f=rows[ids[0]];selected.update(f)
            from .agent_tools import static_check
            check=static_check(f['path'],f['content']);text=self.ledger.stage.diff(job,f['path']) or ('Yeni boş dosya.' if f['original'] is None else 'Değişiklik yok.')
            self.app.set_text(diff,'YEREL KONTROL: '+('Sözdizimi geçti' if check['ok'] else 'Desteklenmiyor' if check['kind']=='unsupported' else 'Sözdizimi HATASI')+'\n'+check.get('error',check['note'])+'\nSHA-256: '+sha(f['content'])+'\n\n'+text)
        def apply():
            try:
                if not selected:raise ValueError('Bir aday dosya seç.')
                if self.project!=project:raise ValueError('Proje değişti.')
                path=selected['path'];expected=sha(selected['content'])
                if (project,path) in self.app.file_tabs:raise ValueError('Uygulamadan önce ilgili editör sekmesini kapat.')
                if self.ledger.get(job)['state']!='completed' or not self.ledger.stage.qa_status(job)['approved']:raise ValueError('Tamamlanan görev ve güncel QA onayı gerekli.')
                if not messagebox.askyesno('Değişikliği uygula',path+' dosyasına gösterilen aday içerik yazılacak. Testlerin geçmesi işlevsel doğruluk garantisi değildir. Onaylıyor musun?',parent=dialog):return
                self.ledger.stage.publish(job,project,path,expected,self.app.workspace);self.app.refresh_files(True);render()
            except (ValueError,OSError,LookupError,sqlite3.Error) as e:messagebox.showwarning('Aday dosyalar',str(e),parent=dialog)
        def export():
            try:
                if self.project!=project:raise ValueError('Proje değişti.')
                data=self.ledger.stage.export_candidate(job,project,self.app.workspace)
                dest=filedialog.asksaveasfilename(parent=dialog,defaultextension='.zip',initialfile='PolyOffice-candidate.zip',filetypes=[('Aday ZIP','*.zip')])
                if not dest:return
                # Exclusive create: even a path chosen in the dialog cannot replace an existing file.
                with open(dest,'xb') as out:
                    try:out.write(data);out.flush();os.fsync(out.fileno())
                    except BaseException:
                        out.close();Path(dest).unlink(missing_ok=True);raise
                messagebox.showinfo('Aday paketi','ZIP kaydedildi; proje değiştirilmedi. Paket yayın veya test garantisi değildir.',parent=dialog)
            except (ValueError,OSError,LookupError,sqlite3.Error) as e:messagebox.showwarning('Aday paketi',str(e),parent=dialog)
        def functional():
            try:
                if not selected or self.project!=project:raise ValueError('Bu projeden aday Python dosyası seç.')
                function=simpledialog.askstring('Sınırlı işlevsel kontrol','Saf tamsayı fonksiyonunun adı (ör. add):',parent=dialog)
                if not function:return
                raw=simpledialog.askstring('Bağımsız örnekler','JSON örnekleri: [{"args":[2,3],"expected":5}]',parent=dialog)
                if raw is None:return
                if len(raw)>16000:raise ValueError('Örnek boyutu aşıldı.')
                result=self.ledger.stage.functional_cases(job,selected['path'],function,json.loads(raw))
                self.app.set_text(diff,json.dumps(result,ensure_ascii=False,indent=2)+'\n\n'+self.ledger.stage.diff(job,selected['path']))
            except (ValueError,OSError,LookupError) as e:messagebox.showwarning('İşlevsel kontrol',str(e),parent=dialog)
        listing.bind('<<TreeviewSelect>>',show)
        footer=ttk.Frame(body);footer.pack(fill='x');ttk.Button(footer,text='Kapat',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Yenile',command=render).pack(side='left',padx=5);ttk.Button(footer,text='Örneklerle kontrol',command=functional).pack(side='left',padx=5);ttk.Button(footer,text='Aday ZIP',command=export).pack(side='left',padx=5);ttk.Button(footer,text='Seçili dosyayı uygula',style='Accent.TButton',command=apply).pack(side='right')
        render();self.app.show_dialog(dialog,listing)

    def connect_cli(self):
        if not self.enabled:raise LiveBlocked('Test modunda gerçek hesap erişimi kapalı.')
        if self.cli_loading or self.thread and self.thread.is_alive():raise LiveBlocked('Bir işlem etkin.')
        self.cli_loading=True;self.cli_info=None;self.state.set('Codex CLI hesabı okunuyor…')
        def read():
            try:
                exe=cli_executable();info=cli_metadata(exe);info['exe']=exe
                self.messages.put(('cli',info))
            except Exception:self.messages.put(('cli',None))
        threading.Thread(target=read,daemon=True).start()
    def consent(self,expected=None,max_turns=MAX_TURNS,agents=None):
        require_dispatch()
        if not self.enabled:raise LiveBlocked('Bu oturumda gerçek hesap erişimi kapalı.')
        if self.thread and self.thread.is_alive():raise LiveBlocked('Bir canlı çalışma zaten etkin.')
        if not self.cli_info:raise LiveBlocked('Önce CLI hesabını kontrol et.')
        account=self.cli_info['account']
        if expected and expected!=account:raise LiveBlocked('Görev farklı hesap/REST kaydına ait. Otomatik aktarım yok.')
        auto=self.auto_wait.get()
        tag=(self.cli_info.get('quota_policy') or {}).get('account_tag')
        if not tag or not (can_dispatch(self.cli_info) or auto and wait_eligible(self.cli_info)):
            raise LiveBlocked('Sağlayıcı hesap/kota/harcama kanıtı eksik veya kullanım kapalı. Her iki mod da yeni kanıt gerektirir.')
        if not auto and exhausted(self.cli_info['limits']):raise LiveBlocked('CLI kotası dolu görünüyor. Yenilenince hesabı yeniden kontrol et veya Kota bekle seç.')
        calls=min(MAX_CALLS,max_turns)
        wait_text=('\nKota bekle açık: bu göreve özel en fazla 24 saat, uygulama açık kaldığı sürece, en çok bir güvenli kota kurtarma. Sağlayıcının dahil kullanım ve sıfır kredi kanıtı yoksa durur. Onayı durdurmak için Dur düğmesi; uygulama yeniden açılırsa yeni onay gerekir. Kredi ayarlarını bu sırada değiştirme.' if auto else '')
        names='\nEkip: '+', '.join(a['name']+' ('+a['model']+'/'+a['effort']+')' for a in agents) if agents else ''
        if not messagebox.askyesno('Codex CLI · harcama ve veri onayı',
            'Bu ayrı Codex kotasıdır; PolyOffice %20 limiti geçerli değildir. Resmî kullanım ekranında kredi bakiyesi 0, otomatik yükleme kapalı ve dahil kota kullanılabilir mi (Kota bekle açık ise yenilendiğinde kullanılacak)? Bu hesapla en fazla '+str(calls)+' CLI turunu, seçili görev/Skill/dosya içeriğinin gönderilmesini onaylıyor musun? CLI kendi oturum kayıtlarını saklayabilir. Salt okunur mod dosya okumasını/aktarımını engellemez; ayrı CLI sürecinin hesap kimliği atomik olarak bağlanmaz. Çalışırken hesabı ve kredi ayarlarını değiştirme; gizli dosyalar içeren ortamda çalıştırma. Belirsiz tur otomatik tekrarlanmaz.'+wait_text+names,parent=self.app.root):return None,None
        return self.cli_info['exe'],CliConsent(account,time.time()+(MAX_AUTO_SECONDS if auto else 900),calls,True,auto_wait=auto,quota_account_tag=tag)
    def submit(self):
        if not self.enabled:raise LiveBlocked('Test modunda gerçek gönderim kapalı.')
        goal=self.goal.get('1.0','end-1c').strip();agents=self.snapshot()
        if self.mode.get()=='Ekip önerisi':
            if self.reference.get() or self.tool_mode.get():raise ValueError('Ekip önerisi yalnız metin modunda çalışır; dosya/araç seçimini kaldır.')
            job=self.submit_management(goal,agents)
        else:job=self.submit_goal(goal,agents,reference=self.reference.get(),tools=self.tool_mode.get())
        if job:self.goal.delete('1.0','end')
    def submit_management(self,goal,agents):
        if self.project!=self.app.project.get() or len(agents)!=1 or agents[0]['role']!='Manager':raise LiveBlocked('Bu projede tek yönetici seç.')
        if not goal or len(goal.encode('utf-8'))>8192:raise ValueError('Hedef 1–8192 bayt olmalı.')
        ref=live_management.reference(self.app.office,self.ledger,self.project,agents[0]['id'])
        vault,consent=self.consent(max_turns=1,agents=agents)
        if not consent:return
        job=self.ledger.create(self.project,consent.account,goal,agents,int(self.app.auto.get()),ref,origin='management')
        self.render(True,job);self.launch(job,vault,consent);return job
    def review_or_apply(self):
        job=self.chosen()
        if not job or self.ledger.origin(job)!='management':return self.review()
        plan=live_management.preview(self.app.office,self.ledger,self.project,job)
        if plan is None:messagebox.showinfo('Ekip önerisi','Yönetici değişiklik önermedi.',parent=self.app.root);return
        if self.app.confirm_change(plan.summary):
            if self.project!=self.app.project.get():raise LiveBlocked('Proje değişti.')
            live_management.apply(self.app.office,self.ledger,self.project,job,plan,confirmed=True)
            self.app.refresh();self.state.set('Ekip önerisi uygulandı · yeni model çağrısı yok.')

    def submit_goal(self,goal,agents,*,reference=False,tools=False,origin='office'):
        if not self.enabled:raise LiveBlocked('Test modunda gerçek gönderim kapalı.')
        if self.project!=self.app.project.get():raise LiveBlocked('Proje kapsamı değişti.')
        ref=''
        if reference and not tools:
            selected=self.app.files.selection()
            if len(selected)!=1:raise ValueError('Gezginden tek bir metin dosyası seç.')
            text,_=self.app.workspace.read(self.project,selected[0]);ref=selected[0]+'\n'+text
            if len(ref.encode('utf-8'))>5500:raise ValueError('Canlı pilot dosya bağlamı en fazla 5500 bayt.')
            if not messagebox.askyesno('Dosya bağlamı',f'{selected[0]} içeriği modele gönderilecek. Gizli bilgi içermediğini kontrol ettin mi?',parent=self.app.root):return
        # Validate before asking for a real account confirmation.
        from .live_office import validated_agents
        validated_agents(agents)
        if not goal or len(goal.encode('utf-8'))>8192:raise ValueError('Görev 1–8192 bayt olmalı.')
        tool_files=None;max_turns=1 if len(agents)==1 else len(agents)+1
        if tools:
            if any(a['role']=='Observer' for a in agents) or not any(a['role']=='Developer' for a in agents):raise ValueError('Araçlı görev için Geliştirici seç; Gözlemci ayrı çalışır.')
            if len(agents)>1 and not any(a['role']=='QA' for a in agents):raise ValueError('Araçlı ekip için bağımsız QA seç. Tek geliştirici yalnızca yayınlanamayan taslak oluşturur.')
            selection=self.choose_scope()
            if selection is None:return
            tool_files,max_turns=selection
            from .live_office import compact_admission
            compact_admission(goal,ref,validated_agents(agents))
        vault,consent=self.consent(max_turns=max_turns,agents=agents)
        if not consent:return
        job=self.ledger.create(self.project,consent.account,goal,agents,int(self.app.auto.get()),ref,tool_files=tool_files,max_turns=max_turns,origin=origin)
        self.render(True,job);self.launch(job,vault,consent);return job
    def observer(self,question=''):
        a=next((x for x in self.agent_map.values() if x['role']=='Observer'),None)
        if not a:raise ValueError('Önce projeye gözlemci ekle.')
        self.app.open_page('live');self.mode.set('Tek çalışan');self.tool_mode.set(False);self.toggle_tools();self.agent_tree.selection_set(a['id']);self.agent_tree.see(a['id'])
        if question:self.app.set_text(self.goal,question,False)
        self.goal.focus_set()
    def export(self):
        job=self.chosen()
        if not job:raise ValueError('Önce canlı görev seç.')
        j=self.ledger.get(job)
        if j['project']!=self.project:raise LiveBlocked('Proje kapsamı uyuşmuyor.')
        name=simpledialog.askstring('Çıktıyı kaydet','Yeni dosya yolu (mevcut dosya üzerine yazılmaz):',initialvalue='canli-'+job[:8]+'.md',parent=self.app.root)
        if not name:return
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/'report.md';source.write_text(self.log.get('1.0','end-1c'),encoding='utf-8')
            self.app.workspace.import_file(self.project,source,name)
        self.app.refresh_files(True)
    def chosen(self):return self.job_map.get(self.job.get())
    def resume(self):
        job=self.chosen()
        if not job:raise ValueError('Önce görev seç.')
        row=self.ledger.get(job)
        if row['state'] not in ('ready','paused'):raise LiveBlocked('Bu görev güvenli devam durumunda değil.')
        vault,consent=self.consent(row['account'],max_turns=max(1,self.ledger.turn_limit(job)-sum(s['state']=='completed' for s in self.ledger.steps(job))),agents=json.loads(row['agents']))
        if not consent:return
        if row['state']=='paused':
            if consent.auto_wait and self.ledger.pool_paused(row['account']):
                q=self.ledger.quota_status(row['account'])
                if not q or q['eligible']!=1:raise LiveBlocked('Bu kota kaydı otomatik kurtarmaya uygun değil; Kota bekle kapalıyken manuel kontrol gerekli.')
                self.launch(job,vault,consent);return
            checked=False
            if self.ledger.pool_paused(row['account']):
                checked=messagebox.askyesno('Kota yenilendi mi?','Resmî ChatGPT Kullanım ayarlarında bu CLI hesabı için yeniden kullanım mümkün mü? Yeni tur öncesi kota yeniden kontrol edilir.',parent=self.app.root)
                if not checked:return
            self.ledger.resume(job,quota_checked=checked)
        self.launch(job,vault,consent)
    def abandon(self):
        if self.thread and self.thread.is_alive():raise LiveBlocked('Çalışan tur devam ediyor; önce güvenli şekilde durdur.')
        job=self.chosen()
        if job and messagebox.askyesno('Belirsiz tur','Önceki program sürecinin kesinlikle kapalı olduğunu doğrula. Bu tur yeniden gönderilmez. Kapatılsın mı?',parent=self.app.root):self.ledger.abandon(job);self.render(True)
    def launch(self,job,vault,consent):
        self.stop.clear();self.state.set('Codex CLI · canlı görev yürütülüyor')
        def worker():
            office=LiveOffice(self.path,registry_path=self.registry_path)
            try:state=office.run(job,CliRuntime(vault,progress=lambda event:self.messages.put(('progress',event))),consent,self.stop.is_set);self.messages.put('Canlı görev: '+state)
            except LiveBlocked as e:self.messages.put(str(e))
            except Exception:self.messages.put('Canlı görev durdu; ayrıntı için görev durumunu kontrol et.')
            finally:office.close()
        self.thread=threading.Thread(target=worker,daemon=True);self.thread.start()
    def poll(self):
        if self.closed:return
        try:
            while True:
                item=self.messages.get_nowait()
                if isinstance(item,tuple) and item[0]=='cli':
                    self.cli_loading=False;self.cli_info=item[1]
                    if self.cli_info:
                        windows=self.cli_info['limits'];parts=[]
                        for k,w in windows.items():
                            if type(w.get('usedPercent')) in (int,float):parts.append(k+' %'+str(w['usedPercent'])+' kullanıldı')
                        self.state.set('CLI metaverisi bağlı · gönderim kapalı · '+str(len(self.cli_info['catalog']))+' model · '+(' / '.join(parts) or 'kota bilinmiyor'))
                    else:self.state.set('CLI hesap kontrolü başarısız · codex login status kontrol et')
                elif isinstance(item,tuple) and item[0]=='progress':
                    e=item[1]
                    if e['phase']=='quota_waiting':
                        reset=e.get('reset_at');hint=datetime.fromtimestamp(reset).strftime('%d.%m %H:%M') if reset else 'bilinmiyor'
                        self.state.set('Kota bekleniyor · tahmini yenilenme: '+hint+' · 60 sn arayla kontrol')
                    else:self.state.set('Codex CLI · '+e['phase']+(' · '+str(e['elapsed_s'])+' sn' if 'elapsed_s' in e else ''))
                else:self.state.set(item)
        except queue.Empty:pass
        # Keep draining worker messages even when this tab is hidden. Only
        # rebuild the expensive log on a visible/changed view.
        if self.app.tabs.select()==str(self.page) and self.project is not None:
            try:
                LivePanel.refresh_visible_jobs(self)
            except (sqlite3.Error,OSError,ValueError):
                self._poll_revision=None
                self.state.set('Canlı kayıtlar okunamadı; sonraki yenilemede tekrar kontrol edilecek.')
        else:
            self._poll_revision=None
        self.timer=self.app.root.after(350,self.poll)
    def refresh_visible_jobs(self):
        stamp=(self.project,self.chosen(),revision(self.ledger.db))
        if stamp!=self._poll_revision:
            self.render()
            self._poll_revision=(stamp[0],self.chosen(),stamp[2])

    def render(self,force=False,choose=None):
        if self.project is None:return
        rows=self.ledger.jobs(self.project);old=self.chosen();sig=tuple((j['id'],j['state']) for j in rows)
        if force or sig!=self.job_signature:
            self.job_map={j['id'][:8]+' · '+j['state']+' · '+j['goal'][:45]:j['id'] for j in rows};self.job_box.configure(values=list(self.job_map));key=next((k for k,v in self.job_map.items() if v==(choose or old)),next(iter(self.job_map),''));self.job.set(key);self.job_signature=sig
        job=self.chosen()
        self.review_button.configure(text='Öneriyi uygula' if job and self.ledger.origin(job)=='management' else 'Aday dosyalar')
        if not job:display='Henüz canlı görev yok. Önce CLI hesabını kontrol et. Model/efor ayarla.\nMetin modu: sohbet. Araçlı görev: izole aday dosyalar ve yerel sözdizimi kontrolü. Terminal kapalı.'
        else:
            j=self.ledger.get(job);agents={a['id']:a for a in json.loads(j['agents'])};lines=['Görev · '+j['state'],'Hedef: '+j['goal'],j['detail']]
            q=self.ledger.quota_status(j['account'])
            if q and j['state']=='paused':
                hint=q['reset_at'];lines.append('Hesap kota beklemesi · tahmini yenilenme: '+(datetime.fromtimestamp(hint).strftime('%d.%m %H:%M') if hint and 0<hint<=4102444800 else 'bilinmiyor')+' · '+('sağlayıcı kontrolüyle otomatik devam adayı' if q['eligible']==1 else 'manuel kontrol gerekli'))
            m=self.ledger.context_report(job)
            lines.append('Kaynak · '+str(m['completed_turns'])+' tamamlanan tur · '+str(m['context_bytes'])+' yerel bağlam baytı ('+str(m['context_unknown_turns'])+' bilinmeyen) · '+str(m['combined_write_finishes'])+' birleşik yaz/bitir')
            lines.append('Önbellek: '+str(m['reported_cached_input_tokens'])+' / önbelleksiz: '+str(m['reported_uncached_input_tokens'])+' girdi tokenı · '+str(m['cache_pair_unknown_turns'])+' bilinmeyen çift · abonelik kotası değildir.')
            for s in self.ledger.steps(job):
                a=agents[s['agent']];u=json.loads(s['usage'] or '{}');lines.extend(['',a['name']+' · istenen model: '+a['model']+' · '+s['state'],'Görev: '+s['task'],'Token: '+str(u.get('total_tokens','bilinmiyor')),s['answer'] or ''])
            if self.ledger.stage.policy(job) is not None:
                lines.extend(['','QA kararı: '+self.ledger.stage.qa_status(job)['state']+' · İşlevsel test ve kullanıcı yayın onayı ayrı.', 'Araç makbuzları (yerel işlemler; model iddiası değil):'])
                for r in self.ledger.stage.receipts(job):
                    result=json.loads(r['result']);brief={k:v for k,v in result.items() if k not in ('text','files')}
                    lines.append(f"{r['ordinal']} · {r['action']} · {json.dumps(brief,ensure_ascii=False)}")
                lines.append('Aday dosyaları görmek ve açık onayla uygulamak için Aday dosyalar düğmesini kullan.')
            lines.extend(['','Proje kullanım özeti (bildirilen token / bilinmeyen tur):'])
            for (kind,key),u in self.ledger.usage(self.project).items():
                if kind in ('agent','department','model'):
                    label=u['label']+(' · '+key[:8] if kind=='agent' else '')
                    fields=' / '.join(f"{n}: {v['reported']} ({v['unknown']} bilinmiyor)" for n,v in u['fields'].items() if n!='total_tokens')
                    lines.append(f"{kind} · {label}: {u['reported']} / {u['unknown']}\n  {fields}")
            display='\n'.join(lines)
        if force or display!=self.display_signature:self.app.set_text(self.log,display);self.display_signature=display
    def close(self):
        self.closed=True;self.stop.set();self.app.root.after_cancel(self.timer);self.ledger.close()
