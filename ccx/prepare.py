"""One command of the person's that gets a new worktree ready before its agent starts, such as `npm ci`.

They say it once for a project (`ccx project prepare "npm ci"`), and it is kept as the tests they clicked are (testcmd.py): in
the hub, never in the project, so nothing in a repository can switch one on. It runs as a check does (`workspace.run_check`:
the same environment, limits and logs) and only while the project makes the same of it as when they said it. When it does not
end well no agent starts: one in a folder that is half ready would only spend tokens on finding that out."""
from __future__ import annotations

import sys
from pathlib import Path

from . import diskroom, guardrails, testcmd
from .config import Paths
from .lang import Keyed
from .workspace import run_check

KIND = ".prepare"                    # behind the project's name in the folder of what was agreed to
MINUTES = 15


class NotReady(diskroom.NotStarted):
    """The new worktree could not be made ready."""


def _project(cwd: Path) -> Path | None:
    """The main checkout: what is said there or in a worktree of it holds for all of them. None outside git."""
    here = guardrails.checkouts(cwd)
    return next((x for x in here if (x / ".git").is_dir()), here[0] if here else None)


def agreed(p: Paths, cwd: Path) -> dict | None:
    """What the person said for this project: {"cmd", "means"}, None when nothing."""
    if not testcmd.folder(p).is_dir():
        return None                                         # git is not asked for a hub where nothing was ever said
    try:
        return testcmd.clicked(p, root, KIND) if (root := _project(cwd)) else None
    except Keyed as e:
        raise ValueError(str(e)) from e


def command(p: Paths, cwd: Path, cmd: str | None, off: bool) -> dict:
    """`ccx project prepare`."""
    if not (root := _project(cwd)):
        raise ValueError(f"{cwd} is not in a git repository: only a new worktree is prepared")
    if cmd is not None and off:
        raise ValueError("give a command or --off, not both")
    if off:
        testcmd.forget(p, root, KIND)
    elif cmd is not None:
        try:
            cmd = testcmd.typed(cmd)
        except Keyed as e:
            raise ValueError(str(e)) from e
        testcmd.agree(p, root, cmd, testcmd.means(cmd, root).held, KIND)
    now = agreed(p, root)
    return {"project": str(root), "prepare": now and now["cmd"]}


def run(was: dict, wt: Path, run_dir: Path) -> dict:
    """Run it in the new worktree. {"cmd", "seconds"}, or NotReady: then nothing else is started."""
    cmd = was["cmd"]
    if names := testcmd.moved(was["means"], testcmd.means(cmd, wt).held):
        more = f" (+{len(names) - testcmd.SHOWN})" if len(names) > testcmd.SHOWN else ""
        raise NotReady(f"no agent was started: what stands behind the prepare command `{cmd}` is not the same in {wt} as when you agreed to "
                           f"it: {', '.join(names[:testcmd.SHOWN])}{more}. Look at that; if it is right, give the command again with `ccx project prepare`")
    print(f"ccx: preparing {wt}: {cmd}", file=sys.stderr)
    out = run_check(cmd, wt, MINUTES * 60, log_dir=run_dir, log_name="prepare", stop_file=run_dir / "stop.request")
    if not out["passed"]:
        raise NotReady(f"no agent was started: the prepare command `{cmd}` did not end well in {wt} (exit {out['exit']}, "
                           f"{out['seconds']}s): {out['tail'].strip()}\n(all it printed: {run_dir})")
    return {"cmd": cmd, "seconds": out["seconds"]}


def for_agent(done: dict | None) -> str:
    """What the sub-agent has to know, behind the sentence about its permissions."""
    return f"; `{done['cmd']}` has already run in this worktree" if done else ""
