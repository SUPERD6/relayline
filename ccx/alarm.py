"""An entry in the Windows Task Scheduler that starts ccx again: when this person signs in (a restart, a power cut) and, if
wanted, at a time; and a second one for a time the computer is woken for, because Windows keeps that wish for a whole entry,
not for each of its times. An ordinary account may register both for itself: no administrator, no
password, no window. ccx keeps no program running for it; what is to be done is not in the entry but in ccx's run records
(ccx/standby.py), so they only say "look again".

Nothing is to stay behind: whoever finds nothing left to wait for drops them, and Windows deletes them by itself after
DAYS, also when ccx was removed meanwhile. They lie at the top of the scheduler's library, because a folder of their own
would stay when they go (schtasks makes folders and deletes none)."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import time
from html import escape          # what it writes is right in XML too; xml.sax.saxutils brings ssl along
from pathlib import Path

DAYS = 8                # a weekly limit comes back within 7
SOONEST = 60.0          # an alarm this near or past is set this far ahead: one in the past was not seen to start
WAIT_S = 20.0
_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
<RegistrationInfo><Description>ccx goes on with work that waits for a usage limit or was cut off by a restart. ccx \
deletes this entry when nothing waits; off: ccx config set run.go_on false</Description></RegistrationInfo>
<Triggers>
{when}</Triggers>
<Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType>\
<RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\
<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\
<StartWhenAvailable>true</StartWhenAvailable><WakeToRun>{wake}</WakeToRun><ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\
<DeleteExpiredTaskAfter>PT0S</DeleteExpiredTaskAfter></Settings>
<Actions Context="Author"><Exec><Command>{exe}</Command><Arguments>{args}</Arguments></Exec></Actions>
</Task>
"""


def here() -> bool:
    return os.name == "nt"


def name(hub: Path, wake: bool = False) -> str:
    """Each ccx folder has its own."""
    return (f"\\ccx-go-on-{hashlib.sha256(os.path.normcase(str(hub)).encode('utf-8')).hexdigest()[:8]}"
            + ("-wake" if wake else ""))


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))         # Z: the same moment after a change of the clock


def _user() -> str:
    import ctypes
    size = ctypes.c_ulong(512)
    buf = ctypes.create_unicode_buffer(size.value)
    if ctypes.WinDLL("secur32").GetUserNameExW(2, buf, ctypes.byref(size)) and buf.value:       # 2: DOMAIN\\name
        return buf.value
    return f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ['USERNAME']}"


def entry(command: list[str], user: str, at: float | None, wake: bool, now: float) -> str:
    """The entry as Windows takes it: with `wake` for `at` alone, else for sign-in and, unless it is None, `at`."""
    end = _utc(now + DAYS * 86400)
    when = ("" if wake else f"<LogonTrigger><EndBoundary>{end}</EndBoundary><Enabled>true</Enabled>"
            f"<UserId>{escape(user)}</UserId></LogonTrigger>\n")
    when += ("" if at is None else f"<TimeTrigger><StartBoundary>{_utc(max(at, now + SOONEST))}</StartBoundary>"
            f"<EndBoundary>{end}</EndBoundary><Enabled>true</Enabled></TimeTrigger>\n")
    return _XML.format(user=escape(user), when=when, wake="true" if wake else "false",
                       exe=escape(command[0]), args=escape(subprocess.list2cmdline(command[1:])))


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    from .winproc import CREATE_NO_WINDOW
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "schtasks.exe"
    return subprocess.run([str(exe), *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=WAIT_S,
                          creationflags=CREATE_NO_WINDOW)


def _windowless() -> str:
    exe = Path(sys.executable).with_name("pythonw.exe")
    if not exe.is_file():
        raise OSError(f"there is no {exe} to start without a window")
    return str(exe)


def put(hub: Path, args: list[str], at: float | None, wake: bool = False) -> None:
    """Register that entry (see `entry`), or replace the one there is: it starts this Python with `args`. OSError says why
    not."""
    text = entry([_windowless(), *args], _user(), at, wake, time.time())
    fd, file = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(text)
        done = _schtasks("/Create", "/TN", name(hub, wake), "/XML", file, "/F")
    except subprocess.TimeoutExpired as e:
        raise OSError("the Task Scheduler did not answer") from e
    finally:
        Path(file).unlink(missing_ok=True)
    if done.returncode:
        said = (done.stderr or done.stdout).decode("mbcs", "replace").strip()
        raise OSError(f"Windows refused the alarm: {said[:200] or done.returncode}")


def there(hub: Path, wake: bool = False) -> bool | None:
    """Is it registered? None: cannot tell."""
    try:
        return _schtasks("/Query", "/TN", name(hub, wake)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return None


def drop(hub: Path, wake: bool | None = None) -> bool:
    """Delete that entry (None: both); True when it is not there afterwards. What one started goes on."""
    if wake is None:
        return all([drop(hub, True), drop(hub, False)])
    try:
        return _schtasks("/Delete", "/TN", name(hub, wake), "/F").returncode == 0 or there(hub, wake) is False
    except (OSError, subprocess.TimeoutExpired):
        return False
