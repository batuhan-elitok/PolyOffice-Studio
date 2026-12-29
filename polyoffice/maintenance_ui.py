"""Separate offline maintenance window; never starts models or the desktop."""
import os
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .backup_bundle import create_backup, restore_backup


class MaintenanceWindow:
    def __init__(self, root):
        self.root = root
        self.busy = False
        self.results = queue.Queue()
        root.title('PolyOffice | Çevrimdışı bakım')
        root.minsize(520, 300)
        root.protocol('WM_DELETE_WINDOW', self.close)
        default = (Path(os.environ['LOCALAPPDATA']) / 'PolyOfficeDemo'
                   if os.name == 'nt' and 'LOCALAPPDATA' in os.environ
                   else Path.home() / '.local/share/PolyOfficeDemo')
        self.source = tk.StringVar(value=str(default))
        self.status = tk.StringVar(value='Hazır — hiçbir model çağrısı yapılmaz.')
        self.closed = tk.BooleanVar(value=False)
        self.upgrade = tk.BooleanVar(value=True)
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='Veri yedekleme ve yeni kopyaya geri yükleme', font=('', 14, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='ZIP şifrelenmez; hesap kasası dahil değildir. Orijinal verinin üzerine yazılmaz.', wraplength=500).pack(anchor='w', pady=8)
        row = ttk.Frame(frame); row.pack(fill='x')
        ttk.Entry(row, textvariable=self.source).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='Klasör seç', command=self.choose_source).pack(side='right')
        ttk.Checkbutton(frame, text='Tüm PolyOffice örnekleri ve dış editörler kapalı.', variable=self.closed).pack(anchor='w', pady=8)
        self.backup_button = ttk.Button(frame, text='Bütüncül ZIP yedeği oluştur', command=self.backup)
        self.backup_button.pack(fill='x')
        ttk.Checkbutton(frame, text='Geri yüklenen kopyada şema ve indeksleri yükselt', variable=self.upgrade).pack(anchor='w', pady=8)
        self.restore_button = ttk.Button(frame, text='ZIP seç ve yeni klasöre geri yükle', command=self.restore)
        self.restore_button.pack(fill='x')
        ttk.Label(frame, textvariable=self.status, wraplength=500).pack(anchor='w', pady=10)

    def choose_source(self):
        value = filedialog.askdirectory(parent=self.root, mustexist=True)
        if value:
            self.source.set(value)

    def start(self, operation):
        if self.busy:
            return
        self.busy = True
        self.backup_button.state(['disabled']); self.restore_button.state(['disabled'])
        self.status.set('Yerel doğrulama ve dosya işlemi sürüyor…')
        def run():
            try:
                self.results.put((True, operation()))
            except Exception:
                # Paths and raw archive/DB contents are not copied to UI logs.
                self.results.put((False, None))
        threading.Thread(target=run, daemon=False).start()
        self.root.after(100, self.poll)

    def poll(self):
        try:
            ok, result = self.results.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return
        self.busy = False
        self.backup_button.state(['!disabled']); self.restore_button.state(['!disabled'])
        if ok:
            extra = ' Şema yükseltildi.' if result.get('migration') else ''
            self.status.set(f"Başarılı: {result['files']} dosya, {result['bytes']} bayt.{extra}")
        else:
            self.status.set('İşlem engellendi: kaynak, hedef, uygulama kilidi veya bütünlük kontrolünü incele.')

    def backup(self):
        if not self.closed.get():
            messagebox.showwarning('Bakım', 'Önce uygulama ve dış editörleri kapat.', parent=self.root)
            return
        source_text = self.source.get().strip()
        source = Path(source_text)
        if not source_text or not source.is_absolute():
            messagebox.showwarning('Bakım', 'Yedeklenecek veri klasörünü seç.', parent=self.root)
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension='.zip', filetypes=[('ZIP', '*.zip')], confirmoverwrite=False)
        if path and os.path.lexists(path):
            messagebox.showwarning('Bakım', 'Hedef zaten var. Farklı bir ZIP adı seç.', parent=self.root)
            return
        if path:
            self.start(lambda: create_backup(source, Path(path), closed=True))

    def restore(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[('ZIP', '*.zip')])
        if not path:
            return
        parent = filedialog.askdirectory(parent=self.root, mustexist=True, title='Yeni klasörün üst dizini')
        if not parent:
            return
        from tkinter import simpledialog
        name = simpledialog.askstring('Yeni klasör', 'Var olmayan klasör adı:', parent=self.root)
        if not name:
            return
        from .workspace import components
        try:
            if len(components(name)) != 1:
                raise ValueError()
        except ValueError:
            messagebox.showwarning('Bakım', 'Geçersiz klasör adı.', parent=self.root)
            return
        destination = Path(parent) / name
        if os.path.lexists(destination):
            messagebox.showwarning('Bakım', 'Hedef klasör zaten var.', parent=self.root)
            return
        upgrade = self.upgrade.get()
        self.start(lambda: restore_backup(Path(path), destination, upgrade=upgrade))

    def close(self):
        if self.busy:
            self.status.set('Bakım işlemi sürüyor; veri bütünlüğü için pencere işlem bitene kadar açık kalmalı.')
        else:
            self.root.destroy()


def main():
    from .desktop import enable_dpi
    enable_dpi()
    root = tk.Tk()
    MaintenanceWindow(root)
    root.mainloop()


if __name__ == '__main__':
    main()
