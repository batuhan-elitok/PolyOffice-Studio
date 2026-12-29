"""A non-blocking, explicit metadata UI. It has no turn/start command."""
import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

from .provider_center import ACTIONS, valid_ref

USAGE_URL = 'https://chatgpt.com/settings/usage'


def command(action, account=None):
    if action not in ACTIONS or (account is not None and not valid_ref(account)):
        raise ValueError('Invalid provider metadata command')
    return [sys.executable, '-B', '-m', 'polyoffice.provider_center', action] + (['--account', account] if account else [])


class ProviderPanel:
    def __init__(self, app, page, enabled=False):
        self.app, self.page, self.enabled = app, page, enabled
        self.catalog = {}; self.active = None; self.process = None; self.output = None; self.timer = None
        self.account_ids = []; self.buttons = []; self.closed = False
        self.message = tk.StringVar(value='Hesap bilgisi henüz okunmadı.' if enabled else 'İzole test modu · gerçek hesap erişimi kapalı.')
        self.binding = tk.StringVar(value='Etkin hesap: —')
        self.credit = tk.StringVar(value='Harcama güvenliği: doğrulanmadı · canlı istek kapalı')
        ttk.Label(page,text='Model ve hesap merkezi',style='Heading.TLabel').pack(anchor='w',pady=(0,6))
        ttk.Label(page,text='GPT aboneliği  /  resmî OAuth',style='Muted.TLabel').pack(anchor='w')
        ttk.Label(page,textvariable=self.binding).pack(anchor='w',pady=(10,2))
        self.combo = ttk.Combobox(page,state='readonly',values=());self.combo.pack(fill='x',pady=(3,4))
        self.row(page,[('Hesapları oku',lambda:self.run('status')),('Yeni bağlantı',lambda:self.run('connect')),('Hesabı seç',self.select),('Yeniden bağla',self.renew)])
        ttk.Label(page,textvariable=self.credit,wraplength=330).pack(anchor='w',pady=(5,2))
        ttk.Button(page,text='ChatGPT kullanım ayarları ↗',command=lambda:webbrowser.open(USAGE_URL)).pack(anchor='w',pady=3)
        ttk.Label(page,text='Model kataloğu / kota',style='Heading.TLabel').pack(anchor='w',pady=(10,2))
        self.row(page,[('Modelleri oku',lambda:self.run('catalog',self.active)),('Kotayı oku',lambda:self.run('limits',self.active))])
        self.row(page,[('GPT doğrudan katalog',lambda:self.run('direct-catalog',self.active)),('Codex bağlantı testi',lambda:self.run('codex-check'))])
        ttk.Label(page,textvariable=self.message,wraplength=340).pack(anchor='w',pady=3)
        self.details = app.text(page,4,read=True)
        app.set_text(self.details,'Katalog yalnızca görünür model ve eforları gösterir.\nKota okunamazsa bilinmiyor olarak kalır.\nClaude: henüz bağlanmadı.\nOllama: protokol önizlemesi; gerçek yürütme kapalı.\nYerel simülasyon: mock-local.')
        self.update_buttons()

    def row(self,page,items):
        f=ttk.Frame(page);f.pack(fill='x',pady=2)
        for i,(title,fn) in enumerate(items):
            b=ttk.Button(f,text=title,command=fn);b.grid(row=i//2,column=i%2,sticky='ew',padx=2,pady=2);self.buttons.append((title,b))
        for i in range(2):f.columnconfigure(i,weight=1)

    def update_buttons(self):
        for title,b in self.buttons:
            needs = title in ('Modelleri oku','Kotayı oku','Hesabı seç','Yeniden bağla','GPT doğrudan katalog')
            b.configure(state='normal' if self.enabled and self.process is None and (not needs or bool(self.account_ids)) else 'disabled')

    def selected(self):
        i=self.combo.current()
        return self.account_ids[i] if 0<=i<len(self.account_ids) else None

    def select(self):
        account=self.selected()
        if account and messagebox.askyesno('Hesap değiştir','Seçilen kayıt etkinleştirilsin mi? Proje verileri değiştirilmez.',parent=self.app.root):self.run('select',account)

    def renew(self):
        if self.selected():self.run('renew',self.selected())

    def run(self,action,account=None):
        if self.closed or not self.enabled or self.process is not None:return
        if action in ('catalog','limits','renew','select','direct-catalog') and not account:
            self.message.set('Önce etkin hesabı oku / seç.');return
        self.action=action;self.expected=account
        self.message.set('Resmî bağlantı işlemi yürütülüyor…')
        self.output=tempfile.TemporaryFile()
        try:
            _win_kw = {}
            if os.name == 'nt':
                _si = subprocess.STARTUPINFO()
                _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                _si.wShowWindow = 0
                _win_kw = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000), 'startupinfo': _si}
            self.process=subprocess.Popen(command(action,account),stdin=subprocess.DEVNULL,stdout=self.output,stderr=subprocess.DEVNULL,**_win_kw)
        except OSError:
            self.output.close();self.output=None;self.message.set('Tanılama başlatılamadı.');return
        self.deadline=time.monotonic()+(240 if action in ('connect','renew') else 130 if action=='codex-check' else 100)
        self.update_buttons();self.timer=self.app.root.after(150,self.poll)

    def poll(self):
        self.timer=None
        if self.closed or self.process is None:return
        if self.process.poll() is None:
            if time.monotonic()>=self.deadline:
                self.stop_process();self.message.set('Tanılama zaman aşımı. Model çağrısı yapılmadı.');return
            self.timer=self.app.root.after(150,self.poll);return
        try:
            self.output.seek(0);raw=self.output.read(65537)
            if len(raw)>65536:raise ValueError('oversize')
            reply=json.loads(raw)
            if self.process.returncode or reply.get('ok') is not True:
                self.message.set('Tanılama kullanılamıyor · '+str(reply.get('error','bilinmiyor'))[:70]);self.app.set_text(self.details,'Veri alınamadı. Eski kota bilgisi geçerli sayılmaz.');return
            self.render(self.action,reply['result'])
        except (ValueError,TypeError,KeyError,AttributeError):self.message.set('Geçersiz tanılama sonucu.');self.app.set_text(self.details,'Veri doğrulanamadı.')
        finally:self.stop_process()

    def render(self,action,result):
        if action=='codex-check':
            lines=['Codex · yalnız metaveri (model yanıtı alınmadı)']
            lines.extend(f'{key}: {value}' for key,value in result['stages'].items())
            lines.append('Model sayısı: '+str(len(result['catalog'])))
            lines.extend(f'{key}: {value if value is not None else "bilinmiyor"}' for key,value in result['policy'].items())
            for key,window in result['limits'].items():
                lines.append(f'{key}: '+(str(window['usedPercent'])+'%' if window['usedPercent'] is not None else 'bilinmiyor'))
            lines.append('İzolasyon doğrulanmadı · canlı gönderim kapalı.')
            self.app.set_text(self.details,'\n'.join(lines));self.message.set('Codex tanılaması tamamlandı; model yanıtı doğrulanmadı.')
            return
        if action=='direct-catalog':
            if result['account']!=self.active:raise ValueError('account changed')
            self.app.set_text(self.details,'Resmî GPT katalog GET · efor/yetki/yanıt kanıtı değil\n'+'\n'.join(result['models']))
            self.message.set('GPT doğrudan katalog: '+str(len(result['models']))+' model · canlı gönderim kapalı')
            return
        if action in ('status','connect','renew','select'):
            self.catalog={};self.active=result['active'];self.account_ids=[a['id'] for a in result['accounts']]
            self.combo.configure(values=[('Etkin · ' if a['active'] else 'Kayıt · ')+a['id'][-8:] for a in result['accounts']]);self.combo.set('')
            if self.active in self.account_ids:self.combo.current(self.account_ids.index(self.active))
            self.binding.set('Etkin hesap: '+(self.active[-8:] if self.active else '—'))
            lines=[]
            for a in result['accounts']:
                lines.append(a['id'][-8:]+(' · etkin' if a['active'] else '')+' · '+('Plan izni var' if a['plan_scope'] else 'Plan izni yok')+' · '+a['credential_state'])
            self.app.set_text(self.details,'\n'.join(lines) or 'Kayıt yok. Yeni bağlantı ile başla.')
            self.message.set('Hesap kayıtları okundu. Model yürütme kapalı.')
            return
        if result['account']!=self.active:raise ValueError('account changed')
        stamp=time.strftime('%d.%m.%Y %H:%M:%S',time.localtime(result['observed_at']))
        self.message.set('Son okuma: '+stamp+' · canlı istek kapalı')
        if action=='catalog':
            self.catalog=result['data']
            self.app.set_text(self.details,'\n'.join(m+'\n  '+(' · '.join(e) or 'Efor bilinmiyor') for m,e in result['data'].items()) or 'Eşleşen model yok.')
        else:
            lines=[]
            for key,w in result['data'].items():
                pct=w['usedPercent'];mins=w['windowDurationMins'];reset=w['resetsAt']
                try:reset_text=time.strftime('%d.%m.%Y %H:%M',time.localtime(reset)) if reset is not None else 'Bilinmiyor'
                except (ValueError,OverflowError,OSError):reset_text='Bilinmiyor'
                lines.extend([('Birincil' if key=='primary' else 'İkincil')+' pencere',
                    'Kullanım: '+(f'%{pct:g}' if pct is not None else 'Bilinmiyor'),
                    'Süre: '+(f'{mins:g} dk' if mins is not None else 'Bilinmiyor'), 'Yenilenme: '+reset_text,''])
            self.app.set_text(self.details,'\n'.join(lines)+'Bu ölçüm canlı harcama izni değildir.')

    def stop_process(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=2)
        self.process=None
        if self.output:self.output.close();self.output=None
        self.update_buttons()

    def close(self):
        self.closed=True
        if self.timer:self.app.root.after_cancel(self.timer);self.timer=None
        self.stop_process()
