"""PolyOffice Workbench: an offline, IDE-style desktop shell."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog, font as tkfont
import re

from .demo import DemoOffice, ROLES, TITLES, EFFORTS, MODEL, label
from .conversations import Blocked, DIMENSIONS
from .workspace import Workspace
from .tabs import TabHost
from .blueprint import layout
from .appearance import rounded, install_buttons, DarkMenu, PaletteItem, SendButton, ComposerSurface
from .provider_panel import ProviderPanel
from .mission_panel import MissionPanel
from .skill_panel import SkillPanel
from .live_panel import LivePanel
from .multimodel_panel import MultiModelPanel
from .live_runtime import LiveBlocked
from .ui_refresh import revision
from .live_bridge import profiles as live_profiles, team_ids, view_jobs, agent_states, usage_rows
from . import __version__
from .backup_bundle import _directory, maintenance_lock
from .live_lock import dispatch_lock
from .test_plan import export as export_test_plan, MAX_FILES as TEST_MAX_FILES, IMAGE as TEST_IMAGE
from .migrations import OBSERVER_SCHEMA

BG='#222326'; PANEL='#202124'; SIDE='#1b1c1f'; TOP='#1d1e21'; INPUT='#2e3034'; FG='#f1f1f2'; MUTED='#a9abb2'; ACCENT='#93cdbc'; LINE='#37393e'; BLUE='#9ec9ef'; GREEN='#8cc8ae'; GOLD='#e7bd79'; GRAPH='#1c2229'
FONT='Segoe UI' if os.name=='nt' else 'DejaVu Sans'
MONO='Consolas' if os.name=='nt' else 'DejaVu Sans Mono'
STATES={'ready':'Hazır','dispatching':'İşleniyor','quota_paused':'Kota bekliyor','completed':'Tamamlandı','uncertain':'Belirsiz','failed':'Başarısız','interrupted':'Kesildi','cancelled':'İptal'}


def enable_dpi():
    # Set before creating Tk; avoid Windows bitmap stretching at high DPI.
    if os.name=='nt':
        import ctypes
        try:
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):return
        except (AttributeError,OSError):pass
        try:
            if ctypes.windll.shcore.SetProcessDpiAwareness(2)==0:return
        except (AttributeError,OSError):pass
        try:ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError,OSError):pass


class Desktop:
    def __init__(self,root,office,workspace=None,custom_chrome=True,enable_accounts=False):
        self.root,self.office=root,office
        self.project=tk.StringVar(); self.status=tk.StringVar(); self.notice=tk.StringVar(value='Hazır'); self.auto=tk.StringVar(value='2')
        self.live_mode=tk.BooleanVar(value=bool(enable_accounts and os.name=='nt'));self.live_tools=tk.BooleanVar(value=False);self.observer_live=tk.BooleanVar(value=bool(enable_accounts and os.name=='nt'));self.observer_signature=None
        self.test_images={'python':[],'verilog':[]};self.agent_ids={};self.after=None;self._taskbar_after=None;self.last_project=None;self.file_tabs={};self.graph_signature=None;self.chat_signature=None;self.file_signature=None;self.project_signature=None;self._next_file_scan=0
        self.maximized=False;self.restore_geometry=None;self.custom_chrome=custom_chrome;self.minimized=False;self.observer_visible=True;self.explorer_visible=True;self.closed=False;self.current_menu=None
        self.workspace=workspace or Workspace(Path(office.db.execute('PRAGMA database_list').fetchone()[2]).parent/'workspaces',lambda p:any(x['name']==p for x in office.projects()))
        self.office.db.execute(OBSERVER_SCHEMA)
        self.office.recover()
        if not self.office.projects():self.office.create_project('SUBÜ ASIC');self.office.seed_base('SUBÜ ASIC')
        self.project.set(self.office.projects()[0]['name'])
        root.title('PolyOffice'); root.configure(bg=BG)
        sw,sh=root.winfo_screenwidth(),root.winfo_screenheight()
        self.scale=max(1.0,min(2.5,root.winfo_fpixels('1i')/96)) if os.name=='nt' else 1.0
        self.px=lambda n:max(1,round(n*self.scale))
        self.min_width=min(self.px(1050),max(720,sw-20));self.min_height=min(self.px(620),max(440,sh-70))
        w=min(self.px(1500),sw-32);h=min(self.px(900),sh-80); root.geometry(f'{w}x{h}+{max(0,(sw-w)//2)}+{max(0,(sh-h)//2)}');root.minsize(self.min_width,self.min_height)
        if custom_chrome:root.overrideredirect(True)
        self.styles(); self.make_titlebar(); self.make_statusbar()
        self.body=tk.Frame(root,bg=LINE);self.body.pack(fill='both',expand=True);self.body.grid_propagate(False)
        self.body.grid_rowconfigure(0,weight=1);self.body.grid_columnconfigure(2,weight=1,minsize=self.px(240))
        self.nav=tk.Frame(self.body,bg=SIDE,width=164);self.nav.grid(row=0,column=0,sticky='nsew',padx=(0,1));self.nav.grid_propagate(False);self.nav.pack_propagate(False)
        self.explorer=tk.Frame(self.body,bg=PANEL,width=218);self.explorer.grid(row=0,column=1,sticky='nsew',padx=(0,1));self.explorer.pack_propagate(False)
        self.center=tk.Frame(self.body,bg=BG);self.center.grid(row=0,column=2,sticky='nsew');self.center.grid_propagate(False);self.center.pack_propagate(False)
        self.right=tk.Frame(self.body,bg=SIDE,width=310);self.right.grid(row=0,column=3,sticky='nsew',padx=(1,0));self.right.pack_propagate(False)
        self.make_nav();self.make_explorer()
        self.tabs=TabHost(self.center,palette={'bg':BG,'strip':TOP,'hover':INPUT,'line':LINE,'fg':FG,'muted':MUTED,'accent':ACCENT},family=FONT,scale=self.scale,on_close=lambda key:self.action(lambda:self.close_tab(key)),on_overflow=self.open_tabs_menu);self.tabs.pack(fill='both',expand=True);self.tabs.bind('<<NotebookTabChanged>>',self.tab_changed);self.tabs.enable_traversal()
        self.pages={};self.make_chat();self.make_office();self.make_tasks();self.make_skills();self.make_resources();self.make_history();self.make_settings();self.mission_panel=MissionPanel(self,self.tab('Misyonlar','missions'));self.provider_panel=ProviderPanel(self,self.tab('Modeller','providers'),enabled=enable_accounts and os.name=='nt');self.live_panel=LivePanel(self,self.tab('Canlı ofis','live'),enable_accounts and os.name=='nt');self.multimodel_panel=MultiModelPanel(self,self.tab('Çoklu AI Ofis','multimodel'),enabled=enable_accounts and os.name=='nt');self.make_observer(self.right)
        for name in ('tasks','skills','benchmarks','resources','history','settings','providers','missions','live','multimodel'):self.tabs.hide(self.pages[name])
        self.root.protocol('WM_DELETE_WINDOW',self.request_close)
        self.root.bind('<Control-s>',lambda e:self.action(self.save_current));self.root.bind('<Control-w>',lambda e:self.action(self.close_current_tab));self.root.bind('<Control-n>',lambda e:self.action(self.new_file));self.root.bind('<F11>',lambda e:self.toggle_maximize());self.root.bind('<Escape>',lambda e:self.cancel_agent_drag());self.root.bind('<Control-Tab>',lambda e:self.tabs.cycle(1));self.root.bind('<Control-Shift-Tab>',lambda e:self.tabs.cycle(-1))
        self.root.bind('<Configure>',self.responsive,add='+');self.root.bind('<Map>',self.restore_from_minimize,add='+')
        self.refresh();self.load_observer();self.timer();root.update_idletasks();self.responsive()
        if os.name=='nt' and custom_chrome:self.schedule_taskbar()

    def styles(self):
        s=ttk.Style(self.root);s.theme_use('clam');s.configure('.',background=BG,foreground=FG,font=(FONT,10),borderwidth=0)
        s.configure('TFrame',background=BG);s.configure('TLabel',background=BG,foreground=FG)
        s.configure('Heading.TLabel',font=(FONT,14,'bold'));s.configure('Muted.TLabel',foreground=MUTED)
        s.configure('TButton',background=INPUT,foreground=FG,padding=(9,6),borderwidth=0,lightcolor=INPUT,darkcolor=INPUT,focuscolor=LINE);s.map('TButton',background=[('active',LINE),('disabled',PANEL)],foreground=[('disabled',MUTED)])
        s.configure('Accent.TButton',background=BG,foreground='#181818',padding=(9,6));s.map('Accent.TButton',background=[('active',BG),('disabled',BG)],foreground=[('disabled',MUTED)])
        s.configure('TScrollbar',background='#3c424d',troughcolor=BG,bordercolor=BG,arrowcolor=MUTED,lightcolor='#3c424d',darkcolor='#3c424d',arrowsize=10)
        s.configure('TNotebook',background=SIDE,borderwidth=0,tabmargins=(0,0,0,0));s.configure('TNotebook.Tab',padding=(14,10),background=PANEL,foreground=MUTED,borderwidth=0,font=(FONT,10));s.map('TNotebook.Tab',background=[('selected',BG),('active',INPUT)],foreground=[('selected',BLUE)])
        s.configure('Treeview',background=BG,fieldbackground=BG,foreground=FG,rowheight=max(24,int(self.root.winfo_fpixels('1i')/96*24)),borderwidth=0);s.configure('Treeview.Heading',background=PANEL,foreground=MUTED,font=(FONT,9,'bold'));s.map('Treeview',background=[('selected','#363b3c')],foreground=[('selected',FG)])
        s.configure('Explorer.Treeview',background=PANEL,fieldbackground=PANEL,foreground=FG,borderwidth=0,relief='flat');s.configure('TCombobox',fieldbackground=INPUT,background=LINE,foreground=FG,arrowcolor=FG,padding=4);s.map('TCombobox',fieldbackground=[('readonly',INPUT)],foreground=[('readonly',FG)])
        s.configure('TEntry',fieldbackground=INPUT,foreground=FG,insertcolor=FG,padding=5)
        s.layout('Explorer.Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
        # Clam defaults have bright bevels even on dark palettes. Remove them
        # explicitly, including disabled state, and use a plain scroll thumb.
        s.configure('TNotebook',bordercolor=LINE,lightcolor=BG,darkcolor=BG,tabmargins=(0,0,0,0))
        s.configure('TNotebook.Tab',bordercolor=LINE,lightcolor=PANEL,darkcolor=PANEL,focuscolor=BG,padding=(14,8))
        s.map('TNotebook.Tab',lightcolor=[('selected',BG)],darkcolor=[('selected',BG)],bordercolor=[('selected',BG)])
        for style in ('Treeview','Explorer.Treeview','TCombobox','TEntry'):
            s.configure(style,bordercolor=LINE,lightcolor=LINE,darkcolor=LINE,focuscolor=ACCENT)
        for direction,axis in (('Vertical','ns'),('Horizontal','ew')):
            name=direction+'.TScrollbar';elem=direction+'.Scrollbar'
            s.layout(name,[(elem+'.trough',{'sticky':axis,'children':[(elem+'.thumb',{'sticky':'nswe'})]})])
            s.configure(name,background='#3c434e',troughcolor=BG,bordercolor=BG,lightcolor='#3c434e',darkcolor='#3c434e',borderwidth=0,gripcount=0,arrowsize=9)
            s.map(name,background=[('disabled',BG),('active','#536071'),('!disabled','#3c434e')],lightcolor=[('disabled',BG),('!disabled','#3c434e')],darkcolor=[('disabled',BG),('!disabled','#3c434e')],bordercolor=[('disabled',BG),('!disabled',BG)])
        s.layout('TNotebook.Tab',[('Notebook.tab',{'sticky':'nswe','children':[('Notebook.padding',{'sticky':'nswe','children':[('Notebook.label',{'sticky':'nswe'})]})]})])
        self.root.option_add('*TCombobox*Listbox.background',INPUT);self.root.option_add('*TCombobox*Listbox.foreground',FG)
        self.root.option_add('*Menu.background',PANEL);self.root.option_add('*Menu.foreground',FG);self.root.option_add('*Menu.activeBackground','#363b3c');self.root.option_add('*Menu.activeForeground',FG);self.root.option_add('*Menu.font',(FONT,10))
        for style, background in (('TCheckbutton',BG),('Composer.TCheckbutton',INPUT)):
            s.configure(style,background=background,foreground=FG,indicatorcolor=INPUT,bordercolor=LINE,lightcolor=LINE,darkcolor=LINE,focuscolor=ACCENT,padding=3)
            s.map(style,background=[('disabled',background),('active',background),('!disabled',background)],foreground=[('disabled',MUTED),('!disabled',FG)],indicatorcolor=[('disabled',LINE),('selected',ACCENT),('!selected',INPUT)],lightcolor=[('disabled',LINE)],darkcolor=[('disabled',LINE)])
        install_buttons(self.root,s,self.px)

    def label(self,p,text='',bg=BG,fg=FG,size=10,bold=False,**kw):return tk.Label(p,text=text,bg=bg,fg=fg,font=(FONT,size,'bold' if bold else 'normal'),anchor='w',**kw)
    def flat(self,p,text,command,bg=SIDE,fg=MUTED,anchor='w',padx=10,pady=6,**kw):
        b=tk.Button(p,text=text,command=command,bg=bg,fg=fg,activebackground=INPUT,activeforeground=FG,relief='flat',bd=0,highlightthickness=0,font=(FONT,10),anchor=anchor,padx=padx,pady=pady,cursor='hand2',**kw)
        # Flat navigation retains its selected background after hover.
        b.bind('<Enter>',lambda e:b.configure(activebackground='#3a3d42'),add='+')
        return b

    def make_titlebar(self):
        bar=tk.Frame(self.root,bg=TOP,height=self.px(42));bar.pack(fill='x');bar.pack_propagate(False);self.titlebar=bar
        brand=self.label(bar,'◈  PolyOffice',TOP,FG,12,True);brand.pack(side='left',padx=(13,14),fill='y')
        self.flat(bar,'Dosya',self.file_menu,TOP,padx=7).pack(side='left');self.flat(bar,'Görünüm',self.view_menu,TOP,padx=7).pack(side='left')
        self.title_project=self.label(bar,'',TOP,MUTED,10);self.title_project.place(relx=.5,rely=.5,anchor='center')
        if self.custom_chrome:
            for text,cmd in [('×',self.request_close),('□',self.toggle_maximize),('—',self.minimize)]:
                self.flat(bar,text,cmd,TOP,FG,anchor='center',padx=0,pady=0,width=5).pack(side='right',fill='y')
        for widget in (bar,brand,self.title_project):
            widget.bind('<ButtonPress-1>',self.drag_start);widget.bind('<B1-Motion>',self.drag_move);widget.bind('<Double-Button-1>',lambda e:self.toggle_maximize())
        self.flat(bar,'Danışman',self.toggle_observer,TOP,padx=9).pack(side='right',fill='y')

    def make_statusbar(self):
        bar=tk.Frame(self.root,bg=TOP,height=self.px(26));bar.pack(side='bottom',fill='x');bar.pack_propagate(False)
        self.label(bar,'◈  YEREL', TOP,BLUE,9,True).pack(side='left',padx=10,fill='y')
        self.label(bar,bg=TOP,fg=MUTED,size=9,textvariable=self.notice).pack(side='left',padx=8,fill='y')
        self.label(bar,bg=TOP,fg=GOLD,size=9,textvariable=self.status).pack(side='right',padx=10,fill='y')
        grip=self.label(bar,'◢',TOP,MUTED,10);grip.pack(side='right',fill='y');grip.configure(cursor='size_nw_se' if os.name=='nt' else 'bottom_right_corner');grip.bind('<ButtonPress-1>',self.resize_start);grip.bind('<B1-Motion>',self.resize_move)

    def workarea(self):
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes
            r=wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030,0,ctypes.byref(r),0):return r.left,r.top,r.right-r.left,r.bottom-r.top
        return 0,0,self.root.winfo_screenwidth(),self.root.winfo_screenheight()
    def toggle_maximize(self):
        if self.maximized:self.root.geometry(self.restore_geometry);self.maximized=False
        else:
            self.restore_geometry=self.root.geometry();x,y,w,h=self.workarea();self.root.geometry(f'{w}x{h}+{x}+{y}');self.maximized=True
    def drag_start(self,e):self.drag=(e.x_root-self.root.winfo_x(),e.y_root-self.root.winfo_y())
    def drag_move(self,e):
        if not self.maximized:self.root.geometry(f'+{e.x_root-self.drag[0]}+{e.y_root-self.drag[1]}')
    def resize_start(self,e):self.resize=(e.x_root,e.y_root,self.root.winfo_width(),self.root.winfo_height())
    def resize_move(self,e):
        if self.maximized:return
        x,y,w,h=self.resize;self.root.geometry(f'{max(self.min_width,w+e.x_root-x)}x{max(self.min_height,h+e.y_root-y)}')
    def schedule_taskbar(self):
        if self._taskbar_after is None:
            self._taskbar_after=self.root.after(100,self.windows_taskbar)

    def windows_taskbar(self):
        self._taskbar_after=None
        # Overrideredirect normally hides the taskbar entry on Windows.
        if self.closed or self.minimized:return
        try:
            import ctypes
            u=ctypes.windll.user32;u.GetParent.restype=ctypes.c_void_p;u.GetParent.argtypes=[ctypes.c_void_p]
            hwnd=u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            get=u.GetWindowLongW;set_=u.SetWindowLongW;get.argtypes=[ctypes.c_void_p,ctypes.c_int];set_.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_long]
            flags=get(hwnd,-20);set_(hwnd,-20,(flags|0x40000)&~0x80)
        except (AttributeError,OSError,tk.TclError):pass
    def minimize(self):
        self.minimized=True
        if self.custom_chrome:self.root.overrideredirect(False)
        self.root.iconify()
    def restore_from_minimize(self,e):
        if e.widget==self.root and self.minimized and self.root.state()=='normal':
            self.minimized=False
            if self.custom_chrome:self.root.overrideredirect(True)
            if os.name=='nt' and self.custom_chrome:self.schedule_taskbar()
    def responsive(self,e=None):
        if e is not None and e.widget!=self.root:return
        w=self.root.winfo_width()/self.scale
        if w<100:return
        # Explicit column sizes; no panedwindow can collapse the workbench.
        nav=170 if w>=1250 else 138;explorer=215 if w>=1250 else 164;right=330 if w>=1400 else 292 if w>=1150 else 242
        if w<900:nav=110;explorer=140;right=200
        self.nav.configure(width=self.px(nav));self.explorer.configure(width=self.px(explorer));self.right.configure(width=self.px(right))
        if hasattr(self,'palette'):
            self.palette.configure(width=self.px(142 if w>=1250 else 116))
            short={'Manager':'Yönetici','Prompt Architect':'İstek','Developer':'Geliştirici','QA':'Test / QA','Critic':'Eleştirmen','UX':'UX / UI','Researcher':'Araştırma','Observer':'Gözlemci'}
            full={'Manager':'Yönetici','Prompt Architect':'İstek mimarı','Developer':'Geliştirici','QA':'Test uzmanı','Critic':'Eleştirmen','UX':'UX / Tasarım','Researcher':'Araştırmacı','Observer':'Gözlemci'}
            compact=self.root.winfo_height()/self.scale<740
            for role,item in self.palette_roles.items():item.update_label('＋  '+(full if w>=1250 else short)[role],4 if compact else 7)

        if w<950:self.title_project.place_forget()
        else:self.title_project.place(relx=.5,rely=.5,anchor='center')
    def toggle_observer(self):
        self.observer_visible=not self.observer_visible
        if self.observer_visible:self.right.grid()
        else:self.right.grid_remove()
    def toggle_explorer(self):
        self.explorer_visible=not self.explorer_visible
        if self.explorer_visible:self.explorer.grid()
        else:self.explorer.grid_remove()
    def popup(self,entries):
        if self.current_menu:self.current_menu.close()
        self.current_menu=DarkMenu(self.root,entries,x=self.root.winfo_pointerx(),y=self.root.winfo_pointery(),
            palette={'shadow':TOP,'surface':'#2b2d31','border':'#44474d','hover':'#41444a','fg':FG,'danger':'#f0a5a5'},
            family=FONT,px=self.px,on_close=lambda:setattr(self,'current_menu',None))
        return self.current_menu
    def file_menu(self):self.popup([('Yeni proje',lambda:self.action(self.new_project)),('Yeni dosya   Ctrl+N',lambda:self.action(self.new_file)),('Kaydet   Ctrl+S',lambda:self.action(self.save_current)),('Sekmeyi kapat   Ctrl+W',lambda:self.action(self.close_current_tab)),(None,None),('Çıkış',self.request_close)])
    def view_menu(self):self.popup([('Dosya gezgini',self.toggle_explorer),('Danışman paneli',self.toggle_observer),('Tam ekran / geri yükle   F11',self.toggle_maximize),('Açık sekmeler',self.open_tabs_menu)])
    def open_tabs_menu(self):
        entries=[(self.tabs.tab(tab)['text'],lambda t=tab:self.tabs.select(t)) for tab in self.tabs.tabs()]
        self.popup(entries)

    def make_nav(self):
        p=self.nav
        self.label(p,'PROJELER',SIDE,MUTED,9,True).pack(fill='x',padx=12,pady=(15,6))
        self.project_list=tk.Listbox(p,bg=SIDE,fg=FG,selectbackground='#343838',selectforeground=FG,highlightthickness=0,bd=0,relief='flat',font=(FONT,10),height=3,exportselection=False,activestyle='none');self.project_list.pack(fill='x',padx=6);self.project_list.bind('<<ListboxSelect>>',lambda e:self.action(self.switch_project))
        self.flat(p,'+  Yeni proje',lambda:self.action(self.new_project),fg=FG).pack(fill='x',padx=5,pady=(2,10))
        tk.Frame(p,bg=LINE,height=1).pack(fill='x',padx=12)
        self.label(p,'ÇALIŞMA ALANI',SIDE,MUTED,9,True).pack(fill='x',padx=12,pady=(15,6))
        self.nav_buttons={}
        for key,name in [('chat','▤  Proje sohbeti'),('office','◇  Ofis'),('multimodel','◈  Çoklu AI Ofis'),('live','◈  Canlı ofis'),('tasks','☷  Görevler'),('missions','◎  Misyonlar'),('skills','▱  Skill merkezi'),('benchmarks','◉  Benchmark'),('resources','▥  Kaynaklar'),('providers','◈  Modeller'),('history','≡  Geçmiş'),('settings','⚙  Ayarlar')]:
            b=self.flat(p,name,lambda k=key:self.open_page(k));b.pack(fill='x',padx=5,pady=1);self.nav_buttons[key]=b
        self.label(p,f'v{__version__}  /  LOCAL',SIDE,MUTED,9).pack(side='bottom',fill='x',padx=12,pady=12)
    def make_explorer(self):
        p=self.explorer
        head=tk.Frame(p,bg=PANEL);head.pack(fill='x',padx=9,pady=(12,5))
        self.label(head,'GEZGİN',PANEL,MUTED,9,True).pack(side='left');self.flat(head,'↻',lambda:self.action(lambda:self.refresh_files(True)),PANEL,padx=4,pady=2).pack(side='right');self.flat(head,'+',lambda:self.action(self.new_file),PANEL,BLUE,padx=5,pady=2).pack(side='right')
        self.explorer_title=self.label(p,'',PANEL,FG,10,True);self.explorer_title.pack(fill='x',padx=11,pady=(2,7))
        holder=tk.Frame(p,bg=PANEL);holder.pack(fill='both',expand=True)
        self.files=ttk.Treeview(holder,show='tree',style='Explorer.Treeview',selectmode='browse');self.files.column('#0',width=165,minwidth=80);self.files.pack(side='left',fill='both',expand=True);sb=ttk.Scrollbar(holder,command=self.files.yview);sb.pack(side='right',fill='y');self.files.configure(yscrollcommand=sb.set)
        self.files.bind('<Double-Button-1>',self.open_selected);self.files.bind('<Return>',self.open_selected);self.files.bind('<Button-3>',self.explorer_menu)
        self.file_empty=self.label(p,'Klasör boş',PANEL,MUTED,9);self.file_empty.pack(fill='x',padx=12,pady=5)
        self.flat(p,'+  Klasör oluştur',lambda:self.action(self.new_folder),PANEL).pack(fill='x',padx=5)
        self.flat(p,'↳  Dosya içe aktar',lambda:self.action(self.import_file),PANEL).pack(fill='x',padx=5,pady=(0,8))
        tk.Frame(p,bg=LINE,height=1).pack(fill='x')
        self.label(p,'Yerel proje dosyaları',PANEL,MUTED,9).pack(fill='x',padx=11,pady=10)
    def switch_project(self,e=None):
        sel=self.project_list.curselection()
        if not sel:return
        target=self.project_names[sel[0]]
        if target==self.project.get():return
        try:
            if not self.close_editors():self.select_project_row();return
        except (OSError,ValueError):
            self.select_project_row();raise
        self.project.set(target);self.refresh()
    def select_project_row(self):
        if self.project.get() in self.project_names:
            index=self.project_names.index(self.project.get())
            if self.project_list.curselection()!=(index,):
                self.project_list.selection_clear(0,'end');self.project_list.selection_set(index);self.project_list.see(index)
    def refresh_files(self,force=False):
        p=self.project.get();entries=self.workspace.entries(p);signature=(p,tuple(entries))
        self._next_file_scan=time.monotonic()+5
        if not force and signature==self.file_signature:return
        same=self.file_signature is not None and self.file_signature[0]==p
        old=self.files.selection() if same else ();opened={x for x in self.file_dirs if self.files.exists(x) and self.files.item(x,'open')} if same else set()
        self.files.delete(*self.files.get_children());self.file_dirs=set()
        for relative,isdir in entries:
            parent=relative.rpartition('/')[0];name=relative.rsplit('/',1)[-1]
            if isdir:self.file_dirs.add(relative)
            self.files.insert(parent,'end',iid=relative,text=('▱  ' if isdir else '·  ')+name,open=relative in opened)
        if old and self.files.exists(old[0]):self.files.selection_set(old[0])
        self.file_signature=signature;self.file_empty.configure(text='Klasör boş' if not entries else f'{sum(not d for _,d in entries)} dosya')
    def folder_prefix(self):
        sel=self.files.selection()
        if not sel:return ''
        if sel[0] in self.file_dirs:return sel[0]+'/'
        parent=sel[0].rpartition('/')[0];return parent+'/' if parent else ''
    def new_file(self):
        name=simpledialog.askstring('Yeni dosya','Proje içindeki dosya yolu:',initialvalue=self.folder_prefix(),parent=self.root)
        if name:self.workspace.create(self.project.get(),name);self.refresh_files(True);self.open_file(name)
    def new_folder(self):
        name=simpledialog.askstring('Yeni klasör','Proje içindeki klasör yolu:',initialvalue=self.folder_prefix(),parent=self.root)
        if name:self.workspace.create(self.project.get(),name,True);self.refresh_files(True);self.files.selection_set(name);self.files.item(name,open=True)
    def import_file(self):
        path=filedialog.askopenfilename(parent=self.root)
        if path:self.workspace.import_file(self.project.get(),Path(path),self.folder_prefix()+Path(path).name);self.refresh_files(True)
    def open_selected(self,e=None):
        sel=self.files.selection()
        if sel and sel[0] not in self.file_dirs:self.action(lambda:self.open_file(sel[0]))
    def explorer_menu(self,e):
        item=self.files.identify_row(e.y)
        if item:self.files.selection_set(item)
        entries=[('Yeni dosya',lambda:self.action(self.new_file)),('Yeni klasör',lambda:self.action(self.new_folder)),('Dosya içe aktar',lambda:self.action(self.import_file)),('Test paketi hazırla',lambda:self.action(self.prepare_test_bundle))]
        if item and item not in self.file_dirs:entries.insert(0,('Dosyayı aç',lambda:self.action(lambda:self.open_file(item))))
        if item:
            entries.extend([(None,None),('Yeniden adlandır / taşı',lambda:self.action(lambda:self.rename_entry(item))),('Kalıcı sil',lambda:self.action(lambda:self.delete_entry(item)))])
        self.popup(entries)

    def test_bundle_selection(self, project, *, candidate_paths=None):
        """Select exact workspace or explicitly supplied candidate names."""
        candidate=candidate_paths is not None
        entries=list(candidate_paths) if candidate else [p for p,is_dir in self.workspace.entries(project) if not is_dir]
        dialog,card=self.dialog_shell('Aday test paketi (yalnız hazırlık)' if candidate else 'İzole test paketi (yalnız hazırlık)')
        content=tk.Frame(card,bg=BG);content.pack(fill='both',expand=True,padx=15,pady=12)
        kind=tk.StringVar(master=dialog,value='python');image=tk.StringVar(master=dialog)
        self.label(content,'Test türü',BG,MUTED,10).pack(anchor='w')
        kinds=ttk.Combobox(content,textvariable=kind,values=('python','verilog'),state='readonly');kinds.pack(fill='x')
        self.label(content,'Kaynak dosyaları (Ctrl / Shift ile çoklu seçim)',BG,MUTED,10).pack(anchor='w',pady=(10,2))
        box=tk.Frame(content,bg=BG);box.pack(fill='both',expand=True)
        scroll=ttk.Scrollbar(box,orient='vertical');scroll.pack(side='right',fill='y')
        listing=tk.Listbox(box,selectmode='extended',exportselection=False,width=58,height=12,
                           bg=INPUT,fg=FG,selectbackground=ACCENT,selectforeground=BG,
                           yscrollcommand=scroll.set,relief='flat');listing.pack(side='left',fill='both',expand=True)
        scroll.configure(command=listing.yview)
        self.label(content,'Sabit imaj (ad@sha256:...) · otomatik indirme yok',BG,MUTED,10).pack(anchor='w',pady=(10,2))
        images=ttk.Combobox(content,textvariable=image,width=58);images.pack(fill='x')
        notice=tk.StringVar(master=dialog);tk.Label(content,textvariable=notice,bg=BG,fg=GOLD,wraplength=460,justify='left').pack(anchor='w',pady=5)
        result={};visible=[]
        def refresh(_=None):
            visible[:]=[p for p in entries if (Path(p).suffix=='.py' if kind.get()=='python' else Path(p).suffix.lower() in ('.v','.sv','.vh','.svh'))]
            listing.delete(0,'end')
            for p in visible:listing.insert('end',p)
            recent=self.test_images[kind.get()];images.configure(values=recent);image.set(recent[0] if recent else '')
            notice.set('1–32 aday dosya seç. Çalışma alanına uygulanmayacak.' if candidate else '1–32 dosya seç. Liste çalışma alanının mevcut görünümüyle sınırlıdır.')
        def done():
            paths=[visible[i] for i in listing.curselection()];ref=image.get().strip()
            if not 1<=len(paths)<=TEST_MAX_FILES:notice.set('1–32 dosya seç.');return
            if not TEST_IMAGE.fullmatch(ref):notice.set('SHA-256 ile sabitlenmiş geçerli imaj adı gerekli.');return
            result.update(kind=kind.get(),paths=paths,image=ref);dialog.destroy()
        kinds.bind('<<ComboboxSelected>>',refresh);refresh()
        footer=tk.Frame(content,bg=BG);footer.pack(fill='x',pady=(8,0))
        ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left')
        ttk.Button(footer,text='Devam',style='Accent.TButton',command=done).pack(side='right')
        self.show_dialog(dialog,listing);return result

    def prepare_test_bundle(self):
        project=self.project.get()
        data=self.test_bundle_selection(project)
        if not data:return
        paths=data['paths']
        path=filedialog.asksaveasfilename(parent=self.root,defaultextension='.zip',filetypes=[('ZIP','*.zip')],confirmoverwrite=False)
        if not path:return
        if self.project.get()!=project:raise ValueError('Proje değişti.')
        if any((project,p) in self.file_tabs for p in paths):raise ValueError('Önce seçilen editörleri kaydedip kapat.')
        if messagebox.askyesno('Test paketi onayı','Seçilen dosyalar ZIP içine kopyalanacak. Kod çalıştırılmayacak. ZIP şifreli değildir.',parent=self.root):
            export_test_plan(self.workspace,project,paths,data['kind'],data['image'],path,confirmed=True)
            recent=self.test_images[data['kind']];recent[:]=[data['image']]+[v for v in recent if v!=data['image']][:7]
            messagebox.showinfo('Test paketi','Hazır. İzolasyon ve test yürütme henüz doğrulanmadı.',parent=self.root)

    def _mutate_entry(self, project, relative, operation):
        if self.project.get()!=project:
            raise ValueError('Proje değişti; işlem iptal edildi.')
        if any(p==project and (name==relative or name.startswith(relative+'/')) for p,name in self.file_tabs):
            raise ValueError('Önce ilgili editör sekmelerini kaydedip kapat.')
        ledger=self.live_panel.ledger
        with dispatch_lock(ledger.lock_path) as held:
            if not held:raise LiveBlocked('Canlı işlem sürüyor.')
            with ledger.tx():
                if ledger.db.execute("SELECT 1 FROM live_job WHERE project=? AND state IN ('ready','running','paused','uncertain') LIMIT 1",(project,)).fetchone():
                    raise LiveBlocked('Projenin açık canlı görevi var.')
                operation()
        self.refresh_files(True)

    def rename_entry(self, relative):
        project=self.project.get()
        target=simpledialog.askstring('Yeniden adlandır / taşı','Proje içindeki yeni yol (mevcut klasör):',initialvalue=relative,parent=self.root)
        if not target or target==relative:return
        if messagebox.askyesno('Taşıma onayı',relative+' → '+target,parent=self.root):
            self._mutate_entry(project,relative,lambda:self.workspace.rename(project,relative,target,confirmed=True))
            if self.files.exists(target):self.files.selection_set(target)

    def delete_entry(self, relative):
        project=self.project.get()
        if messagebox.askyesno('Kalıcı silme',relative+' kalıcı olarak silinsin mi? Geri alma yok.',parent=self.root):
            self._mutate_entry(project,relative,lambda:self.workspace.delete(project,relative,confirmed=True))

    def tab(self,title,key):
        frame=ttk.Frame(self.tabs,padding=12);self.tabs.add(frame,text=title,pinned=key in ('chat','office'));self.pages[key]=frame;return frame
    def open_page(self,key):
        p=self.pages[key]
        self.tabs.add(p);self.tabs.select(p)
    def tab_changed(self,e=None):
        self.cancel_agent_drag()
        active=self.tabs.select()
        for k,b in self.nav_buttons.items():b.configure(bg='#303333' if str(self.pages.get(k))==active else SIDE,fg=FG if str(self.pages.get(k))==active else MUTED)
        if active==str(self.pages.get('office')):self.redraw_graph(True)
        if hasattr(self,'_rendered_revision'):self.refresh_visible_panels()
    def text(self,parent,height=5,read=False,expand=True,bg=INPUT,wrap='word',mono=False):
        holder=tk.Frame(parent,bg=bg);holder.pack(fill='both' if expand else 'x',expand=expand,pady=(4,6));w=tk.Text(holder,height=height,width=1,bg=bg,fg=FG,insertbackground=FG,selectbackground='#3c5754',wrap=wrap,relief='flat',bd=0,highlightthickness=0,padx=10,pady=8,font=(MONO if mono else FONT,10),undo=not read);w.pack(side='left',fill='both',expand=True);scroll=ttk.Scrollbar(holder,command=w.yview)
        def scroll_set(first,last):
            scroll.set(first,last);visible=float(first)>0.0001 or float(last)<0.9999
            if visible and not scroll.winfo_manager():scroll.pack(side='right',fill='y')
            elif not visible and scroll.winfo_manager():scroll.pack_forget()
        w.configure(yscrollcommand=scroll_set)
        if read:w.configure(state='disabled')
        return w
    def set_text(self,w,text,read=True):
        if read and w.get('1.0','end-1c')==text:return
        w.configure(state='normal');w.delete('1.0','end');w.insert('1.0',text);w.configure(state='disabled' if read else 'normal')
    def tree(self,parent,cols,height=9):
        holder=ttk.Frame(parent);holder.pack(fill='both',expand=True,pady=6);holder.grid_columnconfigure(0,weight=1);holder.grid_rowconfigure(0,weight=1)
        t=ttk.Treeview(holder,columns=[x[0] for x in cols],show='headings',selectmode='browse',height=min(height,6));sb=ttk.Scrollbar(holder,command=t.yview);hs=ttk.Scrollbar(holder,orient='horizontal',command=t.xview);t.grid(row=0,column=0,sticky='nsew');sb.grid(row=0,column=1,sticky='ns');hs.grid(row=1,column=0,sticky='ew');t.configure(yscrollcommand=sb.set,xscrollcommand=hs.set)
        for key,title,width in cols:t.heading(key,text=title);t.column(key,width=width,minwidth=45,stretch=False)
        return t
    def rows(self,t,rows):
        old=t.selection(); existing=t.get_children(); ids=tuple(r[0] for r in rows)
        if existing==ids and all(tuple(map(str,t.item(i,'values')))==tuple(map(str,v)) for i,v in rows):return
        t.delete(*existing)
        for i,v in rows:t.insert('','end',iid=i,values=v)
        if old and t.exists(old[0]):t.selection_set(old[0])

    def selected(self,t):
        if not t.selection():raise ValueError('Önce bir satır seç.')
        return t.selection()[0]

    def buttons(self,parent,buttons):
        row=ttk.Frame(parent);row.pack(fill='x',pady=3)
        # Wrap into short rows for IDE-width center; no hidden overflow controls.
        for i,(label,fn) in enumerate(buttons):ttk.Button(row,text=label,command=lambda f=fn:self.action(f)).grid(row=i//3,column=i%3,sticky='ew',padx=(0,5),pady=2)
        for i in range(3):row.columnconfigure(i,weight=1)
        return row
    def make_chat(self):
        p=self.tab('Sohbet','chat');header=ttk.Frame(p);header.pack(fill='x',pady=(0,8))
        ttk.Label(header,text='Proje sohbeti',style='Heading.TLabel').pack(side='left');ttk.Checkbutton(header,text='Canlı CLI',variable=self.live_mode,command=self.refresh).pack(side='right')
        self.chat_mode_label=ttk.Label(p,text='',style='Muted.TLabel');self.chat_mode_label.pack(anchor='w')
        bar=ttk.Frame(p);bar.pack(fill='x',pady=(2,2));ttk.Button(bar,text='Hesap / görevler',command=lambda:self.open_page('live')).pack(side='left');ttk.Checkbutton(bar,text='Aday dosya görevi',variable=self.live_tools).pack(side='right')
        self.chat_surface=ComposerSurface(p,outer=BG,inner=INPUT,border=LINE,px=self.px);self.chat_surface.pack(side='bottom',fill='x',pady=(8,0));composer=self.chat_surface.content
        row=tk.Frame(composer,bg=INPUT);row.pack(fill='x',padx=8,pady=(5,0));self.label(row,'Çalışan',INPUT,MUTED,9).pack(side='left');self.recipient=tk.StringVar();self.recipient_box=ttk.Combobox(row,textvariable=self.recipient,state='readonly',width=17);self.recipient_box.pack(side='right')
        self.prompt=self.text(composer,4,expand=False);self.prompt.bind('<Control-Return>',lambda e:(self.action(self.submit),'break')[1])
        row=tk.Frame(composer,bg=INPUT);row.pack(fill='x',padx=8,pady=(0,7));self.flat(row,'Ekip planı',lambda:self.action(self.submit_team),INPUT,FG,padx=7,pady=5).pack(side='left');self.label(row,'Ctrl+Enter',INPUT,MUTED,9).pack(side='left',padx=6);self.chat_send=SendButton(row,lambda:self.action(self.submit),px=self.px);self.chat_send.pack(side='right');self.bind_send_state(self.prompt,self.chat_send)
        self.chat_log=self.text(p,8,True,bg=BG);self.chat_log.tag_config('author',foreground=FG,font=(FONT,11,'bold'),spacing1=8,spacing3=4,lmargin1=12,lmargin2=12,rmargin=12);self.chat_log.tag_config('meta',foreground=MUTED,font=(FONT,9),lmargin1=12,lmargin2=12);self.chat_log.tag_config('answer',foreground=FG,spacing3=12,lmargin1=12,lmargin2=12,rmargin=12);self.chat_log.tag_config('user',background=INPUT,foreground=FG,lmargin1=18,lmargin2=18,rmargin=18,spacing1=6,spacing3=8);self.chat_log.tag_config('welcome',justify='center',font=(FONT,17,'bold'),foreground=FG,spacing1=38,spacing3=12);self.chat_log.tag_config('welcome_body',justify='center',foreground=MUTED,spacing3=8)
    def live_active(self):return self.live_mode.get() and self.live_panel.enabled
    def start_live(self,text,ids,tools=False,origin='chat'):
        panel=self.live_panel
        if not panel.enabled:raise LiveBlocked('Bu oturumda canlı erişim kapalı.')
        if not panel.cli_info:
            self.open_page('live');raise LiveBlocked('Önce Canlı ofis sekmesinde CLI hesabını kontrol et; sonra gönder. Taslak korunur.')
        p=self.project.get();panel.refresh(p)
        agents=live_profiles(self.office,p,ids,panel.cli_info['catalog'])
        return panel.submit_goal(text.strip(),agents,tools=tools,origin=origin)
    def update_live_chat(self):
        jobs=view_jobs(self.live_panel.ledger,self.project.get(),limit=100)
        signature=('live',self.project.get(),tuple((j['id'],j['state'],j['detail'],tuple((s['ordinal'],s['state'],s['answer']) for s in steps)) for j,_,steps in jobs))
        if signature==self.chat_signature:return
        self.chat_signature=signature;w=self.chat_log;w.configure(state='normal');w.delete('1.0','end')
        if not jobs:w.insert('end','Canlı proje sohbeti\n','welcome');w.insert('end','Hesabı kontrol et, çalışan veya ekip seç ve görevi onayla.\n','welcome_body')
        for j,agents,steps in reversed(jobs):
            names={a['id']:a['name'] for a in agents};w.insert('end','Sen · CLI görevi '+j['id'][:8]+' · '+j['state']+'\n','author');w.insert('end',j['goal']+'\n','user')
            for st in steps:
                w.insert('end',names[st['agent']]+' · '+st['kind']+' · '+st['state']+'\n','meta');w.insert('end',(st['answer'] or 'Yanıt bekleniyor.')+'\n\n','answer')
            if j['detail']:w.insert('end',j['detail']+'\n','meta')
        w.configure(state='disabled');w.see('end')
    def update_chat(self,tasks):
        self.chat_mode_label.configure(text='CANLI CLI · gerçek kota · onay zorunlu' if self.live_active() else 'CANLI erişim kapalı · gönderim engelli' if self.live_mode.get() else 'YEREL SİMÜLASYON · gerçek çağrı yok')
        if self.live_active():return self.update_live_chat()
        signature=(self.project.get(),tuple((t['id'],t['state'],t['answer']) for t in tasks))
        if signature==self.chat_signature:return
        self.chat_signature=signature;w=self.chat_log;w.configure(state='normal');w.delete('1.0','end')
        if not tasks:
            w.insert('end','Bugün ne üzerinde çalışıyoruz?\n','welcome');w.insert('end','Bir görev yaz. Yöneticiyle ekip planı oluştur.\n','welcome_body');w.insert('end','Yerel simülasyon · Gerçek model kapalı.','welcome_body')
        groups={}
        for t in reversed(tasks[:100]):groups.setdefault(t['task'],[]).append(t)
        for group in groups.values():
            w.insert('end','Sen  →  '+('Ekip' if len(group)>1 else group[0]['name'])+'\n','author');w.insert('end',group[0]['prompt']+'\n','user')
            for t in group:
                w.insert('end',t['name']+'  ·  '+STATES.get(t['state'],t['state'])+'\n','meta');w.insert('end',(t['answer'] or 'Yanıt bekleniyor.')+'\n\n','answer')
        w.configure(state='disabled');w.see('end')
    def make_office(self):
        p=self.tab('Ofis','office');row=ttk.Frame(p);row.pack(fill='x');ttk.Label(row,text='Ofis',style='Heading.TLabel').pack(side='left');self.office_count=self.label(row,'',BG,MUTED,10);self.office_count.pack(side='left',padx=10);ttk.Label(row,text='BLUEPRINT',style='Muted.TLabel').pack(side='right')
        row=ttk.Frame(p);row.pack(fill='x',pady=(8,8));ttk.Button(row,text='+ Çalışan',command=lambda:self.action(self.add_agent)).pack(side='left');ttk.Button(row,text='+ Departman',command=lambda:self.action(self.add_department)).pack(side='left',padx=5);self.graph_toggle=ttk.Button(row,text='Liste / arşiv',command=self.toggle_agent_list);self.graph_toggle.pack(side='right')
        holder=ttk.Frame(p);self.graph_holder=holder;holder.pack(fill='both',expand=True)
        self.palette=tk.Frame(holder,bg=PANEL,width=self.px(142));self.palette.pack(side='left',fill='y',padx=(0,8));self.palette.pack_propagate(False)
        self.label(self.palette,'AJAN PALETİ',PANEL,MUTED,9,True).pack(anchor='w',padx=9,pady=(10,3));self.label(self.palette,'Sürükle · Enter',PANEL,MUTED,9).pack(anchor='w',padx=9,pady=(0,8))
        self.palette_roles={};self.drag_agent=None
        names={'Manager':'Yönetici','Prompt Architect':'İstek mimarı','Developer':'Geliştirici','QA':'Test uzmanı','Critic':'Eleştirmen','UX':'UX / Tasarım','Researcher':'Araştırmacı','Observer':'Gözlemci'}
        for role in ROLES:
            item=PaletteItem(self.palette,'＋  '+names[role],family=FONT,px=self.px,pady=7)
            item.pack(fill='x',padx=7,pady=3);self.palette_roles[role]=item
            item.bind('<ButtonPress-1>',lambda e,r=role:self.start_agent_drag(e,'role',r));item.bind('<B1-Motion>',self.move_agent_drag);item.bind('<ButtonRelease-1>',self.finish_agent_drag)
            item.bind('<Return>',lambda e,r=role:self.palette_add(r));item.bind('<space>',lambda e,r=role:self.palette_add(r))
        self.label(self.palette,'Dışarı bırak\n→ Arşiv',PANEL,MUTED,9).pack(side='bottom',anchor='w',padx=9,pady=8)
        self.graph_area=tk.Frame(holder,bg=GRAPH);self.graph_area.pack(side='left',fill='both',expand=True)
        self.graph=tk.Canvas(self.graph_area,bg=GRAPH,highlightthickness=0,width=1,height=1,bd=0);sb=ttk.Scrollbar(self.graph_area,command=self.graph.yview);sb.pack(side='right',fill='y');self.graph.pack(side='left',fill='both',expand=True);self.graph.configure(yscrollcommand=sb.set)
        self.graph.bind('<Configure>',lambda e:self.redraw_graph(True));self.graph.bind('<Button-3>',self.graph_menu);self.graph.bind('<Double-Button-1>',self.graph_edit);self.graph.bind('<ButtonPress-1>',self.graph_press);self.graph.bind('<B1-Motion>',self.move_agent_drag);self.graph.bind('<ButtonRelease-1>',self.finish_agent_drag);self.graph.bind('<MouseWheel>',lambda e:self.graph.yview_scroll(-2 if e.delta>0 else 2,'units'));self.graph.bind('<Button-4>',lambda e:self.graph.yview_scroll(-2,'units'));self.graph.bind('<Button-5>',lambda e:self.graph.yview_scroll(2,'units'))
        self.graph_hint=ttk.Label(p,text='Sürükle: ekle / arşivle  ·  Sağ tık: özellikler',style='Muted.TLabel');self.graph_hint.pack(anchor='w',pady=(6,0))
        self.agent_panel=ttk.Frame(p);self.show_archive=tk.BooleanVar();ttk.Checkbutton(self.agent_panel,text='Arşivi göster',variable=self.show_archive,command=self.refresh).pack(anchor='w');self.people=self.tree(self.agent_panel,[('n','Çalışan',145),('r','Rol',145),('d','Departman',125),('m','Model / efor',150),('l','Kilit',60),('s','Skill',55)],4);self.buttons(self.agent_panel,[('Efor / kilit',self.edit_agent),('Arşivle / geri al',self.archive_agent)])
    def toggle_agent_list(self):
        self.cancel_agent_drag()
        if self.agent_panel.winfo_manager():
            self.agent_panel.pack_forget();self.graph_holder.pack(fill='both',expand=True,before=self.graph_hint);self.graph_toggle.configure(text='Liste / arşiv');self.redraw_graph(True)
        else:
            self.graph_holder.pack_forget();self.agent_panel.pack(fill='both',expand=True,before=self.graph_hint);self.graph_toggle.configure(text='Blueprint');self.refresh()
    def palette_add(self,role):
        self.cancel_agent_drag();self.action(lambda:self.office.add_role(self.project.get(),role));return 'break'
    def graph_press(self,e):
        aid=self.graph_agent(e)
        if aid:self.start_agent_drag(e,'agent',aid)
    def start_agent_drag(self,e,kind,ref):
        self.cancel_agent_drag()
        if hasattr(e,'widget'):e.widget.focus_set()
        self.drag_agent={'kind':kind,'ref':ref,'project':self.project.get(),'x':e.x_root,'y':e.y_root,'moved':False,'ghost':None}
    def inside_graph(self,x,y):
        c=self.graph
        return bool(c.winfo_ismapped() and c.winfo_rootx()<=x<c.winfo_rootx()+c.winfo_width() and c.winfo_rooty()<=y<c.winfo_rooty()+c.winfo_height())
    def move_agent_drag(self,e):
        d=self.drag_agent
        if not d:return
        if not d['moved'] and abs(e.x_root-d['x'])+abs(e.y_root-d['y'])<self.px(10):return
        if not d['moved']:
            d['moved']=True
            name=TITLES[d['ref']] if d['kind']=='role' else self.office.agent(d['project'],d['ref'])['name']
            d['ghost']=tk.Label(self.root,text=name,bg='#344b50',fg=FG,padx=12,pady=7,font=(FONT,10,'bold'),relief='flat',highlightthickness=1,highlightbackground=ACCENT)
        inside=self.inside_graph(e.x_root,e.y_root); valid=inside if d['kind']=='role' else not inside
        d['ghost'].configure(bg='#344b50' if valid else '#4a3939');d['ghost'].place(x=e.x_root-self.root.winfo_rootx()+self.px(12),y=e.y_root-self.root.winfo_rooty()+self.px(12));d['ghost'].lift()
        self.graph_hint.configure(text=('Bırak: çalışan ekle' if inside else 'Blueprint alanına sürükle') if d['kind']=='role' else ('Dışarı sürükle: arşivle' if inside else 'Bırak: çalışanı arşivle'))
    def cancel_agent_drag(self):
        d=getattr(self,'drag_agent',None);self.drag_agent=None
        if d and d['ghost'] is not None:d['ghost'].destroy()
        if hasattr(self,'graph_hint'):self.graph_hint.configure(text='Sürükle: ekle / arşivle  ·  Sağ tık: özellikler')
    def finish_agent_drag(self,e):
        d=self.drag_agent;self.cancel_agent_drag()
        if not d or not d['moved'] or d['project']!=self.project.get() or not self.graph.winfo_ismapped():return
        inside=self.inside_graph(e.x_root,e.y_root)
        if d['kind']=='role' and inside:self.action(lambda:self.office.add_role(d['project'],d['ref']))
        elif d['kind']=='agent' and not inside:self.action(lambda:self.archive_live_safe(d['project'],d['ref']))
    def redraw_graph(self,force=False):
        if not hasattr(self,'graph'):return
        c=self.graph;w=c.winfo_width()
        if w<90:return
        project=self.project.get();agents=self.office.agents(project);counts=self.office.graph_skill_counts(project)
        if self.live_active():
            states=agent_states(self.live_panel.ledger,project);state={a['session']:states[a['id']] for a in agents if a['id'] in states}
            profiles={row[0]:(row[1],row[2]) for row in self.office.db.execute('''SELECT p.agent,p.model,p.effort FROM ui_live_profile p JOIN demo_employee e ON e.id=p.agent JOIN chat_session s ON s.id=e.session WHERE s.project=? AND e.archived=0''',(project,))}
            for a in agents:
                a['model'],a['effort']=profiles.get(a['id'],('default','default'))
        else:
            state=self.office.graph_task_states(project)
        sig=(w,c.winfo_height(),self.project.get(),tuple((a['id'],a['name'],a['role'],a['model'],a['effort'],a['locked'],a['department'],state.get(a['session']),counts.get(a['id'],0)) for a in agents))
        if not force and sig==self.graph_signature:return
        self.graph_signature=sig;c.delete('all');self.graph_nodes={};self.graph_rects=[]
        self.office_count.configure(text=f'{len(agents)} çalışan')
        px=self.px;diagram=layout(agents,w,c.winfo_height(),self.scale);self.diagram=diagram
        # Quiet dot grid rather than high-contrast ruled graph paper.
        step=px(23)
        for x in range(step//2,diagram.width,step):
            for y in range(step//2,diagram.height,step):
                c.create_oval(x,y,x+px(1),y+px(1),fill='#35404a',outline='',tags='grid')
        for pts in diagram.edges:c.create_line(*pts,fill='#678e9b',width=px(2),joinstyle='round',capstyle='round',tags='connection')
        for x,y in diagram.junctions:
            r=px(3);c.create_oval(x-r,y-r,x+r,y+r,fill=ACCENT,outline=GRAPH,tags='junction')
        for x,y,title in diagram.headings:
            c.create_text(x,y,text=title,anchor='nw',fill='#9baab5',font=(FONT,8,'bold'),tags='heading')
        titlefont=tkfont.Font(root=self.root,family=FONT,size=10,weight='bold');smallfont=tkfont.Font(root=self.root,family=FONT,size=9)
        def fit(text,font,maxwidth):
            if font.measure(text)<=maxwidth:return text
            while text and font.measure(text+'…')>maxwidth:text=text[:-1]
            return text+'…' if text else ''
        for a,(x1,y1,x2,y2) in diagram.cards:
            tag='agent_'+a['id'];self.graph_nodes[tag]=a['id'];self.graph_rects.append((a['id'],(x1,y1,x2,y2)))
            primary=a['id']==diagram.primary;observer=a['role']=='Observer';cw=x2-x1
            color='#85bba9' if primary else '#596a79' if observer else '#495862'
            st=state.get(a['session'],'idle');status='Boşta' if st=='idle' else {'running':'Çalışıyor','paused':'Bekliyor'}.get(st,STATES.get(st,st))
            rounded(c,x1,y1+px(3),x2,y2+px(3),px(10),fill='#151a20',outline='',tags=(tag,))
            rounded(c,x1,y1,x2,y2,px(10),fill='#2a353c' if primary else '#272d35',outline=color,width=px(1),tags=(tag,))
            r=px(3);sx=x2-px(12);sy=y1+px(15)
            c.create_oval(sx-r,sy-r,sx+r,sy+r,fill=GREEN if st in ('idle','completed') else GOLD,outline='',tags=(tag,))
            c.create_text(x1+px(11),y1+px(8),anchor='nw',text=fit(a['name'],titlefont,cw-px(31)),fill=FG,font=titlefont,tags=(tag,))
            c.create_text(x1+px(11),y1+px(28),anchor='nw',text=fit(f'{a["model"]} · {a["effort"]}',smallfont,cw-px(21)),fill='#b2bac5',font=smallfont,tags=(tag,))
            c.create_text(x1+px(11),y1+px(47),anchor='nw',text=fit(f'{status} · {counts.get(a["id"],0)} Skill'+(' · Kilit' if a['locked'] else ''),smallfont,cw-px(21)),fill=ACCENT,font=smallfont,tags=(tag,))
        for x,y in diagram.ports:
            r=px(4);c.create_oval(x-r,y-r,x+r,y+r,fill=GRAPH,outline=ACCENT,width=px(2),tags='port')
        if not agents:c.create_text(w/2,px(64),text='Paletten bir ajan sürükle.',fill=MUTED,font=(FONT,10),width=max(10,w-px(30)))
        c.configure(scrollregion=(0,0,diagram.width,diagram.height),yscrollincrement=px(12))
    def graph_agent(self,e):
        x,y=self.graph.canvasx(e.x),self.graph.canvasy(e.y)
        return next((a for a,(x1,y1,x2,y2) in self.graph_rects if x1<=x<=x2 and y1<=y<=y2),None) if hasattr(self,'graph_rects') else None
    def graph_menu(self,e):
        aid=self.graph_agent(e)
        if aid:
            a=self.office.agent(self.project.get(),aid)
            entries=[('Canlı model / efor',lambda:self.action(lambda:self.live_agent_settings(aid))),('Çalışan özellikleri',lambda:self.action(lambda:self.edit_agent(aid))),('Skill ata / kaldır',lambda:self.action(lambda:self.agent_skills(aid))),('Sohbette seç',lambda:self.action(lambda:self.select_agent_chat(aid)))]
            if a['role']=='Manager':entries.append(('Yönetim araçları',lambda:self.action(lambda:self.manager_changes(aid))))
            entries.extend([(None,None),('Arşivle',lambda:self.action(lambda:self.archive_card(aid)))])
            self.popup(entries)
        else:self.popup([('Yeni çalışan',lambda:self.action(self.add_agent)),('Yeni departman',lambda:self.action(self.add_department)),('Çekirdek ekip kur',lambda:self.action(lambda:self.office.seed_team(self.project.get())))])
    def graph_edit(self,e):
        self.cancel_agent_drag()
        aid=self.graph_agent(e)
        if aid:self.action(lambda:self.edit_agent(aid))
    def select_agent_chat(self,aid):
        a=self.office.agent(self.project.get(),aid)
        if a['role']=='Observer':
            if not self.observer_visible:self.toggle_observer()
            self.question.focus_set();return
        self.recipient.set(a['name']);self.open_page('chat');self.prompt.focus_set()
    def archive_card(self,aid):
        self.ensure_live_idle(aid)
        if messagebox.askyesno('Arşivle','Çalışan arşivlensin mi? Geçmiş korunur.',parent=self.root):self.office.archive(self.project.get(),aid)
    def agent_skills(self,aid):
        a=self.office.agent(self.project.get(),aid);active=self.office.db.execute('SELECT s.id,s.name,s.digest FROM demo_project_skill p JOIN demo_skill s ON s.id=p.skill WHERE p.project=? AND s.state=?',(self.project.get(),'approved')).fetchall()
        if not active:raise ValueError('Önce Skill Merkezi’nde onaylı bir Skill’i projede etkinleştir.')
        choices={f'{r["name"]} / {r["digest"][:8]}':r['id'] for r in active};v=self.form(a['name']+' · Skill',[('skill','Skill',next(iter(choices)),list(choices)),('op','İşlem','Ata',('Ata','Kaldır'))]);
        if v:self.office.assign_skill(self.project.get(),aid,choices[v['skill']],remove=v['op']=='Kaldır')

    def make_tasks(self):
        p=self.tab('Görevler','tasks'); ttk.Label(p,text='Yerel görev kuyruğu · DEMO',style='Heading.TLabel').pack(anchor='w');ttk.Button(p,text='Gerçek CLI görevleri ↗',command=lambda:self.open_page('live')).pack(anchor='w'); self.task_tree=self.tree(p,[('a','Çalışan',125),('p','Görev',250),('s','Durum',125),('m','Efor',65)],8); self.task_tree.bind('<<TreeviewSelect>>',lambda e:self.task_details())
        self.buttons(p,[('Bekleyen görevi iptal et',lambda:self.office.cancel(self.project.get(),self.selected(self.task_tree))),('Makbuzla kurtar',self.office.recover)])
        self.task_info=self.text(p,9,True)

    def make_skills(self):
        self.skill_panel=SkillPanel(self,self.tab('Skill Merkezi','skills'),self.tab('Benchmark','benchmarks'))
        self.skill_tree=self.skill_panel.tree;self.skill_info=self.skill_panel.info

    def bind_send_state(self,text,button):
        # Observe real changes, including paste and programmatic prompt transfers.
        def changed(e=None):
            button.set_enabled(bool(text.get('1.0','end-1c').strip()))
            if text.edit_modified():text.edit_modified(False)
        text.bind('<<Modified>>',changed,add='+');changed()

    def make_resources(self):
        p=self.tab('Kaynaklar','resources'); ttk.Label(p,text='Tüketim',style='Heading.TLabel').pack(anchor='w'); self.resource_mode_label=ttk.Label(p,text='',style='Muted.TLabel');self.resource_mode_label.pack(anchor='w'); self.dimension=tk.StringVar(value='department'); self.all_projects=tk.BooleanVar(value=False); row=ttk.Frame(p); row.pack(fill='x'); box=ttk.Combobox(row,textvariable=self.dimension,values=list(DIMENSIONS),state='readonly',width=22); box.pack(side='left',pady=6); box.bind('<<ComboboxSelected>>',lambda e:self.action(self.refresh_resources)); ttk.Checkbutton(row,text='Tüm projeler',variable=self.all_projects,command=lambda:self.action(self.refresh_resources)).pack(side='left',padx=8); self.usage_tree=self.tree(p,[('n','Grup',210),('i','Girdi',85),('o','Çıktı',85),('t','Toplam',85),('u','Bilinmeyen tur',125)])

    def make_history(self):
        p=self.tab('Geçmiş','history'); ttk.Label(p,text='Yerel işlem günlüğü',style='Heading.TLabel').pack(anchor='w'); self.audit_tree=self.tree(p,[('d','Zaman',150),('a','İşlem',150),('i','Ayrıntı',350)],16); self.buttons(p,[('Bütüncül yedek / geri yükle',self.backup)])

    def action(self,fn):
        try:fn(); self.notice.set('İşlem tamamlandı.'); self.refresh()
        except (ValueError,LookupError,Blocked,LiveBlocked,OSError,sqlite3.Error) as exc:
            self.notice.set('İşlem uygulanmadı.'); messagebox.showwarning('PolyOffice',str(exc),parent=self.root)

    def add_department(self):
        n=simpledialog.askstring('Departman','Departman adı',parent=self.root)
        if n:self.office.add_department(self.project.get(),n)

    def dialog_shell(self,title):
        dialog=tk.Toplevel(self.root);dialog.withdraw();dialog.title(title);dialog.transient(self.root);dialog.overrideredirect(True);dialog.configure(bg=LINE)
        card=tk.Frame(dialog,bg=BG);card.pack(fill='both',expand=True,padx=1,pady=1)
        header=tk.Frame(card,bg=TOP);header.pack(fill='x');label=self.label(header,title,TOP,FG,11,True);label.pack(side='left',padx=15,pady=11)
        self.flat(header,'×',dialog.destroy,TOP,MUTED,anchor='center',padx=10,pady=6).pack(side='right',padx=5)
        def start(e):dialog._offset=(e.x_root-dialog.winfo_x(),e.y_root-dialog.winfo_y())
        def move(e):
            if hasattr(dialog,'_offset'):dialog.geometry(f'+{max(0,e.x_root-dialog._offset[0])}+{max(0,e.y_root-dialog._offset[1])}')
        for widget in (header,label):widget.bind('<ButtonPress-1>',start);widget.bind('<B1-Motion>',move)
        dialog.bind('<Escape>',lambda e:dialog.destroy());return dialog,card

    def show_dialog(self,dialog,focus=None):
        dialog.update_idletasks();w=dialog.winfo_reqwidth();h=dialog.winfo_reqheight()
        x=max(0,min(self.root.winfo_screenwidth()-w,self.root.winfo_rootx()+(self.root.winfo_width()-w)//2));y=max(0,min(self.root.winfo_screenheight()-h,self.root.winfo_rooty()+(self.root.winfo_height()-h)//2))
        dialog.geometry(f'{w}x{h}+{x}+{y}');dialog.deiconify();dialog.lift();dialog.wait_visibility();dialog.grab_set()
        if focus:focus.focus_set()
        dialog.wait_window()

    def form(self,title,fields):
        dialog,card=self.dialog_shell(title);results={};variables={};content=tk.Frame(card,bg=BG);content.pack(fill='both',expand=True,padx=15,pady=14);first=None
        for i,(key,caption,value,choices) in enumerate(fields):
            self.label(content,caption,BG,MUTED,10).grid(row=i,column=0,sticky='w',padx=(3,12),pady=7);v=tk.StringVar(value=value);variables[key]=v
            if choices:w=ttk.Combobox(content,textvariable=v,values=choices,state='readonly',width=30)
            else:w=ttk.Entry(content,textvariable=v,width=32)
            w.grid(row=i,column=1,pady=7,sticky='ew');first=first or w
        def done():results.update({k:v.get() for k,v in variables.items()});dialog.destroy()
        footer=tk.Frame(card,bg=BG);footer.pack(fill='x',padx=15,pady=(0,14));ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Kaydet',style='Accent.TButton',command=done).pack(side='right')
        dialog.bind('<Return>',lambda e:done())
        self.show_dialog(dialog,first);return results

    def confirm_change(self,summary):
        dialog,card=self.dialog_shell('Yönetici planı');result={'yes':False};content=tk.Frame(card,bg=BG);content.pack(fill='both',expand=True,padx=18,pady=15)
        self.label(content,'Aşağıdaki değişiklik uygulanacak.',BG,FG,11,True).pack(anchor='w')
        body=tk.Frame(content,bg=BG);body.pack(fill='both',expand=True,pady=5)
        scrollbar=ttk.Scrollbar(body,orient='vertical');scrollbar.pack(side='right',fill='y')
        text=tk.Text(body,height=10,width=52,wrap='word',bg=BG,fg=MUTED,font=(FONT,10),relief='flat',yscrollcommand=scrollbar.set)
        text.pack(side='left',fill='both',expand=True);scrollbar.configure(command=text.yview)
        text.insert('1.0','\n\n'.join('• '+line for line in summary));text.configure(state='disabled')
        self.label(content,'Yerel yönetim aracı · AI çağrısı yapılmaz.',BG,GOLD,9).pack(anchor='w',pady=(10,3))
        footer=tk.Frame(content,bg=BG);footer.pack(fill='x',pady=(10,0))
        def accept():result['yes']=True;dialog.destroy()
        ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Uygula',style='Accent.TButton',command=accept).pack(side='right');self.show_dialog(dialog);return result['yes']

    def manager_changes(self,manager):
        project=self.project.get();options={'Çalışan ekle':'create_agent','Departman ekle':'create_department','Çalışanı arşivle':'archive_agent','Efor değiştir':'set_effort','Departman değiştir':'move_agent','Ad değiştir':'rename_agent','Skill etkinleştir':'activate_skill','Skill ata':'assign_skill','Skill kaldır':'remove_skill'}
        v=self.form('Yönetim araçları',[('op','İşlem',next(iter(options)),list(options))])
        if not v:return
        op=options[v['op']];action={'op':op}
        if op=='create_agent':
            roles={TITLES[r]:r for r in ROLES if r!='Observer'};v=self.form('Çalışan ekle',[('role','Rol','Geliştirici',list(roles))])
            if not v:return
            action['role']=roles[v['role']]
        elif op=='create_department':
            v=self.form('Departman ekle',[('name','Ad','',None)])
            if not v:return
            action['name']=v['name']
        else:
            people={a['name']:a['id'] for a in self.office.agents(project) if a['role']!='Observer' and not a['locked'] and not (op=='archive_agent' and a['id']==manager)}
            fields=[]
            if op!='activate_skill':
                if not people:raise ValueError('Uygun, kilitsiz çalışan bulunamadı.')
                fields.append(('agent','Çalışan',next(iter(people)),list(people)))
            if op=='set_effort':fields.append(('effort','Efor','medium',EFFORTS))
            elif op=='move_agent':
                deps=[d for d in self.office.departments(project) if d!='Danışmanlık'];fields.append(('department','Departman',deps[0],deps))
            elif op=='rename_agent':fields.append(('name','Yeni ad','',None))
            elif op in ('activate_skill','assign_skill','remove_skill'):
                skills={s['name']+' / '+s['digest'][:8]:s['id'] for s in self.office.skills() if s['state']=='approved' and not s['archived']}
                if not skills:raise ValueError('Önce Skill Merkezi’nde bir Skill’i onayla.')
                fields.append(('skill','Skill',next(iter(skills)),list(skills)))
            v=self.form('Yönetici işlemi',fields)
            if not v:return
            for k,value in v.items():action[k]=people[value] if k=='agent' else skills[value] if k=='skill' else value
        plan=self.office.manager.preview(project,manager,[action])
        if self.confirm_change(plan.summary):self.office.manager.execute(plan,confirmed=True)

    def add_agent(self):
        deps=self.office.departments(self.project.get()); v=self.form('Çalışan oluştur',[('name','Ad','',None),('role','Rol','Developer',ROLES),('dep','Departman','Mühendislik' if 'Mühendislik' in deps else deps[0],deps),('effort','Efor','medium',EFFORTS)])
        if v:self.office.add_agent(self.project.get(),v['dep'],v['name'],v['role'],v['effort'])

    def ensure_live_idle(self,aid):
        for j in self.live_panel.ledger.jobs(self.project.get()):
            if j['state'] in ('ready','running','paused','uncertain') and any(a['id']==aid for a in json.loads(j['agents'])):raise LiveBlocked('Çalışanın etkin canlı görevi var; önce görevi tamamla.')
    def archive_live_safe(self,project,aid,restore=False):
        if not restore:self.ensure_live_idle(aid)
        self.office.archive(project,aid,restore)
    def archive_agent(self):self.archive_live_safe(self.project.get(),self.selected(self.people),self.show_archive.get())
    def submit(self):
        aid=self.agent_ids.get(self.recipient.get());text=self.prompt.get('1.0','end-1c')
        if not aid:raise ValueError('Çalışan seç.')
        if self.office.agent(self.project.get(),aid)['role']=='Manager':return self.submit_team()
        if self.live_mode.get():
            if self.start_live(text,[aid],self.live_tools.get()):self.prompt.delete('1.0','end')
            return
        self.office.queue(self.project.get(),aid,text);self.prompt.delete('1.0','end')
    def confirm_team(self,plan):
        dialog,card=self.dialog_shell('Ekip planı');result={'yes':False};content=tk.Frame(card,bg=BG);content.pack(fill='both',expand=True,padx=20,pady=15)
        self.label(content,'Görev ekibi',BG,FG,15,True).pack(anchor='w');self.label(content,'Yerel kural tabanlı plan · Gerçek YZ planı değil',BG,GOLD,9).pack(anchor='w',pady=(4,10))
        details=tk.Text(content,bg=PANEL,fg=FG,font=(FONT,10),width=49,height=min(17,max(5,sum(2+bool(x['skills']) for x in plan))),wrap='word',relief='flat',bd=0,highlightthickness=0,padx=11,pady=8)
        details.pack(fill='both',expand=True);details.tag_config('head',font=(FONT,10,'bold'),spacing1=5,foreground=FG);details.tag_config('sub',foreground=ACCENT,spacing3=4)
        for i,item in enumerate(plan,1):
            name=item.get('agent',{}).get('name',TITLES[item['role']]);details.insert('end',f'{i:02d}  {name}  ·  '+('Yeni' if item['action']=='create' else 'Mevcut')+'\n','head')
            if item['skills']:details.insert('end','     + '+', '.join(s['name'] for s in item['skills'])+'\n','sub')
            elif item.get('agent',{}).get('locked'):details.insert('end','     Kilitli · otomatik Skill eklenmez\n','sub')
        details.configure(state='disabled');self.label(content,'Onaylı Skill’ler atanır; diğer çalışanlar korunur.',BG,MUTED,9).pack(anchor='w',pady=(12,8))
        footer=tk.Frame(content,bg=BG);footer.pack(fill='x')
        def accept():result['yes']=True;dialog.destroy()
        ttk.Button(footer,text='Vazgeç',command=dialog.destroy).pack(side='left');ttk.Button(footer,text='Onayla ve başlat',style='Accent.TButton',command=accept).pack(side='right');self.show_dialog(dialog);return result['yes']
    def submit_team(self):
        text=self.prompt.get('1.0','end-1c');project=self.project.get()
        if self.live_mode.get():
            aid=self.agent_ids.get(self.recipient.get());manager=aid if aid and self.office.agent(project,aid)['role']=='Manager' else None
            if self.start_live(text,team_ids(self.office,project,manager),self.live_tools.get()):self.prompt.delete('1.0','end')
            return
        plan=self.office.preview_team(project,text)
        if self.confirm_team(plan):
            self.office.queue_planned(project,text,expected=plan);self.prompt.delete('1.0','end');self.open_page('office')
    def task_details(self,tasks=None):
        sel=self.task_tree.selection();t=next((t for t in (self.office.tasks(self.project.get()) if tasks is None else tasks) if t['id']==sel[0]),None) if sel else None
        text=''
        if t:
            text='Girdi\n'+t['prompt']+'\n\nYanıt\n'+(t['answer'] or '—')+'\n\nSabit ayarlar: '+str(t['model'])+' / '+str(t['effort'])+' / inisiyatif '+str(t['autonomy'])+'\nSkill: '+', '.join(s['name'] for s in json.loads(t['skills'] or '[]'))
            row=self.office.db.execute('SELECT packet,digest FROM demo_dispatch_context WHERE turn=?',(t['id'],)).fetchone()
            if row:
                packet=json.loads(row['packet']);text+='\n\nAktarılan yerel bağlam (YZ çağrısı değil)\n'+packet['instruction']+'\nSHA-256: '+row['digest']
                if packet['handoff']:text+='\nÖnceki adım: '+packet['handoff']['turn']+'\n'+packet['handoff']['answer']
                if packet.get('references'):text+='\nEk doğrulanmış adımlar: '+', '.join(x['role'] for x in packet['references'])
                text+='\nBağlamdaki Skill: '+(', '.join(x['name'] for x in packet['skills']) or '—')
                if packet['omitted']:text+='\nBütçe nedeniyle hariç: '+', '.join(x['name'] for x in packet['omitted'])
        self.set_text(self.task_info,text)
    def import_skill(self):
        path=filedialog.askopenfilename(parent=self.root,filetypes=[('Skill Markdown','*.md')]);
        if path:self.office.import_skill(Path(path))
    def import_samples(self):
        base=Path(__file__).resolve().parent.parent/'samples'/'skills'
        for f in sorted(base.glob('*/SKILL.md')): self.office.import_text(f.read_text(encoding='utf-8'),f'SUBU v0.1 / {f.parent.name}')
    def approve_skill(self):
        ref=self.selected(self.skill_tree)
        if self.confirm_change(('İçeriği ve lisansını inceledim. Bu sürümü kütüphaneye al.', 'Gerçek model testi ve kapsamlı güvenlik doğrulaması yapılmadı.')):
            self.office.decide_skill(ref,True,confirmed=True);self.skill_panel.filter.set('Kütüphane');self.skill_panel.search.set('');self.skill_panel.refresh();self.skill_tree.selection_set(ref)
    def assign_skill(self,remove=False):
        ref=self.selected(self.skill_tree); names=list(self.agent_ids)
        if not names:raise ValueError('Etkin çalışan yok.')
        v=self.form('Skill ataması',[('agent','Çalışan',names[0],names)])
        if v:self.office.assign_skill(self.project.get(),self.agent_ids[v['agent']],ref,remove=remove)
    def skill_details(self):
        self.skill_panel.details()
    def backup(self):
        messagebox.showinfo('Bütüncül bakım', 'Önce PolyOffice ve dış editörleri kapat. BAKIM.bat ile iki veritabanını ve proje dosyalarını yedekleyebilir veya yeni klasöre geri yükleyebilirsin. Hesap kasası yedeğe dahil değildir.', parent=self.root)
    def refresh_revision(self):
        return (self.project.get(), revision(self.office.db), revision(self.live_panel.ledger.db))

    def timer(self):
        try:
            results=self.office.tick()
            if results:self.notice.set('Kuyruk: '+', '.join(STATES.get(s,s) for s in results.values()))
            if self.refresh_revision()!=self._rendered_revision:
                self.refresh()
            else:
                self.refresh_status()
            self.poll_files()
        except (Blocked,sqlite3.Error,OSError,ValueError) as exc:self.notice.set('Kuyruk hatası: '+str(exc))
        self.after=self.root.after(1000,self.timer)

    def poll_files(self):
        # Files can change without a SQLite commit, including in external editors.
        if self.explorer_visible and time.monotonic() >= self._next_file_scan:
            self.refresh_files()

    def live_agent_settings(self,aid):
        self.open_page('live');self.live_panel.refresh(self.project.get());self.live_panel.agent_tree.selection_set(aid);self.live_panel.configure()
    def edit_agent(self,aid=None):
        a=self.office.agent(self.project.get(),aid or self.selected(self.people))
        v=self.form(a['name']+' · Özellikler',[('role','Rol',TITLES[a['role']],(TITLES[a['role']],)),('department','Departman',a['department'],(a['department'],)),('model','Model (yerel)',a['model'],(MODEL,)),('effort','Düşünme eforu',a['effort'],EFFORTS),('lock','Yönetici kilidi','Açık' if a['locked'] else 'Kapalı',('Açık','Kapalı'))])
        if v:self.office.configure(self.project.get(),a['id'],v['effort'],v['lock']=='Açık')
    def new_project(self):
        n=simpledialog.askstring('Yeni proje','Proje adı:',parent=self.root)
        if not n:return
        n=label(n)
        if any(p['name']==n for p in self.office.projects()):
            raise ValueError('Bu proje adı zaten kullanılıyor.')
        if self.close_editors():
            self.project.set(self.office.create_project(n));self.office.seed_base(self.project.get());self.open_page('chat')
    def make_settings(self):
        p=self.tab('Ayarlar','settings');ttk.Label(p,text='Proje ayarları',style='Heading.TLabel').pack(anchor='w',pady=(0,12))
        row=ttk.Frame(p);row.pack(fill='x',pady=5);ttk.Label(row,text='İnisiyatif (0–5)').pack(side='left');self.auto_box=ttk.Combobox(row,textvariable=self.auto,values=list(range(6)),width=5,state='readonly');self.auto_box.pack(side='right');self.auto_box.bind('<<ComboboxSelected>>',lambda e:self.action(lambda:self.office.set_autonomy(self.project.get(),int(self.auto.get()))))
        ttk.Label(p,text='Ajanların görev başında saklanan inisiyatif ayarı.',style='Muted.TLabel',wraplength=320).pack(anchor='w')
        self.buttons(p,[('Çekirdek ekip kur',lambda:self.office.seed_team(self.project.get())),('Kuyruğu dur / devam',lambda:self.office.stop(not self.office.stopped()))]);ttk.Separator(p).pack(fill='x',pady=15)
        ttk.Label(p,text='Sağlayıcı ve kota',style='Heading.TLabel').pack(anchor='w');ttk.Label(p,text='Yerel simülasyon · GPT / Claude kapalı\nCanlı harcama güvenliği henüz doğrulanmadı.',style='Muted.TLabel',wraplength=330).pack(anchor='w',pady=10)
        self.buttons(p,[('20 sn kota testi',lambda:self.office.simulate_quota()),('Bütüncül yedek / geri yükle',self.backup)]);ttk.Label(p,text='Çalışma dizini',style='Heading.TLabel').pack(anchor='w',pady=(18,5));self.location=tk.StringVar();ttk.Entry(p,textvariable=self.location,state='readonly').pack(fill='x');self.buttons(p,[('Yolu kopyala',self.copy_workspace)])
    def copy_workspace(self):self.root.clipboard_clear();self.root.clipboard_append(str(self.workspace.root(self.project.get())))
    def make_observer(self,p):
        row=tk.Frame(p,bg=SIDE);row.pack(fill='x',padx=12,pady=(14,7));self.label(row,'Danışman',SIDE,FG,14,True).pack(side='left');self.flat(row,'×',self.toggle_observer,SIDE,padx=4,pady=0).pack(side='right')
        row=tk.Frame(p,bg=SIDE);row.pack(fill='x',padx=12,pady=(0,10));ttk.Checkbutton(row,text='Canlı CLI',variable=self.observer_live,command=self.load_observer).pack(side='left');self.flat(row,'Ayarlar',lambda:self.action(self.observer_settings),SIDE,FG,padx=0,pady=1).pack(side='right')
        self.flat(row,'Canlı ↗',lambda:self.action(lambda:self.live_panel.observer(self.question.get('1.0','end-1c').strip())),SIDE,BLUE,padx=5,pady=1).pack(side='right')
        tk.Frame(p,bg=LINE,height=1).pack(fill='x')
        self.obs_composer=ComposerSurface(p,outer=SIDE,inner=INPUT,border=LINE,px=self.px);self.obs_composer.pack(side='bottom',fill='x',padx=10,pady=(5,10));obs_body=self.obs_composer.content;self.label(obs_body,'Proje hakkında sor',INPUT,MUTED,9).pack(anchor='w',padx=8,pady=(6,0));self.question=self.text(obs_body,3,expand=False);self.question.bind('<Control-Return>',lambda e:(self.action(self.ask),'break')[1]);row=tk.Frame(obs_body,bg=INPUT);row.pack(fill='x',padx=6,pady=(0,6));self.flat(row,'Prompt üret',lambda:self.action(self.draft),INPUT,FG,padx=5).pack(side='left');self.flat(row,'Aktar →',lambda:self.action(self.transfer_draft),INPUT,FG,padx=4).pack(side='left');self.observer_send=SendButton(row,lambda:self.action(self.ask),px=self.px);self.observer_send.pack(side='right');self.bind_send_state(self.question,self.observer_send)
        self.draft_holder=tk.Frame(p,bg=INPUT,highlightthickness=1,highlightbackground=LINE);self.label(self.draft_holder,'PROMPT TASLAĞI',INPUT,MUTED,9,True).pack(anchor='w',padx=8,pady=(6,0));self.draft_box=self.text(self.draft_holder,3,expand=False);row=tk.Frame(self.draft_holder,bg=INPUT);row.pack(fill='x',padx=5,pady=(0,5));self.flat(row,'Kopyala',lambda:self.action(self.copy_draft),INPUT,FG,padx=5).pack(side='left');self.flat(row,'Aktar →',lambda:self.action(self.transfer_draft),INPUT,FG,padx=5).pack(side='right');self.flat(row,'×',self.hide_draft,INPUT,padx=4).pack(side='right')
        holder=tk.Frame(p,bg=SIDE);holder.pack(fill='both',expand=True,padx=9,pady=(8,0));self.obs=self.text(holder,5,True,bg=SIDE);self.obs.tag_config('who',foreground=FG,font=(FONT,10,'bold'),spacing3=5);self.obs.tag_config('reply',spacing3=11,foreground=FG);self.obs.tag_config('muted',foreground=MUTED,font=(FONT,9))
    def load_observer(self):
        if self.observer_live.get() and self.live_panel.enabled:
            jobs=view_jobs(self.live_panel.ledger,self.project.get(),observer=True,limit=100)
            sig=('live',self.project.get(),tuple((j['id'],j['state'],j['detail'],tuple((st['state'],st['answer']) for st in steps)) for j,_,steps in jobs))
            if sig==self.observer_signature:return
            self.observer_signature=sig;w=self.obs;w.configure(state='normal');w.delete('1.0','end');w.insert('end','Bağımsız danışman · Codex CLI\n','who');w.insert('end','Sadece metin; dosya yazma ve otomatik görev gönderme yok.\n\n','muted')
            for j,_,steps in reversed(jobs):
                w.insert('end','Sen\n','who');w.insert('end',j['goal']+'\n\n','reply')
                w.insert('end','Gözlemci · '+j['state']+'\n','who');w.insert('end','\n'.join(st['answer'] or '' for st in steps) or j['detail'] or 'Yanıt bekleniyor.','reply');w.insert('end','\n\n')
            w.configure(state='disabled');w.see('end');return
        self.observer_signature=None
        rows=self.office.db.execute('SELECT question,answer FROM ui_observer WHERE project=? ORDER BY id DESC LIMIT 100',(self.project.get(),)).fetchall();w=self.obs;w.configure(state='normal');w.delete('1.0','end');w.insert('end','Projen hakkında konuşalım.\n','who');w.insert('end','Yerel özet ve görev taslağı oluşturabilirim.\n\n','muted')
        for r in reversed(rows):w.insert('end','Sen\n','who');w.insert('end',r['question']+'\n\n','reply');w.insert('end','Gözlemci · Yerel\n','who');w.insert('end',r['answer']+'\n\n','reply')
        w.configure(state='disabled');w.see('end')
    def ask(self):
        q=self.question.get('1.0','end-1c').strip()
        if not q:raise ValueError('Önce bir soru yaz.')
        if len(q)>8192:raise ValueError('Soru en fazla 8192 karakter olabilir.')
        if self.observer_live.get():
            agents=[a for a in self.office.agents(self.project.get()) if a['role']=='Observer']
            if len(agents)!=1:raise ValueError('Tek etkin gözlemci gerekli.')
            if self.start_live(q,[agents[0]['id']],origin='observer'):self.question.delete('1.0','end')
            return
        answer=self.office.observer(self.project.get(),q)
        self.office.db.execute('INSERT INTO ui_observer(project,question,answer) VALUES(?,?,?)',(self.project.get(),q,answer));self.question.delete('1.0','end');self.load_observer()
    def observer_settings(self):
        a=next((a for a in self.office.agents(self.project.get()) if a['role']=='Observer'),None)
        if not a:raise ValueError('Bu projede Gözlemci yok. Ayarlar’dan çekirdek ekip kurabilirsin.')
        if self.observer_live.get():return self.live_agent_settings(a['id'])
        self.edit_agent(a['id'])
    def draft(self):
        q=self.question.get('1.0','end-1c').strip()
        if not q and not self.observer_live.get():
            r=self.office.db.execute('SELECT question FROM ui_observer WHERE project=? ORDER BY id DESC LIMIT 1',(self.project.get(),)).fetchone();q=r[0] if r else ''
        if self.observer_live.get():
            if not q:raise ValueError('Önce danışmana soru / taslak isteği yaz.')
            self.set_text(self.question,'Yöneticiye aktarılabilecek uygulanabilir bir görev promptu hazırla. Yalnızca taslak üret, görevi başlatma.\n'+q,False);return self.ask()
        self.set_text(self.draft_box,self.office.draft_prompt(self.project.get(),q),False);self.draft_holder.pack(side='bottom',fill='x',padx=10,pady=4,after=self.obs_composer)
    def hide_draft(self):self.draft_holder.pack_forget()
    def copy_draft(self):self.root.clipboard_clear();self.root.clipboard_append(self.draft_box.get('1.0','end-1c'))
    def transfer_draft(self):
        a=next((a for a in self.office.agents(self.project.get()) if a['role']=='Manager'),None)
        if not a:raise ValueError('Bu projede yönetici yok.')
        text=self.draft_box.get('1.0','end-1c')
        if self.observer_live.get():
            jobs=view_jobs(self.live_panel.ledger,self.project.get(),observer=True,limit=1)
            if not jobs or jobs[0][0]['state']!='completed':raise ValueError('Önce canlı danışman yanıtı tamamlanmalı.')
            text='\n'.join(st['answer'] or '' for st in jobs[0][2]);self.live_mode.set(True)
        if not text.strip():raise ValueError('Önce prompt üret.')
        self.recipient.set(a['name']);self.set_text(self.prompt,text,False);self.open_page('chat');self.prompt.focus_set();self.hide_draft()
    def open_file(self,relative):
        project=self.project.get();key=(project,relative)
        if key in self.file_tabs:self.tabs.select(self.file_tabs[key]['frame']);return
        text,digest=self.workspace.read(project,relative);newline='\r\n' if '\r\n' in text and '\n' not in text.replace('\r\n','') else '\n';text=text.replace('\r\n','\n');frame=ttk.Frame(self.tabs);self.tabs.add(frame,text=Path(relative).name)
        header=tk.Frame(frame,bg=PANEL);header.pack(fill='x');self.label(header,relative,PANEL,MUTED,9).pack(side='left',padx=10,pady=8);self.flat(header,'×',lambda:self.action(lambda:self.close_editor(key)),PANEL,FG,padx=8).pack(side='right');self.flat(header,'Kaydet',lambda:self.action(lambda:self.save_editor(key)),PANEL,BLUE,padx=8).pack(side='right')
        holder=tk.Frame(frame,bg=BG);holder.pack(fill='both',expand=True);holder.grid_columnconfigure(1,weight=1);holder.grid_rowconfigure(0,weight=1)
        lines=tk.Text(holder,width=4,bg=BG,fg='#697588',font=(MONO,11),padx=5,pady=8,relief='flat',borderwidth=0,highlightthickness=0,takefocus=False,state='disabled',wrap='none');lines.grid(row=0,column=0,sticky='ns')
        editor=tk.Text(holder,bg=BG,fg=FG,insertbackground=FG,selectbackground='#3c5754',font=(MONO,11),padx=8,pady=8,relief='flat',borderwidth=0,highlightthickness=0,wrap='none',undo=True);editor.grid(row=0,column=1,sticky='nsew');v=ttk.Scrollbar(holder,command=editor.yview);v.grid(row=0,column=2,sticky='ns');h=ttk.Scrollbar(holder,orient='horizontal',command=editor.xview);h.grid(row=1,column=1,sticky='ew');editor.configure(xscrollcommand=h.set,yscrollcommand=lambda first,last:(v.set(first,last),lines.yview_moveto(first)))
        editor.insert('1.0',text);editor.edit_modified(False);self.file_tabs[key]={'frame':frame,'editor':editor,'lines':lines,'digest':digest,'original':text,'newline':newline,'dirty':False};self.update_line_numbers(key);self.highlight(key);editor.bind('<<Modified>>',lambda e:self.editor_modified(key));self.tabs.select(frame);editor.focus_set()
    def update_line_numbers(self,key):
        info=self.file_tabs[key];editor,lines=info['editor'],info['lines'];count=int(editor.index('end-1c').split('.')[0]);lines.configure(state='normal');lines.delete('1.0','end');lines.insert('1.0','\n'.join(str(i) for i in range(1,count+1)));lines.configure(state='disabled');lines.yview_moveto(editor.yview()[0])
    def editor_modified(self,key):
        if key not in self.file_tabs:return
        info=self.file_tabs[key];editor=info['editor']
        if not editor.edit_modified():return
        editor.edit_modified(False);info['dirty']=editor.get('1.0','end-1c')!=info['original'];self.tabs.tab(info['frame'],text=Path(key[1]).name+('  ●' if info['dirty'] else ''));self.update_line_numbers(key);self.highlight(key)
    def highlight(self,key):
        editor=self.file_tabs[key]['editor'];text=editor.get('1.0','end-1c');suffix=Path(key[1]).suffix.lower()
        for tag,color in [('keyword','#c4a7eb'),('string','#cda982'),('comment','#779d73'),('number','#9ec8a1'),('heading',BLUE)]:
            editor.tag_config(tag,foreground=color);editor.tag_remove(tag,'1.0','end')
        if len(text)>100000:return
        if suffix in ('.md','.markdown'):
            patterns=[('heading',r'(?m)^#{1,6} .*')]
        elif suffix in ('.py','.v','.sv','.vh','.c','.h','.cpp','.js','.ts','.json','.yaml','.yml','.tcl'):
            patterns=[('keyword',r'\b(?:def|class|return|import|from|if|else|elif|for|while|in|try|except|with|as|True|False|None|module|endmodule|input|output|wire|reg|logic|always|assign|begin|end|posedge|negedge|parameter|localparam|function|const|let|var|int|void|float|struct|include|true|false|null)\b'),('number',r'\b[0-9]+(?:\.[0-9]+)?\b'),('string',r'"[^"\n]*"|\'[^\'\n]*\''),('comment',r'(?m)//[^\n]*|^\s*#[^\n]*' if suffix not in ('.json',) else r'(?!)')]
            if suffix in ('.py','.yaml','.yml','.tcl'):patterns[-1]=('comment',r'#[^\n]*')
        else:return
        for tag,pattern in patterns:
            for m in re.finditer(pattern,text):editor.tag_add(tag,f'1.0+{m.start()}c',f'1.0+{m.end()}c')
    def save_editor(self,key):
        info=self.file_tabs[key];text=info['editor'].get('1.0','end-1c');info['digest']=self.workspace.save(*key,text.replace('\n',info['newline']),info['digest']) if text!=info['original'] else info['digest'];info['original']=text;info['dirty']=False;info['editor'].edit_modified(False);self.tabs.tab(info['frame'],text=Path(key[1]).name);self.notice.set('Dosya kaydedildi: '+key[1])
    def active_editor(self):return next((k for k,i in self.file_tabs.items() if str(i['frame'])==self.tabs.select()),None)
    def save_current(self):
        key=self.active_editor()
        if key:self.save_editor(key)
    def close_editor(self,key):
        info=self.file_tabs[key];dirty=info['editor'].get('1.0','end-1c')!=info['original']
        if dirty:
            result=messagebox.askyesnocancel('Kaydedilmemiş dosya',key[1]+' kaydedilsin mi?',parent=self.root)
            if result is None:return False
            if result:self.save_editor(key)
        self.tabs.forget(info['frame']);info['frame'].destroy();del self.file_tabs[key];return True
    def close_editors(self):
        # Never discard changes silently, including on project switch or exit.
        for key in list(self.file_tabs):
            if not self.close_editor(key):return False
        return True
    def close_tab(self,tab):
        key=next((k for k,i in self.file_tabs.items() if str(i['frame'])==tab),None)
        if key:return self.close_editor(key)
        if tab and tab not in (str(self.pages['chat']),str(self.pages['office'])):self.tabs.hide(tab)
    def close_current_tab(self):self.close_tab(self.tabs.select())
    def refresh(self):
        # Capture before rendering: a concurrent commit during rendering must
        # invalidate the next timer tick, not be marked as already displayed.
        observed=self.refresh_revision()
        projects=self.office.projects();names=[p['name'] for p in projects];self.project_names=names
        if self.project.get() not in names:self.project.set(names[0] if names else '')
        p=self.project.get();changed=self.last_project!=p
        if self.last_project is not None and changed:
            self.cancel_agent_drag()
            for w in (self.prompt,self.question,self.draft_box):self.set_text(w,'',False)
            self.hide_draft();self.recipient.set('');self.load_observer();self.graph.yview_moveto(0)
        self.last_project=p
        if self.project_signature!=tuple(names):
            self.project_list.delete(0,'end')
            for n in names:self.project_list.insert('end','  '+n)
            self.project_signature=tuple(names)
        self.select_project_row();self.title_project.configure(text=(p[:32]+('…' if len(p)>32 else ''))+'  ·  Workspace');self.explorer_title.configure(text=p.upper()[:24]);self.auto.set(str(next((x['autonomy'] for x in projects if x['name']==p),2)));self.location.set(str(self.workspace.root(p)))
        agents=self.office.agents(p);self.agent_ids={a['name']:a['id'] for a in agents if a['role']!='Observer'};self.recipient_box.configure(values=list(self.agent_ids))
        if self.recipient.get() not in self.agent_ids:self.recipient.set(next((a['name'] for a in agents if a['role']=='Manager'),next(iter(self.agent_ids),'')))
        self.rows(self.people,[(a['id'],(a['name'],TITLES[a['role']],a['department'],a['model']+' / '+a['effort'],'Açık' if a['locked'] else '—',len(self.office.assigned(a['id'])))) for a in (self.office.agents(p,True) if self.show_archive.get() else agents)])
        tasks=self.office.tasks(p);self.update_chat(tasks);self.rows(self.task_tree,[(t['id'],(t['name'],t['prompt'].replace('\n',' ')[:100],('Önceki görev' if t['state']=='ready' and t['prerequisite_state'] not in (None,'completed') else STATES.get(t['state'],t['state'])),t['effort'])) for t in tasks]);self.task_details(tasks)
        self.skill_panel.refresh()
        self.mission_panel.refresh(p)
        self.live_panel.refresh(p,render_jobs=False)
        self.multimodel_panel.refresh(p)
        self.refresh_visible_panels(raise_on_error=True)
        if self.observer_live.get():self.load_observer()
        self.refresh_status()
        if changed or self.file_signature is None:self.refresh_files()
        if self.tabs.select()==str(self.pages['office']):self.redraw_graph()
        self._rendered_revision=observed
    def refresh_visible_panels(self,*,raise_on_error=False):
        active=self.tabs.select()
        try:
            if active==str(self.pages['resources']):self.refresh_resources()
            elif active==str(self.pages['history']):
                self.rows(self.audit_tree,[(str(r['seq']),(time.strftime('%d.%m %H:%M:%S',time.localtime(r['at'])),r['action'],r['detail'])) for r in self.office.db.execute('SELECT * FROM demo_audit ORDER BY seq DESC LIMIT 200')])
            elif active==str(self.pages['live']):self.live_panel.refresh_visible_jobs()
        except (sqlite3.Error,OSError,ValueError) as exc:
            if raise_on_error:raise
            self._rendered_revision=None
            self.notice.set('Görünüm yenilenemedi: '+str(exc))

    def refresh_resources(self):
        p=self.project.get();all_projects=self.all_projects.get();dimension=self.dimension.get()
        live=self.live_active()
        projects=self.project_names if all_projects else [p]
        self.resource_mode_label.configure(text='CLI bildirilen token · kota yüzdesi değil' if live else 'Yerel sentetik ölçümler')
        if live:
            rows=usage_rows(self.live_panel.ledger,projects,dimension)
        else:
            groups=self.office.office.totals(dimension,None if all_projects else p)
            id_names={a['id']:a['name'] for proj in projects for a in self.office.agents(proj)+self.office.agents(proj,True)} if dimension=='agent' else {}
            def metric(group,key):
                return group[key]['reported'] if group[key]['reported'] is not None else '—'
            rows=[(k,(id_names.get(k,k),metric(g,'inputTokens'),metric(g,'outputTokens'),metric(g,'totalTokens'),g['totalTokens']['unknown_turns'])) for k,g in sorted(groups.items())]
        self.rows(self.usage_tree,rows)

    def refresh_status(self):
        remaining=self.office.quota();live_busy=self.live_panel.thread and self.live_panel.thread.is_alive();self.status.set(('CANLI CLI · İŞLENİYOR  |  ' if live_busy else 'CANLI CLI · ONAYLI GÖREV  |  ' if self.live_active() else 'DEMO · GPT KAPALI  |  ')+('Canlı kota: hesap ekranını kontrol et' if self.live_active() else 'DURAKLATILDI' if self.office.stopped() else f'Kota testi: {remaining} sn' if remaining else 'Kuyruk hazır'))
    def request_close(self):
        try:
            if (self.live_panel.thread and self.live_panel.thread.is_alive()) or (self.multimodel_panel.thread and self.multimodel_panel.thread.is_alive()):
                self.live_panel.stop.set();self.multimodel_panel.cancel_event.set();messagebox.showinfo('Canlı ofis','Mevcut tur durduruluyor. Tamamlanınca pencereyi kapat.',parent=self.root);return
            if self.close_editors():self.close()
        except (OSError,ValueError) as exc:messagebox.showwarning('PolyOffice',str(exc),parent=self.root)
    def close(self):
        if self.closed:return
        self.closed=True
        self.cancel_agent_drag()
        if self.current_menu:self.current_menu.close()
        if self.after:self.root.after_cancel(self.after)
        if self._taskbar_after:self.root.after_cancel(self._taskbar_after)
        self.skill_panel.close();self.provider_panel.close();self.live_panel.close();self.multimodel_panel.close();self.office.close();self.root.destroy()


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data-dir',type=Path);parser.add_argument('--native-chrome',action='store_true',help='Fallback native window controls');args=parser.parse_args()
    base=args.data_dir or (Path(os.environ['LOCALAPPDATA'])/'PolyOfficeDemo' if os.name=='nt' else Path.home()/'.local'/'share'/'PolyOfficeDemo')
    try:
        base = _directory(base, create=True)
        with maintenance_lock(base):
            enable_dpi();root=tk.Tk();Desktop(root,DemoOffice(base/'demo.sqlite'),custom_chrome=not args.native_chrome,enable_accounts=args.data_dir is None);root.mainloop()
    except (OSError,ValueError) as exc:
        raise SystemExit('PolyOffice başlatılamadı: veri klasörünü, şemayı veya bakım kilidini kontrol et.') from None

if __name__=='__main__':main()
