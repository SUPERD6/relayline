"""The chat page as a program of its own: a window without tabs or an address, and an icon on the desktop that opens it."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .config import ccx_argv
from .osproc import exe_path, which
from .winproc import BACKGROUND

ICON = Path(__file__).with_name("ui_static") / "chat.ico"
ASKED = ["ui", "--chat", "--window"]                     # --chat: an icon made now also works with a ccx from before it opened by itself
# The values come in as variables of the process: nothing is ever written into the script. Save() cannot write to a folder whose
# name has letters outside the computer's own code page (a desktop called 桌面 on an English Windows), so the file is made elsewhere and copied.
_MAKE = """$ErrorActionPreference='Stop'
$folder=if($env:CCX_ICON_FOLDER){$env:CCX_ICON_FOLDER}else{[Environment]::GetFolderPath('Desktop')}
$path=Join-Path $folder 'relayline.lnk'
$made=Join-Path ([IO.Path]::GetTempPath()) ('ccx-'+[Guid]::NewGuid().ToString('N')+'.lnk')
$s=(New-Object -ComObject WScript.Shell).CreateShortcut($made)
$s.TargetPath=$env:CCX_ICON_RUNS;$s.Arguments=$env:CCX_ICON_WITH;$s.IconLocation=$env:CCX_ICON_LOOKS;$s.WorkingDirectory=$env:USERPROFILE
try{$s.Save();[IO.File]::Copy($made,$path,$true)}finally{[IO.File]::Delete($made)}
[Console]::OutputEncoding=[Text.Encoding]::UTF8;[Console]::Out.Write($path)"""


def browser() -> str | None:
    """One that can show a page in a window of its own."""
    if sys.platform == "win32":
        roots = [os.environ.get(x) for x in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        names = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"]
        return next((str(p) for n in names for r in roots if r and (p := Path(r) / n).is_file()), None)
    if sys.platform == "darwin":
        names = ("Google Chrome", "Microsoft Edge", "Chromium")
        return next((str(p) for n in names if (p := Path(f"/Applications/{n}.app/Contents/MacOS/{n}")).is_file()), None)
    return next(filter(None, map(which, ("google-chrome", "microsoft-edge", "chromium", "chromium-browser"))), None)


def open_window(url: str) -> bool:
    """False: no such browser here, or it did not start."""
    try:
        subprocess.Popen([browser() or "", f"--app={url}"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, **BACKGROUND)
        return True
    except OSError:
        return False


def make_icon(folder: Path | None = None) -> Path:
    """On the desktop, or in `folder`. One that is there already is written anew. OSError when it cannot be made."""
    if sys.platform != "win32":
        raise OSError(f"only on Windows so far; elsewhere let your own icon run: {subprocess.list2cmdline([*ccx_argv(), *ASKED])}")
    runs, *more = ccx_argv()
    quiet = Path(runs).with_name("pythonw.exe")                    # no black window behind it
    env = {**os.environ, "CCX_ICON_FOLDER": str(folder or ""), "CCX_ICON_RUNS": str(quiet if quiet.is_file() else runs),
           "CCX_ICON_WITH": subprocess.list2cmdline([*more, *ASKED]), "CCX_ICON_LOOKS": str(ICON)}
    try:
        done = subprocess.run([exe_path("powershell.exe"), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _MAKE], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=60, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise OSError("Windows did not answer within a minute") from None
    if done.returncode or not Path(done.stdout).is_file():
        raise OSError(done.stderr.strip()[-300:] or "Windows did not make it")
    return Path(done.stdout)
