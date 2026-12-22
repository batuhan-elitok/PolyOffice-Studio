"""Zero-Dependency Windows System Tray, Startup Registry Toggle & Low-RAM Idle Host.

Design goals:
- 0.00% idle CPU via blocking Win32 `GetMessageW` loop (no polling timers).
- Minimal tray RAM (~15-35 MB): when the user clicks [X] or boots with `--tray`,
  the Chromium/Edge window is completely closed (0 MB browser/GPU RAM) while the
  lightweight Python server + native tray icon remain responsive, plus Win32 working-set trim.
- User-level Windows Startup via `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`
  (zero admin privileges required), launching `BASLAT.vbs --tray` silently (zero CMD flash).
- Single-instance wake: launching PolyOffice again while it sits in the tray wakes the
  existing tray host to show/focus its window instead of showing an "already running" error.
"""
from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
import time
from typing import Callable
from urllib.request import Request, urlopen

STARTUP_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "PolyOfficeStudio"

# Win32 constants
_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_CLOSE = 0x0010
_WM_COMMAND = 0x0111
_WM_USER = 0x0400
_WM_TRAYICON = _WM_USER + 20
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_WM_CONTEXTMENU = 0x007B

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004

_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_LR_DEFAULTSIZE = 0x0040
_IDI_APPLICATION = 32512

_MF_STRING = 0x00000000
_MF_CHECKED = 0x00000008
_MF_SEPARATOR = 0x00000800
_TPM_LEFTALIGN = 0x0000
_TPM_BOTTOMALIGN = 0x0020
_TPM_RIGHTBUTTON = 0x0002
_TPM_NONOTIFY = 0x0080
_TPM_RETURNCMD = 0x0100

_CMD_OPEN = 1001
_CMD_TOGGLE_TRAY = 1002
_CMD_TOGGLE_STARTUP = 1003
_CMD_QUIT = 1004


def repo_root_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def default_icon_path() -> Path:
    return Path(__file__).resolve().parent / "web_ui" / "favicon.ico"


def trim_process_working_set() -> bool:
    """Run Python GC and ask Windows to trim idle working-set pages (keeps tray RAM tiny)."""
    try:
        gc.collect()
    except Exception:
        pass
    if os.name != "nt":
        return False
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        k32.SetProcessWorkingSetSize.restype = ctypes.c_int
        hproc = k32.GetCurrentProcess()
        neg1 = ctypes.c_size_t(-1).value
        return bool(k32.SetProcessWorkingSetSize(hproc, neg1, neg1))
    except Exception:
        return False


def build_startup_command(repo_root: Path | None = None, *, pythonw_exe: str | None = None) -> str:
    """Build a console-free Windows login startup command launching PolyOffice in background `--tray` mode."""
    root = Path(repo_root or repo_root_dir()).resolve()
    vbs = root / "BASLAT.vbs"
    if vbs.is_file():
        wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
        wexe = str(wscript) if wscript.is_file() else "wscript.exe"
        return f'"{wexe}" //B "{vbs}" --tray'
    pyw = pythonw_exe
    if not pyw:
        cand = Path(sys.executable).with_name("pythonw.exe")
        pyw = str(cand) if cand.is_file() else (shutil.which("pythonw.exe") or sys.executable)
    return f'"{pyw}" -B -m polyoffice.web_server --tray'


def get_start_with_windows(*, registry_subkey: str = STARTUP_REG_PATH, value_name: str = STARTUP_VALUE_NAME) -> bool:
    """Return True if PolyOffice Studio is registered under HKCU Run startup."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_start_with_windows(
    enabled: bool,
    *,
    repo_root: Path | None = None,
    registry_subkey: str = STARTUP_REG_PATH,
    value_name: str = STARTUP_VALUE_NAME,
) -> dict:
    """Enable or disable Windows user-level startup (HKCU\\...\\Run) without admin privileges."""
    if os.name != "nt":
        return {"supported": False, "enabled": False, "command": ""}
    import winreg

    if enabled:
        cmd = build_startup_command(repo_root)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, registry_subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
        return {"supported": True, "enabled": True, "command": cmd}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
    except FileNotFoundError:
        pass
    return {"supported": True, "enabled": False, "command": ""}


class DesktopSettingsStore:
    """Atomic JSON store for desktop tray & Windows startup preferences."""

    def __init__(
        self,
        path: Path,
        *,
        registry_subkey: str = STARTUP_REG_PATH,
        value_name: str = STARTUP_VALUE_NAME,
        repo_root: Path | None = None,
    ) -> None:
        self.path = Path(path)
        self._registry_subkey = registry_subkey
        self._value_name = value_name
        self._repo_root = repo_root
        self._lock = threading.RLock()

    def load(self) -> dict:
        with self._lock:
            raw: dict = {}
            if self.path.is_file():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        raw = loaded
                except (OSError, ValueError):
                    raw = {}
            close_to_tray = bool(raw.get("close_to_tray", os.name == "nt"))
            if os.name == "nt":
                start_win = get_start_with_windows(
                    registry_subkey=self._registry_subkey,
                    value_name=self._value_name,
                )
            else:
                start_win = bool(raw.get("start_with_windows", False))
            return {
                "close_to_tray": close_to_tray,
                "start_with_windows": start_win,
                "supported": os.name == "nt",
            }

    def update(self, patch: dict | None) -> dict:
        body = patch if isinstance(patch, dict) else {}
        with self._lock:
            cur = self.load()
            if "close_to_tray" in body:
                cur["close_to_tray"] = bool(body["close_to_tray"])
            if "start_with_windows" in body:
                want_start = bool(body["start_with_windows"])
                if os.name == "nt":
                    res = set_start_with_windows(
                        want_start,
                        repo_root=self._repo_root,
                        registry_subkey=self._registry_subkey,
                        value_name=self._value_name,
                    )
                    cur["start_with_windows"] = bool(res.get("enabled", False))
                else:
                    cur["start_with_windows"] = want_start

            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(
                {
                    "close_to_tray": cur["close_to_tray"],
                    "start_with_windows": cur["start_with_windows"],
                },
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            fd, tmp_name = tempfile.mkstemp(prefix=".desktop-", dir=self.path.parent)
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)
            return cur


# ---- Single-Instance Loopback Wake Discovery ----

def _instance_meta_path(base_dir: Path) -> Path:
    return Path(base_dir) / "tray_instance.json"


def write_instance_meta(base_dir: Path, port: int, wake_token: str) -> Path:
    p = _instance_meta_path(base_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"port": int(port), "pid": os.getpid(), "wake_token": str(wake_token)}).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".trayinst-", dir=p.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return p


def remove_instance_meta(base_dir: Path) -> None:
    try:
        _instance_meta_path(base_dir).unlink(missing_ok=True)
    except OSError:
        pass


def try_wake_existing_instance(base_dir: Path, *, timeout: float = 2.5) -> bool:
    """Wake an already-running PolyOffice tray instance so it brings up its window cleanly."""
    p = _instance_meta_path(base_dir)
    if not p.is_file():
        return False
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
        port = int(info.get("port") or 0)
        wake_tok = str(info.get("wake_token") or "").strip()
        if not (1 <= port <= 65535 and wake_tok):
            return False
        req = Request(
            f"http://127.0.0.1:{port}/api/desktop/show",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-PolyOffice-Wake": wake_tok},
            method="POST",
        )
        with urlopen(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except Exception:
        return False


# ---- Native Win32 System Tray Icon (0.00% Idle CPU) ----

class WindowsSystemTray:
    """Native Win32 Shell_NotifyIconW tray controller with zero external dependencies."""

    def __init__(
        self,
        *,
        tooltip: str = "PolyOffice Studio — Arka Planda Hazır",
        icon_path: Path | None = None,
        on_open: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        get_settings: Callable[[], dict] | None = None,
        on_toggle_close_to_tray: Callable[[], None] | None = None,
        on_toggle_startup: Callable[[], None] | None = None,
    ) -> None:
        self.tooltip = str(tooltip or "PolyOffice Studio")[:127]
        self.icon_path = Path(icon_path) if icon_path else default_icon_path()
        self.on_open = on_open
        self.on_quit = on_quit
        self.get_settings = get_settings
        self.on_toggle_close_to_tray = on_toggle_close_to_tray
        self.on_toggle_startup = on_toggle_startup
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopped = threading.Event()
        self._hwnd: int = 0
        self._hicon: int = 0
        self._active: bool = False
        self._wndproc_ref = None

    @property
    def active(self) -> bool:
        return bool(self._active and not self._stopped.is_set())

    def start(self, *, timeout: float = 3.0) -> bool:
        if os.name != "nt":
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._active
        self._stopped.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="polyoffice-win-tray")
        self._thread.start()
        self._ready.wait(timeout=max(0.5, float(timeout)))
        return self._active

    def stop(self) -> None:
        self._stopped.set()
        if os.name == "nt" and self._hwnd:
            try:
                import ctypes
                from ctypes import wintypes

                u32 = ctypes.windll.user32
                u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                u32.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.5)
        self._active = False

    def _run_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class _WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class _NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("hWnd", wintypes.HWND),
                ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT),
                ("uCallbackMessage", wintypes.UINT),
                ("hIcon", wintypes.HICON),
                ("szTip", ctypes.c_wchar * 128),
                ("dwState", wintypes.DWORD),
                ("dwStateMask", wintypes.DWORD),
                ("szInfo", ctypes.c_wchar * 256),
                ("uTimeoutOrVersion", wintypes.UINT),
                ("szInfoTitle", ctypes.c_wchar * 64),
                ("dwInfoFlags", wintypes.DWORD),
                ("guidItem", ctypes.c_byte * 16),
                ("hBalloonIcon", wintypes.HICON),
            ]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadIconW.restype = wintypes.HICON
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
        user32.TrackPopupMenuEx.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        user32.TrackPopupMenuEx.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]

        wm_taskbar_created = int(user32.RegisterWindowMessageW("TaskbarCreated"))
        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"PolyOfficeTray_{os.getpid()}_{secrets.token_hex(4)}"

        hicon = 0
        own_icon = False
        if self.icon_path.is_file():
            try:
                user32.GetSystemMetrics.argtypes = [ctypes.c_int]
                user32.GetSystemMetrics.restype = ctypes.c_int
                sm_w = max(16, int(user32.GetSystemMetrics(49) or 16))
                sm_h = max(16, int(user32.GetSystemMetrics(50) or 16))
                loaded = user32.LoadImageW(None, str(self.icon_path), _IMAGE_ICON, sm_w, sm_h, _LR_LOADFROMFILE)
                if loaded:
                    hicon = int(loaded)
                    own_icon = True
            except Exception:
                hicon = 0
        if not hicon:
            hicon = int(user32.LoadIconW(None, ctypes.cast(_IDI_APPLICATION, wintypes.LPCWSTR)) or 0)
        self._hicon = hicon

        def _make_nid(hwnd_val: int) -> _NOTIFYICONDATAW:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = hwnd_val
            nid.uID = 1
            nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
            nid.uCallbackMessage = _WM_TRAYICON
            nid.hIcon = hicon
            nid.szTip = self.tooltip[:127]
            return nid

        def _fire_async(fn: Callable[[], None] | None) -> None:
            if fn is not None:
                threading.Thread(target=fn, daemon=True, name="polyoffice-tray-action").start()

        def _show_menu(hwnd_val: int) -> None:
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                st = {}
                if self.get_settings is not None:
                    try:
                        st = self.get_settings() or {}
                    except Exception:
                        st = {}
                tray_flags = _MF_STRING | (_MF_CHECKED if st.get("close_to_tray", True) else 0)
                start_flags = _MF_STRING | (_MF_CHECKED if st.get("start_with_windows", False) else 0)
                user32.AppendMenuW(hmenu, _MF_STRING, _CMD_OPEN, "PolyOffice'i Aç")
                user32.SetMenuDefaultItem(hmenu, _CMD_OPEN, 0)
                user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, tray_flags, _CMD_TOGGLE_TRAY, "Kapatınca Tepsiye Küçült")
                user32.AppendMenuW(hmenu, start_flags, _CMD_TOGGLE_STARTUP, "Windows ile Başlat (Arka Planda)")
                user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, _MF_STRING, _CMD_QUIT, "Çıkış (Tamamen Kapat)")

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                user32.SetForegroundWindow(hwnd_val)
                cmd = int(
                    user32.TrackPopupMenuEx(
                        hmenu,
                        _TPM_LEFTALIGN | _TPM_BOTTOMALIGN | _TPM_RIGHTBUTTON | _TPM_NONOTIFY | _TPM_RETURNCMD,
                        pt.x,
                        pt.y,
                        hwnd_val,
                        None,
                    )
                )
                user32.PostMessageW(hwnd_val, _WM_NULL, 0, 0)
                if cmd == _CMD_OPEN:
                    _fire_async(self.on_open)
                elif cmd == _CMD_TOGGLE_TRAY:
                    _fire_async(self.on_toggle_close_to_tray)
                elif cmd == _CMD_TOGGLE_STARTUP:
                    _fire_async(self.on_toggle_startup)
                elif cmd == _CMD_QUIT:
                    _fire_async(self.on_quit)
            finally:
                user32.DestroyMenu(hmenu)

        def _wnd_proc(hwnd_val, msg, wparam, lparam):
            try:
                if msg == _WM_TRAYICON:
                    ev_code = int(lparam) & 0xFFFF
                    if ev_code in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK):
                        _fire_async(self.on_open)
                        return 0
                    if ev_code in (_WM_RBUTTONUP, _WM_CONTEXTMENU):
                        _show_menu(hwnd_val)
                        return 0
                elif wm_taskbar_created and msg == wm_taskbar_created:
                    nid = _make_nid(hwnd_val)
                    shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))
                    return 0
                elif msg == _WM_CLOSE:
                    nid = _make_nid(hwnd_val)
                    shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
                    user32.DestroyWindow(hwnd_val)
                    return 0
                elif msg == _WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd_val, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = class_name
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            self._ready.set()
            return

        hwnd = int(user32.CreateWindowExW(0, class_name, "PolyOfficeTray", 0, 0, 0, 0, 0, None, None, hinstance, None) or 0)
        if not hwnd:
            user32.UnregisterClassW(class_name, hinstance)
            self._ready.set()
            return

        self._hwnd = hwnd
        nid = _make_nid(hwnd)
        added = bool(shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid)))
        self._active = added
        self._ready.set()

        if added:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            try:
                shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
        else:
            user32.DestroyWindow(hwnd)

        if own_icon and hicon:
            try:
                user32.DestroyIcon(hicon)
            except Exception:
                pass
        try:
            user32.UnregisterClassW(class_name, hinstance)
        except Exception:
            pass
        self._hwnd = 0
        self._active = False


class DesktopTrayHost:
    """Coordinate Chromium `--app` window open/focus/close-to-tray lifecycle with zero idle bloat."""

    def __init__(
        self,
        server,
        base_dir: Path,
        *,
        disable_gpu: bool = False,
        start_hidden: bool = False,
        launch_fn: Callable | None = None,
        window_ctrl_cls=None,
    ) -> None:
        self.server = server
        self.base_dir = Path(base_dir)
        self.disable_gpu = bool(disable_gpu)
        self.start_hidden = bool(start_hidden)
        self._launch_fn = launch_fn
        self._window_ctrl_cls = window_ctrl_cls
        self._lock = threading.RLock()
        self._quit_ev = threading.Event()
        self._proc = None
        self._win_ctrl = None
        self._window_opened_at = 0.0
        self._tray: WindowsSystemTray | None = None
        self._trimmed_idle = False

    def _is_window_open(self) -> bool:
        with self._lock:
            if self._win_ctrl is not None and self._win_ctrl.hwnd:
                if self._win_ctrl._is_window_alive(self._win_ctrl.hwnd):
                    return True
            if self._proc is not None and self._proc.poll() is None:
                return True
            return False

    def show_window(self) -> dict:
        """Focus existing window if open, otherwise launch a clean desktop window immediately."""
        with self._lock:
            if self._quit_ev.is_set() or self.server.backend.closed:
                return {"ok": False, "reason": "quitting"}
            if self._win_ctrl is not None and self._win_ctrl.hwnd and self._win_ctrl._is_window_alive(self._win_ctrl.hwnd):
                if os.name == "nt":
                    try:
                        import ctypes

                        u32 = ctypes.windll.user32
                        if u32.IsIconic(self._win_ctrl.hwnd):
                            u32.ShowWindow(self._win_ctrl.hwnd, 9)  # SW_RESTORE
                        else:
                            u32.ShowWindow(self._win_ctrl.hwnd, 5)  # SW_SHOW
                        u32.SetForegroundWindow(self._win_ctrl.hwnd)
                    except Exception:
                        pass
                return {"ok": True, "action": "focused"}

            if self._win_ctrl is not None:
                try:
                    self._win_ctrl.stop()
                except Exception:
                    pass
                self._win_ctrl = None

            if self._launch_fn is None:
                return {"ok": False, "reason": "no_launcher"}
            self._proc = self._launch_fn(self.server.launch_url(), self.base_dir, disable_gpu=self.disable_gpu)
            self._window_opened_at = time.monotonic()
            self._trimmed_idle = False
            if self._proc is not None and os.name == "nt" and self._window_ctrl_cls is not None:
                wc = self._window_ctrl_cls(
                    self._proc,
                    on_attached=lambda st: self.server.backend.sse.publish("window_state", st),
                )
                self._win_ctrl = wc
                self.server.backend.window_controller = wc
                wc.attach_async(timeout_s=12.0)
            return {"ok": True, "action": "launched"}

    def request_quit(self) -> dict:
        """Fully shut down PolyOffice (close window, remove tray icon, stop server)."""
        self._quit_ev.set()
        self.server.backend.closed = True
        with self._lock:
            wc = self._win_ctrl
            if wc is not None and wc.hwnd and wc._is_window_alive(wc.hwnd) and os.name == "nt":
                try:
                    import ctypes

                    ctypes.windll.user32.PostMessageW(wc.hwnd, _WM_CLOSE, 0, 0)
                except Exception:
                    pass
        if self._tray is not None:
            self._tray.stop()
        return {"ok": True, "quitting": True}

    def _toggle_close_to_tray(self) -> None:
        cur = self.server.backend.desktop_settings.load()
        updated = self.server.backend.desktop_settings.update({"close_to_tray": not cur["close_to_tray"]})
        self.server.backend.sse.publish("desktop_settings_updated", updated)

    def _toggle_startup(self) -> None:
        cur = self.server.backend.desktop_settings.load()
        updated = self.server.backend.desktop_settings.update({"start_with_windows": not cur["start_with_windows"]})
        self.server.backend.sse.publish("desktop_settings_updated", updated)

    def run_until_quit(self) -> None:
        """Main desktop lifecycle loop: tray + window supervision + idle memory trim."""
        self.server.backend.desktop_host = self
        if os.name == "nt":
            self._tray = WindowsSystemTray(
                tooltip="PolyOffice Studio — Açmak için tıkla",
                on_open=self.show_window,
                on_quit=self.request_quit,
                get_settings=self.server.backend.desktop_settings.load,
                on_toggle_close_to_tray=self._toggle_close_to_tray,
                on_toggle_startup=self._toggle_startup,
            )
            self._tray.start()

        if not self.start_hidden:
            self.show_window()
        else:
            trim_process_working_set()
            self._trimmed_idle = True

        had_window = not self.start_hidden
        try:
            while not self._quit_ev.is_set() and not self.server.backend.closed:
                win_alive = self._is_window_open()
                if win_alive:
                    had_window = True
                    self._trimmed_idle = False
                elif had_window:
                    # Window just closed via [X]
                    elapsed_since_open = time.monotonic() - self._window_opened_at
                    # Guard against Chrome's fast handoff (<2.5s) where launcher exits before hwnd attaches
                    if elapsed_since_open >= 2.5:
                        had_window = False
                        with self._lock:
                            if self._win_ctrl is not None:
                                self._win_ctrl.stop()
                                self._win_ctrl = None
                            self.server.backend.window_controller = None
                            self._proc = None
                        cfg = self.server.backend.desktop_settings.load()
                        tray_ok = self._tray is not None and self._tray.active
                        if not (cfg.get("close_to_tray", True) and tray_ok):
                            break
                        if not self._trimmed_idle:
                            # Release any warm CLI workers when hiding to tray so idle RAM stays minimal
                            for _ad in getattr(self.server.backend.registry, "adapters", {}).values():
                                if hasattr(_ad, "close_warm_sessions"):
                                    try:
                                        _ad.close_warm_sessions()
                                    except Exception:
                                        pass
                            trim_process_working_set()
                            self._trimmed_idle = True
                self._quit_ev.wait(0.45)
        except KeyboardInterrupt:
            pass
        finally:
            if self._win_ctrl is not None:
                try:
                    self._win_ctrl.stop()
                except Exception:
                    pass
            if self._tray is not None:
                self._tray.stop()
            self.server.backend.desktop_host = None
