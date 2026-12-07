"""Local, user-operated project files. Never executes files or follows links.

Each project has a distinct managed directory below the demo data directory.
The UI does not expose arbitrary host directories to agents. The checks protect
normal application use, not a hostile process racing the local filesystem.
"""
import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path
from .fs_atomic import rename_no_overwrite

MAX_BYTES = 1024 * 1024
MAX_ENTRIES = 2000
_RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)', re.I)


def components(relative):
    if not isinstance(relative, str) or not relative or len(relative) > 400:
        raise ValueError('Geçersiz dosya yolu.')
    parts = relative.split('/')
    if len(parts) > 16:
        raise ValueError('Klasör derinliği en fazla 16 olabilir.')
    for part in parts:
        if (not part or part in ('.', '..') or len(part)>100 or part[-1] in ' .'
                or any(ord(c)<32 or c in '\\:*?"<>|' for c in part) or _RESERVED.match(part)):
            raise ValueError('Geçersiz veya güvenli olmayan dosya adı.')
    return parts


def _check(path):
    try:
        info=path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
        raise ValueError('Bağlantı veya yeniden ayrıştırma noktası açılamaz.')
    return info


def _check_ancestors(path):
    for parent in reversed(path.parents):
        info = _check(parent)
        if info is not None and not stat.S_ISDIR(info.st_mode):
            raise ValueError('Üst klasör geçersiz.')


class Workspace:
    def __init__(self, base, project_exists):
        self.base=Path(base).absolute()
        _check_ancestors(self.base)
        _check(self.base)
        self.base.mkdir(parents=True,exist_ok=True)
        _check(self.base)
        self.project_exists=project_exists

    def root(self, project):
        if not self.project_exists(project):
            raise LookupError('Proje bulunamadı.')
        _check_ancestors(self.base)
        _check(self.base)
        path=self.base / hashlib.sha256(project.encode('utf-8')).hexdigest()
        path.mkdir(exist_ok=True)
        if not stat.S_ISDIR(_check(path).st_mode):
            raise ValueError('Proje klasörü geçersiz.')
        return path

    def path(self, project, relative):
        p=self.root(project)
        parts=components(relative)
        for i,part in enumerate(parts):
            p=p/part
            info=_check(p)
            if i<len(parts)-1 and (info is None or not stat.S_ISDIR(info.st_mode)):
                raise ValueError('Üst klasör bulunamadı.')
        return p

    def entries(self, project):
        root=self.root(project)
        result=[]
        def visit(base, prefix, depth):
            if depth>=16:return
            # Bound work even if a large folder was copied in manually.
            with os.scandir(base) as scan:
                entries=[]
                for entry in scan:
                    entries.append(entry)
                    if len(entries)>=MAX_ENTRIES:break
            for entry in sorted(entries,key=lambda e:e.name.casefold()):
                if len(result)>=MAX_ENTRIES:return
                relative=prefix+entry.name
                try:
                    components(relative); info=_check(Path(entry.path))
                    if info is None:continue
                except (ValueError,OSError):continue
                if stat.S_ISDIR(info.st_mode):
                    result.append((relative,True));visit(Path(entry.path),relative+'/',depth+1)
                elif stat.S_ISREG(info.st_mode):result.append((relative,False))
        visit(root,'',0)
        return result

    def create(self, project, relative, directory=False):
        p=self.path(project,relative)
        if directory:p.mkdir()
        else:
            with p.open('xb'):pass
        return p

    def read(self, project, relative):
        p=self.path(project,relative); info=_check(p)
        if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>MAX_BYTES:
            raise ValueError('Yalnızca 1 MiB altındaki normal metin dosyaları açılabilir.')
        with p.open('rb') as f:raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES or b'\0' in raw:raise ValueError('İkili veya büyük dosya açılamaz.')
        try:text=raw.decode('utf-8')
        except UnicodeDecodeError as e:raise ValueError('Dosya UTF-8 metin değil.') from e
        return text,hashlib.sha256(raw).hexdigest()

    def save(self, project, relative, text, expected):
        p=self.path(project,relative)
        _,digest=self.read(project,relative)
        if digest!=expected:raise ValueError('Dosya dışarıdan değişmiş. Önce yeniden aç; değişikliklerin korunuyor.')
        raw=text.encode('utf-8')
        if len(raw)>MAX_BYTES or b'\0' in raw:raise ValueError('Dosya 1 MiB sınırını aşıyor veya ikili veri içeriyor.')
        fd,name=tempfile.mkstemp(prefix='.polyoffice-',dir=p.parent)
        tmp=Path(name)
        try:
            with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
            # Recheck immediately before replacement; no overwrite on known conflict.
            if self.read(project,relative)[1]!=expected:raise ValueError('Dosya kaydetme sırasında değişti.')
            os.replace(tmp,p)
        finally:tmp.unlink(missing_ok=True)
        return hashlib.sha256(raw).hexdigest()

    def _managed_entry(self, project, relative):
        parts=components(relative)
        if any(part.casefold().startswith('.polyoffice-') for part in parts):
            raise ValueError('İç işlem dosyası değiştirilemez.')
        p=self.path(project,relative)
        info=_check(p)
        if info is None:
            raise FileNotFoundError('Dosya veya klasör bulunamadı.')
        if stat.S_ISREG(info.st_mode) and info.st_nlink==1:
            return p,info
        if stat.S_ISDIR(info.st_mode):
            with os.scandir(p) as scan:
                if next(scan,None) is not None:
                    raise ValueError('Şimdilik yalnız boş klasörler taşınabilir veya silinebilir.')
            return p,info
        raise ValueError('Bağlantı veya özel dosya değiştirilemez.')

    def rename(self, project, relative, destination, *, confirmed=False):
        if confirmed is not True:
            raise ValueError('Açık kullanıcı onayı gerekli.')
        source,_=self._managed_entry(project,relative)
        parts=components(destination)
        if any(part.casefold().startswith('.polyoffice-') for part in parts):
            raise ValueError('İç işlem adı kullanılamaz.')
        target=self.path(project,destination)
        existing = _check(target)
        if existing is not None:
            # A case-only rename is special only on Windows, in the SAME directory,
            # for a single actual directory entry. Never accept a hardlink alias.
            if not (os.name=='nt' and source.parent == target.parent and
                    source.name != target.name and source.name.casefold() == target.name.casefold() and
                    os.path.samefile(source, target)):
                raise FileExistsError('Hedef zaten var; üzerine yazılmaz.')
            with os.scandir(source.parent) as scan:
                names = [e.name for e in scan if e.name.casefold() == target.name.casefold()]
            if names != [source.name]:
                raise FileExistsError('Hedef adı belirsiz; üzerine yazılmaz.')
        rename_no_overwrite(source, target)
        return target

    def delete(self, project, relative, *, confirmed=False):
        if confirmed is not True:
            raise ValueError('Kalıcı silme için açık kullanıcı onayı gerekli.')
        path,info=self._managed_entry(project,relative)
        if stat.S_ISDIR(info.st_mode):path.rmdir()
        else:path.unlink()

    def import_file(self, project, source, relative):
        source=Path(source).absolute()
        _check_ancestors(source)
        info=_check(source)
        if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>MAX_BYTES:
            raise ValueError('Yalnızca 1 MiB altındaki dosyalar içe aktarılır.')
        with source.open('rb') as f:raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError('Dosya çok büyük.')
        dest=self.path(project,relative)
        f=dest.open('xb')
        try:
            with f:f.write(raw);f.flush();os.fsync(f.fileno())
        except BaseException:
            dest.unlink(missing_ok=True);raise
        return dest
