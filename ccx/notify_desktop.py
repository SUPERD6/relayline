"""Local desktop helpers for the experimental watcher. No shell, audio or action buttons."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
from pathlib import Path

from .runners import exe_path

# The Start-menu app ID Windows registers for Windows PowerShell (FOLDERID_System GUID + relative path). Windows drops
# toasts from an unregistered ID without an error, so the script would exit 0 and the event would count as sent.
WINDOWS_APP_ID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"

_MAC_SEND = '''on run argv
    display notification (item 1 of argv) with title "ccx"
end run'''
_MAC_FRONT = '''tell application "System Events"
    tell (first application process whose frontmost is true)
        set isFull to false
        try
            set isFull to value of attribute "AXFullScreen" of front window
        end try
        return (isFull as text) & linefeed & (name as text)
    end tell
end tell'''


def _run(argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=8,
                          encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _script() -> Path:
    return Path(__file__).with_name("notify.ps1")


def failure_hint() -> str:
    """Likely reasons a send is refused on this platform. Fixed text plus the packaged script path, no data."""
    if sys.platform == "win32":
        return ("Possible causes: an execution policy set by Group Policy does not allow scripts; the script is "
                f"marked as downloaded (unpacked from a ZIP), run Unblock-File -LiteralPath "
                f"'{str(_script()).replace(chr(39), chr(39) * 2)}'; or powershell.exe is not found on PATH.")
    if sys.platform == "darwin":
        return "Possible causes: /usr/bin/osascript is missing, or notifications are turned off for Script Editor."
    return "Possible causes: notify-send is not installed, or there is no desktop session (DBUS) for this user."


def send(line: str) -> bool:
    try:
        if sys.platform == "win32":
            # Local packaged file, process scope only. Never interpolate data into PowerShell code.
            argv = [exe_path("powershell.exe"), "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle",
                    "Hidden", "-ExecutionPolicy", "RemoteSigned", "-File", str(_script()), "-AppId", WINDOWS_APP_ID,
                    "-Line", line]
        elif sys.platform == "darwin":
            argv = ["/usr/bin/osascript", "-e", _MAC_SEND, line]
        else:
            argv = ["notify-send", "--hint=boolean:suppress-sound:true", "ccx", line]
        return _run(argv).returncode == 0
    except OSError:
        return False
    except subprocess.TimeoutExpired:
        raise RuntimeError("ccx notify: desktop timed out, delivery unknown, skipping replay") from None


def _windows(programs):
    import ctypes
    from ctypes import wintypes as wt
    state = ctypes.c_int()
    if not ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) and state.value in (2, 3, 4):
        return True
    if not programs:
        return False
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user.GetForegroundWindow.restype = wt.HWND
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(pid))
    handle = kernel.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        size = wt.DWORD(32768)
        name = ctypes.create_unicode_buffer(size.value)
        return bool(kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
                    and Path(name.value).name.casefold() in programs)
    finally:
        kernel.CloseHandle(handle)


def full_screen(programs: set[str]) -> bool:
    """Best effort where the desktop exposes foreground state. Query only local X displays."""
    try:
        if sys.platform == "win32":
            try:
                return _windows(programs)
            except ctypes.ArgumentError:  # a handle Windows hands back that ctypes cannot pass on
                return False
        if sys.platform == "darwin":
            result = _run(["/usr/bin/osascript", "-e", _MAC_FRONT])
            full, _, name = result.stdout.strip().partition("\n")
            return full == "true" or name.casefold() in programs
        if re.fullmatch(r":\d+(?:\.\d+)?", os.environ.get("DISPLAY", "")):
            active = _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"])
            xid = re.search(r"0x[0-9a-fA-F]+", active.stdout)
            if xid and int(xid[0], 16):
                result = _run(["xprop", "-id", xid[0], "_NET_WM_STATE", "WM_CLASS"])
                names = re.findall(r'"([^"]+)"', result.stdout)
                return "_NET_WM_STATE_FULLSCREEN" in result.stdout or any(n.casefold() in programs for n in names)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False
