"""Skill Lab and benchmark workbench. Explicit, text-only evaluation."""
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog
import time
from pathlib import Path

from .skill_lab import github_raw_url, download_text
from .conversations import Blocked

FILTERS={'Tümü':None,'Deneme':'lab','Kütüphane':'approved','Reddedilen':'rejected','Arşiv':'archive'}
STATES={'lab':'Deneme','approved':'Onaylı','rejected':'Reddedildi'}


class SkillPanel:
    def __init__(self,app,page,benchmark_page):
        self.app=app;self.page=page;self.lab=app.office.lab;self.closed=False;self.job=None;self.poll_id=None
        self.filter=tk.StringVar(value='Deneme');self.search=tk.StringVar();self.status=tk.StringVar(value='Sadece metin · Script ve model çalıştırılmaz')
        self.counts=tk.StringVar();self.active=tk.StringVar(value='Skill seç.');self.detail_signature=None
        ttk.Label(page,text='Skill merkezi',style='Heading.TLabel').pack(anchor='w')
        ttk.Label(page,textvariable=self.counts,style='Muted.TLabel').pack(anchor='w',pady=(2,6))
        toolbar=ttk.Frame(page);toolbar.pack(fill='x',pady=(0,4))
        self.filter_box=ttk.Combobox(toolbar,textvariable=self.filter,values=list(FILTERS),state='readonly',width=12);self.filter_box.pack(side='left',padx=(0,5))
        self.filter_box.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        ttk.Label(toolbar,text='Ara',style='Muted.TLabel').pack(side='left',padx=(2,5))
        self.search_box=ttk.Entry(toolbar,textvariable=self.search,width=10);self.search_box.pack(side='left',fill='x',expand=True);self.search.trace_add('write',lambda *_:self.refresh() if hasattr(self,'tree') else None)
        ttk.Button(toolbar,text='+ Ekle',command=self.import_menu).pack(side='right',padx=(5,0))
        self.tree=app.tree(page,[('n','Skill',205),('s','Durum',88),('v','Sürüm',92),('t','Test',75)],5)
        self.tree.column('n',stretch=True,minwidth=140);self.tree.bind('<<TreeviewSelect>>',lambda e:self.details());self.tree.bind('<Button-3>',self.context_menu)
        self.controls=ttk.Frame(page);self.controls.pack(fill='x',pady=(0,4));self.actions={}
        for i,(k,text,fn) in enumerate([('inspect','Statik test',self.inspect),('compare','Karşılaştır',self.compare),('approve','Onayla',app.approve_skill),('activate','Etkinleştir',self.activate),('assign','Skill ata',app.assign_skill),('more','Diğer ⋯',self.more_menu)]):
            b=ttk.Button(self.controls,text=text,command=(fn if k=='more' else lambda f=fn:app.action(f)),style='Accent.TButton' if k=='approve' else 'TButton');b.grid(row=i//3,column=i%3,sticky='ew',padx=2,pady=2);self.actions[k]=b
        for i in range(3):self.controls.columnconfigure(i,weight=1)
        ttk.Label(page,textvariable=self.active,style='Muted.TLabel',wraplength=310).pack(anchor='w')
        self.info=app.text(page,5,read=True);ttk.Label(page,textvariable=self.status,style='Muted.TLabel',wraplength=320).pack(anchor='w')
        self.make_benchmark(benchmark_page)

    def import_menu(self):
        self.app.popup([('Yerel SKILL.md',lambda:self.app.action(lambda:self.import_local(False))),('Örnek skill paketi',lambda:self.app.action(lambda:self.import_local(True))),('GitHub · sabit commit',lambda:self.app.action(self.import_github))])
    def import_local(self,samples):
        if samples:self.app.import_samples()
        else:self.app.import_skill()
        self.filter.set('Deneme');self.search.set('');self.refresh()
    def selected(self):return self.app.selected(self.tree)
    def selected_row(self):
        ids=self.tree.selection();return self.lab.get(ids[0]) if ids else None
    def inspect(self):self.app.office.inspect_skill(self.selected())
    def activate(self):self.app.office.activate_skill(self.app.project.get(),self.selected())
    def reject(self):
        ref=self.selected()
        if self.app.confirm_change(('Skill reddedilecek. İçerik ve deneme kaydı korunur.',)):self.app.office.decide_skill(ref,False)
    def more_menu(self):
        row=self.selected_row()
        if not row:return
        actions=[('Yeni sürüm oluştur',self.revise),('Sürüm geçmişi',self.version_history)]
        if row['state']=='lab':actions.append(('Reddet',self.reject))
        if row['state']=='approved':
            if row['archived']:actions.append(('Arşivden geri al',lambda:self.archive(True)))
            else:actions.extend([('Sürüm değiştir / geri al',self.switch),('Atamayı kaldır',lambda:self.app.assign_skill(True)),('Projede devre dışı bırak',self.deactivate),('Arşivle',self.archive)])
        self.app.popup([(title,lambda f=fn:self.app.action(f)) for title,fn in actions])
    def context_menu(self,e):
        iid=self.tree.identify_row(e.y)
        if iid:self.tree.selection_set(iid);self.more_menu()
    def revise(self):
        ref=self.selected();old=self.lab.get(ref)
        dialog,card=self.app.dialog_shell('Yeni Skill sürümü');result={};editor=self.app.text(card,16,False,mono=True);self.app.set_text(editor,old['content'],False)
        def done():result['text']=editor.get('1.0','end-1c');dialog.destroy()
        footer=ttk.Frame(card);footer.pack(fill='x',padx=10,pady=8);ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Denemeye kaydet',style='Accent.TButton',command=done).pack(side='right')
        self.app.show_dialog(dialog,editor)
        if 'text' in result:
            new=self.lab.revise(ref,result['text']);self.filter.set('Tümü');self.search.set('');self.refresh();self.tree.selection_set(new);self.details()
    def version_history(self):
        ref=self.selected();versions=self.lab.versions(ref);dialog,card=self.app.dialog_shell('Skill sürümleri')
        text='\n'.join(f"{s['digest'][:12]} · {('Arşiv' if s['archived'] else STATES[s['state']])} · {s['source']}" for s in versions)
        changes=self.lab.changes(self.app.project.get())
        family={s['id'] for s in versions}
        text+='\n\nProje sürüm değişimleri:\n'+'\n'.join(f"{time.strftime('%d.%m %H:%M',time.localtime(c['created']))} · {self.lab.get(c['target'])['digest'][:12]}" for c in changes if c['target'] in family)
        info=self.app.text(card,12,read=True);self.app.set_text(info,text);ttk.Button(card,text='Kapat',command=dialog.destroy).pack(pady=8);self.app.show_dialog(dialog)
    def switch(self):
        target=self.selected();row=self.lab.get(target);project=self.app.project.get();old=self.lab.active_versions(project,row['name'])
        if not old or old==[target]:raise Blocked('Farklı bir etkin sürüm yok. İlk kurulum için Etkinleştir kullan.')
        if self.app.confirm_change((f"{row['name']} → {row['digest'][:12]}",'Bu projedeki aynı Skill ailesinin atamaları taşınacak. Eski görevlerin sürüm kayıtları korunur.')):
            self.lab.switch(project,target,expected=old,confirmed=True)
    def deactivate(self):
        if self.app.confirm_change(('Seçilen Skill bu projede devre dışı bırakılacak.',)):self.lab.deactivate(self.app.project.get(),self.selected(),confirmed=True)
    def archive(self,restore=False):
        if self.app.confirm_change(('Sürümü geri al.' if restore else 'Sürüm arşivlenecek; geçmiş görevler korunur.',)):self.lab.archive(self.selected(),restore=restore,confirmed=True)
    def import_github(self):
        if self.job:raise Blocked('Bir indirme zaten sürüyor.')
        values=self.app.form('GitHub Skill içe aktar',[('url','Commit bağlantısı','',None)])
        if not values:return
        url=values['url'].strip();github_raw_url(url)
        if not self.app.confirm_change(('Yalnızca bu sabit committeki herkese açık SKILL.md indirilecek. Kod çalıştırılmaz. Lisans ve içerik incelemesi sana ait.',)):return
        result=queue.Queue(maxsize=1);self.job=result;self.status.set('GitHub metni indiriliyor…')
        def work():
            try:result.put((True,download_text(url)))
            except Exception as e:result.put((False,type(e).__name__))
        threading.Thread(target=work,daemon=True).start();self.poll_id=self.app.root.after(100,lambda:self.poll_import(url))
    def poll_import(self,url):
        self.poll_id=None
        if self.closed or self.job is None:return
        try:ok,value=self.job.get_nowait()
        except queue.Empty:self.poll_id=self.app.root.after(150,lambda:self.poll_import(url));return
        self.job=None
        if not ok:self.status.set('İndirme başarısız: '+value);return
        try:
            ref=self.app.office.import_text(value,url);self.filter.set('Tümü');self.search.set('');self.refresh();self.tree.selection_set(ref);self.details();self.status.set('İçe aktarıldı · Onay ve lisans incelemesi gerekli.')
        except (ValueError,Blocked) as e:self.status.set(str(e))
    def compare(self):
        ref=self.selected();row=self.lab.get(ref);options={'Skill yok':None}
        options.update({s['digest'][:12]+' · '+STATES[s['state']]:s['id'] for s in self.lab.versions(ref) if s['id']!=ref})
        values=self.app.form('Yerel karşılaştırma',[('scenario','Örnek görev','Verilen görevi uygula, sonuçları doğrula.',None),('reference','Ek referans','Skill yok',list(options))])
        if not values:return
        bid=self.lab.benchmark(ref,values['scenario'],options[values['reference']]);self.refresh();self.app.open_page('benchmarks');self.bench_tree.selection_set(bid);self.benchmark_details()
    def refresh(self):
        skills=self.lab.catalog();state=FILTERS[self.filter.get()];query=self.search.get().strip().casefold()
        counts={s:sum(r['state']==s and not r['archived'] for r in skills) for s in STATES};archived=sum(r['archived'] for r in skills);self.counts.set(f"Deneme {counts['lab']}  ·  Kütüphane {counts['approved']}  ·  Arşiv {archived}")
        self.app.rows(self.tree,[(s['id'],(s['name'],'Arşiv' if s['archived'] else STATES[s['state']],s['digest'][:8],('Geçti' if json.loads(s['report'])['passed'] else 'Kaldı') if s['report'] else '—')) for s in skills if (not state or (state=='archive' and s['archived']) or (s['state']==state and not s['archived'])) and query in (s['name']+' '+s['source']).casefold()]);self.details()
        self.app.rows(self.bench_tree,[(r['id'],(r['name'],r['digest'][:8],time.strftime('%d.%m %H:%M',time.localtime(r['created'])))) for r in self.lab.results()]);self.benchmark_details()
    def details(self):
        s=self.selected_row();state=s['state'] if s else None
        for k,b in self.actions.items():
            enabled=bool(s) and (k in ('compare','more') or (k in ('activate','assign') and state=='approved' and not s['archived']) or (k=='inspect' and state=='lab') or (k=='approve' and state=='lab' and s['report'] and json.loads(s['report'])['passed']))
            b.state(['!disabled'] if enabled else ['disabled'])
        if not s:self.active.set('Skill seç.');self.app.set_text(self.info,'Deneme sürümleri hiçbir çalışana atanamaz.');return
        active=self.lab.active_versions(self.app.project.get(),s['name']);self.active.set('Bu projede etkin' if s['id'] in active else 'Bu projede etkin değil')
        report=json.loads(s['report']) if s['report'] else None
        test='Yapılmadı' if not report else ('Geçti' if report['passed'] else 'Kaldı')+' · '+report.get('kind','static-only')+'\n'+', '.join(k+(' ✓' if v else ' ✕') for k,v in report['checks'].items())+'\n'+ '\n'.join(report.get('warnings',[])+report.get('flags',[]))
        self.app.set_text(self.info,'Kaynak: '+s['source']+'\nSHA-256: '+s['digest']+'\nLisans: insan incelemesi gerekli\nTest: '+test+'\n\n'+s['content'])
    def make_benchmark(self,page):
        ttk.Label(page,text='Benchmark merkezi',style='Heading.TLabel').pack(anchor='w')
        ttk.Label(page,text='Yerel ölçüm · Model kalitesi ve token tüketimi ölçülmedi.',style='Muted.TLabel',wraplength=300).pack(anchor='w',pady=(2,5))
        self.bench_tree=self.app.tree(page,[('n','Skill',190),('v','Sürüm',95),('d','Tarih',135)],4);self.bench_tree.column('n',stretch=True,minwidth=130);self.bench_tree.bind('<<TreeviewSelect>>',lambda e:self.benchmark_details())
        self.metric=tk.StringVar(value='Deney seç.');ttk.Label(page,textvariable=self.metric,style='Muted.TLabel',wraplength=320).pack(anchor='w')
        self.bench_info=self.app.text(page,7,read=True)
        ttk.Button(page,text='JSON raporu dışa aktar',command=lambda:self.app.action(self.export)).pack(anchor='e',pady=(4,0))
    def benchmark_details(self):
        sel=self.bench_tree.selection()
        if not sel:self.metric.set('Deney seç.');self.app.set_text(self.bench_info,'Skill merkezinden bir karşılaştırma çalıştır.');return
        try:r=self.lab.result(sel[0])
        except Blocked as e:self.metric.set('Kayıt geçersiz');self.app.set_text(self.bench_info,str(e));return
        self.metric.set('0 model çağrısı  ·  '+str(len(r['variants']))+' senaryo  ·  UTF-8 bayt ölçümü')
        lines=['Görev: '+r['scenario'],'']
        for v in r['variants']:
            lines.append(v['name']+(' · '+v['digest'][:12] if v['digest'] else ' (baseline)'))
            lines.append(f"  {v['context_bytes']} bayt · +{v['extra_bytes']} bayt")
            if v['static']:lines.append('  Statik: '+('Geçti' if v['static']['passed'] else 'Kaldı')+' · '+('Bağlama dahil' if v['included'] else 'Bağlam dışında'))
            lines.append('')
        lines.append('Kalite / gerçek token / gerçek A/B: ölçülmedi.');self.app.set_text(self.bench_info,'\n'.join(lines))
    def export(self):
        ref=self.app.selected(self.bench_tree);report=self.lab.result(ref);path=filedialog.asksaveasfilename(parent=self.app.root,defaultextension='.json',initialfile='benchmark-'+ref[:8]+'.json')
        if path:
            with Path(path).open('x',encoding='utf-8') as target:
                target.write(json.dumps(report,ensure_ascii=False,indent=2))
    def close(self):
        self.closed=True
        if self.poll_id:self.app.root.after_cancel(self.poll_id);self.poll_id=None
        self.job=None
