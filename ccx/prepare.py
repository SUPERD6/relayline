"""One command of the person's that gets a new worktree ready before its agent starts, such as `npm ci`.

They say it once for a repository (`ccx project prepare "npm ci"`), and it is kept as the tests they clicked are (testcmd.py):
in the hub, never in the project, so nothing in a repository can switch one on. It runs as a check does (`workspace.run_check`:
the same environment, limits and logs) and only where the project makes the same of it as when they said it. When it does not
end well no agent starts: one in a folder that is half ready would only spend tokens on finding that out."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from . import diskroom, gitpaths, ledger, printed, testcmd
from .config import Paths, load_config, worktree_location
from .lang import Keyed
from .runners import git_exe, real_objects
from .workspace import place_away, run_check, worktree_path

KIND = ".prepare"                    # behind the repository's name in the folder of what was agreed to
MINUTES = 15
KEPT = 20                            # ways that the project's branches make something of it, each agreed to
# An install may put git hooks in too, new ones in each worktree, and ccx then holds the repository until a person has looked.
# The agent does not commit there: these leave them out (husky, simple-git-hooks).
NO_HOOKS = {"HUSKY": "0", "SKIP_INSTALL_SIMPLE_GIT_HOOKS": "1"}
# what says which packages are got: by whom it was changed counts, see `_got_otherwise`
LISTS = re.compile(r"(?:.*/)?(?:package\.json|package-lock\.json|npm-shrinkwrap\.json|pnpm-(?:lock|workspace)\.yaml|bun\.lockb|pyproject\.toml|pixi\.toml"
                   r"|Pipfile|setup\.(?:py|cfg)|environment[^/]*\.ya?ml|[^/]*(?:requirements|constraints)[^/]*\.(?:txt|in)|requirements/.*|go\.(?:mod|sum|work)"
                   r"|Cargo\.toml|Gemfile|composer\.json|deno\.json|vcpkg\.json|pylock\.toml|Package\.swift|pom\.xml|packages\.lock\.json|packages\.config|Directory\.Packages\.props|libs\.versions\.toml"
                   r"|[^/]*\.(?:lock|lockfile|gemspec|csproj|fsproj|vbproj|gradle|gradle\.kts))", re.DOTALL | re.IGNORECASE)


class NotReady(diskroom.NotStarted):
    """The new worktree could not be made ready."""


class NotAgreed(NotReady):
    """What the command would do there is not what the person agreed to: other worktrees may well be made ready."""


def _asked(cwd: Path, *args: str) -> str | None:
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="surrogateescape",
                       stdin=subprocess.DEVNULL, env=real_objects())
    return None if r.returncode else r.stdout


def _repo(cwd: Path) -> Path | None:
    """What all worktrees of it share, also those of a bare repository or a submodule: what is said in one holds in all of
    them. None: git does not say."""
    said = _asked(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return gitpaths.canonical(said.rstrip("\r\n")) if said else None


def agreed(p: Paths, cwd: Path) -> dict | None:
    """What the person said for this repository: {"cmd", "means", "also"}, None when nothing. NotReady: that cannot be read."""
    if not any(testcmd.folder(p).glob(f"*{KIND}.json")):
        return None                                         # git is not asked for a hub where nothing was ever said
    if not (repo := _repo(cwd)):
        raise NotReady(f"no agent was started: git does not say which repository {cwd} is of, so ccx cannot tell whether a command gets "
                       "its new worktrees ready")
    for left in range(9, -1, -1):
        try:
            return testcmd.clicked(p, repo, KIND)
        except Keyed as e:
            if not left or not isinstance(e.__cause__, PermissionError):          # Windows: while another ccx replaces it
                raise NotReady(f"no agent was started: {e}. The person gives the command again with `ccx project prepare`") from e
            time.sleep(0.05)


def for_new(p: Paths, cwd: Path) -> dict | None:
    """`agreed`, for a worktree that is to be made. Not one inside a checkout of the project, by worktree.location = inside or
    beside one that is in the main checkout itself: npm, uv and their like go up from the folder they are started in until one
    looks like a project. From a branch without a package.json that is the main checkout, and `npm ci` empties the
    node_modules there."""
    was = agreed(p, cwd)
    if was and (top := _asked(cwd, "rev-parse", "--show-toplevel")):
        top = top.rstrip("\r\n")
        place, trees = worktree_path(Path(top), "x", worktree_location(load_config())), [top]          # of a submodule git names its git folder
        for one in (_asked(cwd, "worktree", "list", "--porcelain") or "").split("\n\n"):
            has = one.strip().split("\n")
            trees += [has[0][9:]] if has[0].startswith("worktree ") and "bare" not in has else []
        for tree in trees:                                  # one may be on a locked drive, or gone
            if (up := gitpaths.canonical_or_as_is(tree)) in place.parents and os.path.exists(up / ".git"):
                raise NotReady(f"no agent was started: the new worktree would be inside {up}, and what the prepare command installs could take "
                               "that for its project. Set a place outside (`ccx config set worktree.location` with the full path of a folder, or "
                               "`sibling` where it was `inside`), or take the command off (`ccx project prepare --off`)")
    return was


def command(p: Paths, cwd: Path, cmd: str | None, off: bool) -> dict:
    """`ccx project prepare`. A command is agreed to as the checkout at `cwd` has the scripts behind it; the same one said again
    in another checkout holds as well as before in the others."""
    if not (repo := _repo(cwd)):
        raise ValueError(f"{cwd} is not in a git repository: only a new worktree is prepared")
    if cmd is not None and off:
        raise ValueError("give a command or --off, not both")
    if off:
        testcmd.forget(p, repo, KIND)
    elif cmd is not None:
        if not (top := _asked(cwd, "rev-parse", "--show-toplevel")):
            raise ValueError(f"{cwd} has no files of the project: say it in one of its worktrees")
        try:
            cmd = testcmd.typed(cmd)
        except Keyed as e:
            raise ValueError(str(e)) from e
        try:
            was = testcmd.clicked(p, repo, KIND)
        except Keyed:                                       # a broken one is what this puts right
            was = None
        now = testcmd.means(cmd, Path(top.rstrip("\r\n")), installs=True).held
        also = [x for x in (was["means"], *was.get("also", ())) if x != now] if was and was["cmd"] == cmd else []
        testcmd.agree(p, repo, cmd, now, KIND, also=also[:KEPT])
    now = agreed(p, cwd)
    return {"project": str(repo.parent if repo.name == ".git" else repo), "prepare": now and now["cmd"]}


def _moved(was: dict, wt: Path) -> list[str]:
    """What stands behind it here and is in no way as the person agreed to it, by name."""
    now = testcmd.means(was["cmd"], wt, installs=True).held
    return min((testcmd.moved(x, now) for x in (was["means"], *was.get("also", ()))), key=len)


def _changes(wt: Path) -> set[str]:
    """What git would take for work done in it."""
    if (said := _asked(wt, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")) is None:
        raise NotReady(f"no agent was started: git does not say what is changed in {wt}, so ccx cannot tell what the prepare command changes")
    return {x[3:] for x in said.split("\0") if x}


def _got_otherwise(was: dict, wt: Path, since: str) -> list[str]:
    """The lists of packages that the commits after `since` changed, and the files the command names. Those are of pieces that
    nobody has accepted yet (handon.py): an AI wrote them, and an install starts what the packages bring. Of a package.json the
    scripts are left to `_moved`, with the other files that the command names and that compares, and of a pyproject.toml what
    tools that install nothing are told."""
    def said(commit: str, name: str) -> object:
        text = _asked(wt, "show", f"{commit}:{name}")
        try:
            if name.endswith("package.json"):
                return {k: v for k, v in json.loads(text or "").items() if k != "scripts"}
            if name.endswith("pyproject.toml"):
                has = tomllib.loads(text or "")
                return {**has, "tool": {k: v for k, v in has.get("tool", {}).items() if k not in testcmd.NO_BUILD}}
        except (ValueError, AttributeError, RecursionError):
            pass
        return text

    def named(name: str) -> bool:                           # `pip install -r tools/dev.txt`, also as `-rtools/dev.txt`
        return "=" + name not in was["means"] and bool(re.search(rf"(?:^|[\s\"'=/\\]|-[a-zA-Z]){re.escape(name.rpartition('/')[2])}(?![\w.-])", was["cmd"]))
    if (names := _asked(wt, "diff", "--name-only", "--no-renames", "-z", since, "HEAD")) is None:
        raise NotReady(f"no agent was started: git does not say what the pieces before this one changed in {wt}")
    return [n for n in names.split("\0") if n and (named(n) or LISTS.fullmatch(n) and
            not (n.endswith(("package.json", "pyproject.toml")) and said(since, n) == said("HEAD", n)))]


def _some(names: list[str]) -> str:
    return ", ".join(printed.one_line(n, 120) for n in names[:testcmd.SHOWN]) + (f" (+{len(names) - testcmd.SHOWN})" if len(names) > testcmd.SHOWN else "")


def noted(was: dict, cwd: Path, on_others: bool) -> dict:
    """What the run's record says of it before it runs. `on_others`: the worktree starts from pieces that nobody has accepted
    yet, and `since` is where the project itself stands."""
    if not on_others:
        return {"cmd": was["cmd"]}
    if not (head := _asked(cwd, "rev-parse", "--verify", "-q", "HEAD^{commit}")):
        raise NotReady(f"no agent was started: git does not say where {cwd} stands, so ccx cannot tell what the pieces before this one changed")
    return {"cmd": was["cmd"], "since": head.strip()}


def as_now(p: Paths, wt: Path, had: dict) -> dict:
    """Of the run that another one goes on from: when the command never ended well there, the one that is agreed to now."""
    if "seconds" in had:
        return had
    if now := agreed(p, wt):
        return {**had, **noted(now, gitpaths.worktree_repo(wt) or wt, "since" in had)}         # they may be accepted by now
    if "had" in had and (made := sorted(_changes(wt) - {*had["had"]})):
        raise NotReady(f"no agent was started: the prepare command `{had['cmd']}` left changes in {wt} that would be taken for the agent's "
                       f"work: {_some(made)}. Take them away there, or start the task again in a new worktree")
    return {}


def _away(wt: Path) -> str | None:
    """`place_away`, where no work is lost yet."""
    return place_away(str(wt)) and (f"no agent was started: {wt.parents[2]} is not to be seen any more. Plug in or unlock its drive, or set another "
                                    "worktree.location, then start this again")


def _run(p: Paths, wt: Path, run_dir: Path, record: dict) -> None:
    said = record["prepared"]["cmd"]
    was = agreed(p, wt)
    if not was or was["cmd"] != said:
        raise NotReady(f"no agent was started: the prepare command `{said}` is another one by now")
    if names := _moved(was, wt):
        # what to do is near the beginning: a list's own line has room for that alone
        raise NotAgreed(f"no agent was started: the person has to look at {_some(names)} in {wt}. If it is right, they agree to it as it is "
                        f"there, by typing the same `ccx project prepare` command with `--cwd {printed.folder(wt)}`; then start this again. It stands "
                        f"behind the prepare command `{said}`, and is not the same there as where they agreed to that")
    if (since := record["prepared"].get("since")) and (names := _got_otherwise(was, wt, since)):
        raise NotAgreed(f"no agent was started: the person has to look at {_some(names)} in {wt}. If it is right, accept the pieces that this one goes "
                        f"on from (`ccx q accept`), then start this again. They changed what the prepare command `{said}` installs, and nobody has "
                        "accepted them yet")
    print(f"ccx: run {run_dir.name}: getting {wt} ready: {said}", file=sys.stderr, flush=True)
    if "had" not in record["prepared"]:                     # a try that was cut off may have left more by now
        record["prepared"]["had"] = sorted(_changes(wt))
    record["prepared"].pop("tree_job", None)                # of an earlier try
    record["host"] = socket.gethostname()                   # where `ccx stop` looks for what it leaves, however this ends: no agent may come to say it
    ledger.write_record(run_dir, record)
    out = run_check(said, wt, MINUTES * 60, log_dir=run_dir, log_name="prepare", env={**os.environ, **NO_HOOKS, "CCX_PARENT_RUN": run_dir.name},          # by that `ccx stop` finds what it leaves at work
                    stop_file=run_dir / "stop.request")
    if out.get("own_files_longer"):
        record["own_files_longer"] = out["own_files_longer"]
    if out.get("git_config_changed"):
        record["git_config_changed"] = out["git_config_changed"]
    if out.get("tree_job"):
        record["prepared"]["tree_job"] = out["tree_job"]
    if out.get("stopped"):
        return
    if not out["passed"]:
        if why := _away(wt):
            raise NotReady(f"{why}. The prepare command `{said}` was at work there. {out['tail'].strip()}")
        raise NotReady(f"no agent was started: the prepare command `{said}` did not end well in {wt} (exit {out['exit']}, "
                       f"{out['seconds']}s; all it printed is in {run_dir}). The end of that: {out['tail'].strip()}")
    if made := sorted(_changes(wt) - {*record["prepared"]["had"]}):
        raise NotReady(f"no agent was started: the prepare command `{said}` changed files that git does not ignore, and they would be taken for "
                       f"the agent's work: {_some(made)}. Use a command that leaves them alone (`npm ci`, `uv sync --frozen`), or put what it "
                       "makes in .gitignore")
    del record["prepared"]["had"]
    record["prepared"]["seconds"] = out["seconds"]


def ready(p: Paths, record: dict, run_dir: Path) -> None:
    """Run it in the new worktree, once the run can be seen and stopped. NotReady: nothing else is started, and the run has
    ended. A stop meanwhile is left for the run, which looks for one before it starts an agent."""
    was = record.get("prepared")
    if not was or "seconds" in was:                         # none, or the run that this one goes on from had it done
        return
    try:
        try:
            _run(p, Path(record["cwd"]), run_dir, record)
        except OSError as e:                                # its drive is away, somebody got the repository held meanwhile
            if isinstance(e, NotReady) or diskroom.is_full(e):
                raise
            raise NotReady(_away(Path(record["cwd"])) or f"no agent was started: {e}") from e
    except NotReady as e:
        # no session, no spend: not a piece of work in stats or the ui
        record.update(state="finished", ok=False, kind="refused", error=str(e), ephemeral=True,
                      result={"status": "refused", "summary": str(e), "next_step": "tell the person what it says; once that is put right, run this task again"})
        ledger.write_record(run_dir, record)
        raise


def for_agent(has: dict | None) -> str:
    """What the sub-agent has to know, behind the sentence about its permissions; it starts only when that is done."""
    return f"; `{has['cmd']}` has already run in this worktree" if has else ""
