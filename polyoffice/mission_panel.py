"""Compact mission dashboard. Only the offline mission engine can run here."""
import tkinter as tk
from tkinter import ttk
from .live_bridge import team_ids


MISSION_STATES={
    'active':'Çalışıyor','paused':'Duraklatıldı','quota_wait':'Kota bekliyor',
    'recovery':'Kurtarma bekliyor','succeeded':'Simülasyon geçti','review':'İnceleme gerekli',
    'failed':'Başarısız','cancelled':'İptal','exhausted':'Bütçe doldu',
}
FIXTURE_TITLES={'pass':'Başarılı akış','repair':'Hata → revizyon → başarı','stalled':'Tekrarlanan hata'}


class MissionPanel:
    def __init__(self,app,page):
        self.app,self.page=app,page;self.project=None;self.data={}
        ttk.Label(page,text='Otonom görevler',style='Heading.TLabel').pack(anchor='w')
        ttk.Label(page,text='Yerel misyon veya sınırlı gerçek CLI görevi.',style='Muted.TLabel',wraplength=320).pack(anchor='w',pady=(2,5))
        ttk.Label(page,text='Misyon hedefi',style='Muted.TLabel').pack(anchor='w')
        self.goal=app.text(page,2,expand=False)
        livebar=ttk.Frame(page);livebar.pack(fill='x',pady=2)
        ttk.Button(livebar,text='Canlı görev',command=lambda:app.action(self.start_live)).pack(side='left')
        ttk.Button(livebar,text='Canlı kayıtlar ↗',command=lambda:app.open_page('live')).pack(side='right')
        self.live_summary=tk.StringVar(value='Canlı: ayrı onay, en çok 6 tur; otomatik revizyon yok.')
        ttk.Label(page,textvariable=self.live_summary,style='Muted.TLabel',wraplength=340).pack(anchor='w')
        self.goal.bind('<Control-Return>',lambda e:(app.action(self.start),'break')[1])
        self.controls=ttk.Frame(page);self.controls.pack(fill='x',pady=(0,4));self.control_buttons={}
        for i,(key,title,fn) in enumerate([('start','Demo misyon',self.start),('pause','Duraklat',lambda:self.control('pause')),
                 ('resume','Devam et',lambda:self.control('resume')),('cancel','İptal',lambda:self.control('cancel'))]):
            b=ttk.Button(self.controls,text=title,style='Accent.TButton' if key=='start' else 'TButton',command=lambda f=fn:app.action(f))
            b.grid(row=i//2,column=i%2,sticky='ew',padx=2,pady=2);self.control_buttons[key]=b
        for i in range(2):self.controls.columnconfigure(i,weight=1)
        self.tree=app.tree(page,[('g','Hedef',190),('s','Durum',140),('r','Tur',45),('p','Adımlar',75),('t','Token*',80)],3)
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.details())
        self.summary=tk.StringVar(value='Misyon seç.')
        ttk.Label(page,textvariable=self.summary,style='Muted.TLabel',wraplength=320).pack(anchor='w')
        ttk.Style(page).configure('Mission.Horizontal.TProgressbar',troughcolor='#313438',background='#93cdbc',
                                 bordercolor='#313438',lightcolor='#93cdbc',darkcolor='#93cdbc',thickness=6,borderwidth=0)
        self.progress=ttk.Progressbar(page,mode='determinate',style='Mission.Horizontal.TProgressbar');self.progress.pack(fill='x',pady=(4,2))
        self.info=app.text(page,6,read=True)
        page.bind('<Configure>',self.resize,add='+')

    def resize(self,event):
        if event.widget is not self.page:return
        # Leave space for the actual mission log on small IDE windows.
        rows=1 if event.height<540 else 2 if event.height<680 else 3
        lines=1 if event.height<540 else 2
        if int(self.tree.cget('height'))!=rows:self.tree.configure(height=rows)
        if int(self.goal.cget('height'))!=lines:self.goal.configure(height=lines)

    def start_live(self):
        app=self.app;project=app.project.get();goal=self.goal.get('1.0','end-1c').strip()
        if not goal:raise ValueError('Önce misyon hedefini yaz.')
        data=app.form('Sınırlı canlı görev',[('criteria','Kabul ölçütleri','Sonuç ve doğrulanmamış noktaları raporla.',None),('mode','Görev türü','Metin',('Metin','Aday dosya'))])
        if not data:return
        ids=team_ids(app.office,project)
        if app.start_live(goal+'\nKabul ölçütleri: '+data['criteria'],ids,data['mode']=='Aday dosya',origin='mission'):
            self.goal.delete('1.0','end');self.refresh(project)

    def start(self):
        app=self.app;project=app.project.get();goal=self.goal.get('1.0','end-1c').strip()
        if not goal:raise ValueError('Önce misyon hedefini yaz.')
        plan=app.office.missions.preview(project,goal)
        values=app.form('Misyon sınırları',[
            ('criteria','Kabul ölçütleri','Bağımsız test ve denetim tamamlanmalı.',None),
            ('turns','Maksimum çağrı','24',None),('tokens','Sentetik token sınırı','25000',None),
            ('seconds','Etkin süre (sn)','3600',None),('revisions','Revizyon sınırı','2',None),
            ('fixture','Yerel senaryo',FIXTURE_TITLES['repair'],tuple(FIXTURE_TITLES.values()))])
        if not values:return
        # Validate numeric inputs before plan approval.
        limits={'max_turns':int(values['turns']),'max_tokens':int(values['tokens']),
                'max_active_seconds':int(values['seconds']),'max_revisions':int(values['revisions'])}
        fixture=next((k for k,v in FIXTURE_TITLES.items() if v==values['fixture']),None)
        if not app.confirm_team(plan):return
        mid=app.office.missions.create(project,goal,values['criteria'],fixture=fixture,
                         expected=plan,confirmed=True,**limits)
        self.goal.delete('1.0','end');self.refresh(project);self.tree.selection_set(mid);self.details()

    def control(self,action):
        mid=self.app.selected(self.tree)
        if action=='cancel' and not self.app.confirm_change(('Bekleyen adımları iptal et. Tamamlanan kayıtlar korunur.',)):
            return
        self.app.office.missions.control(self.app.project.get(),mid,action)

    def refresh(self,project):
        if self.project!=project:
            self.project=project;self.goal.delete('1.0','end');self.tree.selection_remove(self.tree.selection())
        if hasattr(self.app,'live_panel'):
            ledger=self.app.live_panel.ledger
            states=ledger.db.execute("""
                SELECT j.state FROM live_job j JOIN live_origin o ON o.job=j.id
                WHERE j.project=? AND o.origin='mission' ORDER BY j.rowid DESC
            """,(project,)).fetchall()
            self.live_summary.set('Canlı: '+str(len(states))+' kayıt'+(' · son: '+states[0][0] if states else '')+' · otomatik revizyon yok.')
        rows=self.app.office.missions.list(project);self.data={r['id']:r for r in rows}
        self.app.rows(self.tree,[(r['id'],(r['goal'].replace('\n',' ')[:100],MISSION_STATES.get(r['display_state'],r['display_state']),
                        r['round']+1,f"{r['done']}/{r['total']}",r['tokens'])) for r in rows])
        self.details()

    def details(self):
        selected=self.tree.selection();m=self.data.get(selected[0]) if selected else None
        for key,b in self.control_buttons.items():
            enabled=key=='start' or (m is not None and ((key=='pause' and m['state']=='active') or
                         (key=='resume' and m['state']=='paused') or (key=='cancel' and m['state'] in ('active','paused'))))
            b.state(['!disabled'] if enabled else ['disabled'])
        if not m:
            self.summary.set('Misyon seç. *Token değerleri sentetiktir.');self.progress.configure(value=0)
            self.app.set_text(self.info,'Misyonlar kalıcıdır. Kota bekleme süresi etkin çalışma süresine eklenmez.');return
        self.summary.set(f"Çağrı {m['calls']}/{m['max_turns']} · Token* {m['tokens']}/{m['max_tokens']} · Etkin {m['active_ms']/1000:.2f}s"+(' + bilinmeyen' if m['unknown_time'] else ''))
        self.progress.configure(maximum=max(1,m['total']),value=m['done'])
        d=self.app.office.missions.detail(self.project,m['id'])
        from .demo import TITLES
        from .desktop import STATES
        findings={'fixture_work':'Yerel görev kaydı','fixture_missing_edge_case':'Örnek uç durum eksik','fixture_check_pass':'Örnek kontrol geçti'}
        verdicts={'work':'Görev','pass':'Geçti','fail':'Kaldı'}
        text=[m['reason'],f"Hedef: {m['goal']}",f"Kabul: {m['criteria']}",f"Sabit inisiyatif: {m['autonomy']}/5  ·  Revizyon: {m['round']}/{m['max_revisions']}",
              '\nADIMLAR (simülasyon)']
        for s in d['steps']:
            text.append(f"{s['round']+1}.{s['ordinal']+1} {TITLES.get(s['role'],s['role'])}  ·  {STATES.get(s['state'],s['state'])}"+
                        (f"  · {verdicts.get(s['verdict'],s['verdict'])}: {findings.get(s['finding'],s['finding'])}" if s['verdict'] else ''))
        text.append('\nÇALIŞMA NOKTALARI')
        text.extend(x['event']+'  ·  '+x['detail'] for x in d['checkpoints'])
        self.app.set_text(self.info,'\n'.join(text))
