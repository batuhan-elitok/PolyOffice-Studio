"""Desktop Chromium App Window Launcher & Token-Scrubbed Startup Error Diagnostics.

Extracted cleanly from `polyoffice.web_server` to keep launcher / OS windowing concerns
modular while preserving exact symbol re-exports in `web_server.py`.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable
import webbrowser

_TOKEN_SCRUB_RE = re.compile(r"(?i)([?&](?:token|pair|launch)=|token=|pair=|launch=)[^&\s\"']+")


def _scrub_startup_secret(text: str) -> str:
    return _TOKEN_SCRUB_RE.sub(r"\1[REDACTED]", str(text or ""))


def _find_chromium_app_browser() -> str | None:
    """Prefer Chrome (zero Edge Copilot/Compose popups) and fall back cleanly to Edge."""
    if os.name == "nt":
        candidates = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        )
        for p in candidates:
            if p.is_file():
                return str(p)
    for name in ("google-chrome", "chromium", "chromium-browser", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _suppress_edge_compose_prefs(profile_dir: Path) -> None:
    """Disable Microsoft Edge's built-in Compose/Copilot blue-pencil bubble in the isolated app profile."""
    try:
        def_dir = profile_dir / "Default"
        def_dir.mkdir(parents=True, exist_ok=True)
        pref_path = def_dir / "Preferences"
        prefs: dict = {}
        if pref_path.is_file():
            try:
                prefs = json.loads(pref_path.read_text(encoding="utf-8", errors="ignore"))
                if not isinstance(prefs, dict):
                    prefs = {}
            except ValueError:
                prefs = {}
        prefs.setdefault("edge_compose", {})["enabled"] = False
        prefs.setdefault("compose", {})["proactive_nudge_enabled"] = False
        prefs.setdefault("browser", {})["show_hub_apps_tower"] = False
        prefs.setdefault("edge", {})["text_prediction_enabled"] = False
        prefs.setdefault("edge", {})["mini_menu_enabled"] = False
        pref_path.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def launch_desktop_window(url: str, data_dir: Path, *, disable_gpu: bool = False) -> subprocess.Popen | None:
    """Open PolyOffice Studio in a clean, maximized standalone desktop app window (no Edge Compose popups)."""
    browser = _find_chromium_app_browser()
    if browser:
        profile_dir = data_dir / "studio-app-profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        is_edge = Path(browser).name.lower().startswith("msedge")
        if is_edge:
            _suppress_edge_compose_prefs(profile_dir)
        env_disable_gpu = str(os.environ.get("POLYOFFICE_DISABLE_GPU", "")).strip().lower() in ("1", "true", "yes", "on")
        args = [
            browser,
            f"--app={url}",
            "--start-maximized",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-features=msEdgeCompose,msComposeTextArea,msEdgeTextPrediction,msEdgeMiniMenu,msEdgeSidebarV2,msEdgeHoverCard,ComposeProactiveNudge",
        ]
        if disable_gpu or env_disable_gpu:
            args.extend(["--disable-gpu", "--disable-gpu-compositing"])
        kwargs: dict = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 3  # SW_MAXIMIZE
            kwargs["startupinfo"] = si
        try:
            return subprocess.Popen(args, **kwargs)
        except OSError:
            pass
    webbrowser.open(url)
    return None


def _report_startup_error(base: Path | None, title: str, message: str) -> None:
    """Persist token-scrubbed startup diagnostics and alert the user if running windowless (pythonw.exe)."""
    clean_msg = _scrub_startup_secret(message)
    log_path: Path | None = None
    if base is not None:
        try:
            base.mkdir(parents=True, exist_ok=True)
            log_path = base / "startup_error.log"
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{ts}] {title}: {clean_msg}\n")
        except OSError:
            log_path = None
    if sys.stderr is not None:
        try:
            print(f"{title}: {clean_msg}", file=sys.stderr, flush=True)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
    elif os.name == "nt":
        # Windowless launch (BASLAT.vbs / pythonw.exe): surface actionable error instead of vanishing silently
        try:
            import ctypes

            shown = clean_msg
            if log_path is not None:
                shown += f"\n\nGünlük dosyası:\n{log_path}"
            ctypes.windll.user32.MessageBoxW(0, shown[:1200], f"PolyOffice Studio — {title}", 0x10)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)


# ---- Windows Frameless Soft Window Chrome Controller (Zero Extra Dependencies) ----

_GWL_STYLE = -16
_WS_MAXIMIZEBOX = 0x00010000
_WS_MINIMIZEBOX = 0x00020000
_WS_THICKFRAME = 0x00040000
_WS_SYSMENU = 0x00080000
_WS_CAPTION = 0x00C00000
_SW_MAXIMIZE = 3
_SW_MINIMIZE = 6
_SW_RESTORE = 9
_SWP_NOSIZE = 0x0001
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_WM_CLOSE = 0x0010
_WM_SETICON = 0x0080
_ICON_SMALL = 0
_ICON_BIG = 1
_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x0010
_SM_CXICON = 11
_SM_CYICON = 12
_SM_CXSMICON = 49
_SM_CYSMICON = 50
_WM_SYSCOMMAND = 0x0112
_SC_MOVE_CAPTION = 0xF012
_MONITOR_DEFAULTTONEAREST = 2
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWA_CAPTION_COLOR = 35
_DWMWCP_ROUND = 2


class DesktopWindowController:
    """Attach cleanly to the local Chromium `--app` window on Windows for frameless soft chrome.

    - Removes the duplicate OS titlebar (`WS_CAPTION`) while preserving soft Windows 11 rounded
      corners, edge resizing (when restored), and exact `rcWork` bounds (never covers taskbar).
    - Exposes safe minimize / toggle_maximize / move_by / close actions for the custom in-app
      window controls rendered in PolyOffice's own topbar.
    - Gracefully stays inactive (`attached = False`) on non-Windows, normal browser tabs, or if
      `POLYOFFICE_NATIVE_FRAME=1` is set.
    """

    def __init__(
        self,
        proc: subprocess.Popen | None = None,
        *,
        title_prefix: str = "PolyOffice Studio",
        on_attached: Callable[[dict], None] | None = None,
    ) -> None:
        self.proc = proc
        self.title_prefix = str(title_prefix or "PolyOffice Studio")
        self.on_attached = on_attached
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.hwnd: int = 0
        self.attached: bool = False
        self.maximized: bool = True
        self._restored_rect: tuple[int, int, int, int] | None = None
        self._thread: threading.Thread | None = None
        self._hicons: list[int] = []

    def status(self) -> dict:
        with self._lock:
            alive = bool(self.attached and self.hwnd and self._is_window_alive(self.hwnd))
            if not alive and self.attached:
                self.attached = False
                self.hwnd = 0
            is_max = bool(self.maximized)
            if alive and os.name == "nt":
                try:
                    import ctypes
                    is_max = bool(ctypes.windll.user32.IsZoomed(self.hwnd))
                    self.maximized = is_max
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            if not alive:
                return {"frameless": False, "maximized": False}
            return {
                "frameless": False,
                "native_snap": True,
                "drag_enabled": True,
                "maximized": is_max,
            }

    def stop(self) -> None:
        self._stop.set()
        if os.name == "nt" and self._hicons:
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                user32.DestroyIcon.argtypes = [wintypes.HICON]
                for hi in list(self._hicons):
                    if hi:
                        try:
                            user32.DestroyIcon(hi)
                        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._hicons.clear()

    def _apply_window_icon(self, hwnd: int) -> None:
        """Apply transparent `favicon.ico` directly to the Win32 window (taskbar & titlebar)."""
        if os.name != "nt" or not hwnd or self._hicons:
            return
        ico_path = Path(__file__).resolve().parent / "web_ui" / "favicon.ico"
        if not ico_path.is_file():
            return
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            user32.GetSystemMetrics.argtypes = [ctypes.c_int]
            user32.GetSystemMetrics.restype = ctypes.c_int

            sm_w = max(16, int(user32.GetSystemMetrics(_SM_CXSMICON) or 16))
            sm_h = max(16, int(user32.GetSystemMetrics(_SM_CYSMICON) or 16))
            big_w = max(32, int(user32.GetSystemMetrics(_SM_CXICON) or 32))
            big_h = max(32, int(user32.GetSystemMetrics(_SM_CYICON) or 32))

            h_small = int(user32.LoadImageW(None, str(ico_path), _IMAGE_ICON, sm_w, sm_h, _LR_LOADFROMFILE) or 0)
            h_big = int(user32.LoadImageW(None, str(ico_path), _IMAGE_ICON, big_w, big_h, _LR_LOADFROMFILE) or 0)
            if h_small:
                user32.SendMessageW(hwnd, _WM_SETICON, _ICON_SMALL, h_small)
                self._hicons.append(h_small)
            if h_big:
                user32.SendMessageW(hwnd, _WM_SETICON, _ICON_BIG, h_big)
                self._hicons.append(h_big)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def attach_async(self, *, timeout_s: float = 12.0) -> bool:
        if os.name != "nt":
            return False
        if str(os.environ.get("POLYOFFICE_NATIVE_FRAME", "")).strip().lower() in ("1", "true", "yes", "on"):
            return False
        if self.proc is None or not hasattr(self.proc, "pid"):
            return False
        self._thread = threading.Thread(
            target=self._attach_loop,
            args=(max(1.0, float(timeout_s)),),
            name="po-frameless-attach",
            daemon=True,
        )
        self._thread.start()
        return True

    @staticmethod
    def _is_window_alive(hwnd: int) -> bool:
        if os.name != "nt" or not hwnd:
            return False
        try:
            import ctypes

            return bool(ctypes.windll.user32.IsWindow(hwnd))
        except Exception:
            return False

    @staticmethod
    def _get_work_area(hwnd: int) -> tuple[int, int, int, int]:
        """Return `(left, top, width, height)` of the monitor work area (excludes Windows taskbar)."""
        import ctypes
        from ctypes import wintypes

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        hmon = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcWork
            return (int(r.left), int(r.top), max(640, int(r.right - r.left)), max(480, int(r.bottom - r.top)))
        w = max(800, int(user32.GetSystemMetrics(0)))
        h = max(600, int(user32.GetSystemMetrics(1)) - 48)
        return (0, 0, w, h)

    @staticmethod
    def _get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (int(rect.left), int(rect.top), max(320, int(rect.right - rect.left)), max(240, int(rect.bottom - rect.top)))
        return (80, 50, 1280, 820)

    def _find_app_hwnd(self) -> int:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        target_pid = int(getattr(self.proc, "pid", 0) or 0)
        prefix = self.title_prefix.lower()
        exact_pid_hits: list[int] = []
        title_hits: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            tlen = user32.GetWindowTextLengthW(hwnd)
            if tlen <= 0:
                return True
            tbuf = ctypes.create_unicode_buffer(tlen + 1)
            user32.GetWindowTextW(hwnd, tbuf, tlen + 1)
            title = tbuf.value.strip()
            if prefix not in title.lower():
                return True
            cbuf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cbuf, 128)
            if cbuf.value != "Chrome_WidgetWin_1":
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if target_pid and int(pid.value) == target_pid:
                exact_pid_hits.append(int(hwnd))
            else:
                title_hits.append(int(hwnd))
            return True

        user32.EnumWindows(_enum_cb, 0)
        if exact_pid_hits:
            return exact_pid_hits[0]
        if title_hits:
            return title_hits[0]
        return 0

    def _apply_frameless_style(self, hwnd: int, *, maximize: bool) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)

        # Apply transparent PolyOffice icon to both Win32 titlebar and Windows taskbar
        self._apply_window_icon(hwnd)

        # Apply Windows 11 dark titlebar color (#06080d) + rounded corners cleanly
        if dwmapi is not None:
            try:
                val_dark = ctypes.c_int(1)
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(val_dark), ctypes.sizeof(val_dark))
                val_col = ctypes.c_int(0x000D0806)  # BGR for #06080d
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_CAPTION_COLOR, ctypes.byref(val_col), ctypes.sizeof(val_col))
                val_round = ctypes.c_int(_DWMWCP_ROUND)
                dwmapi.DwmSetWindowAttribute(hwnd, _DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(val_round), ctypes.sizeof(val_round))
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

        # CRITICAL FOR WINDOWS 11 AERO SNAP:
        # Preserve WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX | WS_MINIMIZEBOX | WS_SYSMENU
        # so dragging to left/right screen edges (50/50 split), dragging down from maximized,
        # Win+Left/Right, Snap Layouts, and edge resizing all work 100% natively!
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_long.restype = ctypes.c_ssize_t
        style = int(get_long(hwnd, _GWL_STYLE))
        snap_flags = _WS_CAPTION | _WS_THICKFRAME | _WS_MAXIMIZEBOX | _WS_MINIMIZEBOX | _WS_SYSMENU
        if (style & snap_flags) != snap_flags:
            set_long(hwnd, _GWL_STYLE, ctypes.c_ssize_t(style | snap_flags))
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, _SWP_NOSIZE | 0x0002 | _SWP_NOZORDER | _SWP_FRAMECHANGED)

        if maximize:
            if not user32.IsZoomed(hwnd):
                user32.ShowWindow(hwnd, _SW_MAXIMIZE)
        else:
            if user32.IsZoomed(hwnd):
                user32.ShowWindow(hwnd, _SW_RESTORE)
            rx, ry, rw, rh = self._compute_restored_rect(hwnd)
            user32.SetWindowPos(hwnd, 0, rx, ry, rw, rh, _SWP_NOZORDER | _SWP_FRAMECHANGED)

    def _compute_restored_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        if self._restored_rect is not None:
            return self._restored_rect
        wx, wy, ww, wh = self._get_work_area(hwnd)
        rw = max(560, min(int(ww * 0.78), ww - 40))
        rh = max(500, min(int(wh * 0.84), wh - 30))
        rx = wx + max(0, (ww - rw) // 2)
        ry = wy + max(0, (wh - rh) // 2)
        self._restored_rect = (rx, ry, rw, rh)
        return self._restored_rect

    def _attach_loop(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while not self._stop.is_set() and time.monotonic() < deadline:
            # Note: On Windows, Chrome/Edge --app launcher processes often hand off to a sibling
            # browser process and exit with code 0 before the window appears — only abort on non-zero failure.
            if self.proc is not None:
                rc = self.proc.poll()
                if rc is not None and rc != 0:
                    return
            try:
                hwnd = self._find_app_hwnd()
            except Exception:
                hwnd = 0
            if hwnd:
                try:
                    with self._lock:
                        self.hwnd = hwnd
                        self._apply_frameless_style(hwnd, maximize=True)
                        self.attached = True
                        self.maximized = True
                        st = self.status()
                    if self.on_attached:
                        try:
                            self.on_attached(st)
                        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                    return
                except Exception:
                    return
            time.sleep(0.18)

    def handle_action(
        self,
        action: str,
        *,
        dx: int = 0,
        dy: int = 0,
        x: int | None = None,
        y: int | None = None,
        ratio_x: float | None = None,
    ) -> dict:
        act = str(action or "").strip().lower()
        if act == "status":
            return self.status()
        with self._lock:
            if not (self.attached and self.hwnd and self._is_window_alive(self.hwnd)):
                self.attached = False
                self.hwnd = 0
                return {"ok": False, "frameless": False, "maximized": False}
            import ctypes

            user32 = ctypes.windll.user32
            if act == "minimize":
                user32.ShowWindow(self.hwnd, _SW_MINIMIZE)
                return {"ok": True, **self.status()}
            if act == "toggle_maximize":
                if user32.IsZoomed(self.hwnd):
                    self.maximized = False
                    self._apply_frameless_style(self.hwnd, maximize=False)
                else:
                    self._restored_rect = self._get_window_rect(self.hwnd)
                    self.maximized = True
                    self._apply_frameless_style(self.hwnd, maximize=True)
                return {"ok": True, **self.status()}
            if act in ("snap_left", "snap_right"):
                if user32.IsZoomed(self.hwnd):
                    user32.ShowWindow(self.hwnd, _SW_RESTORE)
                self.maximized = False
                wx, wy, ww, wh = self._get_work_area(self.hwnd)
                half_w = max(480, ww // 2)
                sx = wx if act == "snap_left" else (wx + ww - half_w)
                user32.SetWindowPos(self.hwnd, 0, sx, wy, half_w, wh, _SWP_NOZORDER | _SWP_FRAMECHANGED)
                self._restored_rect = (sx, wy, half_w, wh)
                return {"ok": True, **self.status()}
            if act == "start_drag":
                # Native Windows unmaximize-under-cursor + WM_SYSCOMMAND(SC_MOVE|HTCAPTION)
                # Works from ANY thread (unlike ReleaseCapture) and triggers 100% native Aero Snap!
                if user32.IsZoomed(self.hwnd) or self.maximized:
                    self.maximized = False
                    if user32.IsZoomed(self.hwnd):
                        user32.ShowWindow(self.hwnd, _SW_RESTORE)
                    wx, wy, ww, wh = self._get_work_area(self.hwnd)
                    _, _, rw, rh = self._compute_restored_rect(self.hwnd)
                    r_x = max(0.12, min(0.88, float(ratio_x if ratio_x is not None else 0.5)))
                    cx_cur = int(x) if x is not None else (wx + ww // 2)
                    cy_cur = int(y) if y is not None else (wy + 24)
                    nx = max(wx, min(wx + ww - rw, int(cx_cur - rw * r_x)))
                    ny = max(wy, int(cy_cur - 22))
                    user32.SetWindowPos(self.hwnd, 0, nx, ny, rw, rh, _SWP_NOZORDER | _SWP_FRAMECHANGED)
                    self._restored_rect = (nx, ny, rw, rh)
                try:
                    user32.PostMessageW(self.hwnd, _WM_SYSCOMMAND, _SC_MOVE_CAPTION, 0)
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
                return {"ok": True, **self.status()}
            if act in ("move_by", "move_to"):
                if self.maximized:
                    self.maximized = False
                    self._apply_frameless_style(self.hwnd, maximize=False)
                    if x is not None and y is not None:
                        wx, wy, ww, _ = self._get_work_area(self.hwnd)
                        _, _, rw, rh = self._compute_restored_rect(self.hwnd)
                        r_x = max(0.12, min(0.88, float(ratio_x if ratio_x is not None else 0.5)))
                        nx = max(wx, min(wx + ww - rw, int(int(x) - rw * r_x)))
                        ny = max(wy, int(int(y) - 22))
                        user32.SetWindowPos(self.hwnd, 0, nx, ny, rw, rh, _SWP_NOZORDER | _SWP_FRAMECHANGED)
                        self._restored_rect = (nx, ny, rw, rh)
                        return {"ok": True, **self.status()}
                cx, cy, cw, ch = self._get_window_rect(self.hwnd)
                nx = int(x) if (act == "move_to" and x is not None) else (cx + int(dx))
                ny = int(y) if (act == "move_to" and y is not None) else (cy + int(dy))
                user32.SetWindowPos(self.hwnd, 0, nx, ny, 0, 0, _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE)
                self._restored_rect = (nx, ny, cw, ch)
                return {"ok": True, **self.status()}
            if act == "close":
                user32.PostMessageW(self.hwnd, _WM_CLOSE, 0, 0)
                return {"ok": True, "closing": True, "frameless": True, "maximized": self.maximized}
            raise ValueError(f"Geçersiz pencere işlemi: {act}")


# ---- Native Microsoft Edge WebView2 Runtime Detection & Optional pywebview Shell ----

def detect_webview2_runtime() -> dict:
    """Detect whether Windows Edge WebView2 Runtime and optional `pywebview` shell are available."""
    runtime_version = ""
    runtime_installed = False
    if os.name == "nt":
        roots = (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "EdgeWebView" / "Application",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "EdgeWebView" / "Application",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "EdgeWebView" / "Application",
        )
        ver_re = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
        for base in roots:
            try:
                if not base.is_dir():
                    continue
                versions = sorted(
                    [p.name for p in base.iterdir() if p.is_dir() and ver_re.match(p.name)],
                    key=lambda s: tuple(int(x) for x in s.split(".")),
                    reverse=True,
                )
                if versions:
                    runtime_installed = True
                    runtime_version = versions[0]
                    break
            except OSError:
                continue

    pywebview_installed = False
    try:
        import importlib.util

        pywebview_installed = importlib.util.find_spec("webview") is not None
    except Exception:
        pywebview_installed = False

    return {
        "runtime_installed": runtime_installed,
        "runtime_version": runtime_version,
        "pywebview_installed": pywebview_installed,
        "native_ready": bool(runtime_installed and pywebview_installed),
        "mode": "webview2" if (runtime_installed and pywebview_installed) else "chromium_app",
    }


class PyWebViewWindowBridge:
    """JS-accessible native window bridge exposed as `window.pywebview.api` inside WebView2."""

    def __init__(self) -> None:
        self._window = None
        self._maximized = True

    def bind(self, window) -> None:
        self._window = window

    def status(self) -> dict:
        return {"ok": True, "frameless": True, "maximized": bool(self._maximized), "shell": "webview2"}

    def minimize(self) -> dict:
        if self._window is not None:
            self._window.minimize()
        return self.status()

    def toggle_maximize(self) -> dict:
        if self._window is not None:
            if self._maximized:
                self._window.restore()
                self._maximized = False
            else:
                self._window.maximize()
                self._maximized = True
        return self.status()

    def start_drag(self, x: int = 0, y: int = 0, ratio_x: float = 0.5) -> dict:
        if self._window is not None:
            if self._maximized:
                self._window.restore()
                self._maximized = False
                try:
                    w = int(getattr(self._window, "width", 1200) or 1200)
                    r_x = max(0.12, min(0.88, float(ratio_x)))
                    nx = max(0, int(int(x) - w * r_x))
                    ny = max(0, int(int(y) - 22))
                    self._window.move(nx, ny)
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self.status()

    def move_by(self, dx: int = 0, dy: int = 0) -> dict:
        if self._window is not None:
            if self._maximized:
                self._window.restore()
                self._maximized = False
            try:
                self._window.move(int(self._window.x) + int(dx), int(self._window.y) + int(dy))
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return self.status()

    def close(self) -> dict:
        if self._window is not None:
            self._window.destroy()
        return {"ok": True, "closing": True, "frameless": True, "shell": "webview2"}


def launch_native_webview2(
    url: str,
    title: str = "PolyOffice Studio — Çoklu AI Ofis",
    *,
    data_dir: Path | None = None,
    on_closed: Callable[[], None] | None = None,
) -> bool:
    """Run a true native Windows Edge WebView2 frameless window via optional `pywebview`.

    Returns `True` if the native WebView2 loop ran to completion, or `False` if WebView2 /
    `pywebview` is unavailable so the caller seamlessly falls back to Chromium `--app`.
    """
    info = detect_webview2_runtime()
    if not info["native_ready"]:
        return False
    try:
        import webview  # type: ignore
    except Exception:
        return False

    bridge = PyWebViewWindowBridge()
    storage_dir = str((data_dir / "webview2-profile") if data_dir is not None else "")
    window = webview.create_window(
        title,
        url=url,
        frameless=True,
        easy_drag=False,
        maximized=True,
        min_size=(480, 500),
        background_color="#06080d",
        js_api=bridge,
    )
    bridge.bind(window)
    if on_closed is not None:
        try:
            window.events.closed += on_closed
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
    start_kwargs: dict = {"gui": "edgechromium", "private_mode": False}
    if storage_dir:
        Path(storage_dir).mkdir(parents=True, exist_ok=True)
        start_kwargs["storage_path"] = storage_dir
    webview.start(**start_kwargs)
    return True
