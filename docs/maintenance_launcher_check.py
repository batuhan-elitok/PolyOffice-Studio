"""Exercise BAKIM.bat with a real Tk window on Windows and a disposable profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import shutil
import subprocess

PROBE = """
import os
import tkinter as tk

parent = tk.Tk

class Probe(parent):
    def __init__(self):
        if os.environ.get('POLYOFFICE_LAUNCH_FAIL') == '1':
            raise SystemExit(23)
        super().__init__()
        self.after(300, self.verify)

    def verify(self):
        print('actual Tk title:', ascii(self.title()), flush=True)
        self.destroy()

tk.Tk = Probe
"""


def main():
    with TemporaryDirectory(prefix='polyoffice-launch-') as work:
        root = Path(work)
        shutil.copy2('BAKIM.bat', root)
        shutil.copytree('polyoffice', root / 'polyoffice')
        (root / 'sitecustomize.py').write_text(PROBE, encoding='utf-8')
        profile = root / 'synthetic-profile'
        profile.mkdir()
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(root),
                   PYTHONIOENCODING='utf-8', LOCALAPPDATA=str(profile))
        for expected in (0, 23):
            env['POLYOFFICE_LAUNCH_FAIL'] = str(int(expected != 0))
            result = subprocess.run(['cmd.exe', '/d', '/c', 'BAKIM.bat'], cwd=root, env=env,
                                    input=b'\n', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
            output = result.stdout.decode('utf-8', errors='replace')
            assert result.returncode == expected, (result.returncode, output)
            if expected == 0:
                assert 'PolyOffice | ' in output, output
                print(output.strip())
            print(f'BAKIM.bat exit {result.returncode}')
        assert not list(profile.iterdir()), 'Launcher created data'
        print('Synthetic profile remained empty.')


if __name__ == '__main__':
    main()
