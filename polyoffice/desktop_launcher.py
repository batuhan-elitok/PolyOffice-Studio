"""Desktop Chromium App Window Launcher & Token-Scrubbed Startup Error Diagnostics.

Extracted cleanly from `polyoffice.web_server` to keep launcher / OS windowing concerns
modular while preserving exact symbol re-exports in `web_server.py`.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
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
        except Exception:
            pass
    elif os.name == "nt":
        # Windowless launch (BASLAT.vbs / pythonw.exe): surface actionable error instead of vanishing silently
        try:
            import ctypes

            shown = clean_msg
            if log_path is not None:
                shown += f"\n\nGünlük dosyası:\n{log_path}"
            ctypes.windll.user32.MessageBoxW(0, shown[:1200], f"PolyOffice Studio — {title}", 0x10)
        except Exception:
            pass
