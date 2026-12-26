"""`mcp_handoff.py practice`: the MCP job tools with pretend AIs, in a folder of their own (docs/mcp-jobs.md).
Everything is the real ccx except the two AI programs (practice_ai.py): no login, no network, no cost."""
from __future__ import annotations

import os
import re
import site
import subprocess
import sys
from pathlib import Path

from . import config, demo, firstchange, holds, oslock
from .handoff_store import Rejected, init, validate_id
from .mcp_jobs import OURS
from .runners import git_exe, which

MARK = "ccx-practice.txt"
LOCK = "setup.lock"
ROOM = "practice"
PLAYED = ("claude", "codex")                               # the AIs practice_ai.py pretends to be
# what could lead to a real AI, its login, this machine's own ccx or a repository of the person's
OWN = re.compile(r"(CCX|CLAUDE|CODEX|ANTHROPIC|OPENAI|GEMINI|GOOGLE|DSH|ANTIGRAVITY|GIT|XDG)_|CLAUDECODE$|.*_(API_KEY|TOKEN|BASE_URL)$",
                 re.I)
GIT = """[user]
\tname = practice
\temail = practice@example.invalid
[commit]
\tgpgsign = false
[core]
\thooksPath = {none}
\tautocrlf = false
[safe]
\tdirectory = *
"""


def enter(folder: Path, actor: str, ask: bool = False, agree: bool = False) -> tuple[Path, dict]:
    """Make the folder, or take up an earlier one, and point this process at it. (state, checks) for the server."""
    folder = folder.resolve()
    validate_id(actor)
    if actor in OURS:
        raise Rejected(f"{actor} is a name ccx uses itself; choose another --actor")
    if not which("git"):
        raise Rejected("practice needs git, and there is none on PATH")
    mark = folder / MARK
    # looked at in this order: another server that is setting it up wrote the mark before anything else
    if folder.exists() and (not folder.is_dir() or any(f.name != LOCK for f in folder.iterdir()) and not mark.is_file()):
        raise Rejected(f"{folder} holds something else; practice needs a new or empty folder")
    try:                                                   # two programs may start on a new folder at the same moment
        lock = oslock.take(folder / LOCK, 60, lambda: Rejected(f"another practice server is setting up {folder}; try again"))
    except oslock.Unlockable:
        lock = None
    try:
        return _set_up(folder, mark, actor, ask, agree)
    finally:
        if lock:
            oslock.let_go(lock)


def _set_up(folder: Path, mark: Path, actor: str, ask: bool, agree: bool) -> tuple[Path, dict]:
    named = re.search(r"--actor (\S+)\n", mark.read_text(encoding="utf-8")) if mark.is_file() else None
    made_for = named[1] if named else actor
    if actor not in (made_for, *PLAYED):
        raise Rejected(f"{folder} was made for --actor {made_for}: use that name or a new folder")
    project, state = folder / "project", folder / "state"
    own = demo.env(folder)
    home = folder / "homes" / "person"                     # git, and whatever else looks there, finds nothing of the person's
    for file, text in ((mark, "Made by ccx for practice with pretend AIs. Delete the folder when you are done.\n"
                              f"Made for --actor {made_for}\n"), (home / ".gitconfig", GIT.format(none=os.devnull))):
        file.parent.mkdir(parents=True, exist_ok=True)
        if not file.is_file() or file.read_text(encoding="utf-8") != text:       # another server may be reading it
            file.write_text(text, encoding="utf-8")
    for d in (project, *map(Path, own.values())):
        d.mkdir(parents=True, exist_ok=True)
    base = site.getuserbase()                              # where a `pip install --user` of ccx is: under the real home
    for name in [n for n in os.environ if OWN.match(n)]:
        del os.environ[name]
    pretend = str(Path(__file__).with_name("practice_ai.py"))
    os.environ.update({f"CCX_{a.upper()}_BIN": pretend if a in PLAYED else "none" for a in config.DELEGATE_AGENTS})
    os.environ.update({
        **own, "CCX_CONFIG": str(folder / "config.toml"), "HOME": str(home), "USERPROFILE": str(home), "PYTHONUSERBASE": base,
        "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        "GIT_CEILING_DIRECTORIES": os.pathsep.join((str(folder), str(folder.parent))),      # never up into a repository that the folder lies in
        "CCX_AB_RATE": "0", "CCX_NO_BENCH_REFRESH": "1", "CCX_NO_QUOTA_PROBE": "1", "CCX_NO_LOCATE": "1", "CCX_NO_AUTO_ARCHIVE": "1",
        "CCX_PRACTICE": "run the command of this practice server once more with --agree at its end"})
    if not holds.held(project, "git") and (                    # #1656: a job here got it held, so it has begun before
            subprocess.run([git_exe(project), "rev-parse", "--verify", "-q", "HEAD"], cwd=project, capture_output=True,
                           stdin=subprocess.DEVNULL).returncode or not (project / ".git").exists()):   # also after a first start cut short
        (project / "README.md").write_text("A project to practise on.\n", encoding="utf-8")
        for name, code in (("passes", "print('ok')"), ("fails", "raise SystemExit('practice: this check always fails')")):
            (project / f"{name}.py").write_text(code + "\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "README.md", "passes.py", "fails.py"], ["commit", "-qm", "start"]):
            _run(git_exe(project), *args, cwd=project)
    firstchange.agree(project, "made by ccx to practise on")
    store = state / "receipts.sqlite3"
    if not store.is_file() or not store.stat().st_size:
        init(state, ROOM, project, sorted({made_for, *PLAYED}))
    if ask and not (config.Paths(folder / "hub").state / "projects.json").exists():
        _run(*config.ccx_argv(), "projects", "scan", "--root", str(folder), cwd=project)      # listed, so its level is asked for
    if agree:
        _run(*config.ccx_argv(), "autonomy", "set", "L2", "--project", project.name, cwd=project)
    return state, {name: f'"{sys.executable}" {name}.py' for name in ("passes", "fails")}


def _run(*argv: str, cwd: Path) -> None:
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Rejected(f"practice: {argv[0]} could not be run: {exc}") from None
    if r.returncode:
        raise Rejected(f"practice: {argv[0]} ended with {r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}\n"
                       "Try once more; if this stays, delete the practice folder and start again.")
