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

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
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
_WM_ACTIVATE = 0x0006
_WM_PAINT = 0x000F
_WM_CLOSE = 0x0010
_WM_ERASEBKGND = 0x0014
_WM_SETCURSOR = 0x0020
_WM_KEYDOWN = 0x0100
_WM_COMMAND = 0x0111
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONUP = 0x0205
_WM_MOUSELEAVE = 0x02A3
_WM_USER = 0x0400
_WM_TRAYICON = _WM_USER + 20
_WM_CONTEXTMENU = 0x007B

_WS_POPUP = 0x80000000
_WS_CLIPSIBLINGS = 0x04000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_CS_DROPSHADOW = 0x00020000
_SW_SHOW = 5
_IDC_ARROW = 32512
_IDC_HAND = 32649
_TME_LEAVE = 0x00000002
_VK_RETURN = 0x0D
_VK_ESCAPE = 0x1B
_VK_UP = 0x26
_VK_DOWN = 0x28
_MONITOR_DEFAULTTONEAREST = 2
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_BORDER_COLOR = 34
_DWMWCP_ROUND = 2
_DI_NORMAL = 0x0003
_DT_LEFT = 0x00000000
_DT_RIGHT = 0x00000002
_DT_VCENTER = 0x00000004
_DT_SINGLELINE = 0x00000020
_DT_END_ELLIPSIS = 0x00008000
_TRANSPARENT = 1
_CLEARTYPE_QUALITY = 5
_NULL_PEN = 8

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002
_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004
_NIF_INFO = 0x00000010
_NIIF_USER = 0x00000004
_NIIF_NOSOUND = 0x00000010
_NIN_BALLOONUSERCLICK = _WM_USER + 5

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
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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
    """Build a WSH-free, console-free Windows login startup command launching PolyOffice in `--tray` mode."""
    root = Path(repo_root or repo_root_dir()).resolve()
    pyw = pythonw_exe
    if not pyw:
        venv_pyw = root / ".venv" / "Scripts" / "pythonw.exe"
        sib_pyw = Path(sys.executable).with_name("pythonw.exe")
        if venv_pyw.is_file():
            pyw = str(venv_pyw)
        elif sib_pyw.is_file():
            pyw = str(sib_pyw)
        else:
            pyw = shutil.which("pythonw.exe") or ""
    if pyw:
        root_lit = json.dumps(str(root), ensure_ascii=False)
        bootstrap_code = (
            f"import os,sys;p={root_lit};os.chdir(p);sys.path.insert(0,p);"
            "from polyoffice.web_server import main;raise SystemExit(main(['--tray']))"
        )
        return f'"{pyw}" -B -c "{bootstrap_code}"'
    vbs = root / "BASLAT.vbs"
    if vbs.is_file():
        wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
        wexe = str(wscript) if wscript.is_file() else "wscript.exe"
        return f'"{wexe}" //B "{vbs}" --tray'
    return f'"{sys.executable}" -B -m polyoffice.web_server --tray'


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


# ---- Native Win32 System Tray Icon + Custom Dark Glass Context Menu (0.00% Idle CPU) ----

def _rgb(r: int, g: int, b: int) -> int:
    return (int(r) & 0xFF) | ((int(g) & 0xFF) << 8) | ((int(b) & 0xFF) << 16)


def build_tray_menu_items(settings: dict | None = None, active_work: dict | None = None) -> dict:
    """Compute structured PolyOffice custom tray menu layout/state (100% platform-neutral & testable)."""
    st = settings if isinstance(settings, dict) else {}
    aw = active_work if isinstance(active_work, dict) else {}
    active_count = max(0, int(aw.get("active_count", 0) or 0))
    if active_count > 0:
        subtitle = f"{active_count} aktif görev arka planda çalışıyor"
    else:
        subtitle = "Arka planda hazır"
    return {
        "title": "PolyOffice Studio",
        "subtitle": subtitle,
        "busy": active_count > 0,
        "active_count": active_count,
        "items": [
            {"id": _CMD_OPEN, "label": "PolyOffice'i Aç", "kind": "primary"},
            {"id": 0, "kind": "divider"},
            {
                "id": _CMD_TOGGLE_TRAY,
                "label": "Kapatınca Tepsiye Küçült",
                "kind": "toggle",
                "checked": bool(st.get("close_to_tray", True)),
            },
            {
                "id": _CMD_TOGGLE_STARTUP,
                "label": "Windows ile Başlat",
                "kind": "toggle",
                "checked": bool(st.get("start_with_windows", False)),
            },
            {"id": 0, "kind": "divider"},
            {"id": _CMD_QUIT, "label": "Çıkış (Tamamen Kapat)", "kind": "danger"},
        ],
    }


_WIN32_API_CACHE: dict | None = None
_DPI_ENABLED = False


def _enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness once so custom Win32 popups & tray icons render razor-sharp."""
    global _DPI_ENABLED
    if os.name != "nt" or _DPI_ENABLED:
        return
    _DPI_ENABLED = True
    try:
        import ctypes

        u32 = ctypes.windll.user32
        fn = getattr(u32, "SetProcessDpiAwarenessContext", None)
        if fn is not None:
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_int
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
            if fn(ctypes.c_void_p(-4)):
                return
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
    try:
        import ctypes

        shcore = getattr(ctypes.windll, "shcore", None)
        if shcore is not None:
            shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
            shcore.SetProcessDpiAwareness.restype = ctypes.c_long
            if shcore.SetProcessDpiAwareness(2) == 0:
                return
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
    try:
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)


def _get_win32_tray_api() -> dict:
    """Lazily initialize & cache all Win32/GDI/GDI+ struct classes and 64-bit ctypes bindings ONCE.

    CRITICAL: Struct classes (`_WNDCLASSEXW`, `_PAINTSTRUCT`, `_TRACKMOUSEEVENT`, `_MONITORINFO`,
    `_NOTIFYICONDATAW`) MUST be created once globally — redefining them on repeated popup opens
    breaks `argtypes` on already-registered `WNDPROC` callbacks and causes blank/hollow windows.
    """
    global _WIN32_API_CACHE
    if _WIN32_API_CACHE is not None:
        return _WIN32_API_CACHE

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    shcore = getattr(ctypes.windll, "shcore", None)
    gdiplus = None
    gdip_token = ctypes.c_void_p(0)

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

    class _PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC),
            ("fErase", wintypes.BOOL),
            ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL),
            ("fIncUpdate", wintypes.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    class _TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("hwndTrack", wintypes.HWND),
            ("dwHoverTime", wintypes.DWORD),
        ]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    class _GDIP_STARTUP_INPUT(ctypes.Structure):
        _fields_ = [
            ("GdiplusVersion", wintypes.UINT),
            ("DebugEventCallback", ctypes.c_void_p),
            ("SuppressBackgroundThread", wintypes.BOOL),
            ("SuppressExternalCodecs", wintypes.BOOL),
        ]

    # Explicit 64-bit Win32 signatures (bound ONCE)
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
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.HRGN, wintypes.UINT]
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
    user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
    user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
    user32.DrawIconEx.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON,
        ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT,
    ]
    user32.TrackMouseEvent.argtypes = [ctypes.POINTER(_TRACKMOUSEEVENT)]
    user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadCursorW.restype = wintypes.HANDLE
    user32.SetCursor.argtypes = [wintypes.HANDLE]
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.COLORREF]
    gdi32.CreatePen.restype = wintypes.HPEN
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wintypes.HGDIOBJ
    gdi32.RoundRect.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ]
    gdi32.Ellipse.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.GetDeviceCaps.restype = ctypes.c_int
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wintypes.HFONT

    if shcore is not None:
        try:
            shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    # Optional built-in Windows GDI+ for silky-smooth anti-aliased pills, dots & toggle switches
    try:
        gp = ctypes.windll.gdiplus
        gp.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_GDIP_STARTUP_INPUT), ctypes.c_void_p]
        gp.GdiplusStartup.restype = ctypes.c_int
        gp.GdipCreateFromHDC.argtypes = [wintypes.HDC, ctypes.POINTER(ctypes.c_void_p)]
        gp.GdipCreateFromHDC.restype = ctypes.c_int
        gp.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
        gp.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gp.GdipCreateSolidFill.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
        gp.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
        gp.GdipFillEllipse.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        gp.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        gp.GdipDeletePath.argtypes = [ctypes.c_void_p]
        gp.GdipAddPathArc.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
        gp.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
        gp.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        inp = _GDIP_STARTUP_INPUT(1, None, 0, 0)
        if gp.GdiplusStartup(ctypes.byref(gdip_token), ctypes.byref(inp), None) == 0:
            gdiplus = gp
    except Exception:
        gdiplus = None

    _WIN32_API_CACHE = {
        "user32": user32,
        "gdi32": gdi32,
        "shell32": shell32,
        "kernel32": kernel32,
        "dwmapi": dwmapi,
        "shcore": shcore,
        "gdiplus": gdiplus,
        "gdip_token": gdip_token,
        "WNDPROC": WNDPROC,
        "WNDCLASSEXW": _WNDCLASSEXW,
        "NOTIFYICONDATAW": _NOTIFYICONDATAW,
        "PAINTSTRUCT": _PAINTSTRUCT,
        "TRACKMOUSEEVENT": _TRACKMOUSEEVENT,
        "MONITORINFO": _MONITORINFO,
    }
    return _WIN32_API_CACHE


def _argb(a: int, r: int, g: int, b: int) -> int:
    return ((int(a) & 0xFF) << 24) | ((int(r) & 0xFF) << 16) | ((int(g) & 0xFF) << 8) | (int(b) & 0xFF)


class _DarkTrayPopupMenu:
    """Custom Per-Monitor-V2 DPI-sharp dark-glass Win32 popup window replacing legacy white HMENU.

    - Zero external dependencies; uses Windows 11 DWM rounded corners + built-in GDI+ anti-aliasing.
    - Created on demand on right-click and destroyed immediately on dismiss (0 bytes idle RAM).
    - Reuses global cached Win32 struct bindings so repeated opens never fail or render hollow.
    """

    def __init__(
        self,
        *,
        hinstance,
        hicon: int,
        icon_path: Path | None = None,
        owner_hwnd: int = 0,
        on_command: Callable[[int], None],
    ) -> None:
        self._hinstance = hinstance
        self._hicon = int(hicon or 0)
        self._icon_path = Path(icon_path) if icon_path else default_icon_path()
        self._hdr_hicon: int = 0
        self._hdr_hicon_sz: int = 0
        self._bg_brush: int = 0
        self._owner_hwnd: int = int(owner_hwnd or 0)
        self._on_command = on_command
        self._hwnd: int = 0
        self._class_name = f"PolyOfficeTrayPopup_{os.getpid()}_{secrets.token_hex(4)}"
        self._registered = False
        self._wndproc_ref = None
        self._model: dict = build_tray_menu_items()
        self._row_rects: list[tuple[int, int, int, int, int]] = []
        self._hover_id: int = 0
        self._tracking_leave = False
        self._scale = 1.0
        self._width = 274
        self._height = 228
        self._pad_x = 8
        self._header_h = 54
        self._row_h = 36
        self._div_h = 11
        self._shown_at = 0.0
        self._refocused_once = False

    def _px(self, v: float) -> int:
        return max(1, int(round(v * self._scale)))

    def _ensure_header_icon(self, desired_sz: int) -> int:
        if os.name != "nt":
            return 0
        if self._hdr_hicon and self._hdr_hicon_sz == desired_sz:
            return self._hdr_hicon
        api = _get_win32_tray_api()
        u32 = api["user32"]
        if self._hdr_hicon:
            try:
                u32.DestroyIcon(self._hdr_hicon)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._hdr_hicon = 0
            self._hdr_hicon_sz = 0
        if self._icon_path and self._icon_path.is_file():
            try:
                loaded = int(u32.LoadImageW(None, str(self._icon_path), _IMAGE_ICON, desired_sz, desired_sz, _LR_LOADFROMFILE) or 0)
                if loaded:
                    self._hdr_hicon = loaded
                    self._hdr_hicon_sz = desired_sz
                    return loaded
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self._hicon

    def close(self) -> None:
        if os.name != "nt" or not self._hwnd:
            return
        try:
            api = _get_win32_tray_api()
            api["user32"].DestroyWindow(self._hwnd)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        self._hwnd = 0

    def cleanup_class(self) -> None:
        self.close()
        if os.name != "nt":
            return
        api = _get_win32_tray_api()
        if self._hdr_hicon:
            try:
                api["user32"].DestroyIcon(self._hdr_hicon)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._hdr_hicon = 0
        if self._registered:
            try:
                api["user32"].UnregisterClassW(self._class_name, self._hinstance)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._registered = False
        if self._bg_brush:
            try:
                api["gdi32"].DeleteObject(self._bg_brush)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._bg_brush = 0

    def _hit_test(self, mx: int, my: int) -> int:
        for cid, l, t, r, b in self._row_rects:
            if l <= mx <= r and t <= my <= b:
                return cid
        return 0

    def _selectable_ids(self) -> list[int]:
        return [cid for cid, *_ in self._row_rects]

    def _paint(self, hwnd_val: int) -> None:
        import ctypes
        from ctypes import wintypes

        api = _get_win32_tray_api()
        user32 = api["user32"]
        gdi32 = api["gdi32"]
        gp = api["gdiplus"]
        px = self._px
        width, height = self._width, self._height
        pad_x, header_h, row_h, div_h = self._pad_x, self._header_h, self._row_h, self._div_h

        ps = api["PAINTSTRUCT"]()
        hdc = user32.BeginPaint(hwnd_val, ctypes.byref(ps))
        if not hdc:
            return
        mem_dc = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, width, height)
        old_bmp = gdi32.SelectObject(mem_dc, bmp)
        try:
            c_bg = _rgb(11, 17, 30)
            c_hdr_bg = _rgb(15, 23, 40)
            c_div = _rgb(28, 40, 62)
            c_hover = _rgb(24, 37, 59)
            c_dhover = _rgb(48, 20, 32)
            c_text_hi = _rgb(241, 245, 249)
            c_text = _rgb(203, 213, 225)
            c_muted = _rgb(138, 156, 184)
            c_danger = _rgb(251, 113, 133)
            is_busy = bool(self._model.get("busy"))
            c_dot = _rgb(56, 189, 248) if is_busy else _rgb(52, 211, 153)

            br_bg = gdi32.CreateSolidBrush(c_bg)
            br_hdr = gdi32.CreateSolidBrush(c_hdr_bg)
            br_div = gdi32.CreateSolidBrush(c_div)
            br_hover = gdi32.CreateSolidBrush(c_hover)
            br_dhover = gdi32.CreateSolidBrush(c_dhover)
            br_dot = gdi32.CreateSolidBrush(c_dot)
            br_ton = gdi32.CreateSolidBrush(_rgb(16, 185, 129))
            br_toff = gdi32.CreateSolidBrush(_rgb(51, 65, 85))
            br_kon = gdi32.CreateSolidBrush(_rgb(255, 255, 255))
            br_koff = gdi32.CreateSolidBrush(_rgb(186, 198, 216))
            null_pen = gdi32.GetStockObject(_NULL_PEN)

            f_title = gdi32.CreateFontW(-px(13.5), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, _CLEARTYPE_QUALITY, 0, "Segoe UI")
            f_sub = gdi32.CreateFontW(-px(11), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, _CLEARTYPE_QUALITY, 0, "Segoe UI")
            f_primary = gdi32.CreateFontW(-px(13), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, _CLEARTYPE_QUALITY, 0, "Segoe UI")
            f_item = gdi32.CreateFontW(-px(12.5), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, _CLEARTYPE_QUALITY, 0, "Segoe UI")

            gp_gfx = ctypes.c_void_p(0)
            if gp is not None:
                try:
                    if gp.GdipCreateFromHDC(mem_dc, ctypes.byref(gp_gfx)) == 0 and gp_gfx.value:
                        gp.GdipSetSmoothingMode(gp_gfx, 4)  # SmoothingModeAntiAlias
                except Exception:
                    gp_gfx = ctypes.c_void_p(0)

            def _aa_round_rect(l: int, t: int, r: int, b: int, rad: int, argb_col: int, fallback_br) -> None:
                if gp is not None and gp_gfx.value:
                    path = ctypes.c_void_p(0)
                    br = ctypes.c_void_p(0)
                    try:
                        d = float(max(2, min(rad * 2, r - l, b - t)))
                        if gp.GdipCreatePath(0, ctypes.byref(path)) == 0 and gp.GdipCreateSolidFill(argb_col, ctypes.byref(br)) == 0:
                            gp.GdipAddPathArc(path, float(l), float(t), d, d, 180.0, 90.0)
                            gp.GdipAddPathArc(path, float(r) - d, float(t), d, d, 270.0, 90.0)
                            gp.GdipAddPathArc(path, float(r) - d, float(b) - d, d, d, 0.0, 90.0)
                            gp.GdipAddPathArc(path, float(l), float(b) - d, d, d, 90.0, 90.0)
                            gp.GdipClosePathFigure(path)
                            gp.GdipFillPath(gp_gfx, br, path)
                            return
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                    finally:
                        if path.value:
                            gp.GdipDeletePath(path)
                        if br.value:
                            gp.GdipDeleteBrush(br)
                old_p = gdi32.SelectObject(mem_dc, null_pen)
                old_b = gdi32.SelectObject(mem_dc, fallback_br)
                gdi32.RoundRect(mem_dc, l, t, r, b, rad * 2, rad * 2)
                gdi32.SelectObject(mem_dc, old_b)
                gdi32.SelectObject(mem_dc, old_p)

            def _aa_circle(cx: float, cy: float, diam: float, argb_col: int, fallback_br) -> None:
                if gp is not None and gp_gfx.value:
                    br = ctypes.c_void_p(0)
                    try:
                        if gp.GdipCreateSolidFill(argb_col, ctypes.byref(br)) == 0:
                            gp.GdipFillEllipse(gp_gfx, br, float(cx), float(cy), float(diam), float(diam))
                            return
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                    finally:
                        if br.value:
                            gp.GdipDeleteBrush(br)
                old_p = gdi32.SelectObject(mem_dc, null_pen)
                old_b = gdi32.SelectObject(mem_dc, fallback_br)
                gdi32.Ellipse(mem_dc, int(round(cx)), int(round(cy)), int(round(cx + diam)), int(round(cy + diam)))
                gdi32.SelectObject(mem_dc, old_b)
                gdi32.SelectObject(mem_dc, old_p)

            try:
                rc_all = wintypes.RECT(0, 0, width, height)
                user32.FillRect(mem_dc, ctypes.byref(rc_all), br_bg)

                # Elevated header band
                rc_hdr = wintypes.RECT(0, 0, width, header_h - px(1))
                user32.FillRect(mem_dc, ctypes.byref(rc_hdr), br_hdr)
                rc_hdr_sep = wintypes.RECT(0, header_h - px(1), width, header_h)
                user32.FillRect(mem_dc, ctypes.byref(rc_hdr_sep), br_div)

                # Razor-sharp DPI-matched transparent PolyOffice icon inside header
                ico_sz = px(24)
                ico_x = px(14)
                ico_y = (header_h - ico_sz) // 2
                hdr_ico = self._ensure_header_icon(ico_sz)
                if hdr_ico:
                    user32.DrawIconEx(mem_dc, ico_x, ico_y, hdr_ico, ico_sz, ico_sz, 0, None, _DI_NORMAL)

                gdi32.SetBkMode(mem_dc, _TRANSPARENT)
                text_x = ico_x + ico_sz + px(11)

                old_f = gdi32.SelectObject(mem_dc, f_title)
                gdi32.SetTextColor(mem_dc, c_text_hi)
                rc_t = wintypes.RECT(text_x, px(10), width - px(12), px(29))
                user32.DrawTextW(mem_dc, self._model["title"], -1, ctypes.byref(rc_t), _DT_LEFT | _DT_VCENTER | _DT_SINGLELINE)

                # Smooth anti-aliased status dot + subtitle
                dot_sz = float(px(7))
                dot_y = float(px(33.5))
                _aa_circle(float(text_x), dot_y, dot_sz, _argb(255, 56, 189, 248) if is_busy else _argb(255, 52, 211, 153), br_dot)

                gdi32.SelectObject(mem_dc, f_sub)
                gdi32.SetTextColor(mem_dc, c_muted)
                rc_s = wintypes.RECT(text_x + px(13), px(28), width - px(12), px(46))
                user32.DrawTextW(mem_dc, self._model["subtitle"], -1, ctypes.byref(rc_s), _DT_LEFT | _DT_VCENTER | _DT_SINGLELINE | _DT_END_ELLIPSIS)

                # Rows & dividers
                cur_y = header_h
                rad = px(7)
                for item in self._model["items"]:
                    kind = item["kind"]
                    if kind == "divider":
                        dy = cur_y + (div_h // 2)
                        rc_d = wintypes.RECT(px(12), dy, width - px(12), dy + 1)
                        user32.FillRect(mem_dc, ctypes.byref(rc_d), br_div)
                        cur_y += div_h
                        continue

                    cid = int(item["id"])
                    hovered = cid == self._hover_id
                    rl, rt, rr, rb = pad_x, cur_y + px(2), width - pad_x, cur_y + row_h - px(2)
                    if hovered:
                        _aa_round_rect(
                            rl, rt, rr, rb, rad,
                            _argb(255, 48, 20, 32) if kind == "danger" else _argb(255, 24, 37, 59),
                            br_dhover if kind == "danger" else br_hover,
                        )

                    if kind == "primary":
                        gdi32.SelectObject(mem_dc, f_primary)
                        gdi32.SetTextColor(mem_dc, c_text_hi)
                    elif kind == "danger":
                        gdi32.SelectObject(mem_dc, f_item)
                        gdi32.SetTextColor(mem_dc, c_danger)
                    else:
                        gdi32.SelectObject(mem_dc, f_item)
                        gdi32.SetTextColor(mem_dc, c_text_hi if hovered else c_text)

                    right_pad = px(54) if kind == "toggle" else px(14)
                    rc_lbl = wintypes.RECT(rl + px(10), rt, rr - right_pad, rb)
                    user32.DrawTextW(mem_dc, item["label"], -1, ctypes.byref(rc_lbl), _DT_LEFT | _DT_VCENTER | _DT_SINGLELINE | _DT_END_ELLIPSIS)

                    if kind == "primary":
                        gdi32.SelectObject(mem_dc, f_sub)
                        gdi32.SetTextColor(mem_dc, c_dot if hovered else c_muted)
                        rc_arr = wintypes.RECT(rr - px(28), rt, rr - px(10), rb)
                        user32.DrawTextW(mem_dc, "↗", -1, ctypes.byref(rc_arr), _DT_RIGHT | _DT_VCENTER | _DT_SINGLELINE)
                    elif kind == "toggle":
                        checked = bool(item.get("checked"))
                        sw_w, sw_h = px(34), px(18)
                        sw_r = rr - px(10)
                        sw_l = sw_r - sw_w
                        sw_t = rt + ((rb - rt) - sw_h) // 2
                        sw_b = sw_t + sw_h
                        _aa_round_rect(
                            sw_l, sw_t, sw_r, sw_b, sw_h // 2,
                            _argb(255, 16, 185, 129) if checked else _argb(255, 51, 65, 85),
                            br_ton if checked else br_toff,
                        )
                        knob_pad = max(2.0, 2.5 * self._scale)
                        knob_d = float(sw_h) - (knob_pad * 2.0)
                        kx = (float(sw_r) - knob_pad - knob_d) if checked else (float(sw_l) + knob_pad)
                        ky = float(sw_t) + knob_pad
                        _aa_circle(
                            kx, ky, knob_d,
                            _argb(255, 255, 255, 255) if checked else _argb(255, 196, 208, 224),
                            br_kon if checked else br_koff,
                        )

                    cur_y += row_h

                gdi32.SelectObject(mem_dc, old_f)
                gdi32.BitBlt(hdc, 0, 0, width, height, mem_dc, 0, 0, 0x00CC0020)  # SRCCOPY
            finally:
                if gp is not None and gp_gfx.value:
                    gp.GdipDeleteGraphics(gp_gfx)
                for obj in (br_bg, br_hdr, br_div, br_hover, br_dhover, br_dot, br_ton, br_toff, br_kon, br_koff, f_title, f_sub, f_primary, f_item):
                    if obj:
                        gdi32.DeleteObject(obj)
        finally:
            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem_dc)
            user32.EndPaint(hwnd_val, ctypes.byref(ps))

    def _ensure_registered(self) -> bool:
        if self._registered:
            return True
        import ctypes
        from ctypes import wintypes

        api = _get_win32_tray_api()
        user32 = api["user32"]
        gdi32 = api["gdi32"]
        WNDPROC = api["WNDPROC"]
        WNDCLASSEXW = api["WNDCLASSEXW"]
        TRACKMOUSEEVENT = api["TRACKMOUSEEVENT"]

        def _popup_wndproc(hwnd_val, msg, wparam, lparam):
            try:
                if msg == _WM_ERASEBKGND:
                    return 1
                if msg == _WM_PAINT:
                    self._paint(hwnd_val)
                    return 0
                if msg == _WM_SETCURSOR:
                    cur = _IDC_HAND if self._hover_id else _IDC_ARROW
                    hcur = user32.LoadCursorW(None, ctypes.cast(cur, wintypes.LPCWSTR))
                    if hcur:
                        user32.SetCursor(hcur)
                        return 1
                if msg == _WM_MOUSEMOVE:
                    mx = ctypes.c_short(int(lparam) & 0xFFFF).value
                    my = ctypes.c_short((int(lparam) >> 16) & 0xFFFF).value
                    if not self._tracking_leave:
                        tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), _TME_LEAVE, hwnd_val, 0)
                        user32.TrackMouseEvent(ctypes.byref(tme))
                        self._tracking_leave = True
                    nh = self._hit_test(mx, my)
                    if nh != self._hover_id:
                        self._hover_id = nh
                        user32.InvalidateRect(hwnd_val, None, False)
                    return 0
                if msg == _WM_MOUSELEAVE:
                    self._tracking_leave = False
                    if self._hover_id != 0:
                        self._hover_id = 0
                        user32.InvalidateRect(hwnd_val, None, False)
                    return 0
                if msg == _WM_LBUTTONUP:
                    mx = ctypes.c_short(int(lparam) & 0xFFFF).value
                    my = ctypes.c_short((int(lparam) >> 16) & 0xFFFF).value
                    cid = self._hit_test(mx, my)
                    user32.DestroyWindow(hwnd_val)
                    if cid:
                        self._on_command(cid)
                    return 0
                if msg == _WM_KEYDOWN:
                    vk = int(wparam) & 0xFFFF
                    if vk == _VK_ESCAPE:
                        user32.DestroyWindow(hwnd_val)
                        return 0
                    ids = self._selectable_ids()
                    if vk in (_VK_UP, _VK_DOWN) and ids:
                        if self._hover_id not in ids:
                            self._hover_id = ids[0] if vk == _VK_DOWN else ids[-1]
                        else:
                            idx = ids.index(self._hover_id)
                            self._hover_id = ids[(idx + (1 if vk == _VK_DOWN else -1)) % len(ids)]
                        user32.InvalidateRect(hwnd_val, None, False)
                        return 0
                    if vk == _VK_RETURN and self._hover_id:
                        cid = self._hover_id
                        user32.DestroyWindow(hwnd_val)
                        self._on_command(cid)
                        return 0
                if msg == _WM_ACTIVATE:
                    if (int(wparam) & 0xFFFF) == 0:
                        # Guard against Windows 11 NotifyIconOverflowWindow focus bounce on initial open
                        if not self._refocused_once and (time.monotonic() - self._shown_at) < 0.18:
                            self._refocused_once = True
                            user32.SetForegroundWindow(hwnd_val)
                            return 0
                        user32.DestroyWindow(hwnd_val)
                    return 0
                if msg == _WM_DESTROY:
                    if self._hwnd == hwnd_val:
                        self._hwnd = 0
                    return 0
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            return user32.DefWindowProcW(hwnd_val, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_popup_wndproc)
        self._bg_brush = int(gdi32.CreateSolidBrush(_rgb(11, 17, 30)) or 0)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = _CS_DROPSHADOW
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = self._hinstance
        wc.hbrBackground = self._bg_brush
        wc.lpszClassName = self._class_name
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            return False
        self._registered = True
        return True

    def show(self, cursor_x: int, cursor_y: int, *, settings: dict | None = None, active_work: dict | None = None) -> int:
        if os.name != "nt":
            return 0
        import ctypes
        from ctypes import wintypes

        _enable_dpi_awareness()
        api = _get_win32_tray_api()
        user32 = api["user32"]
        gdi32 = api["gdi32"]
        dwmapi = api["dwmapi"]
        shcore = api["shcore"]

        self.close()
        if not self._ensure_registered():
            return 0

        self._model = build_tray_menu_items(settings, active_work)
        self._hover_id = 0
        self._tracking_leave = False
        self._refocused_once = False

        # Detect true Per-Monitor DPI at cursor location
        pt = wintypes.POINT(int(cursor_x), int(cursor_y))
        hmon = user32.MonitorFromPoint(pt, _MONITOR_DEFAULTTONEAREST)
        dpi = 96
        if shcore is not None and hmon:
            try:
                dx = wintypes.UINT(0)
                dy = wintypes.UINT(0)
                if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0 and dx.value >= 96:
                    dpi = int(dx.value)
            except Exception:
                dpi = 96
        if dpi <= 96:
            try:
                hdc_scr = user32.GetDC(None)
                if hdc_scr:
                    dpi = max(96, int(gdi32.GetDeviceCaps(hdc_scr, 88) or 96))
                    user32.ReleaseDC(None, hdc_scr)
            except Exception:
                dpi = 96
        self._scale = dpi / 96.0
        px = self._px

        # Compute exact DPI-scaled layout geometry on `self` (read directly by `_paint`)
        self._pad_x = px(8)
        self._width = px(274)
        self._header_h = px(56)
        self._row_h = px(36)
        self._div_h = px(11)
        pad_b = px(8)
        y = self._header_h
        row_rects: list[tuple[int, int, int, int, int]] = []
        for item in self._model["items"]:
            if item["kind"] == "divider":
                y += self._div_h
            else:
                row_rects.append((int(item["id"]), self._pad_x, y, self._width - self._pad_x, y + self._row_h))
                y += self._row_h
        self._height = y + pad_b
        self._row_rects = row_rects

        mi = api["MONITORINFO"]()
        mi.cbSize = ctypes.sizeof(mi)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            wl, wt, wr, wb = int(mi.rcWork.left), int(mi.rcWork.top), int(mi.rcWork.right), int(mi.rcWork.bottom)
        else:
            wl, wt, wr, wb = 0, 0, 1920, 1040

        margin = px(10)
        x = int(cursor_x) - (self._width // 2)
        py = int(cursor_y) - self._height - px(10)
        if py < wt + margin:
            py = int(cursor_y) + px(12)
        x = max(wl + margin, min(wr - self._width - margin, x))
        py = max(wt + margin, min(wb - self._height - margin, py))

        # KB135788: foreground owner tray window before showing popup so focus transfers reliably
        if self._owner_hwnd:
            try:
                user32.SetForegroundWindow(self._owner_hwnd)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        hwnd = int(
            user32.CreateWindowExW(
                _WS_EX_TOPMOST | _WS_EX_TOOLWINDOW,
                self._class_name,
                "PolyOfficeMenu",
                _WS_POPUP | _WS_CLIPSIBLINGS,
                x,
                py,
                self._width,
                self._height,
                None,
                None,
                self._hinstance,
                None,
            )
            or 0
        )
        if not hwnd:
            return 0
        self._hwnd = hwnd
        self._shown_at = time.monotonic()

        # Windows 11 native rounded corners + crisp dark border
        if dwmapi is not None:
            try:
                v_dark = ctypes.c_int(1)
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(v_dark), ctypes.sizeof(v_dark))
                v_round = ctypes.c_int(_DWMWCP_ROUND)
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(v_round), ctypes.sizeof(v_round))
                v_border = ctypes.c_int(_rgb(38, 54, 82))
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_BORDER_COLOR, ctypes.byref(v_border), ctypes.sizeof(v_border))
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        user32.SetWindowPos(hwnd, ctypes.c_void_p(-1), x, py, self._width, self._height, 0x0040)  # HWND_TOPMOST | SWP_SHOWWINDOW
        user32.ShowWindow(hwnd, _SW_SHOW)
        user32.SetForegroundWindow(hwnd)
        user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0100 | 0x0400)  # RDW_INVALIDATE | RDW_UPDATENOW | RDW_FRAME
        return hwnd


class WindowsSystemTray:
    """Native Win32 Shell_NotifyIconW tray controller with custom dark-glass menu and zero idle CPU."""

    def __init__(
        self,
        *,
        tooltip: str = "PolyOffice Studio",
        icon_path: Path | None = None,
        on_open: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        get_settings: Callable[[], dict] | None = None,
        get_active_work: Callable[[], dict] | None = None,
        on_toggle_close_to_tray: Callable[[], None] | None = None,
        on_toggle_startup: Callable[[], None] | None = None,
    ) -> None:
        self.tooltip = str(tooltip or "PolyOffice Studio")[:127]
        self.icon_path = Path(icon_path) if icon_path else default_icon_path()
        self.on_open = on_open
        self.on_quit = on_quit
        self.get_settings = get_settings
        self.get_active_work = get_active_work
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

    def show_notification(self, title: str, message: str) -> bool:
        """Show a native Windows PolyOffice Studio tray notification (clicking opens & focuses PolyOffice)."""
        if os.name != "nt" or not self._active or not self._hwnd:
            return False
        try:
            import ctypes

            api = _get_win32_tray_api()
            nid = api["NOTIFYICONDATAW"]()
            nid.cbSize = ctypes.sizeof(nid)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = _NIF_INFO | _NIF_ICON
            nid.hIcon = self._hicon
            nid.hBalloonIcon = self._hicon
            nid.szInfoTitle = (str(title or "PolyOffice Studio").strip() or "PolyOffice Studio")[:63]
            nid.szInfo = (str(message or "").strip() or "Görev tamamlandı.")[:255]
            nid.dwInfoFlags = _NIIF_USER | _NIIF_NOSOUND
            return bool(api["shell32"].Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(nid)))
        except Exception:
            return False

    def stop(self) -> None:
        self._stopped.set()
        if os.name == "nt" and self._hwnd:
            try:
                import ctypes
                from ctypes import wintypes

                u32 = ctypes.windll.user32
                u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                u32.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if self._thread is not None and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=2.5)
        self._active = False

    def _run_loop(self) -> None:
        import ctypes
        from ctypes import wintypes

        _enable_dpi_awareness()
        api = _get_win32_tray_api()
        user32 = api["user32"]
        shell32 = api["shell32"]
        kernel32 = api["kernel32"]
        WNDPROC = api["WNDPROC"]
        _WNDCLASSEXW = api["WNDCLASSEXW"]
        _NOTIFYICONDATAW = api["NOTIFYICONDATAW"]

        wm_taskbar_created = int(user32.RegisterWindowMessageW("TaskbarCreated"))
        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"PolyOfficeTray_{os.getpid()}_{secrets.token_hex(4)}"

        hicon = 0
        own_icon = False
        if self.icon_path.is_file():
            try:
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

        def _dispatch_cmd(cmd: int) -> None:
            if cmd == _CMD_OPEN:
                _fire_async(self.on_open)
            elif cmd == _CMD_TOGGLE_TRAY:
                _fire_async(self.on_toggle_close_to_tray)
            elif cmd == _CMD_TOGGLE_STARTUP:
                _fire_async(self.on_toggle_startup)
            elif cmd == _CMD_QUIT:
                _fire_async(self.on_quit)

        popup_menu = _DarkTrayPopupMenu(
            hinstance=hinstance,
            hicon=hicon,
            icon_path=self.icon_path,
            on_command=_dispatch_cmd,
        )
        last_menu_ts = [0.0]

        def _show_menu(hwnd_val: int) -> None:
            now_m = time.monotonic()
            if (now_m - last_menu_ts[0]) < 0.08:
                return
            last_menu_ts[0] = now_m
            popup_menu._owner_hwnd = hwnd_val
            st = {}
            if self.get_settings is not None:
                try:
                    st = self.get_settings() or {}
                except Exception:
                    st = {}
            aw = {}
            if self.get_active_work is not None:
                try:
                    aw = self.get_active_work() or {}
                except Exception:
                    aw = {}
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            if popup_menu.show(pt.x, pt.y, settings=st, active_work=aw):
                return
            # Safe fallback only if custom popup creation unexpectedly fails
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            try:
                tray_flags = _MF_STRING | (_MF_CHECKED if st.get("close_to_tray", True) else 0)
                start_flags = _MF_STRING | (_MF_CHECKED if st.get("start_with_windows", False) else 0)
                user32.AppendMenuW(hmenu, _MF_STRING, _CMD_OPEN, "PolyOffice'i Aç")
                user32.SetMenuDefaultItem(hmenu, _CMD_OPEN, 0)
                user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, tray_flags, _CMD_TOGGLE_TRAY, "Kapatınca Tepsiye Küçült")
                user32.AppendMenuW(hmenu, start_flags, _CMD_TOGGLE_STARTUP, "Windows ile Başlat")
                user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, _MF_STRING, _CMD_QUIT, "Çıkış (Tamamen Kapat)")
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
                _dispatch_cmd(cmd)
            finally:
                user32.DestroyMenu(hmenu)

        def _wnd_proc(hwnd_val, msg, wparam, lparam):
            try:
                if msg == _WM_TRAYICON:
                    ev_code = int(lparam) & 0xFFFF
                    if ev_code in (_WM_LBUTTONUP, _WM_LBUTTONDBLCLK, _NIN_BALLOONUSERCLICK):
                        popup_menu.close()
                        _fire_async(self.on_open)
                        return 0
                    if ev_code == _WM_RBUTTONUP:
                        _show_menu(hwnd_val)
                        return 0
                elif wm_taskbar_created and msg == wm_taskbar_created:
                    nid = _make_nid(hwnd_val)
                    shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))
                    return 0
                elif msg == _WM_CLOSE:
                    popup_menu.close()
                    nid = _make_nid(hwnd_val)
                    shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(nid))
                    user32.DestroyWindow(hwnd_val)
                    return 0
                elif msg == _WM_DESTROY:
                    popup_menu.close()
                    user32.PostQuitMessage(0)
                    return 0
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        else:
            user32.DestroyWindow(hwnd)

        popup_menu.cleanup_class()
        if own_icon and hicon:
            try:
                user32.DestroyIcon(hicon)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        try:
            user32.UnregisterClassW(class_name, hinstance)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                return {"ok": True, "action": "focused"}

            if self._win_ctrl is not None:
                try:
                    self._win_ctrl.stop()
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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

    def notify(self, title: str, message: str) -> dict:
        """Show a native PolyOffice Studio tray notification that opens & focuses the app on click."""
        shown = bool(self._tray is not None and self._tray.active and self._tray.show_notification(title, message))
        return {"ok": True, "shown": shown}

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
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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

    def _active_work_summary(self) -> dict:
        fn = getattr(self.server.backend, "active_work_summary", None)
        if callable(fn):
            try:
                res = fn()
                if isinstance(res, dict):
                    return res
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        # Fallback introspection of cancel maps on StudioBackend
        bk = self.server.backend
        try:
            with bk._lock:
                cnt = (
                    len(getattr(bk, "chat_cancels", {}) or {})
                    + len(getattr(bk, "job_cancels", {}) or {})
                    + len(getattr(bk, "plan_cancels", {}) or {})
                    + len(getattr(bk, "observer_cancels", {}) or {})
                )
            return {"active_count": cnt}
        except Exception:
            return {"active_count": 0}

    def _trim_idle_resources(self) -> None:
        """Close ONLY idle warm CLI workers and trim working set — NEVER interrupt active AI jobs!"""
        active_cnt = int((self._active_work_summary() or {}).get("active_count", 0) or 0)
        for _ad in getattr(self.server.backend.registry, "adapters", {}).values():
            fn = getattr(_ad, "close_warm_sessions", None)
            if callable(fn):
                try:
                    fn(only_idle=True)
                except TypeError:
                    if active_cnt == 0:
                        try:
                            fn()
                        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if active_cnt == 0:
            trim_process_working_set()
            self._trimmed_idle = True

    def run_until_quit(self) -> None:
        """Main desktop lifecycle loop: tray + window supervision + background-work-safe idle trim."""
        self.server.backend.desktop_host = self
        if os.name == "nt":
            self._tray = WindowsSystemTray(
                tooltip="PolyOffice Studio",
                on_open=self.show_window,
                on_quit=self.request_quit,
                get_settings=self.server.backend.desktop_settings.load,
                get_active_work=self._active_work_summary,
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
                        active_cnt = int((self._active_work_summary() or {}).get("active_count", 0) or 0)
                        if not (cfg.get("close_to_tray", True) and tray_ok) and active_cnt == 0:
                            break
                        self._trim_idle_resources()
                elif not self._trimmed_idle:
                    # Deferred trim once background AI jobs finish cleanly while hidden in tray
                    active_cnt = int((self._active_work_summary() or {}).get("active_count", 0) or 0)
                    if active_cnt == 0:
                        cfg = self.server.backend.desktop_settings.load()
                        tray_ok = self._tray is not None and self._tray.active
                        if not (cfg.get("close_to_tray", True) and tray_ok):
                            break
                        self._trim_idle_resources()
                self._quit_ev.wait(0.45)
        except KeyboardInterrupt:
            pass
        finally:
            if self._win_ctrl is not None:
                try:
                    self._win_ctrl.stop()
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            if self._tray is not None:
                self._tray.stop()
            self.server.backend.desktop_host = None
