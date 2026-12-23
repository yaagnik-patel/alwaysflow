"""Safe Windows `open "..."` handler for URLs, folders, and installed apps."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from ..open_links import SCHEME, instant_link, link_error

_FOLDERS = {
    "downloads": "Downloads",
    "documents": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
}

_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome.exe", "chrome"),
    "google chrome": ("chrome.exe", "chrome"),
    "edge": ("msedge.exe", "msedge"),
    "microsoft edge": ("msedge.exe", "msedge"),
    "firefox": ("firefox.exe", "firefox"),
    "brave": ("brave.exe", "brave"),
    "notepad": ("notepad.exe",),
    "calculator": ("calc.exe",),
    "calc": ("calc.exe",),
    "explorer": ("explorer.exe",),
    "file explorer": ("explorer.exe",),
    "paint": ("mspaint.exe",),
    "mspaint": ("mspaint.exe",),
    "terminal": ("wt.exe", "powershell.exe"),
    "windows terminal": ("wt.exe",),
    "powershell": ("powershell.exe",),
    "cmd": ("cmd.exe",),
    "command prompt": ("cmd.exe",),
    "task manager": ("taskmgr.exe",),
    "snipping tool": ("SnippingTool.exe",),
    "vs code": ("Code.exe", "code.cmd", "code"),
    "vscode": ("Code.exe", "code.cmd", "code"),
    "visual studio code": ("Code.exe", "code.cmd", "code"),
    "word": ("WINWORD.EXE",),
    "excel": ("EXCEL.EXE",),
    "powerpoint": ("POWERPNT.EXE",),
    "outlook": ("OUTLOOK.EXE",),
    "slack": ("slack.exe",),
    "discord": ("Discord.exe",),
    "spotify": ("Spotify.exe",),
    "settings": ("ms-settings:",),
}


def _app_path_registry(exe_name: str) -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, None)
                if val:
                    expanded = os.path.expandvars(str(val).strip().strip('"'))
                    if Path(expanded).is_file():
                        return expanded
        except OSError:
            continue
    return None


def _find_start_menu_shortcut(query: str) -> Path | None:
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    q = query.strip().lower()
    if not q:
        return None
    exact: Path | None = None
    partial: Path | None = None
    for root in roots:
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            stem = lnk.stem.lower()
            if stem == q:
                return lnk
            if exact is None and stem.replace(" ", "") == q.replace(" ", ""):
                exact = lnk
            elif partial is None and q in stem:
                partial = lnk
    return exact or partial


def _launch_executable(exe_path: str) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([exe_path], creationflags=flags, close_fds=True)


def _foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(ctypes.WinDLL("user32", use_last_error=True).GetForegroundWindow() or 0)
    except Exception:
        return 0


def _wait_for_foreground_shift(before_hwnd: int, timeout_s: float = 1.1) -> None:
    if sys.platform != "win32":
        return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        cur = _foreground_hwnd()
        if cur and cur != before_hwnd:
            time.sleep(0.25)
            return
        time.sleep(0.05)


def open_target_windows(target: str) -> tuple[str, str]:
    """Open a URL, mailto draft, user folder, or Windows application safely.

    Returns ``(opened_kind, opened_name)`` matching Executor's reporting fields.
    """
    raw = (target or "").strip()
    if not raw or any(ord(c) < 32 for c in raw):
        raise ValueError(f"invalid open target: {target!r}")

    fg_before = _foreground_hwnd()

    if SCHEME.match(raw):
        err = link_error(raw)
        if err:
            raise ValueError(err)
        kind = "draft" if raw.lower().startswith("mailto:") else "url"
        os.startfile(raw)  # noqa: S606 - validated scheme via link_error
        _wait_for_foreground_shift(fg_before)
        return kind, raw

    bare_url = instant_link(raw)
    if bare_url is not None:
        os.startfile(bare_url)  # noqa: S606 - validated URL via instant_link
        _wait_for_foreground_shift(fg_before)
        return "url", bare_url

    low = raw.lower()
    if low in _FOLDERS:
        folder_path = Path.home() / _FOLDERS[low]
        if folder_path.is_dir():
            os.startfile(str(folder_path))  # noqa: S606
            _wait_for_foreground_shift(fg_before, 0.8)
            return "folder", _FOLDERS[low]

    candidates = list(_APP_ALIASES.get(low, ()))
    if not candidates:
        base = raw if low.endswith(".exe") else f"{raw}.exe"
        candidates = [base, raw]

    for cand in candidates:
        if cand == "ms-settings:":
            os.startfile(cand)  # noqa: S606
            _wait_for_foreground_shift(fg_before, 0.8)
            return "app", raw
        found = shutil.which(cand)
        if found:
            _launch_executable(found)
            _wait_for_foreground_shift(fg_before, 1.0)
            return "app", raw
        if cand.lower().endswith(".exe"):
            reg_path = _app_path_registry(cand)
            if reg_path:
                _launch_executable(reg_path)
                _wait_for_foreground_shift(fg_before, 1.0)
                return "app", raw

    lnk = _find_start_menu_shortcut(raw)
    if lnk is not None:
        os.startfile(str(lnk))  # noqa: S606
        _wait_for_foreground_shift(fg_before, 1.0)
        return "app", lnk.stem

    raise ValueError(f"could not find Windows app, folder, or URL for {target!r}")
