"""Finding a helper program, running one for its text, and asking whether a process still runs: about this computer, not
about any AI tool. ccx/runners.py keeps the names it had (`which`, `exe_path`, `pid_alive`, `kill_tree`, `group_flags`)."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import holds

_WIN_PATHEXT = ".COM;.EXE;.BAT;.CMD"
_LAUNCH_EXTS = (".exe", ".com")        # what CreateProcess itself adds to a bare name; .cmd/.bat go through cmd.exe


def which(name: str, path: str | None = None, exts: tuple[str, ...] | None = None) -> str | None:
    """`shutil.which` that never finds a program through the current directory on Windows (#727).

    A task repository is untrusted: a `node.exe` / `claude.cmd` / `git.exe` it carries must not win over the
    program on PATH. `shutil.which` searches "." first on Windows in Python 3.11, and in 3.12+ unless
    NeedCurrentDirectoryForExePath says no (that is the `NoDefaultCurrentDirectoryInExePath` environment variable,
    which we cannot ask every user to set); passing `path=` does not help in any of them. So on Windows the PATH
    directories are walked here and the answer is an absolute path. Only absolute PATH entries are searched: an
    empty entry, "." , a relative directory, a drive-relative `C:bin`, a root-relative `\\bin` (no drive) and an unexpanded `%VAR%\\bin` would all
    resolve against the current directory or its drive (and Python 3.11 and 3.13 disagree on whether `\\bin` is
    absolute), so only an entry with a drive letter or a UNC share is searched and the rest are skipped.

    Differences from `shutil.which`, besides the current directory: a PATHEXT that is unset or empty falls back to
    `.COM;.EXE;.BAT;.CMD` (shutil's default is longer); a name that already ends in one of those extensions is tried
    as written only; double quotes around a PATH entry are removed; and `exts`, when given, replaces PATHEXT
    (`exe_path` passes `.exe`/`.com`). A name with a directory part or a drive (`.\\x`, `C:\\x`) is an explicit path
    and goes to `shutil.which` unchanged, as does everything on Linux and macOS."""
    if os.name != "nt" or os.path.isabs(name) or any(c in name for c in "/\\:"):
        return shutil.which(name, path=path)
    raw = os.environ.get("PATH", "") if path is None else path
    wanted = exts if exts is not None else tuple((os.environ.get("PATHEXT") or _WIN_PATHEXT).split(";"))
    wanted = tuple(e for e in wanted if e)
    low = name.lower()
    names = [name] if any(low.endswith(e.lower()) for e in wanted) else [name + e for e in wanted]
    seen: set[str] = set()
    for d in raw.split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not (os.path.splitdrive(d)[0] and os.path.isabs(d)) or os.path.normcase(d) in seen:
            continue
        seen.add(os.path.normcase(d))
        for n in names:
            cand = os.path.join(d, n)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


_EXE_CACHE: dict[tuple[str, str], str] = {}


def exe_path(name: str) -> str:
    """What to put first in an argv that starts a helper program by its bare name (`git`, `taskkill`...). On Windows
    that is the absolute path of an `.exe`/`.com` on PATH: a bare name handed to `subprocess` is searched for in the
    parent process's current directory too (measured: a planted `gh.exe` ran when the parent had no
    `NoDefaultCurrentDirectoryInExePath` in its own environment), and a `.cmd`/`.bat` is never chosen, because Python
    starts those through cmd.exe without escaping the arguments. Raises FileNotFoundError when there is none
    (what `subprocess` would have raised). Elsewhere the name itself: nothing changes on Linux and macOS."""
    if os.name != "nt":
        return name
    key = (name, os.environ.get("PATH", ""))
    hit = _EXE_CACHE.get(key)
    if hit and os.path.isfile(hit):
        return hit
    found = which(name, exts=_LAUNCH_EXTS)
    if not found:
        raise FileNotFoundError(f"{name} (.exe) not found on PATH")
    _EXE_CACHE[key] = found
    return found


def git_exe(cwd: Path | str | None = None) -> str:
    """`exe_path("git")` for a git command that runs in `cwd`: every one ccx starts in a project goes through here.
    `holds.Held` while a person has to look at that repository's git settings first (#1656)."""
    holds.free(cwd, "git")
    return exe_path("git")


def pid_alive(pid: int | None) -> bool:
    """Is this process still running? (Windows: os.kill(pid, 0) would terminate it, so ask the kernel instead.)"""
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        try:
            h = k.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
        except ctypes.ArgumentError:        # a damaged record: which process it meant is not known, so not "gone"
            raise OverflowError(f"{pid} is no process number") from None    # what os.kill says elsewhere
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def ask(argv, timeout=20, env=None) -> subprocess.CompletedProcess:
    """Run a program that is only asked something about itself (its version, its login). In an empty folder: the answer
    is about this computer, so the project ccx is called in has no part in it."""
    env = {k: os.path.abspath(v) if k.endswith(("_HOME", "_DIR")) and v and not os.path.isabs(v) and os.path.isdir(v) else v
           for k, v in (os.environ if env is None else env).items()}         # its own folder, named from this one (CODEX_HOME)
    with tempfile.TemporaryDirectory(prefix="ccx-ask-", ignore_cleanup_errors=True) as empty:
        return subprocess.run(argv, cwd=empty, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              env=env, encoding="utf-8", errors="replace")


def ask_text(argv, timeout=20, env=None) -> tuple[int, str]:
    """(exit code, stdout + stderr) of `ask`; (-1, why) when it did not run or took too long."""
    try:
        r = ask(argv, timeout, env)
        return r.returncode, (r.stdout + r.stderr).strip()
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _same_image(pid: int, child: str | None) -> bool:
    """With its ccx process gone, is `pid` still the sub-agent it recorded (pids get reused)? Windows only: on POSIX
    the process group stop kills is the sub-agent's own (start_new_session)."""
    if os.name != "nt" or not child:
        return True
    want = child.lower()
    if want.endswith((".cmd", ".bat")):
        want = "cmd.exe"                      # a .cmd shim runs as cmd.exe
    elif "." not in want:
        want += ".exe"
    try:
        r = subprocess.run([exe_path("tasklist"), "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=20, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip().strip('"').split('","')[0].lower() == want


def group_flags() -> dict:
    """Popen arguments that start a child in its own process group, so it and everything it starts (a .cmd shim's
    real CLI, the CLI's own tool processes) can be stopped together by kill_tree."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(pid: int | None) -> bool:
    """Kill a process started with group_flags() and every process under it: Windows `taskkill /T /F`, POSIX its
    process group (start_new_session makes the group id the child's pid, and the group outlives its leader)."""
    if not pid:
        return False
    try:
        if os.name == "nt":
            r = subprocess.run([exe_path("taskkill"), "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                               stdin=subprocess.DEVNULL, timeout=30)
            return r.returncode == 0
        import signal
        os.killpg(int(pid), signal.SIGKILL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
