"""The workspace around a write run: a worktree, the acceptance check ccx runs again, the snapshot taken
before the run and `ccx undo` (from delegate.py)."""
from __future__ import annotations

import codecs
import difflib
import errno
import functools
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext, suppress
from pathlib import Path, PurePosixPath

from . import childenv, diskroom, gitpaths, happened, holds, keptgit, lead, ledger, lineends, notkept, own_files, printed, staging, swap, undoback, waitlist, without, worktree_files
from .awake import Awake
from .check_programs import CMD_INTERNAL
from .config import WORKTREE_LOCATIONS, Paths, check_no_cwd_exe, check_skip_new_programs, hub_dir, load_config, worktree_location
from .newname import rename_new
from .gitpaths import SIBLING_WORKTREE_DIR, _known, _readable, unquoted, canonical, worktree_repo, z_names
from .jsonfile import atomic_json, atomic_text
from .keyfiles import is_key
from .outlived import outlived
from .recover import _look_for_undo
from .verdicts import _hard_verdict, verify
from .runners import git_exe, real_objects
from .untracked import (blocked_parents, _git_z, _marks_for_next, marks_of, _real_folder,  # noqa: F401
                        undo_path, untracked_marks, blobs, untracked_by_run, untracked_changed, changed_commit)   # (moved there, #1589)

# `git worktree add` reads every worktree already registered; one another `worktree add` is creating at that moment
# has its .git/worktrees/<name>/ but no commondir yet, and git stops: "fatal: failed to read
# .git/worktrees/<name>/commondir" (CI, windows-latest, two writers of one `ccx q run`, 2026-10-30)
# matched on the path, not on the (translated) message; a path may hold spaces
_WT_RACE = re.compile(r"worktrees[\\/][^\\/\r\n]+[\\/](commondir|gitdir)")
_WT_LOCKS: dict[str, threading.Lock] = {}
_WT_LOCKS_GUARD = threading.Lock()


def worktree_path(root: Path, run_id: str, location: str = "sibling") -> Path:
    """The configured layout for a new worktree, with one spelling for symlinks and Windows short names."""
    root = canonical(root)
    if location == "inside":
        return canonical(root / ".ccx" / "worktrees" / run_id)
    if location != "sibling":           # a folder for the worktrees of all projects: two of them may have one name
        try:
            return canonical(Path(location) / SIBLING_WORKTREE_DIR / gitpaths.place_name(root) / run_id)
        except OSError as e:            # a locked drive on Windows
            raise _not_usable(location, e) from e
    return canonical(root.parent / SIBLING_WORKTREE_DIR / root.name / run_id)


def worktree_places(checkout: Path) -> tuple[Path, Path]:
    """Where `worktree_path` puts the worktrees of this checkout, beside it and inside; elsewhere when a folder on the way
    is a link."""
    return worktree_path(checkout, "x").parent, worktree_path(checkout, "x", "inside").parent


def made_by_ccx(folder: Path) -> bool:
    """Is it, by its name, a place where ccx puts worktrees (`worktree_path`), of any project?"""
    up = folder.parent
    return up.parent.name == SIBLING_WORKTREE_DIR or (up.name, up.parent.name) == ("worktrees", ".ccx")


class NoPlace(diskroom.NotStarted, ValueError):
    """The run did not start: the folder that worktree.location names cannot be used now (its drive is not plugged in)."""


def _named_folder(root: Path, wt: Path, location: str, look: bool = False) -> None:
    """Get the folder that worktree.location names ready for this project, with the note by which ccx knows later whose the
    worktrees in it are. Raises before anything is made when it cannot be used; `look`: only that."""
    try:
        _use_folder(root, wt, canonical(location), look)
    except NoPlace:
        raise
    except OSError as e:                     # there, and locked or read-only
        raise _not_usable(location, e) from e


def _not_usable(location: str, e: OSError) -> diskroom.NotStarted:
    said = f"worktree.location: {location} cannot be used now ({e.strerror or e}); nothing was started"
    return (diskroom.DiskFull if diskroom.is_full(e) else NoPlace)(said)


def place_away(worktree: str | None) -> str | None:
    """Why this worktree cannot be reached now, when it is in a folder that worktree.location named and that whole folder is
    not to be seen (its drive is not plugged in, or locked). None when it is, or when the worktree alone is gone: somebody
    deleted that one. In ccx's other two places a folder that is gone was moved or deleted."""
    at = Path(worktree) if worktree else None
    if at is None or not made_by_ccx(at) or not re.search("-[0-9a-f]{8}$", at.parent.name) or os.path.isdir(at.parents[2]):
        return None
    # what to do comes first: where several pieces wait, a list's own line has room for the beginning of each
    return (f"plug in or unlock the drive of {at.parents[2]}, then go on: its work so far is in {at}. If that is gone for good: "
            "`ccx q done <id> --ok 0`, and add the piece again")


def _use_folder(root: Path, wt: Path, folder: Path, look: bool) -> None:
    if not folder.is_dir():
        raise NoPlace(f"worktree.location: there is no folder {folder}. Plug in its drive or make it first, or set another place")
    if folder.is_relative_to(root):
        raise NoPlace(f"worktree.location: {folder} is in the project itself; for that, set it to inside")
    if wt.parent.parent != folder / SIBLING_WORKTREE_DIR:
        raise NoPlace(f"worktree.location: a link in {folder} leads elsewhere, to {wt.parent}")
    # a drive may take nothing any more, also where all the folders and the note are there. Not by `tempfile`: on Windows, Python
    # before 3.13 tries again without an end where writing is refused
    probe = next((d for d in (wt.parent, wt.parent.parent) if d.is_dir()), folder) / f".ccx-try-{uuid.uuid4().hex}"
    os.close(os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    with suppress(OSError):             # it was taken: a scanner that holds it now does not matter
        probe.unlink()
    if look:
        return
    wt.parent.mkdir(parents=True, exist_ok=True)
    if gitpaths.noted_project(wt.parent) is None:
        atomic_text(wt.parent / gitpaths.PROJECT_NOTE, str(root))
    if worktree_repo(wt) != root:
        raise NoPlace(f"worktree.location: {wt.parent / gitpaths.PROJECT_NOTE} names another project")


def branch_name(start: str | None, run_id: str) -> str:
    """The branch of a run's worktree: ccx/<run id>, or what the person wants its name to start with and then the run id.
    So it is always a new one, and ccx knows it again (`printed.branch_run`)."""
    if start is None:
        return f"ccx/{run_id}"
    name = f"{start}{'' if start.endswith(('/', '-')) else '-'}{run_id}"
    if not printed.plain_name(start) or start.startswith("refs/") or subprocess.run(
            [git_exe(), "check-ref-format", "--branch", name], capture_output=True, env=real_objects()).returncode:
        raise ValueError(f"--branch {printed.one_line(start, 80)!r} cannot start a branch name: letters, digits and . _ - /, such as team/ or fix-login")
    return name


def _worktree_lock(root: Path) -> threading.Lock:
    """One lock per repository: keyed by its common git folder, which every linked worktree of it shares."""
    rc, common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    key = os.path.normcase(str(canonical(common if rc == 0 and common else root)))
    with _WT_LOCKS_GUARD:
        return _WT_LOCKS.setdefault(key, threading.Lock())


def _upstream_state(root: Path, cfg: dict) -> dict | None:
    """The current branch's upstream, refreshed when [worktree] fetch is on. None = detached HEAD, no upstream or not
    a plain repository. `fetched` is False when the refresh failed: the upstream ref is then the last-fetched one and
    its distance is not trusted (the caller prints `fetch_error`)."""
    from .config import worktree_fetch, worktree_fetch_timeout
    from .runners import group_flags, kill_tree

    fetch, timeout = worktree_fetch(cfg), worktree_fetch_timeout(cfg)
    if not (root / ".git").exists() and not os.environ.get("GIT_DIR"):
        return None
    rc, ref = _git(root, "symbolic-ref", "--quiet", "HEAD")
    if rc != 0:
        return None
    branch = ref.removeprefix("refs/heads/")
    # Git does not accept refs/heads/<branch>@{u}; resolve its full upstream ref without short-name lookup.
    rc, upstream_ref = _git(root, "for-each-ref", "--format=%(upstream)", ref)
    if rc != 0 or not upstream_ref:
        return None
    rc, upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", upstream_ref)
    if rc != 0:
        return None
    state = {"branch": branch, "upstream_ref": upstream_ref, "upstream": upstream, "fetched": True}
    if fetch:
        rc, remote = _git(root, "config", "--get", f"branch.{branch}.remote")
        merge_rc, merge = _git(root, "config", "--get", f"branch.{branch}.merge")
        if rc != 0 or merge_rc != 0:
            return None
        remote_branch = merge.removeprefix("refs/heads/")
        error = ""
        try:
            proc = subprocess.Popen([git_exe(root), "fetch", "--", remote, remote_branch], cwd=root,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                    env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, **group_flags())
            try:
                _, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                if not kill_tree(proc.pid):
                    proc.kill()
                # Bound the drain too if a helper could not be stopped and still owns a pipe.
                proc.communicate(timeout=5)
                raise
            if proc.returncode != 0:
                error = next(iter((stderr or "").strip().splitlines()), f"exit {proc.returncode}")
        except subprocess.TimeoutExpired:
            error = f"timed out after {timeout}s"
        except OSError as e:
            error = next(iter(str(e).splitlines()), type(e).__name__)
        if error:
            state["fetched"] = False
            state["fetch_error"] = f"git fetch {remote} {remote_branch} failed: {error}"
    return state


def _count(root: Path, spec: str) -> int | None:
    rc, out = _git(root, "rev-list", "--count", spec)
    return int(out) if rc == 0 and out.isdigit() else None


BASE_TIP = ("ccx: tip: --base upstream (or `ccx config set worktree.base upstream`) starts the worktree from the "
            "upstream instead")


def _local_git_env() -> dict:
    # A partial clone may otherwise fetch missing objects while inspecting a ref or checking out the tree.
    return {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_TERMINAL_PROMPT": "0"}


class BranchUnavailable(ValueError):
    """No work was started because the selected worktree base is no longer available as requested."""


def branch_start(cwd: Path, name: str, *, mode: str = "write", worktree: bool = True,
                 expected: dict | None = None) -> dict:
    """Only literal, existing branch refs. No DWIM, symbolic aliases, rev expressions or upstream refresh."""
    if mode != "write" or worktree is not True:
        raise ValueError("--from-branch requires a write run with --worktree")
    if expected and expected.get("base_parts"):          # a piece of a list, from what those before it left (handon.py): these commits
        if _git(cwd, "cat-file", "-e", expected["base_sha"] + "^{commit}")[0]:
            raise BranchUnavailable(f"the commit {expected['base_sha'][:12]} that it was to start from is gone")
        return dict(expected)
    heads, remotes = "refs/heads/", "refs/remotes/"
    if not isinstance(name, str) or not name or not name.isprintable() or name != name.strip():
        raise ValueError("--from-branch needs a nonempty branch name")
    short = name.removeprefix(heads) if name.startswith(heads) else name.removeprefix(remotes)
    if (name.startswith("refs/") and not name.startswith((heads, remotes))
            or short.startswith("-") or short in ("HEAD", "@") or not short
            or name.startswith(remotes) and "/" not in short
            or _git(cwd, "check-ref-format", heads + short)[0]):
        raise ValueError(f"invalid branch name {name!r}")
    refs = [name] if name.startswith("refs/") else [heads + name] + ([remotes + name] if "/" in name else [])
    # A for-each-ref pattern also matches children. Compare the exact full names, including case.
    r = subprocess.run([git_exe(cwd), "for-each-ref", "--format=%(refname)%09%(symref)%09%(objecttype)%09%(objectname)",
                        *refs], cwd=cwd, env=real_objects(_local_git_env()), stdin=subprocess.DEVNULL, capture_output=True)
    wanted = {ref.encode("utf-8") for ref in refs}
    matches = [row.split(b"\t") for row in r.stdout.splitlines() if row.partition(b"\t")[0] in wanted]
    if r.returncode or not matches:
        raise BranchUnavailable(f"branch {name!r} not found locally or unavailable (no fetch)")
    if len(matches) != 1:
        raise BranchUnavailable(f"ambiguous branch {name!r}: use {heads}{name} or {remotes}{name}")
    ref, alias, kind, sha = matches[0]
    if alias or kind != b"commit" or not re.fullmatch(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise BranchUnavailable(f"branch {name!r} must point directly to a local commit")
    info = {"worktree_base": "branch", "base_ref": ref.decode("utf-8"), "base_sha": sha.decode("ascii")}
    if expected is not None and info != expected:
        raise BranchUnavailable(f"branch {name!r} changed after preflight; check the branch and retry")
    return info


def branch_has_path(cwd: Path, sha: str, value: str) -> bool:
    """Relative inputs will be read at the new worktree's root, even when invoked in a subdirectory."""
    path = Path(os.path.normpath(value))
    if path.is_absolute():
        return path.exists()
    if path.anchor or ".." in path.parts:
        return False
    spec = f"{sha}:{path.as_posix()}" if path.parts else f"{sha}:"
    return subprocess.run([git_exe(cwd), "cat-file", "-e", spec], cwd=cwd, env=real_objects(_local_git_env()),
                          stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def base_preview(cwd: str | Path, base: str | None = None) -> dict:
    """What a worktree started now would be based on, from local refs only (no fetch): for the parent of
    `ccx run --bg --worktree`, which tells the person before detaching (the detached child fetches and warns again,
    in its log). {} when there is nothing to say."""
    from .config import worktree_base
    cfg = load_config()
    base = base or worktree_base(cfg)    # a bad [worktree] base fails here, before detaching, not in the child's log
    try:
        rc, top = _git(canonical(cwd), "rev-parse", "--show-toplevel")
        if rc != 0:
            return {}
        root = canonical(top)
        state = _upstream_state(root, {**cfg, "worktree": {**(cfg.get("worktree") or {}), "fetch": False}})
        if state is None:
            return ({"worktree_base": "head", "note": "no usable upstream: the worktree will start from the local HEAD"}
                    if base == "upstream" else {})
        if base == "upstream":
            out = {"worktree_base": "upstream", "base_ref": state["upstream"]}
            ahead = _count(root, f"{state['upstream_ref']}..HEAD")
            if ahead:
                out["local_ahead"] = ahead
                out["warning"] = (f"{state['branch']} has {ahead} local commit(s) not in {state['upstream']}; the "
                                  "worktree starts without them")
            return out
        behind = _count(root, f"HEAD..{state['upstream_ref']}")
    except Exception:  # noqa: BLE001 — a note only; never stops the run
        return {}
    if not behind:
        return {}
    return {"worktree_base": "head", "base_behind": behind,
            "warning": f"{state['branch']} is {behind} commit(s) behind {state['upstream']} (as of the last fetch); "
                       "the worktree starts from the local HEAD. Use --base upstream, or git pull first"}


def place_preview(cwd: Path, name_start: str | None = None, base: str | None = None, branch: dict | None = None) -> dict:
    """What `make_worktree` would make now, for `ccx run --dry-run`; and what it would refuse, raised before anything is
    made. The commit is by local refs, without a fetch. {} outside git, where the run itself says so."""
    from .config import worktree_base
    rc, top = _git(cwd, "rev-parse", "--show-toplevel")
    if rc:
        return {}
    root, cfg = canonical(top), load_config()
    location = worktree_location(cfg)
    wt = worktree_path(root, "RUN_ID", location)
    if location not in WORKTREE_LOCATIONS:
        _named_folder(root, wt, location, look=True)
    if branch is None:
        rc, sha = 1, ""
        if (base or worktree_base(cfg)) == "upstream":
            rc, sha = _git(root, "rev-parse", "--verify", "-q", "@{upstream}^{commit}")
        branch = {"base_sha": sha if rc == 0 else _git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")[1]}
    name = branch_name(name_start, "RUN_ID")
    for up in [str(x) for x in PurePosixPath(name).parents][:-1]:       # git has no room for team/x beside a branch `team`
        if _git(root, "show-ref", "--verify", "-q", f"refs/heads/{up}")[0] == 0:
            raise ValueError(f"{'--branch: ' if name_start else ''}there is a branch {printed.shown(up)}, and git takes no branch {printed.shown(up)}/... beside it")
    return {"folder": str(wt), "branch": name, "from": branch["base_sha"] or None}


def _resolve_base(root: Path, cfg: dict, base: str) -> tuple[str | None, dict]:
    """(start point for `git worktree add`, facts for the run record). Every warning is printed here, before the
    sub-agent starts. head: start point None (git's default, HEAD), base_behind = how far HEAD trails the upstream.
    upstream: the full upstream ref; no upstream falls back to head with a note, never an error."""
    state = _upstream_state(root, cfg)
    if base == "upstream":
        if state is None:
            print("ccx: note: base = upstream, but the current branch has no usable upstream (none set, its "
                  "remote-tracking ref is gone, or HEAD is detached); the worktree starts from the local HEAD",
                  file=sys.stderr)
            return None, {"worktree_base": "head", "worktree_base_fallback": "no upstream"}
        # the commit, not the ref name: a fetch elsewhere between here and `git worktree add` cannot move the base
        rc, sha = _git(root, "rev-parse", "--verify", "--quiet", state["upstream_ref"] + "^{commit}")
        if rc != 0 or not sha:
            print(f"ccx: note: base = upstream, but {state['upstream']} does not resolve to a commit; the worktree "
                  "starts from the local HEAD", file=sys.stderr)
            return None, {"worktree_base": "head", "worktree_base_fallback": "no upstream"}
        info = {"worktree_base": "upstream", "base_ref": state["upstream"], "base_sha": sha}
        if state["fetched"]:
            info["base_behind"] = 0
        else:
            print(f"ccx: warning: {state['fetch_error']}; continuing from the last-fetched {state['upstream']}",
                  file=sys.stderr)
        ahead = _count(root, f"{sha}..HEAD")
        if ahead:
            info["local_ahead"] = ahead
            print(f"ccx: warning: {state['branch']} has {ahead} local commit(s) not in {state['upstream']}; the "
                  f"worktree starts from {state['upstream']} without them", file=sys.stderr)
        return sha, info
    if state is None:
        return None, {}
    if not state["fetched"]:
        print(f"ccx: warning: {state['fetch_error']}; continuing from local HEAD", file=sys.stderr)
        return None, {}
    behind = _count(root, f"HEAD..{state['upstream_ref']}")
    if behind is None:
        return None, {}
    if behind > 0:
        print(f"ccx: warning: {state['branch']} is {behind} commit(s) behind {state['upstream']}; "
              "the worktree starts from the local HEAD (git pull first if you want the newer base)",
              file=sys.stderr)
        print(BASE_TIP, file=sys.stderr)
    return None, {"base_behind": behind}


def make_worktree(cwd: Path, run_id: str, tries: int = 3, *, base_info: dict | None = None,
                  base: str | None = None, from_branch: str | None = None, branch_preview: dict | None = None,
                  name_start: str | None = None, link: bool = True) -> Path:
    """A new worktree on a branch of its own (`branch_name`) in the configured location (beside the repo by default), started from
    `base`: head = the local HEAD, upstream = the current branch's upstream; None = [worktree] base (default head).
    `from_branch` instead pins an existing local or remote-tracking branch without fetching.
    Threads of this process (the writers of one `ccx q run`
    or `ccx batch`) add theirs one at a time, so they never meet git's race above. Another process (a second ccx, a
    `ccx run --bg --worktree` beside it) still can: then this one tries again, up to `tries` times, on the branch git
    already made for it (deleting it first would read the worktrees again and meet the same race)."""
    from .config import WORKTREE_BASES, worktree_base
    cwd = canonical(cwd)
    top = subprocess.run([git_exe(cwd), "rev-parse", "--show-toplevel"], cwd=cwd, env=real_objects(),
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if top.returncode != 0:
        raise RuntimeError("--worktree needs a git repository")
    root = canonical(top.stdout.strip())
    cfg = load_config()
    location = worktree_location(cfg)
    if from_branch is not None:
        if base is not None:
            raise ValueError("choose either --base or --from-branch")
        info = branch_start(root, from_branch, expected=branch_preview)
        start = info["base_sha"]
    else:
        if base is None:
            base = worktree_base(cfg)
        elif base not in WORKTREE_BASES:
            raise ValueError("--base must be head or upstream")
        start, info = _resolve_base(root, cfg, base)
    if base_info is not None:
        base_info.update(info)
    wt, branch = worktree_path(root, run_id, location), branch_name(name_start, run_id)
    if location not in WORKTREE_LOCATIONS:
        _named_folder(root, wt, location)
    if location == "inside":
        if _git(root, "check-ignore", "-q", ".ccx/")[0] != 0:
            print("ccx: warning: worktree.location = inside, but git does not ignore .ccx/ in "
                  f"{root}. Add .ccx/ to {root / '.gitignore'} to keep worktrees out of git status; "
                  "ccx will not edit .gitignore.", file=sys.stderr)
    wt.parent.mkdir(parents=True, exist_ok=True)
    with _worktree_lock(root):
        # start is a commit, which never sets up tracking; --no-track stays as a guard (branch.autoSetupMerge)
        args = ["--no-track", "-b", branch, str(wt), start] if start else ["-b", branch, str(wt)]
        for n in range(tries):
            r = subprocess.run([git_exe(root), "worktree", "add", *args], cwd=root,
                               env=real_objects(_local_git_env() if from_branch is not None else None),
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                if from_branch is not None and (_git(wt, "rev-parse", "HEAD") != (0, start)
                                                or _git(wt, "symbolic-ref", "HEAD") != (0, f"refs/heads/{branch}")):
                    raise RuntimeError(f"worktree {wt} did not start on {branch} at {start}; nothing was dispatched")
                break
            if n + 1 == tries or not _WT_RACE.search(r.stderr or ""):
                raise RuntimeError("git worktree add failed: " + r.stderr.strip())
            if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[0] == 0:
                args = [str(wt), branch]      # git made this run's branch before the step that failed: use it
            try:
                wt.rmdir()                    # an empty folder git may have left (never one with files)
            except OSError:
                pass
            time.sleep(0.2 * (n + 1))         # the other process is mid-add: give it a moment to finish
    if brought := worktree_files.bring(root, wt, link=link):
        print(worktree_files.note(brought), file=sys.stderr)
        if base_info is not None:
            base_info["worktree_files"] = brought
    return wt


# pytest's own exit codes for "this command did not test anything": 4 = usage error (e.g. a file that does not
# exist), 5 = no tests collected. Neither says the work is wrong; the check itself is broken.
PYTEST_BROKEN = {4: "pytest usage error (exit 4): a named file or option does not exist",
                 5: "pytest collected no tests (exit 5): the paths or -k filter match nothing"}
_TOKEN = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")


def _cmd_word(name: str) -> str:
    """A file's name as one word of a cmd.exe line: in quotes unless it is plain (no name on Windows holds a `"`)."""
    return name if re.fullmatch(r"[\w./:+@~-]+", name) else f'"{name}"'


def _expand_globs(cmd: str, cwd: Path) -> str:
    """For cmd.exe, which knows neither globs nor single quotes, in one pass over the tokens: expand unquoted * / ?
    tokens relative to cwd the way a POSIX shell would (a token with no match stays as it is), and turn a
    single-quoted token with no double quote inside into a double-quoted one: `-k 'a or b'` reached pytest as three
    words there (exit 4, r5e-h: 5/80 checks broken). Only those tokens change; everything else, `&&`, `|` and
    redirects included, is kept character for character (never re-joined with shlex / list2cmdline)."""
    def one(tok: str) -> str:
        if len(tok) >= 2 and tok[0] == tok[-1] == "'" and "'" not in tok[1:-1] and '"' not in tok:
            return '"' + tok[1:-1] + '"'
        if any(c in tok for c in "\"'") or not any(c in tok for c in "*?") or tok.startswith("-"):
            return tok
        hits = sorted(glob.glob(tok, root_dir=str(cwd)))
        return " ".join(_cmd_word(h.replace("\\", "/")) for h in hits) if hits else tok
    words, new = _shell_words(cmd), []
    for t in words:
        n = t if t.isspace() else one(t)
        if n != t and t[0] != "'" and '"' in n and ("".join(new).count('"') % 2 or '^"' in cmd):
            n = t                       # to cmd.exe a quote is open here (a `\"` before): one more would close it
        new.append(n)
    if "".join(new).count("%") > 1:     # cmd.exe fills `%name%` in within quotes too: a glob whose names hold one stays
        new = [t if "%" in n and t[0] != "'" else n for t, n in zip(words, new)]
    return "".join(new)


_BOOL_WORDS = ("or", "and", "not")
_CMD_SEP = ("&&", "||", "|", ";", "&")


# #834: a token that is plainly a Windows file path: an optional drive, then names joined by single backslashes.
# Nothing else (quote, escape, glob, operator, regex) is ever rewritten.
_WIN_PATH_TOKEN = re.compile(r"[A-Za-z]:(?:\\[\w.\-]+)+|[\w.\-]+(?:\\[\w.\-]+)+")
_NOT_PLAIN = set("\"'`$*?[]{}()<>|&;!#~%^=\0\r\n\t")


def bash_form(check: str, windows: bool | None = None) -> str:
    r"""#834: the `--check` as a Git Bash sub-agent can write it. ccx runs the check under cmd.exe, so a Windows check
    spells paths with backslashes; Bash reads a backslash as an escape, so the sub-agent writes slashes, and a
    `Bash(<check>)` allow rule only matches the exact text. Returns the check with the backslashes of its file path
    words (`.venv\Scripts\python.exe`, `tests\test_a.py`, `C:\...\x.py`) turned into `/`, only on Windows. A word
    counts as a path only if it ends in a file extension and its last segment does not start with a dot (a folder
    like `.venv` in the middle is fine; `a\.b`, a regex, is not); anything
    else, and anything uncertain, returns the check unchanged and the caller adds no rule: a check ccx itself runs
    under Bash (`needs_bash`), any whitespace other than a plain space, any quote, escape or `\\`, a UNC path, a
    trailing backslash, a glob, an operator, `$`, `=`, and a backslash word that is no such path (`a\.b`, `a\d`)."""
    if not (os.name == "nt" if windows is None else windows) or "\\" not in check:
        return check
    from .check_shell import needs_bash
    if needs_bash(check):                       # ccx runs this one under Git Bash as written: the same command
        return check
    if any(c.isspace() and c != " " for c in check):      # bash splits words on blank/tab/newline only
        return check
    if _NOT_PLAIN & set(check) or "\\\\" in check or check.rstrip().endswith("\\"):
        return check
    parts = check.split(" ")
    for i, tok in enumerate(parts):
        if "\\" not in tok:
            continue
        if not _WIN_PATH_TOKEN.fullmatch(tok):
            return check
        segs = tok.split("\\")
        if not re.search(r"\.\w+$", segs[-1]) or any(not x or x.startswith(".") for x in segs[1:][-1:]) \
                or any(not x or x == "." for x in segs[1:]):
            return check
        if not re.match(r"[A-Za-z]:", tok) and any(len(x) == 1 for x in segs[1:]):
            return check
        parts[i] = tok.replace("\\", "/")
    return " ".join(parts)


def quote_k_expr(cmd: str) -> str:
    """A pytest `-k` / `-m` expression written without quotes (`-k undo or verify or verdict`) reached pytest as
    `-k undo` plus the paths `or`, `verify`, ... (exit 4: two units of the P1-10 audit judged "not ok" for that).
    Such an expression is put in double quotes, which both cmd.exe and a POSIX shell read as one argument; anything
    already quoted, and every other character of the command, is kept as it is."""
    if "pytest" not in cmd or not any(f" {w} " in f" {cmd} " for w in _BOOL_WORDS):
        return cmd
    words = _shell_words(cmd)
    idx = [i for i, t in enumerate(words) if not t.isspace()]
    out = list(words)
    k = 0
    while k < len(idx):
        if words[idx[k]] in ("-k", "-m") and k + 1 < len(idx):
            j = k + 1
            expr = []
            want_operand = True
            while j < len(idx):
                t = words[idx[j]]
                if t in _CMD_SEP or t.startswith(("-", '"', "'")) or any(c in t for c in "<>"):
                    break
                if want_operand:
                    expr.append(t)
                    want_operand = t == "not"            # `not x`: still an operand to come
                elif t in _BOOL_WORDS:
                    expr.append(t)
                    want_operand = True
                else:
                    break
                j += 1
            if len(expr) > 1 and not want_operand:
                first, last = idx[k + 1], idx[k + len(expr)]
                out[first:last + 1] = ['"' + " ".join(expr) + '"'] + [""] * (last - first)
            k = k + len(expr) + 1
            continue
        k += 1
    return "".join(out)


def _shell_words(cmd: str) -> list[str]:
    """cmd split into words and the whitespace runs between them (joined back, it is cmd again), tracking quote
    state the way the MSVC argv rules do: a `"` toggles it unless an odd number of backslashes comes right before
    it, and a `'` groups only outside double quotes. So a `'...'` inside a double-quoted argument
    (`"print('a b')"`, `--opt="a 'b c' d"`, one after a `\\"`) stays part of that word and is never rewritten on
    its own. An unclosed quote makes the rest of the line one word, which is then left as it is."""
    out: list[str] = []
    cur: list[str] = []
    dq = sq = False
    bs = 0
    for ch in cmd:
        if ch.isspace() and not dq and not sq:
            if cur:
                out.append("".join(cur))
                cur = []
            if out and out[-1].isspace():
                out[-1] += ch
            else:
                out.append(ch)
            bs = 0
            continue
        if ch == '"' and not sq and bs % 2 == 0:
            dq = not dq
        elif ch == "'" and not dq:
            sq = not sq
        bs = bs + 1 if ch == "\\" else 0
        cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def _typo_of(want: str, have: str) -> bool:
    """`have` is `want` with a typo (same folder, file name a letter or two off), not a different file that merely
    looks alike, so swapping it into the check is safe."""
    (wd, _, wn), (hd, _, hn) = want.rpartition("/"), have.rpartition("/")
    wn, hn = wn.removeprefix("test_"), hn.removeprefix("test_")
    return wd == hd and abs(len(wn) - len(hn)) <= 2 and difflib.SequenceMatcher(None, wn, hn).ratio() >= 0.85


def missing_test_paths(cmd: str, cwd: Path, *, base_sha: str | None = None) -> list[dict]:
    """`tests/....py` paths the check names that do not exist under cwd, each with close matches, so a check that
    could never pass (a guessed file name) stops before a sub-agent is paid to satisfy it."""
    known = None
    out = []
    for tok in _TOKEN.findall(cmd or ""):
        path = tok.strip("\"'").split("::")[0]
        pattern = r"(?:[\w.+@ -]+[/\\])*tests[/\\].*\.py" if base_sha else r"(\./)?tests[/\\].*\.py"
        if not re.fullmatch(pattern, path) or any(c in path for c in "*?"):
            continue
        if base_sha:
            # Never substitute a different test from the caller's checkout into a named-branch run.
            if not branch_has_path(cwd, base_sha, path):
                out.append({"path": path, "close": [], "sure": [], "prefix": []})
            continue
        if (cwd / path).exists():
            continue
        if known is None:
            tests = cwd / "tests"
            known = sorted(q.relative_to(cwd).as_posix() for q in tests.rglob("*.py")) if tests.is_dir() else []
        want = path.replace("\\", "/")
        stem = want.removesuffix(".py") + "_"
        # these two are written into the check in its place: only plain names
        prefix = [] if "::" in tok else [k for k in known if k.startswith(stem) and "/" not in k[len(stem):]]
        sure = [k for k in known if _typo_of(want, k)]
        if not all(re.fullmatch(r"[\w./+@~-]+", k) for k in prefix + sure):
            prefix = sure = []                  # nor another one instead: the person says which
        out.append({"path": path, "close": difflib.get_close_matches(want, known, n=3, cutoff=0.5),
                    "sure": sure, "prefix": prefix})
    return out


def _read_chunk(fd: int) -> bytes:
    """One blocking read of a check's pipe (its own function, so a test can make it fail without touching `os.read`,
    which Popen itself uses)."""
    return os.read(fd, 65536)


class _Pipe:
    """One of a check's output pipes, read by a daemon thread of its own (#963), instead of communicate(), whose
    Windows reader threads ccx could only find through a private Popen attribute (#912).
    `f` is Popen's file object for the pipe, held here as long as the thread runs, so nothing closes it in another
    thread while a read is blocked (on Windows that close waits for the read: #911/#912). From start() on only the
    thread touches it: it reads `f.fileno()` in chunks and closes `f` once, at EOF or after an error (POSIX also once
    dropped). The lock covers only the dropped flag and the kept chunks, never a read. When the thread ends it sets
    `finished` and puts itself on `done` (shared by a command's two pipes), so _wait sees either reader end at once."""

    def __init__(self, f, done: queue.Queue | None = None):
        self.f, self.chunks, self.dropped, self.error, self.started = f, [], False, None, False
        self.finished, self.done = False, queue.Queue() if done is None else done
        self.encoding, self.errors = getattr(f, "encoding", None), getattr(f, "errors", None)   # None: binary mode
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._read, daemon=True, name="ccx-check-pipe")

    def start(self) -> None:
        self.started = True                        # set first: once the thread may run, only it closes f
        try:
            self.thread.start()
        except RuntimeError:                       # "can't start new thread": no thread, so f is ours to close. Not on
            self.started = False                   # a Ctrl-C inside start(): the thread may run already, f stays its
            self._close()
            raise

    def _close(self) -> None:
        try:
            self.f.close()
        except Exception:  # noqa: BLE001
            pass

    def _read(self) -> None:
        sel = None
        try:
            fd = self.f.fileno()
            if os.name != "nt":                    # POSIX: wake up now and then, so a dropped pipe is closed, as before
                import selectors
                sel = (selectors.PollSelector if hasattr(selectors, "PollSelector") else selectors.SelectSelector)()
                sel.register(fd, selectors.EVENT_READ)
            while True:
                if sel is not None:
                    if self.dropped:
                        break
                    if not sel.select(0.2):
                        continue
                data = _read_chunk(fd)
                if not data:
                    break
                with self.lock:
                    if not self.dropped:           # Windows: drained to EOF after a give-up, as before, but not kept
                        self.chunks.append(data)
        except Exception as e:  # noqa: BLE001 — raised by the main thread (_wait), not printed by this one
            self.error = e
        finally:
            try:
                if sel is not None:
                    sel.close()
            finally:
                self._close()
                self.finished = True               # after `error` and the close: _wait reads them once it sees this
                self.done.put(self)

    def take(self) -> bytes:
        """Everything kept so far; the list is emptied, so the chunks and the joined bytes never both stay."""
        with self.lock:
            data, self.chunks = b"".join(self.chunks), []
        return data

    def drop(self) -> bytes:
        """Give up on the pipe: what was kept, and from now on nothing is. A pipe no thread reads is closed here."""
        with self.lock:
            self.dropped = True
            data, self.chunks = b"".join(self.chunks), []
        if not self.started:
            self._close()
        return data

    def text(self, data: bytes, complete: bool):
        """`data` as text mode gives it: decoded at once, then universal newlines (Popen._translate_newlines, and what
        TextIOWrapper.read() gives). Output cut by a give-up (`complete` False) leaves out a character cut at its end."""
        if self.encoding is None:
            return data
        if complete:
            s = data.decode(self.encoding, self.errors)
        else:
            s = codecs.getincrementaldecoder(self.encoding)(self.errors).decode(data, final=False)
        return s.replace("\r\n", "\n").replace("\r", "\n")


def _wait(proc, pipes, end: float) -> None:
    """communicate()'s wait: both pipes to EOF, then the process; TimeoutExpired at `end` (monotonic). Whichever reader
    ends first is seen at once (through `done`), and its error, if any, is raised then, even while the other pipe is
    still open. The order matters: the process is reaped only once both pipes are done, so after a timeout or a
    reader's error it is not reaped yet and the kill that follows cannot reach a reused pid (POSIX)."""
    while True:
        for p in pipes:
            if p.finished and p.error is not None:
                raise p.error
        if all(p.finished for p in pipes):
            break
        try:
            pipes[0].done.get(timeout=max(0.0, end - time.monotonic()))
        except queue.Empty:
            raise subprocess.TimeoutExpired(proc.args, None) from None
    proc.wait(max(0.0, end - time.monotonic()))


class Stopped(Exception):
    """`ccx stop` ended the command `run_tree` was running (what it had written), or came before it was started."""

    def __init__(self, stdout=None, stderr=None, started: bool = True):
        super().__init__("stopped by `ccx stop`")
        self.stdout, self.stderr, self.started = stdout, stderr, started


def _end_tree(proc, job, pipes) -> bool:
    """Kill the tree under a process this `Popen` started, then wait up to 5 s for its pipes and itself; True if ccx
    gave up on that (something outside the tree still holds a pipe, a reader failed, or the root did not exit), when
    the output collected is what had arrived. The tree first, while its parent links still lead from proc.pid to
    everything under it (a child started before the job took the root is reached only that way), then the job, which
    also holds the orphans those links no longer reach (#911)."""
    from .runners import _tree_job_end, kill_tree

    kill_tree(proc.pid)
    if job is not None:
        _tree_job_end(job)
    try:
        _wait(proc, pipes, time.monotonic() + 5)
        return False
    except Exception:  # noqa: BLE001 — a timeout or a reader's error: either way the output may be incomplete
        proc.kill()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        return True


def run_tree(*popen_args, timeout: float, capture_output: bool = True, stop_file: Path | None = None,
              awake: Awake | None = None, **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run that, on timeout, kills the whole process tree (#571). subprocess.run kills only the child; with
    shell=True on Windows that is cmd.exe, and communicate() then waits for the real command to end by itself.
    The child gets its own process group (runners.group_flags) so kill_tree can stop it and everything under it.
    Raises TimeoutExpired carrying the output collected so far, like subprocess.run. With `stop_file` (#828), the file
    appearing ends the same tree and raises Stopped; if it is there already, nothing is started. A command that ended
    by itself keeps its result. Output is read by ccx's own threads (_Pipe, #963), as text mode gives it; no `input`
    and no stdin pipe.
    Windows (#911): the child is also put in a Job Object right after it starts, so ending the tree also ends an orphan
    whose parent already exited, which `taskkill /T` cannot find. A command that ends normally leaves what it started
    running. If the job cannot be made or joined, the kill is today's alone, and the returned CompletedProcess or the
    raised exception carries `tree_job` (why). Known limits: a process that left the tree before the job held the root
    (a tiny window right after the start) or that the job does not hold (POSIX: one that called setsid, #959) is not
    killed. If it holds the pipes, ccx gives up waiting about 5 s after the kill: the exception carries what had arrived
    and `gave_up` True (also when a reader failed or the root did not exit by then). A root that already ended cannot
    join, so the children it started are outside the job and no `tree_job` is left. If a join fails for another reason
    and the root ends just before the poll() that checks for this, that real fallback is taken for an ended root and
    leaves no `tree_job` either. A second Ctrl-C inside the `finally` below can still skip its end of the job.
    Linux (#959): such a process is still not ended, but reported. The check's environment carries a token of its own
    (CCX_CHECK_TREE); after a timeout or a stop ccx reads /proc for at most 2 s for processes that still carry it (read
    only; not those in the group the kill reached) and puts on the exception `tree_left` = (how many, whether it
    could look at all of them), naming them (pid, start time, comm) in `tree_job`. None on other platforms, or where
    /proc cannot be read as ours (then `tree_job` says why, on every run, as the Windows fallback does). The count can
    be too low: a process that dropped the token (`env -i`, a tool passing on only some variables, `systemd-run`),
    one ccx may not read (another user's, not dumpable) or one that overwrote its initial environment is missed."""
    from .runners import (_tree_job_add, _tree_job_close, _tree_job_end, _tree_job_env, _tree_job_left, _tree_job_new,
                          group_flags, kill_tree)

    assert capture_output and "input" not in kwargs and kwargs.get("stdin") is not subprocess.PIPE
    if stop_file is not None and stop_file.exists():
        raise Stopped(started=False)
    job, why = _tree_job_new()                     # before Popen: only the join is left between the start and the job
    env = _tree_job_env(job, kwargs.get("env"))    # Linux (#959): a copy carrying the check's token, else None
    if env is not None:
        kwargs["env"] = env
    finished = False
    try:
        proc = subprocess.Popen(*popen_args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_flags(), **kwargs)
        note, stopped, timed_out, gave_up, pipes = "", False, False, False, ()
        awake = awake or Awake()
        end = awake.now() + timeout
        try:                                       # the join and the readers are inside: a Ctrl-C still kills and reaps
            if job is not None:
                why = _tree_job_add(job, proc.pid)
                if why:
                    # Windows only, so poll() here is safe: Popen holds the process handle and the pid cannot be reused
                    # (the rule below is about POSIX). A command that already ended cannot join a job: no fallback
                    if proc.poll() is not None:
                        why = ""
                    j, job = job, None             # cleared first: a Ctrl-C here never ends or closes it twice
                    _tree_job_close(j)
            note = f"unavailable ({why})" if why else ""
            # the readers only after the join, so nothing comes between the start and the job (#911); until they
            # exist, `pipes` is empty and a Ctrl-C closes the two pipes below, no thread reading them
            done = queue.Queue()
            pipes = (_Pipe(proc.stdout, done), _Pipe(proc.stderr, done))
            for p in pipes:
                p.start()
            while True:                            # in short waits: a night's sleep in between is not the command's time
                try:
                    _wait(proc, pipes, time.monotonic() + max(0.0, min(STOP_POLL_SEC, end - awake.now())))
                    finished = True
                    break
                except subprocess.TimeoutExpired:
                    # no poll() / wait() before the kill: until it is reaped, proc.pid is no other process's
                    if stop_file is not None and stop_file.exists():
                        stopped = True
                        gave_up = _end_tree(proc, job, pipes)
                        break
                    if awake.now() >= end:
                        raise
        except subprocess.TimeoutExpired:
            gave_up, timed_out = _end_tree(proc, job, pipes), True
        except BaseException:                      # e.g. Ctrl-C (the new group no longer shares our terminal), a reader
            kill_tree(proc.pid)
            if job is not None:
                _tree_job_end(job)
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
            for p in pipes:
                p.drop()
            if not pipes:                          # before the readers existed: nothing reads these pipes
                for f in (proc.stdout, proc.stderr):
                    try:
                        f.close()
                    except Exception:  # noqa: BLE001
                        pass
            raise
        # decoded only here: the process may be reaped, and an error now must not reach the kill_tree above
        out, err = (p.text(p.drop(), False) if gave_up else p.text(p.take(), True) for p in pipes)
        # Linux (#959): after a timeout or a stop, which processes the check started are still running (read only)
        left, left_note = _tree_job_left(job, "stop" if stopped else "timeout") if stopped or timed_out else (None, "")
        note = "; ".join(x for x in (note, left_note) if x)
        if timed_out:
            e = subprocess.TimeoutExpired(proc.args, timeout, output=out, stderr=err)
            e.tree_job, e.gave_up, e.tree_left = note, gave_up, left
            raise e from None
        if stopped:
            e = Stopped(out, err)
            e.tree_job, e.gave_up, e.tree_left = note, gave_up, left
            raise e
        r = subprocess.CompletedProcess(proc.args, proc.returncode, out, err)
        r.tree_job = note
        return r
    finally:
        if job is not None:
            j, job = job, None
            if not finished:                       # e.g. a second Ctrl-C while taskkill ran skipped the end above
                _tree_job_end(j)
            _tree_job_close(j)


STOP_POLL_SEC = 0.5       # how often a running check looks for `ccx stop`'s file


NO_CWD_EXE_VAR = "NoDefaultCurrentDirectoryInExePath"


def no_cwd_exe_env(env: dict[str, str]) -> dict[str, str]:
    """`[check] no_cwd_exe` (#753): a copy of `env` that makes cmd.exe skip the current directory (the task repo)
    when it looks up a bare program name. cmd.exe reads the variable from the environment it was started with
    (the `env=` we pass), not from ccx's own."""
    out = {k: v for k, v in env.items() if k.upper() != NO_CWD_EXE_VAR.upper()}
    out[NO_CWD_EXE_VAR] = "1"
    return out


def _cwd_exe_hint(ran: str, cwd: Path, env: dict[str, str], why: str) -> str:
    """Where cmd.exe was told to skip the task directory (`why`), a failed check whose first word is a program that sits in the task directory
    and is not on PATH was probably not found: say it needs `.\\name`. cmd.exe's exit code for "not found" is 1
    through subprocess, the same as any failure, so the missing PATH entry is the evidence. "" if there is none."""
    m = _TOKEN.match(ran.strip())
    word = m.group(0).strip("\"'") if m else ""
    if not word or any(c in word for c in "\\/:"):
        return ""
    pathext = next((v for k, v in env.items() if k.upper() == "PATHEXT"), ".COM;.EXE;.BAT;.CMD")
    exts = [""] if "." in word else [e for e in pathext.split(";") if e]
    from .runners import which
    if which(word, path=env.get("PATH") or env.get("Path")):
        return ""
    try:
        names = {f.name.lower(): f.name for f in Path(cwd).iterdir() if f.is_file()}     # the name as it is on disk
    except OSError:
        return ""
    for ext in exts:
        real = names.get((word + ext).lower())
        if real:
            return (f"ccx: {why}, so cmd.exe does not look for {word!r} in the task directory "
                    f"({cwd}); if it was not found, write .\\{real} in --check to run that file")
    return ""


# #827: words a shell runs itself, so "not on PATH" says nothing about them. cmd.exe: its internal commands
# (check_programs.CMD_INTERNAL). POSIX sh/bash: the reserved words and builtins of the bash manual.
_SH_BUILTIN = frozenset("""alias bg bind break builtin caller case cd command compgen complete continue declare dirs
    disown do done echo elif else enable esac eval exec exit export false fc fg fi for function getopts hash help
    history if in jobs kill let local logout mapfile popd printf pushd pwd read readarray readonly return select set
    shift shopt source suspend test then time times trap true type typeset ulimit umask unalias unset until wait while
    """.split())
_PLAIN_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*\Z")


def _env_get(env: dict[str, str], name: str) -> str | None:
    return next((v for k, v in env.items() if k.upper() == name), None)


def _relative_path_entry(path: str, posix_shell: bool) -> bool:
    """A PATH entry the shell resolves against the task directory, which `runners.which` (absolute entries only on
    Windows, the ccx process's own directory on POSIX) cannot see: a relative entry such as `.`, `C:sub` or a
    directory name with a backslash, for cmd.exe; an empty entry, `.`, `node_modules/.bin`, `~/x` for a POSIX shell. cmd.exe skips an empty entry and an unexpanded
    `%VAR%` one, so those are no reason to hold back."""
    for entry in path.split(";" if not posix_shell else ":"):
        entry = entry.strip().strip('"')
        if posix_shell:
            if not entry.startswith("/"):
                return True
        elif entry and not entry.startswith("%") and not re.match(r"[A-Za-z]:[\\/]|\\\\", entry):
            return True
    return False


def _task_dir_file(word: str, cwd: Path, env: dict[str, str]) -> str:
    """The file in the task directory cmd.exe would run for the bare name `word` (PATHEXT of `env`), as named on disk."""
    exts = [""] if "." in word else [e for e in (_env_get(env, "PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
    try:
        names = {f.name.lower(): f.name for f in Path(cwd).iterdir() if f.is_file()}
    except OSError:
        return ""
    return next((names[(word + e).lower()] for e in exts if (word + e).lower() in names), "")


def _unresolved_program(ran: str, cwd: Path, env: dict[str, str], posix_shell: bool) -> str:
    """#827: the check's first word when it is a bare program name that neither PATH nor (cmd.exe, current directory
    not skipped) the task directory can supply, else "". Judged before the run; the caller marks the check broken
    only if it then also failed. Anything that is not plainly "one program, then arguments" gives "" (never a
    verdict): a path, a quoted word, `VAR=x prog`, a shell builtin (cmd.exe: by its letters, so `cd..` and `echo.`
    too), a `|`, `&` or `;` after the first word, and a PATH entry the shell would resolve against the task directory.
    Not used for Git Bash on Windows: it adds its own `/usr/bin` to PATH, which this lookup cannot see."""
    m = _TOKEN.match(ran.strip())
    word = m.group(0) if m else ""
    rest = ran.strip()[len(word):].replace("&&", " ")
    if not _PLAIN_WORD.match(word) or any(c in rest for c in "|&;\n`") or "$(" in rest:
        return ""
    if posix_shell:
        if word in _SH_BUILTIN:
            return ""
    elif re.match(r"[A-Za-z]+", word).group(0).lower() in CMD_INTERNAL:
        return ""
    path = _env_get(env, "PATH") or ""
    if _relative_path_entry(path, posix_shell):
        return ""
    from .runners import which
    pathext = _env_get(env, "PATHEXT") or ".COM;.EXE;.BAT;.CMD"
    if which(word, path=path, exts=None if posix_shell else tuple(e for e in pathext.split(";") if e)):
        return ""
    if not posix_shell and not any(k.upper() == NO_CWD_EXE_VAR.upper() for k in env) and _task_dir_file(word, cwd, env):
        return ""                                                   # cmd.exe looks in "." too
    return word


def _left_hint(e) -> str:
    """What a timed-out or stopped check's `tail` adds about processes it started that may still be running. Linux
    (#959) counts them (`tree_left`), always as "at least": a process that dropped the marker or cannot be read is
    missed; otherwise, or when it found none, ccx can only say so when it gave up waiting on a held pipe (#963). Never
    a pid: the tail goes into prompts (a sub-agent's retry, accept, merge, review), where one could be taken for a
    kill, and the list may hold a process this check did not start (so the count may be high too). The pids are under
    `tree_job` in the check's record, never in what ccx prints for an agent: a run's run.json (`check.tree_job`, also
    for merge's checks), a relay record file (`check_result.tree_job`), the `q accept` ledger event
    (`check.tree_job`)."""
    left = getattr(e, "tree_left", None)
    if left:
        n, done = left
        if n:
            s = n != 1
            return (f"; at least {n} process{'es' if s else ''} it started {'are' if s else 'is'} still running (ccx "
                    f"did not end {'them' if s else 'it'}; pids and start times under tree_job in this check's record)")
        if not done:
            return "; ccx could not finish checking for processes it started (see tree_job in this check's record)"
    return "; some of its processes may still be running" if getattr(e, "gave_up", False) else ""


def printed_end(text: str, size: int) -> str:
    """The last `size` characters of what a check printed, without what looks like a key: this goes to the AI that did the
    work, to its reviewer, into the record and onto the page."""
    from .check_baseline import LOG_BYTES
    from .transcript import without_keys
    return without_keys(text[-LOG_BYTES:])[-size:]


def _error_lines(text: str, tail: str) -> list[dict]:
    """The lines of a failed check's output that look like errors, when its end (`tail`) does not show them, without what looks
    like a key. Of a very long output its two ends are looked at. Help for whoever goes on: the end is there without it."""
    from .check_baseline import LOG_BYTES
    from .checkerrors import errors
    from .transcript import without_keys
    try:
        if len(text) > 4 * LOG_BYTES:
            text = text[:2 * LOG_BYTES].rpartition("\n")[0] + "\n\n" + text[-2 * LOG_BYTES:].partition("\n")[2]
        return errors(without_keys(text), tail)
    except Exception:  # noqa: BLE001
        return []


def run_check(cmd: str, cwd: Path, timeout: int = 900, tail_chars: int = 800, *,
              log_dir: Path | None = None, log_name: str = "check", env: dict | None = None,
              stop_file: Path | None = None, watch_git: bool = True, base=None) -> dict:
    """The lead's acceptance command, run by ccx after the sub-agent says it is done (not trusting its report).
    `broken` (status check_broken) = the command could not test anything or its result does not count, which is not a verdict on the work. Nor is a
    result when ccx's own settings or approvals changed meanwhile (`own_files_changed`, own_files.py).
    `tail_chars`: how much of the end of its output is kept (a focused retry hands the sub-agent ~2000). A failed check, or
    one whose report says that a test failed, also gets `errors` (checkerrors.py).
    `stop_file` (#828): once it is there the command is ended with its process tree, or not started; the result then
    has no verdict (`passed` None, `stopped` True).
    `watch_git` (#1656): a check that changed the repository's git config says so (`git_config_changed`), and does not
    pass when git would start a program because of it (`git_held`). A run compares by itself, from its own start.
    While the repository is held, whoever caused that, the command is not started and does not pass either.
    `base` (#774): a commit, tree or check_programs.Start from before the work, when that is not (or is earlier than)
    what undo.json in `log_dir` says."""
    from . import check_programs, gitconfig, nested
    from .runners import without_launcher_vars
    from .check_shell import NO_BASH, every_line, find_bash, needs_bash, posix_shell

    not_run: dict = {}
    if gitconfig.settle(None, cwd, None, not_run):              # #1656: a check may well start git
        return {"cmd": cmd, "exit": -1, "passed": False, "seconds": 0.0, **not_run,
                "tail": "not started: " + gitconfig.said_held(not_run["git_held"])}
    git_config = gitconfig.state(cwd) if watch_git else None
    ran = quote_k_expr(cmd)
    check_env = without_launcher_vars(os.environ if env is None else env)
    from .plan_check import env_for
    check_env = env_for(log_dir, check_env, cmd)   # a plan's file checks: git's path, where changes count from
    unread = False
    try:
        cfg = load_config()
    except (OSError, ValueError):                  # settings that cannot be read: the names that ship with ccx
        if os.name == "nt":
            raise
        cfg, unread = {}, True
    check_env, withheld = childenv.for_check(check_env, cfg)
    no_cwd_exe = os.name == "nt" and check_no_cwd_exe(cfg)
    if no_cwd_exe:
        check_env = no_cwd_exe_env(check_env)
    hub = Paths(hub_dir())
    own = own_files.look(hub)
    bash_required = os.name == "nt" and needs_bash(ran)
    bash = find_bash(check_env) if bash_required else None
    # Bash must see the original quotes/globs, rather than cmd.exe's rewrites.
    broken = NO_BASH if bash_required and not bash else ""
    if not broken:
        try:
            ran = every_line(ran, posix_shell(bash, os.name == "nt"), lambda line: _expand_globs(line, cwd))
        except ValueError as e:
            broken = str(e)
    # before the run: a program that deletes itself while the check runs must still be seen (#774)
    planted = check_programs.Found()
    if os.name == "nt" and _env_get(check_env, NO_CWD_EXE_VAR.upper()) is None:
        start, given = check_programs.start_of(log_dir), base or check_env.get("CCX_CHECK_BASE")
        given = given if isinstance(given, check_programs.Start) else check_programs.Start(given)
        start = start._replace(first=given if base else start.first) if start.ref else given
        planted = check_programs.look(ran, cwd, check_env, _git, start, skip=check_skip_new_programs(cfg),
                                      cmd_exe=not bash_required)
        if planted.skip:
            no_cwd_exe, check_env = True, no_cwd_exe_env(check_env)
    unresolved = "" if bash else _unresolved_program(ran, cwd, check_env, os.name != "nt")
    stdout, stderr, cut, errors = "", "", False, []
    stopped = None
    login_hint = ""
    tree_job = None                 # the check's record only (never the tail): why the Windows Job Object (#911) or
                                    # the Linux /proc look (#959) could not be used; on Linux also what is still
                                    # running after a timeout or stop
    awake = Awake()                 # a duration: unmoved by wall-clock changes (#392)
    try:
        if broken:
            code, tail, stderr = -1, broken[-tail_chars:], broken
        else:
            invocation = [bash, "--noprofile", "--norc", "-c", ran] if bash else ran
            with nested.checking(hub, check_env := dict(check_env)):
                r = run_tree(invocation, shell=not bool(bash), cwd=cwd, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", env=check_env, awake=awake,
                             **({} if stop_file is None else {"stop_file": stop_file}))
            stdout, stderr = r.stdout, r.stderr
            tree_job = getattr(r, "tree_job", None)
            code = r.returncode
            if no_cwd_exe and not bash and code != 0:
                hint = _cwd_exe_hint(ran, cwd, check_env, "[check] no_cwd_exe is on" if not planted.skip else
                                     f"{planted.skip[0]} came in during the run and is named like a program on PATH")
                if not hint and planted.skip:
                    hint = (f"ccx: {', '.join(planted.skip[:3])} came in during the run and is named like a program on "
                            f"PATH: the check ran the one on PATH. If it is meant to run the new file, write "
                            f".\\{planted.skip[0]} in --check")
                if hint:
                    stderr = (stderr + "\n" if stderr and not stderr.endswith("\n") else stderr) + hint + "\n"
            hint, login_hint = childenv.check_hint(withheld, stdout + stderr, None if unread else cfg, code == 0)
            tail = printed_end(stdout + stderr, tail_chars)
            cut = len(tail) == tail_chars < len(stdout + stderr)
            errors = _error_lines(stdout + "\n" + stderr, tail) if code else []
            if hint:                    # above what it printed: whoever keeps only the end keeps the error itself
                tail = f"{hint}\n{tail}"
                stderr = (stderr + "\n" if stderr and not stderr.endswith("\n") else stderr) + hint + "\n"
    except subprocess.TimeoutExpired as e:
        tree_job = getattr(e, "tree_job", None)
        stdout = e.stdout or b""
        stderr = e.stderr or b""
        stdout = stdout.decode("utf-8", errors="replace") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
        code, tail = -1, f"timed out after {timeout}s"
        tail += _left_hint(e)
    except Stopped as e:
        stopped = e
        tree_job = getattr(e, "tree_job", None)
        stdout, stderr, code = e.stdout or "", e.stderr or "", -1
        after = f"after {awake.now():.0f}s" if e.started else "before the check started"
        tail = f"stopped by `ccx stop` {after}: no verdict"
        if e.started:
            tail += _left_hint(e)
    except OSError as e:
        # Only the new missing-Bash case is recoverable, including an executable
        # that disappeared after discovery. All pre-existing OS errors propagate.
        if not (bash_required and bash and cwd.is_dir() and not Path(bash).is_file()):
            raise
        broken = NO_BASH + f" ({str(e).replace(';', '.')})"
        code, tail = -1, broken[-tail_chars:]
        stderr = broken
    out = {"cmd": cmd, "exit": code, "passed": None if stopped else code == 0,
           "seconds": round(awake.now() + awake.slept(), 1), "tail": tail, **({"tail_cut": True} if cut else {}),
           **({"errors": errors} if errors else {})}
    if slept := awake.slept():             # part of `seconds`
        out["slept"] = slept
    if gitconfig.settle(git_config, cwd, None, out, by="a check command") and watch_git and not stopped:
        out.update(passed=False, tail=(tail + "\n" + gitconfig.said_held(out["git_held"])).strip())
    own_changed, own_longer = own_files.compare(hub, own)
    if own_longer:
        out["own_files_longer"] = own_longer
    if own_changed:
        out["own_files_changed"] = own_changed
        if not stopped:
            broken = own_files.said(own_changed)
            out.update(passed=False, tail=f"{broken}\n{out['tail']}")
    if code == 0 and not out["passed"]:
        login_hint = ""                 # it says "this check passed"; this one does not count
    if tree_job:
        out["tree_job"] = tree_job
    if stopped:                         # neither passed nor failed, and none of the judgements below apply
        out["stopped"] = True
        if not stopped.started:
            out["started"] = False
    if bash_required and "\\" in ran:
        out["shell_warning"] = ("Bash treats backslashes as escapes. Use forward slashes or quote Windows paths "
                                "carefully in --check")
    if log_dir is not None:
        from .check_baseline import failed_cases, save_logs
        out["failed_cases"] = failed_cases(stdout + "\n" + stderr, code)
        try:
            save_logs(out, stdout, stderr, log_dir, log_name)
        except OSError as e:                        # what was found is said, also with no room left for the logs
            if not (own_changed and diskroom.is_full(e)):
                raise
    if check_env.get("CCX_CHECK_ARTIFACTS") and not stopped:
        from .check_artifacts import save
        out["artifacts"] = save(check_env, cmd, ran, cwd, code, stdout, stderr)
    if withheld:
        out["env_withheld"] = withheld      # names only
    if login_hint:
        out["login_hint"] = login_hint
    if ran != cmd:
        out["ran"] = ran
    if not broken and not (stopped and not stopped.started):
        if planted.label:
            out["program_from_task_dir"] = planted.label
        if planted.skip:
            out["programs_passed_over"] = list(planted.skip)
    if broken:
        out.update(status="check_broken", broken=broken)
    elif stopped:
        pass
    elif unresolved and code != 0 and (code == 127 or os.name == "nt"):
        # cmd.exe says "not found" with exit 1 in the system's language, so there the unresolved word is the evidence;
        # a POSIX shell says it with 127, which a builtin or a found program does not give
        real = _task_dir_file(unresolved, cwd, check_env) if os.name == "nt" else ""
        where = (f"it is in the task directory as {real}, but cmd.exe does not search the current directory here "
                 f"(NoDefaultCurrentDirectoryInExePath), write .\\{real} in --check" if real
                 else "not on PATH, fix the check or PATH, not the code")
        out.update(status="check_broken", broken=f"check program not found: {unresolved} ({where}; "
                   f"ccx resume <run_id> --check \"...\")")
    elif code in PYTEST_BROKEN and "pytest" in cmd:
        out.update(status="check_broken", broken=PYTEST_BROKEN[code] + "; fix the check (ccx resume <run_id> "
                   "--check \"...\"), not the code")
    if out["passed"]:
        from .testsran import NOTE_FAILED, looked_at
        out.update(looked_at(cmd, stdout, stderr) or _check_doubt(cmd, cwd))
        if out.get("note") == NOTE_FAILED and (errors := _error_lines(stdout + "\n" + stderr, tail)):
            out["errors"] = errors                         # it ended well, and its report says that a test failed
    return out


def _check_doubt(cmd: str, cwd: Path) -> dict:
    """J7: when this command (here) passed work later judged wrong too often, say so with the result."""
    try:
        from .config import hub_dir
        p = Paths(hub_dir())
        g = ledger.check_trust(ledger.rows(p), p).get(ledger.check_key(cmd, str(cwd))[0])
    except Exception:  # noqa: BLE001 — a note, never a reason for the run to fail
        return {}
    if not g or not g["weak"]:
        return {}
    return {"weak": f"{g['wrong']}/{g['judged']} passed but judged wrong", "note": ledger.WEAK_CHECK_NOTE}


def _git(cwd: Path, *args: str, timeout: float | None = None) -> tuple[int, str]:
    run = subprocess.run if timeout is None else run_tree
    r = run([git_exe(cwd), *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, env=real_objects(), timeout=timeout)
    return r.returncode, r.stdout.strip()


def contains(root: Path, commit: str, part: str) -> bool:
    """Is the commit `part` in the history of `commit`? False also when git cannot tell."""
    return _git(root, "merge-base", "--is-ancestor", part, commit)[0] == 0


def _git_said(cwd: Path, *args: str) -> tuple[int, str]:
    """Like _git, for a command that changes files: (exit code, what git said on stderr and stdout), so that a failure
    can say why (#896: `git checkout failed: ` with nothing after it)."""
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, env=real_objects())
    return r.returncode, "\n".join(x for x in (r.stderr.strip(), r.stdout.strip()) if x)


def _added_since(repo: Path, base: str, head: str | None = None,
                 index_start: str | None = None) -> tuple[int, list[str], set[str]]:
    """(git's exit code, every path that differs from `base` now, the ones `base` does not have at all). Without
    renames (#897): with them git names only the new side of a `git mv` (or of a file it pairs up as moved), and
    the old name, which is in `base`, would be neither put back nor told about. A path `base` does not have but the
    index has now (#896: `git add` of a new file, the new name of a `git mv`) cannot be checked out from `base`.
    `head`, `index_start`: the snapshot's HEAD and its record of the index, to tell what the index held at the start
    (see _staged_and_gone)."""
    rc, items = _git_z(repo, "diff", "--no-renames", "--name-status", base)
    names: list[str] = []
    letters: dict[str, set[str]] = {}
    for letter, name in zip(items[::2], items[1::2]):
        if name not in letters:
            names.append(name)
        letters.setdefault(name, set()).add(letter)
    added = {n for n, ls in letters.items() if ls == {"A"}}
    if rc == 0:
        for n in _staged_and_gone(repo, base, head, set(letters), index_start):
            names.append(n)
            added.add(n)
    return rc, names, added


def _index_at_start(repo: Path, base: str, head: str | None, index_start: str | None) -> str | None:
    """What names the git index a run started with (`_staged_and_gone` says where each kind of snapshot has it), or
    None when nothing does."""
    if head == "HEAD":
        return index_start or None
    if not head:
        return None                                # nothing says what the index held at the start
    if base == head:
        return base
    rc, line = _git(repo, "rev-list", "--parents", "-n", "1", base)
    parts = line.split()
    if rc != 0 or len(parts) != 3 or parts[1] != head:
        return None                                # not the stash of a dirty start: the same
    return parts[2]                                # the commit `git stash create` made of the index


def _staged_and_gone(repo: Path, base: str, head: str | None, listed: set[str],
                     index_start: str | None = None) -> list[str]:
    """#1210: the paths the run put into the git index and then deleted from the disk (`git status`: `AD`). `git diff
    <base>` compares `base` with the files, and such a path is in neither, so it is in no listing; the index is the
    only place that has it. Found as: added in the index since `base`, and also since the index the run started with
    (a snapshot taken with something staged is a stash commit whose second parent is that index; a clean start is
    HEAD itself, whose second parent, if it is a merge, is no index). An entry that was already there is not the
    run's. With no commit at the start (head is the word HEAD) there is no commit to read the index from: the tree the
    snapshot recorded (`start_index`), else nothing is told. Empty when git cannot say: the entry stays, as before
    (undo does less, never more)."""
    rc, items = _git_z(repo, "diff", "--cached", "--no-renames", "--name-status", base)
    if rc != 0:
        return []
    new = [n for letter, n in zip(items[::2], items[1::2]) if letter == "A" and n not in listed]
    if not new:
        return []
    start = _index_at_start(repo, base, head, index_start)
    if start is None:
        return []
    if start != base:
        rc, items = _git_z(repo, "diff", "--cached", "--no-renames", "--name-status", start)
        if rc != 0:
            return []
        since_start = {n for letter, n in zip(items[::2], items[1::2]) if letter == "A"}
        new = [n for n in new if n in since_start]
    return new


def _same_blob(repo: Path, tree: str, rel: str) -> bool:
    """#898: whether the regular file at `rel` holds what `tree` has there, read the way git would add it (its
    filters, line endings). For a file out of the index but still on disk, which `git diff <tree>` always lists."""
    rc, listed = _git_z(repo, "ls-tree", tree, "--", rel)    # ls-tree matches names as they are, no wildcards
    want = None
    for entry in listed if rc == 0 else []:
        head, _, name = entry.partition("\t")
        parts = head.split()
        if name == rel and len(parts) == 3 and parts[1] == "blob" and parts[0].startswith("100"):
            want = parts[2]
    if want is None:
        return False
    rc, have = _git(repo, "hash-object", "--", rel)
    return rc == 0 and have == want


_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
              "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def _is_ignore_file(name: str) -> bool:
    return name.rstrip("/").rsplit("/", 1)[-1].casefold() == ".gitignore"       # git reads it so on a case-folding disk


def _rules_in(repo: Path, name: str) -> str:
    """The lines that say something in this .gitignore, or in `.git/info/exclude` (""), each byte as one character; "" when there
    are none. An OSError when it is there and cannot be read."""
    rc, at = (0, name) if name else _git(repo, "rev-parse", "--git-path", "info/exclude")
    try:
        text = (repo / at).read_bytes().decode("latin-1") if rc == 0 and at and not (name and (repo / at).is_symlink()) else ""
    except (FileNotFoundError, NotADirectoryError):
        return ""
    return "".join(x + "\n" for x in text.split("\n") if x.strip(" \t\r") and not x.startswith("#"))


def _unlisted_rules(repo: Path) -> dict[str, str] | None:
    """{file: its rules} of what tells git to ignore files and is in no list of git's: `.git/info/exclude` ("") and each .gitignore that
    is ignored itself (`.venv/.gitignore` holds `*`), but in no folder that is ignored as a whole. None: git cannot tell."""
    rc, there = _git_z(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "--", ":(glob,icase)**/.gitignore")
    if rc != 0:
        return None
    try:
        return {n: x for n in ("", *(n for n in there if _is_ignore_file(n) and not n.endswith("/"))) if (x := _rules_in(repo, n))}
    except OSError:
        return None


def _ignored_at_start(repo: Path, base: str, before: set[str], paths: list[str], edited: dict, own: dict | None) -> set[str]:
    """#1222: of these paths, those the .gitignore files of the run's start ignored. An ignored file is not in the
    snapshot's list of untracked files, so whether it was there before the run is told by the rules of the start; the
    rules of now are wrong once the run changed a .gitignore (it dropped the line that ignored `secret.env`, and the
    file looked like the run's new one). The start's files: the tracked ones as `base` holds them (it is the working
    tree of the start), the untracked ones (`before`) as they are now or, where the run changed one, as its copy of the start
    has it (`edited`, as undoback.touched says it, None: which text it had is not known; without a copy nothing can be told), and
    those that git does not list (`own`, see _unlisted_rules; None: ccx could not note them). They are put into a throwaway repository (no template, none of the
    environment's GIT_DIR and the like), and git's own `check-ignore` judges the names there (it needs no file to be
    there). Every path when that cannot be done: in doubt a file stays. The user's own git configuration (global
    excludes file) is read as it is now, and so is a `core.excludesFile` set in the repository's config: a run does
    not change them as a rule, and a rule only they add leaves more files in place."""
    import tempfile
    everything = set(paths)
    rc, tracked = _git_z(repo, "ls-tree", "-r", "--name-only", "--full-tree", base)
    if rc != 0 or own is None:
        return everything
    rules = [n for n in tracked if _is_ignore_file(n)]
    rules_there = {n for n in before if _is_ignore_file(n) and not n.endswith("/")}
    work = Path(tempfile.mkdtemp(prefix="ccx-ignore-"))
    clean = {k: v for k, v in real_objects().items() if k not in _REPO_VARS}
    try:
        r = subprocess.run([git_exe(work), "init", "-q", "--template=", str(work)], capture_output=True,
                           stdin=subprocess.DEVNULL, env=clean)
        if r.returncode != 0:
            return everything
        for n in rules:
            r = subprocess.run([git_exe(repo), "cat-file", "blob", f"{base}:{n}"], cwd=repo, capture_output=True,
                               stdin=subprocess.DEVNULL, env=real_objects())
            if r.returncode != 0:
                return everything
            (work / n).parent.mkdir(parents=True, exist_ok=True)
            (work / n).write_bytes(r.stdout)
        (work / ".git" / "info").mkdir(parents=True, exist_ok=True)
        ours = {n: x for n, x in edited.items() if n in rules_there - set(rules)}
        if None in ours.values() or ours and set(ours) - set(undoback.fetch(repo, ours, work / ".git" / "info")[0]):
            return everything
        for n in rules_there - set(rules):
            text = work / ".git" / "info" / str(list(ours).index(n)) if n in ours else repo / n
            if not text.is_file():                       # an untracked .gitignore of the start that is gone now
                return everything
            (work / n).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(text, work / n)
        for n, text in {"": _rules_in(repo, ""), **own}.items():                # an older ccx did not note them
            at = work / (n or ".git/info/exclude")
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_bytes(text.encode("latin-1"))
        r = subprocess.run([git_exe(work), "check-ignore", "--no-index", "-z", "--stdin"], cwd=work,
                           input=b"".join(b"./" + x.encode("utf-8") + b"\0" for x in paths), capture_output=True,
                           env=clean)
        if r.returncode not in (0, 1):
            return everything
        return {n[2:] for n in z_names(r.stdout)} & everything
    except OSError:
        return everything
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _maybe_there_before(repo: Path, staged: list[str], before: set[str], at_start=None) -> list[str]:
    """#896: of the paths the run added to the index, those that may have been on disk before it, which undo only
    takes out of the index and never moves: listed as untracked when the run started, also as a nested repository
    (`sub/`, which `git add` turns into `sub`) or under another case or Unicode form; in ccx's own `.ccx/` folder,
    never a new file of the run (#871); or ignored by git now (an ignored file is not in the snapshot's list, so
    whether it was there cannot be told). In doubt a file stays: also when git cannot say what it ignores.
    #1222: `at_start(paths)` says which of them the .gitignore files of the start ignored (see _ignored_at_start),
    when the run changed one: they stay too."""
    folded = {_folded(b.rstrip("/")) for b in before}
    out = [x for x in staged if _folded(x) in folded or x == ".ccx" or x.startswith(".ccx/")]
    rest = [x for x in staged if x not in out]
    if rest:
        # check-ignore reads its input as pathspecs and has no --literal-pathspecs: `./` keeps a name that starts
        # with `:` from being read as pathspec magic; it matches no wildcard and says the path back as it was given
        r = subprocess.run([git_exe(repo), "check-ignore", "--no-index", "-z", "--stdin"], cwd=repo,
                           input=b"".join(b"./" + x.encode("utf-8") + b"\0" for x in rest), capture_output=True,
                           env=real_objects())
        ignored = ({n[2:] for n in z_names(r.stdout)} if r.returncode in (0, 1)
                   else set(rest))                                                  # cannot tell: it stays
        ignored |= at_start(rest) if at_start else set()
        out += [x for x in rest if x in ignored]
    return [x for x in staged if x in out]


def _index_tree(top: Path) -> str | None:
    """A tree object of the git index as it is, or None. Made from a copy of the index file: `git write-tree` on the
    real one would rewrite its cache (the snapshot leaves the index as it found it, #1232)."""
    import tempfile
    rc, real = _git(top, "rev-parse", "--git-path", "index")
    if rc != 0 or not real:
        return None
    src = Path(real) if Path(real).is_absolute() else top / real
    d = ""
    try:
        d = tempfile.mkdtemp(prefix="ccx-index-")
        if src.is_file():
            shutil.copy2(src, Path(d) / "index")
        r = subprocess.run([git_exe(top), "write-tree"], cwd=top, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL,
                           env=real_objects({**os.environ, "GIT_INDEX_FILE": str(Path(d) / "index")}))
        return r.stdout.strip() or None if r.returncode == 0 else None
    except OSError:
        return None
    finally:
        if d:
            shutil.rmtree(d, ignore_errors=True)


def _unborn(snap: dict) -> bool:
    """Whether a snapshot was taken in a repository with no commit yet: `undo_snapshot` then has the word HEAD for its
    base and for its head (git prints it back for a HEAD that names nothing)."""
    return snap.get("base") == "HEAD" and snap.get("head") == "HEAD"


def git_base(snap: dict) -> str:
    """What git is asked to compare with for a snapshot: its base, or, with no commit at the start, the tree the
    snapshot kept of the tracked files (`start_tree`, #1232). The word HEAD names no tree then, and after the run's
    first commit it names that commit, not the start (#1237). A snapshot written without the tree keeps the word: git
    cannot answer for it, and the callers say so. The record itself is unchanged (`base` stays HEAD)."""
    return str(snap.get("start_tree")) if _unborn(snap) and snap.get("start_tree") else str(snap.get("base"))


def undo_snapshot(cwd: Path, marks: bool = True) -> dict | None:
    """Before a write run: remember the exact working tree (incl. uncommitted edits) without touching it. Of the
    untracked files it keeps the names and, with `marks`, what tells whether they changed (#1558), not their text."""
    rc, top = _git(cwd, "rev-parse", "--show-toplevel")
    if rc != 0:
        return None
    born, head = _git(cwd, "rev-parse", "HEAD")
    big = {}
    if keptgit.active():
        rc, stash, big = changed_commit(Path(top), head)
    else:
        rc, stash = _git(cwd, "stash", "create")     # a commit object of the dirty tree; "" if clean
    if rc != 0 and keptgit.active():
        return None
    if rc != 0 and born == 0:
        # it refuses in the middle of a merge, say. That is no clean tree: going back to HEAD would drop what is there
        stash = _dirty_commit(cwd, head)
        if not stash:
            return None
    base = stash or head
    if not base:
        return None
    _, untracked = _untracked_record(Path(top))
    snap = {"repo": top, "base": base, "head": head, "untracked": untracked, **({"big": big} if big else {})}
    if marks:
        from .check_programs import programs_in         # #774
        snap["programs"] = programs_in(cwd)
        if (own := _unlisted_rules(Path(top))) != {}:
            snap["rules"] = own
    if marks and untracked:
        snap["untracked_marks"], snap["taken"] = untracked_marks(Path(top), untracked), time.time()
        if held := _key_blobs(Path(top), untracked):
            snap["key_blobs"] = held
    # #1232: with no commit yet, `stash create` gives nothing and `base` is the word HEAD, which names no tree. Keep
    # one of the tracked files as they are now, so that what the run changes can still be told (changed.diff_base);
    # undo and a resume read it for the base when there is no commit (git_base)
    if born != 0 and (tree := full_tree(cwd, tracked_only=True)):
        snap["start_tree"] = tree
        # #1210: the index as it was, to tell what the run added to it (a commit's second parent says it otherwise)
        if idx := _index_tree(Path(top)):
            snap["start_index"] = idx
    if marks and not keptgit.active():             # what was staged before this run is not the run's; a clean start: as in HEAD
        snap["index_began"] = head if born == 0 and not stash else _index_tree(Path(top))
    return snap


def _key_blobs(top: Path, untracked: list[str]) -> list[str]:
    """Git's ids of what the untracked files that look like they hold a key have in them, to know such a text again
    under another name (changed.py). The text itself is not kept."""
    keys = [n for n in untracked if is_key(n.strip('"'))]
    return sorted(set(blobs(top, keys).values())) if keys else []


def _dirty_commit(cwd: Path, head: str) -> str | None:
    """What `git stash create` gives, where it cannot: a commit on `head` of the tracked files as they are on disk. It
    has no second parent: what the index held is not known (_index_at_start then says so)."""
    tree = full_tree(cwd, tracked_only=True)
    if not tree:
        return None
    rc, made = _git(cwd, "-c", "user.name=ccx", "-c", "user.email=ccx@localhost", "-c", "commit.gpgSign=false",
                    "commit-tree", tree, "-p", head, "-m", "ccx: the tracked files before a run")
    return made if rc == 0 and made else None


_C_ESCAPES = {7: "a", 8: "b", 9: "t", 10: "n", 11: "v", 12: "f", 13: "r", 34: '"', 92: "\\"}


def _cquote(raw: bytes) -> str:
    """A name the way git prints it with core.quotepath on: in double quotes, \\" \\\\ and the control characters as
    letters, every other control or non-ASCII byte as a three-digit octal escape. `unquoted` reads it back."""
    out = []
    for b in raw:
        if b in _C_ESCAPES:
            out.append("\\" + _C_ESCAPES[b])
        elif b < 0x20 or b >= 0x7F:
            out.append("\\%03o" % b)
        else:
            out.append(chr(b))
    return '"' + "".join(out) + '"'


def record_name(raw: bytes) -> str:
    """How a file name is written into an undo record (#980): the real name, so that `unquoted` gives back exactly
    what is on disk. C-quoted (the form older records hold, which `unquoted` reads too) only for the two names whose
    real form `unquoted` would misread: one that starts and ends with a double quote, and one that is not UTF-8. The
    second stays unreadable on purpose (#982: it cannot be restored, so `ccx undo` refuses a record that holds it)."""
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _cquote(raw)
    return _cquote(raw) if len(name) >= 2 and name[0] == name[-1] == '"' else name


def _untracked_record(repo: Path, timeout: float | None = None) -> tuple[int, list[str]]:
    """(git's exit code, the untracked files that are not ignored, as `record_name` writes them). Read with `-z`
    as bytes: no whitespace trimmed off the first name, no name cut at a character `splitlines` takes for a line end
    (U+2028, U+0085), and the same list whatever `core.quotepath` is set to. An old snapshot wrote the C-quoted
    form of every non-ASCII name; compare through `_known`, which reads both."""
    run = subprocess.run if timeout is None else run_tree
    r = run([git_exe(repo), "ls-files", "-z", "--others", "--exclude-standard"], cwd=repo,
            capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(), timeout=timeout)
    return r.returncode, [record_name(x) for x in r.stdout.split(b"\0") if x]


def tree_state(cwd: Path) -> dict | None:
    """HEAD, the content of the working tree (tracked files, incl. uncommitted edits) and the untracked files."""
    snap = undo_snapshot(cwd, marks=False)
    if not snap:
        return None
    rc, tree = _git(cwd, "rev-parse", git_base(snap) + "^{tree}")           # #1237: with no commit, the tracked files
    return {"head": snap.get("head"), "tree": tree if rc == 0 else None, "untracked": sorted(snap["untracked"]),
            **({"big": snap["big"]} if "big" in snap else {})}


def left_as_it_was(cwd: Path, snap: dict | None) -> bool | None:
    """Is the folder still as the run of this snapshot left it? None: how it left it is not known. ccx's own folder at the
    top is left out, as `changed.changes` leaves it out of the diff that this is said about."""
    def shown(state):
        return {**state, "untracked": [n for n in state.get("untracked") or [] if not str(n).lstrip('"').startswith(".ccx/")]}
    try:
        after, new_in_git = (snap or {}).get("after"), set()
        if not after:
            return None
        after, now = shown(after), shown(tree_state(cwd) or {})
        was, had, has = (_known(s.get("untracked")) for s in (snap, after, now))
        gone = had - has
        if has <= had and not gone & was and after.get("tree") and now.get("tree") and after["tree"] != now["tree"]:
            # new files of the run that git tracks now: a commit alone changes no file. One that was there before the run is not compared below
            rc, names = _git_z(cwd, "diff-tree", "-r", "--no-renames", "--name-only", after["tree"], now["tree"])
            if rc == 0 and {n for n in names if not n.startswith(".ccx/")} == gone:
                now, new_in_git = {**now, "tree": after["tree"], "untracked": after["untracked"]}, gone
        if {**now, "head": after.get("head")} != after or _written_since(snap, new_in_git):       # of a new file git has only the name
            return False
        return None if had - was and "end_blobs" not in snap and "end_ts" not in snap else True             # an older ccx kept neither
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return None


def keep_snapshot(run_dir: Path, snap: dict) -> None:
    """Write the run's undo.json: the snapshot `ccx undo` goes by. Written only here."""
    atomic_json(run_dir / "undo.json", snap)       # a full disk (#1876) leaves the one before it as it was


def files_id(cwd: Path) -> str | None:
    """HEAD and what committing everything here would put into it, as one text: two that are the same, and nothing that
    `ccx q accept` would take in changed in between. None when git cannot tell (in a minute)."""
    rc, head = _git(cwd, "rev-parse", "HEAD")
    try:
        tree = full_tree(cwd, timeout=60, include_ccx=True) if rc == 0 else None
    except OSError:                              # a full disk: no reason to stop a run
        tree = None
    return f"{head} {tree}" if tree else None


def keep_start(run_dir: Path, snap: dict, cwd: Path) -> None:
    """keep_snapshot for a run that starts. One that starts in a worktree where another worked before also keeps how it found
    the files (`began`; mark_run_end adds `ended`): the snapshot itself may be from the start of the chain."""
    if worktree_repo(cwd) and run_dir.name not in Path(cwd).parts:
        snap["began"] = files_id(cwd)
    keep_snapshot(run_dir, snap)


def _how_it_is(cwd: Path, repo: Path) -> dict:
    """What undo.json keeps of the files when a run ends: what git tracks and the names of the rest, and what is in those."""
    after = tree_state(cwd)
    new = (after or {}).get("untracked") or []
    read = blobs(repo, new)
    return {"after": after, "end_blobs": read, "end_stamps": undoback.stamps(repo, new, read)}


def mark_run_end(run_dir: Path, cwd: Path) -> None:
    """Add to a write run's undo.json how it left the tree, so a resume can tell whether anything changed since, and
    whether it left a merge open (`merging`, beside `after`: a resume compares `after` as a whole)."""
    f = run_dir / "undo.json"
    try:
        if f.exists():
            snap = json.loads(f.read_text(encoding="utf-8"))
            with keptgit.kept(snap):
                snap.update(_how_it_is(cwd, Path(str(snap["repo"]))))
                snap["end_raw"] = undoback.exact(Path(str(snap["repo"])), snap["end_blobs"])
                snap["end_ts"] = time.time()
                if not snap.get("store"):                       # there the branch is one of ccx's own copy
                    snap["end_branch"] = _git(cwd, "symbolic-ref", "-q", "HEAD")[1]             # "": on none
                if worktree_repo(cwd):                          # what is taken in later is to be what was there now
                    snap["end_big"] = undoback.big_blobs(Path(str(snap["repo"])), (snap["after"] or {}).get("untracked") or [], snap["end_blobs"])
                # #1210: the index as the run left it (beside `after`, not in it: a resume compares `after` as a whole),
                # to tell a staged-then-deleted entry of the run from one made after it ended
                snap["end_index"] = _index_tree(Path(str(snap.get("repo") or cwd)))
                if isinstance(snap.get("untracked_marks"), dict):
                    snap["end_marks"] = marks_of(Path(str(snap["repo"])), snap["untracked_marks"])
                    snap.update(undoback.keep_ends(Path(str(snap["repo"])), run_dir, snap))
                if "began" in snap:
                    snap["ended"] = files_id(cwd)
                first = snap.get("began_in") or (snap.get("chain_gap") or {}).get("after") or run_dir.name
                first = (_json_or_none(run_dir.parent / first / "undo.json") or {}).get("began_in") or first
                if (wrote := lineends.wrote(Path(str(snap["repo"])), run_dir, run_dir.parent / first)) is not None:
                    snap["wrote"] = wrote
                snap["merging"] = {0: True, 1: False}.get(_git(cwd, "rev-parse", "-q", "--verify", "MERGE_HEAD")[0])
            keep_snapshot(run_dir, snap)
    except (OSError, ValueError, TypeError):    # best effort: without it a resume just checks HEAD
        pass


def full_tree(cwd: Path, timeout: float | None = None, tracked_only: bool = False, *,
              include_ccx: bool = False) -> str | None:
    """A git tree object of the working tree as it is now, new untracked files included, built in a throwaway index:
    the real index, the files and HEAD stay as they are. Left out: .gitignore'd files, and every `.ccx/` folder (an
    untracked one is absent, a tracked file there keeps its indexed version). None when git can't answer. Used by
    [review] fix_rereview = "focus" (end.json) and by the L2 merge's checked_tree (#1054); undo.json is never touched
    by it. `tracked_only`: the files the index has, as they are on disk now (no untracked file is added).
    `include_ccx`: match the unrestricted git add -A used to commit a piece, even when .ccx/ isn't ignored.

    `timeout` (seconds, for all of its git calls together): each git then runs through run_tree, so past it the
    whole process tree is ended (on Windows `git.exe` in Git's cmd folder is a launcher and the real git, with any
    filter it starts, runs under it holding the pipes), ccx waits at most about 5 s more, the throwaway index is
    removed and the answer is None. Without it the calls are as they always were and wait as long as git takes."""
    import shutil
    import tempfile
    if holds.held(cwd, "git"):                           # #1656
        return None
    deadline = None if timeout is None else time.monotonic() + timeout

    def left() -> float | None:
        if deadline is None:
            return None
        rest = deadline - time.monotonic()
        if rest <= 0:
            raise subprocess.TimeoutExpired("git", timeout)
        return rest

    def bounded(where: Path, env: dict | None, *args: str) -> tuple[int, str]:
        r = run_tree([git_exe(where), *args], timeout=left(), cwd=where, text=True, encoding="utf-8",
                      errors="replace", stdin=subprocess.DEVNULL, env=env)
        return r.returncode, r.stdout.strip()

    def rev_parse(where: Path, *args: str) -> tuple[int, str]:
        return _git(where, "rev-parse", *args) if deadline is None else bounded(where, real_objects(), "rev-parse", *args)
    try:
        rc, top = rev_parse(cwd, "--show-toplevel")
        if rc != 0 or not top:
            return None
        rc, real = rev_parse(Path(top), "--git-path", "index")
    except subprocess.TimeoutExpired:
        return None
    d = tempfile.mkdtemp(prefix="ccx-tree-")
    try:
        idx = Path(d) / "index"
        if rc == 0 and real:
            src = Path(real) if Path(real).is_absolute() else Path(top) / real
            if src.is_file():
                # its stat cache: only changed files are hashed again. copy2 keeps the index's own mtime, which is
                # how git knows to re-read a file edited in the same second the index was written (#1054)
                shutil.copy2(src, idx)
        env = real_objects({**os.environ, "GIT_INDEX_FILE": str(idx)})

        def g(*args: str) -> tuple[int, str]:
            if deadline is not None:
                return bounded(Path(top), env, *args)
            r = subprocess.run([git_exe(top), *args], cwd=top, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", stdin=subprocess.DEVNULL, env=env)
            return r.returncode, r.stdout.strip()
        # the glob alone: a literal ":(exclude).ccx" makes `git add` exit 1 when .ccx/ is ignored (#1054)
        # `add -u` takes no pathspec: one that matches nothing tracked (an empty index) is an error
        add = ("-A",) if include_ccx else ("-A", "--", ".", ":(exclude,glob)**/.ccx/**")
        if tracked_only:
            add = ("-u",)
        if g("add", *add)[0] != 0:
            return None
        rc, tree = g("write-tree")
        return tree if rc == 0 and tree else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def write_end_tree(run_dir: Path, cwd: Path) -> None:
    """end.json: the tree as this run left it (full_tree), so the review of the fix round that follows can show the
    fix alone. A file of its own: undo.json and `ccx undo` are unchanged."""
    try:
        tree = full_tree(cwd)
        if tree:
            atomic_json(run_dir / "end.json", {"tree": tree, "ts": time.time()})
    except (OSError, ValueError):                 # best effort: without it the fix round gets the full review
        pass


def fix_delta(p: Paths, prev_id: str | None, cwd: Path, attrs: str | None = None) -> str | None:
    """`git diff` from the tree run prev_id left (its end.json) to the working tree now, new files included, the text of
    files that look like they hold a key left out (changed.KEY_FILE); None when there is no end.json or git can't answer.
    `attrs`: as for real_objects."""
    from .changed import key_file_notes, key_files, left_out
    if not prev_id:
        return None
    try:
        end = json.loads((p.runs / prev_id / "end.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    now = full_tree(cwd)
    if not now or not end.get("tree"):
        return None
    rc, top = _git(cwd, "rev-parse", "--show-toplevel")
    top = Path(top) if rc == 0 and top else cwd
    try:
        keys = key_files(top, end["tree"], now)
        if keys is None:
            return None
        r = subprocess.run([git_exe(cwd), "-c", "core.quotepath=off", "diff", "--submodule=short", end["tree"], now, "--", ":(top)", *left_out(keys)],
                           cwd=top, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, env=real_objects(attrs=attrs))
    except OSError:
        return None
    return key_file_notes(keys) + r.stdout if r.returncode == 0 else None


def chain_snapshot(p: Paths, record: dict, cwd: Path, prev_id: str | None) -> dict | None:
    """A resume / review fix round's undo snapshot: the chain's first one when the tree is still exactly as the
    previous link left it (same HEAD, same files and the same text in them; HEAD only when that link never finished), so its review and
    `ccx undo` cover the whole chain. When the lead committed or edited in between, a fresh snapshot instead:
    undoing then must not revert the lead's own work."""
    inherited = run_snapshot(p, record)
    if not inherited:
        return undo_snapshot(cwd)
    after = inherited.get("after")
    state, edited = None, False
    if after:
        state = tree_state(cwd)
        edited = _written_since(inherited)
        same = _but_own(after) == _but_own(state) and not edited
    else:
        now = undo_snapshot(cwd, marks=False)
        same = bool(inherited.get("head")) and bool(now) and inherited.get("head") == now.get("head")
    if not same:
        snap = undo_snapshot(cwd)
        if snap:
            snap["chain_broken"] = (f"the tree changed after run {prev_id} ended (a commit or an edit): this run's "
                                    "review and undo count from its own start")
            try:
                gap = _chain_gap(inherited, snap, state, prev_id) if after and not edited else None
            except Exception as e:             # noqa: BLE001 - only a record for undo: the run keeps its snapshot
                gap = None
                # leave a trace (the kind of error and a short message only) so a missing chain_gap can be told
                # from "nothing to record" (#943)
                snap["chain_gap_error"] = f"{type(e).__name__}: {str(e)[:200]}"
            if gap:
                snap["chain_gap"] = gap
        return snap
    # chain_gap is about how *that* run broke away from its predecessor, not about this link
    # chain_gap_error is likewise about how that run broke away (#948), not about this link's own check
    snap = {k: v for k, v in inherited.items() if k not in ("after", "chain_gap", "chain_gap_error", "end_index", "wrote",
                                                            "end_marks", "end_blobs", "end_raw", "end_texts", "end_texts_tree", "end_ts", "end_stamps", "end_big", "began", "began_as", "ended")}
    _marks_for_next(snap, inherited.get("end_marks"))
    if not after:                          # that one was killed: how it left the files is in no record, so how they are now is noted
        snap["began_as"] = _how_it_is(cwd, Path(snap["repo"]))
    if held := _key_blobs(Path(snap["repo"]), (state or now)["untracked"]):      # what was written into one since
        snap["key_blobs"] = [*(snap.get("key_blobs") or []), *held]
    snap["chain_from"] = inherited.get("chain_from") or prev_id
    snap.pop("found", None)
    if not after:                                # how the one that was cut off left the files, as far as that can still be told
        snap["found"] = git_base(now)
    if not keptgit.active():
        snap["index_began"] = _index_tree(Path(snap["repo"]))
    return snap


def _but_own(state: dict | None) -> dict | None:
    """A tree_state without ccx's own folder: what ccx writes down for itself is no change of the project."""
    return state and {**state, "untracked": [n for n in state.get("untracked") or [] if "/.ccx/" not in "/" + n.lstrip('"')]}


def _written_since(snap: dict, tracked=()) -> bool:
    """Did anybody write in a file that this run made or changed, and that git does not track, since the run ended? git's
    lists have only their names. `tracked`: those of them that git tracks by now."""
    was, now = _known(snap.get("untracked")), _known((snap.get("after") or {}).get("untracked"))
    made = sorted(n for n in now - was if not n.startswith(".ccx/"))
    later = [undoback.written_since(Path(snap["repo"]), [n for n in made if (n in tracked) is its], [snap], in_git=its) for its in (False, True)]
    return any(later) or not all(untracked_by_run(snap).values())


def _chain_gap(inherited: dict, snap: dict, state: dict | None, prev_id: str | None) -> dict | None:
    """#890: when a resume could not join its predecessor's chain, whether the only difference is files that are new
    and untracked (a tool cache that is not ignored, such as `__pycache__/`, a file another session put down):
    `{"after": <predecessor>, "added": [names]}`, else None. Recorded only; the chain is broken exactly as before
    (the resume's review and `ccx undo <resume>` are unchanged). `ccx undo <first run>` reads it to undo the resume
    along with the first run, and leaves the added files where they are. All of these must hold: the predecessor
    left an end record, HEAD and the content of every tracked file are the same as it left them, no untracked file
    it left is gone, and no added name is, or lies above or below, a path the chain's base tracks (undo's checkout
    of the base would otherwise overwrite someone's new file; compared with case and Unicode form folded)."""
    if not prev_id or not state or not _has_end(inherited) or inherited.get("repo") != snap.get("repo"):
        return None
    ended = inherited["after"]
    if not state.get("head") or ended.get("head") != state.get("head") or not state.get("tree") \
            or ended.get("tree") != state.get("tree"):
        return None
    was = {unquoted(n) for n in ended["untracked"] if not unquoted(n).startswith(".ccx/")}
    now = {unquoted(n) for n in state["untracked"] if not unquoted(n).startswith(".ccx/")}
    if was - now:
        return None
    added = sorted(now - was)
    if _meets_tracked(Path(str(snap["repo"])), git_base(inherited), added):
        return None
    new = set(added)
    return {"after": prev_id, "added": [n for n in state["untracked"] if unquoted(n) in new]}


def _meets_tracked(repo: Path, base: str, names: list[str]) -> bool:
    """Is any of these (new, untracked) names, or a folder above or below it, a path the tree `base` tracks, compared
    with case and Unicode form folded? Also True when git cannot say. `ccx undo` checks files out of `base`: that
    would overwrite such a file."""
    rc, tracked_names = _git_z(repo, "ls-tree", "-r", "--name-only", "--full-tree", base)
    if rc != 0 or not base:
        return True
    tracked = {_folded(n) for n in tracked_names}
    parents = {"/".join(n.split("/")[:i]) for n in tracked for i in range(1, n.count("/") + 1)}
    for n in names:
        f = _folded(n)
        if f in tracked or f in parents or any("/".join(f.split("/")[:i]) in tracked for i in range(1, f.count("/") + 1)):
            return True
    return False


def run_snapshot(p: Paths, record: dict, depth: int = 5, stored: bool = False) -> dict | None:
    """The undo snapshot a run's changes count from: its own, or (a resume, a review fix round) the one of the
    run it continued, followed back a few links. None too for one of a folder without git, unless the caller reads its
    copy (ccx/keptgit.py) or says that it knows of them (`stored`): to all others such a run is one git knows nothing of.
    `began_in`: the run that has it, whose start it is (`chain_from` may be one that only read)."""
    rec = record
    for _ in range(depth):
        f = p.runs / str(rec.get("run_id")) / "undo.json"
        try:
            if f.exists():
                snap = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(snap, dict):
                    snap.setdefault("began_in", snap.get("chain_from") or rec["run_id"])
                return snap if not (isinstance(snap, dict) and snap.get("store")) or stored or keptgit.active() else None
            parent = rec.get("resumed_from")
            if not printed.is_run_id(parent):
                return None
            rec = ledger.read_record(p.runs / parent / "run.json")
        except (OSError, TypeError, ValueError):
            return None
    return None


def diffstat(snap: dict | None) -> str | None:
    """One line of what a write run changed since its snapshot: `git diff --shortstat` plus files that are new
    since then (untracked), or were untracked before and are not as they were. None when there is no snapshot or git
    can't answer: the lead then just has no line."""
    if not snap or _unborn(snap):                 # #1237: HEAD names no start (after the run's first commit, that commit)
        return None
    try:
        repo = Path(snap["repo"])
        rc, stat = _git(repo, "diff", "--shortstat", snap["base"], "--", ".", ":(exclude).ccx")
        if rc != 0:
            return None
        rc, others = _untracked_record(repo)
        before = _known(snap.get("untracked"))
        old = untracked_changed(snap)
    except (OSError, KeyError, TypeError, ValueError):       # git missing, odd snapshot
        return None
    new = [n for n in (_known(others) if rc == 0 else []) if n not in before and not n.startswith(".ccx/")]
    parts = [stat.strip()] if stat.strip() else []
    if new:
        parts.append(f"{len(new)} new untracked file{'s' if len(new) > 1 else ''}")
    if old:
        parts.append(f"{len(old)} changed file{'s' if len(old) > 1 else ''} that git did not track before the run")
    return "; ".join(parts) or "no changes"


def commit_state(cwd: Path, snap: dict | None) -> dict | None:
    """How a `--worktree` write run left its worktree's commits (#334): the files still uncommitted, which the lead
    commits (ccx never asks a sub-agent to: a Codex workspace-write sandbox cannot write the worktree's git directory,
    which lives under the main repository's .git), and whether the sub-agent committed anyway (HEAD moved).
    None outside a ccx worktree or when git cannot answer. `left_out`: those of the files that look like they hold a key,
    which ccx itself does not commit (ccx/staging.py)."""
    if worktree_repo(cwd) is None:
        return None
    rc, out = _git(cwd, "status", "--porcelain", "--untracked-files=all")
    if rc != 0:
        return None
    files = []
    for row in out.splitlines():
        parts = row.strip().split(None, 1)              # "XY path" or "R  old -> new" (_git strips the 1st row)
        if len(parts) == 2:
            name = unquoted(parts[1].split(" -> ")[-1])
            if not name.startswith(".ccx/"):
                files.append(name)
    _, head = _git(cwd, "rev-parse", "HEAD")
    _, root = _git(cwd, "rev-parse", "--show-toplevel")    # porcelain paths are relative to it, not to cwd
    before = (snap or {}).get("head")
    out = staging.left_out(cwd)
    return {"uncommitted": files, "committed": bool(before and head and head != before), "root": root or str(cwd),
            **({"left_out": out} if out else {})}


def _local_submodule(repo: Path, name: str) -> bool:
    """Only enter a real directory with its own .git or Git's local .git/modules/<path> layout."""
    import stat

    parts = name.split("/")
    if "\\" in name or ":" in name or any(p in ("", ".", "..") for p in parts):
        return False
    if blocked_parents(repo, [name + "/.git"]):  # includes the module itself, even a Windows junction
        return False
    marker = repo / name / ".git"
    st = marker.lstat()
    if getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if stat.S_ISREG(st.st_mode):
        # Compare the pointer literally. Never resolve an arbitrary path from the file.
        storage = ".git/modules/" + name
        expected = ("gitdir: " + "../" * len(parts) + storage).encode()
        if st.st_size > len(expected) + 2 or marker.read_bytes().rstrip(b"\r\n") != expected:
            return False
        if blocked_parents(repo, [storage + "/HEAD"]):
            return False
        marker = repo / storage
    elif not stat.S_ISDIR(st.st_mode):
        return False
    return not os.path.lexists(marker / "commondir")


HANDOFF_TIMEOUT = 10.0  # seconds per bounded check when a different vendor takes over
_HANDOFF_SCOPE = ("--", ":(top)**", ":(exclude,top).ccx")


def _handoff_git(module: bool, cwd: Path) -> tuple[list[str], dict[str, str]]:
    git = [git_exe(cwd), "--no-optional-locks"]
    env = real_objects()
    if module:
        # Inspect only the validated checkout, even with a redirected core.worktree or parent index.
        git.extend(("--git-dir=.git", "--work-tree=."))
        for key in _REPO_VARS:
            env.pop(key, None)
    return git, env


def handoff_content_matches(cwd: Path, tree: str, timeout: float, *, module: bool = False) -> bool:
    """Verify a candidate tree against disk without trusting the index's size and timestamp cache.

    Even full_tree copies that cache. Load only the candidate's paths and blobs into a new index so Git
    must check their contents. The caller checks other files, hidden index entries and gitlinks separately.
    """
    import tempfile
    deadline = time.monotonic() + timeout
    try:
        git, env = _handoff_git(module, cwd)
        with tempfile.TemporaryDirectory(prefix="ccx-handoff-") as d:
            env["GIT_INDEX_FILE"] = str(Path(d) / "index")
            git.extend(("-c", "core.splitIndex=false", "-c", "core.fsmonitor=false", "-c", "core.ignoreStat=false",
                        # Compare Git-normalized bytes without a conversion warning on this read-only
                        # temporary index. Keep actual conversion rules and reject other diagnostics.
                        "-c", "core.safecrlf=false", "-c", "submodule.recurse=false", "-c", f"core.hooksPath={d}"))
            scope = () if module else _HANDOFF_SCOPE
            for args in (("read-tree", "--no-sparse-checkout", tree),
                         ("diff", "--quiet", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", *scope)):
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                result = run_tree([*git, *args], cwd=cwd, timeout=left, stdin=subprocess.DEVNULL, env=env)
                if result.returncode or result.stderr:
                    return False
            return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def handoff_visible(cwd: Path, timeout: float, ignored: list[str] | None = None) -> bool:
    """Whether the trees being compared cover the hand-off. They record no ignored file, no `.ccx/` below the top
    one, and nothing uncommitted inside a submodule or another repository. Without a baseline for those, their
    presence leaves the contribution uncertain. `ignored`: gets the ignored files and folders ("dir/") instead, from the
    top of the repository, for a caller that looks out for them itself."""
    def seen(entry: bytes) -> bool:
        if ignored is not None and entry.startswith(b"! "):
            ignored.append(entry[2:].decode("utf-8", "surrogateescape"))
            return True
        # v2: ignored entries start with "! ", tracked entries give the submodule state after the XY flags.
        if entry.startswith(b"? "):
            path = entry[2:]
        elif entry.startswith(b"1 ") and entry[5:9] == b"N...":
            # In XY, X compares HEAD to the index and Y compares the index to disk. When both
            # differ (e.g. AD or MM), the index can hold content neither working tree shows.
            if b"." not in entry[2:4]:
                return False
            path = entry.split(b" ", 8)[-1]
        else:
            return False
        return not path.endswith(b"/") and b".ccx" not in path.split(b"/")[1:]     # "dir/": another repository

    deadline = time.monotonic() + timeout

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("git", timeout)
        return remaining

    def listing(*args: str, module: Path | None = None) -> bytes | None:
        git, env = _handoff_git(module is not None, module or cwd)
        r = run_tree([*git, *args], cwd=module or cwd, timeout=left(), stdin=subprocess.DEVNULL, env=env)
        return r.stdout if not r.returncode and not r.stderr else None

    def index(module: Path | None = None) -> list[str] | None:
        """Gitlinks, or None for any invisible entry. -v --stage gives 'H mode oid stage<TAB>path'."""
        # Only ordinary cached entries (H). Both status and diff can miss edits behind
        # assume-unchanged (lowercase) or skip-worktree (S), even if the next writer clears the flag.
        args = ("--others", "--directory") if module is not None else _HANDOFF_SCOPE
        tracked = listing("ls-files", "-v", "--stage", "-z", "--full-name", "--no-recurse-submodules",
                          *args, module=module)
        if tracked is None:
            return None
        links = []
        for entry in tracked.split(b"\0"):
            if not entry:
                continue
            if not entry.startswith(b"H ") or b"/.ccx/" in entry:
                return None
            if entry.startswith(b"H 160000 "):
                links.append(entry.partition(b"\t")[2].decode())
        return links

    try:
        links = index()
        if links is None:
            return False
        # Let the parent report changed gitlink commits, never run its own recursive status in a submodule.
        status = ("status", "--porcelain=v2", "-z", "--no-renames", "--ignore-submodules=dirty")
        if links:
            rc, top = _git(cwd, "rev-parse", "--show-toplevel", timeout=left())
            repo = Path(top)
            if rc or not top or not cwd.absolute().is_relative_to(repo):
                return False
            # The module index check includes *all* other files, collapsing untracked directories.
            # Deeper gitlinks remain unverified. Check tracked edits separately from the parent.
            for name in links:
                if not _local_submodule(repo, name) or index(repo / name) != []:
                    return False
                if listing(*status, "--untracked-files=no", module=repo / name) != b"":
                    return False
                if not handoff_content_matches(repo / name, "HEAD", left(), module=True):
                    return False
        out = listing(*status, "--ignored=matching", "--untracked-files=all", *_HANDOFF_SCOPE)
        return out is not None and all(seen(x) for x in out.split(b"\0") if x)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def handover_border(cwd: Path, timeout: float) -> dict:
    """The files as one company's agent hands them to the next one, for its attempt's record: `handover_tree`, and as a
    git blob the names .gitignore kept out of it then (`handover_ignored`): who wrote those is not known, should they be
    in the change later. {} when something else is hidden there (handoff_visible) or git cannot tell."""
    import tempfile
    names: list[str] = []
    try:
        if not handoff_visible(cwd, timeout, names):
            return {}
        tree = full_tree(cwd, timeout=timeout)
        if not tree or not handoff_content_matches(cwd, tree, timeout):
            return {}
        if not names:
            return {"handover_tree": tree}
        with tempfile.TemporaryDirectory(prefix="ccx-border-") as d:
            f = Path(d) / "ignored"
            f.write_bytes("\0".join(names).encode("utf-8", "surrogateescape"))
            r = run_tree([git_exe(cwd), "hash-object", "-w", "--no-filters", str(f)], cwd=cwd, timeout=timeout,
                         stdin=subprocess.DEVNULL, env=real_objects())
        blob = r.stdout.decode().strip()
        return {"handover_tree": tree, "handover_ignored": blob} if r.returncode == 0 and blob else {}
    except Exception:  # noqa: BLE001 — not known, so not guessed; the run goes on
        return {}


def has_content_baseline(snap: dict | None) -> bool:
    """The tracked snapshot may differ from the starting commit. Undo only names untracked files."""
    if not isinstance(snap, dict):
        return False
    for oid in (snap.get("head"), snap.get("base")):
        if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            return False
    names = snap.get("untracked")
    return isinstance(names, list) and all(isinstance(n, str) and n.startswith(".ccx/") for n in names)


def unchanged(snap: dict | None, since: float | None = None, *, timeout: float | None = None,
              require_content: bool = False) -> bool | None:
    """Did a write run leave the tree exactly as its undo snapshot found it? True only when HEAD is the same (a
    commit of the builder's own is a change), no tracked file differs from the snapshot's base, no untracked file is
    new or gone, and no untracked file that was already there is different (untracked_changed; with a snapshot of an
    older ccx: was written after `since`, the run's start). For writer attribution (`require_content`), names and
    mtimes cannot prove equality. Not seen: files .gitignore'd or outside the repo (a run that writes only those looks
    unchanged; the hint says so). None when there is no snapshot or git can't answer: then nothing is claimed."""
    if not snap or not snap.get("base"):
        return None
    if require_content:
        if not has_content_baseline(snap):
            return None
        if timeout is None:
            timeout = HANDOFF_TIMEOUT
    try:
        repo = Path(snap["repo"])
        rc, head = _git(repo, "rev-parse", "HEAD", timeout=timeout)
        if rc != 0:
            return None
        if snap.get("head") and head != snap["head"]:
            return False
        run = subprocess.run if timeout is None else run_tree
        git = [git_exe(repo), "--no-optional-locks"] if require_content else [git_exe(repo)]
        r = run([*git, "diff", "--quiet", snap["base"], "--", ".", ":(exclude).ccx"], cwd=repo,
                capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(), timeout=timeout)
        if r.returncode == 1:
            return False
        if r.returncode != 0 or (require_content and r.stderr):
            return None
        rc, others = _untracked_record(repo, timeout=timeout)
        if rc != 0:
            return None
        # real names on both sides (#980): a snapshot written by an older ccx holds non-ASCII names C-quoted
        before = {n for n in _known(snap.get("untracked")) if not n.startswith(".ccx/")}
        now = {n for n in _known(others) if not n.startswith(".ccx/")}
        if now - before:
            return False                        # a new untracked file
        if before - now:
            return False                        # an untracked file that was there is gone (deleted, moved, added)
        if isinstance(snap.get("untracked_marks"), dict):
            if untracked_changed(snap):
                return False
            now = {n for n in now if n.endswith("/")}       # a nested repository: only its folder's write time
        for n in now:
            if since is not None and (repo / n).stat().st_mtime > since:
                return False
        if require_content and not handoff_content_matches(repo, snap["base"], timeout):
            return None
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired):
        return None
    return True


UNDO_NAMES_MAX = 8


def _names(names: list[str]) -> str:
    """At most UNDO_NAMES_MAX file names, then how many more and the total."""
    shown = ", ".join(names[:UNDO_NAMES_MAX])
    return shown + (f" (+{len(names) - UNDO_NAMES_MAX} more, {len(names)} in all)" if len(names) > UNDO_NAMES_MAX else "")


def _never_ran(run_dir: Path, snap: dict) -> bool:
    """A run that got as far as its copy (ccx/folders.py: `store`, made before run.json is) and no further, turned down
    or cut off: its record comes before its AI, so nothing in the folder is its work."""
    if _has_end(snap) or not snap.get("store"):
        return False
    try:
        (run_dir / "run.json").stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def _run_ends(p: Paths, run_id: str, snap: dict, broken: dict | None = None,
              joined: dict | None = None, of: list[str] | None = None, group: set[str] | None = None) -> list[dict] | None:
    """The trees runs left (undo.json's `after`) that count as "when the run ended" for this undo: its own, and
    those of the chain it belongs to (a resume, a review fix round: their work is undone with it, so it is not "after
    the run"). Of a chain only the last link counts (the latest run id: it starts with the run's start time, and the
    links of a chain run one after another), so a file someone set back to an earlier link's content is still a later
    change. None when a link that went on from the chain's first run has no usable record (still running, killed): then
    nothing can be said about what came later. `broken` is filled with the snapshots of runs that went on from some
    run but did not join its chain (for _later_runs: the same walk over the run folders). `joined` (#890) is filled
    with the runs that undo takes along (see _gap_runs): they count here like links of the chain, and leave `broken`.
    `of` gets the run ids the returned trees belong to, in the same order; `group` every run that is undone with this
    one, also when nothing is returned. An end record of a wrong shape (only a damaged one: _end_shape_ok) raises UndoRecordError instead of passing for "no end record" (#978)."""
    root = snap.get("chain_from") or run_id
    snaps, links = {run_id: snap}, {run_id: snap} if snap.get("chain_from") else {}
    seen: dict[str, dict] = {}
    for d in p.runs.iterdir():
        try:
            text = (d / "undo.json").read_text(encoding="utf-8")
            wanted = (root in text or d.name in (root, run_id) or (broken is not None and '"chain_broken"' in text)
                      or (joined is not None and ('"chain_gap"' in text or '"chain_from"' in text)))
            other = json.loads(text) if wanted else None
        except (OSError, ValueError):
            continue
        if not isinstance(other, dict) or other.get("repo") != snap.get("repo") or _never_ran(d, other):
            continue
        if broken is not None and other.get("chain_broken"):
            broken[d.name] = other
        if joined is not None and (other.get("chain_gap") or other.get("chain_from")):
            seen[d.name] = other
        if other.get("chain_from") == root:
            snaps[d.name] = links[d.name] = other
        elif d.name == root and other.get("base") == snap.get("base"):
            snaps[d.name] = other

    for name, s in (links or snaps).items():
        if not _end_shape_ok(s):
            after = s["after"]
            field, value = ("after.untracked", after.get("untracked")) if isinstance(after, dict) else ("after", after)
            raise _bad_record(run_id, name, field, value, git_base(snap))
    if group is not None:
        group.update(snaps)
    if not all(_has_end(s) for s in (links or snaps).values()):
        return None
    if joined is not None:
        found = _gap_runs(p, {root, run_id, *snaps}, seen)
        joined.update(found)
        snaps.update(found)
        links.update(found)
        if group is not None:
            group.update(found)
        for name in found:
            if broken is not None:
                broken.pop(name, None)
    ended = {name: s for name, s in snaps.items() if _has_end(s)}
    last = max((name[:15] for name in ended), default="")                    # YYYYMMDD-HHMMSS, not a file time
    names = sorted(name for name in ended if name[:15] == last)              # (same second: all of them, the later one last)
    if of is not None:
        of[:] = names
    return [ended[name]["after"] for name in names]


def _gap_runs(p: Paths, group: set[str], seen: dict[str, dict]) -> dict[str, dict]:
    """#890: the later runs that `ccx undo` takes along. A resume that could not join the chain because only
    untracked files were added (`chain_gap`, see _chain_gap) is one if the run it went on from is in the group, so
    a second and third resume follow one another until nothing more joins (a fixed point). It comes with the links
    of its own chain (its review fix rounds, resumes that did join it). Left out, with the run staying as it is today
    (a run of its own, named with the order to undo in): a run, or one of its links, that has no end record (killed,
    still running), was undone by itself already, has a verdict from the lead (a soft one from ccx does not count),
    or was merged. {run id: its undo.json}."""
    group = set(group)
    joined: dict[str, dict] = {}
    gaps = {n: s for n, s in seen.items() if _gap_ok(s) and not s.get("chain_from")}
    while True:
        for name in sorted(gaps):           # ids start with the start time: the earlier run first
            if name in group or gaps[name]["chain_gap"].get("after") not in group:
                continue
            members = {n: s for n, s in seen.items() if n == name or s.get("chain_from") == name}
            if all(_has_end(s) for s in members.values()) and _may_join(p, list(members), group):
                joined.update(members)
                group |= set(members)
                break
        else:
            return joined


def _gap_ok(snap: dict) -> bool:
    """A usable `chain_gap`: the run it went on from, and the list of files added in between (without it nothing could
    be left alone: when in doubt, nothing joins)."""
    g = snap.get("chain_gap")
    return (isinstance(g, dict) and isinstance(g.get("after"), str) and isinstance(g.get("added"), list)
            and len(_gap_added(snap)) == len(g["added"]))


def _gap_added(snap: dict) -> list[str]:
    """The names in a run's `chain_gap.added`: only the items `unquoted` can read, in order ([] when it is missing or
    not a list at all). A damaged record must not make `ccx undo` fail. On the resume that broke the chain (no
    `chain_from`) the record as a whole is judged by `_gap_ok`: a list with any other item does not pass it, so that
    run is not taken along. A later link of that resume's chain (has `chain_from`; only a damaged record carries a
    `chain_gap` there) is not judged by `_gap_ok`: it is taken along as usual, and `undo()` just drops the bad items."""
    g = snap.get("chain_gap")
    added = g.get("added") if isinstance(g, dict) else None
    return [n for n in added if _readable(n)] if isinstance(added, list) else []


def _undone_here(d: Path) -> bool:
    """Not when only the second folder of that run was put back (`not_here`, ccx/undoboth.py)."""
    if not (d / "undone.json").exists():
        return False
    try:
        done = json.loads((d / "undone.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not (isinstance(done, dict) and done.get("not_here") is True)


def _may_join(p: Paths, names: list[str], group: set[str]) -> bool:
    for name in names:
        d = p.runs / name
        if (d / "merge.json").exists():
            return False
        if _undone_here(d):
            # undone by itself: stays as it is. Undone *together with* a run of this group (a first --apply that left
            # files because later runs changed them): still part of it, or the rest could never be taken back
            try:
                done = json.loads((d / "undone.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            with_run = done.get("undone_with") if isinstance(done, dict) else None
            # a damaged record (not a run id: a list, a dict, a number) says nothing: the run stays as it is
            if not (isinstance(with_run, str) and with_run in group):
                return False
        try:
            if _hard_verdict(ledger.load_run(p, name)):
                return False
        except (OSError, ValueError, KeyError):         # no readable record: say nothing about it, leave it alone
            return False
    return True


def _has_end(snap: dict) -> bool:
    after = snap.get("after")
    return isinstance(after, dict) and bool(after.get("tree")) and isinstance(after.get("untracked"), list)


def _end_shape_ok(snap: dict) -> bool:
    """No end record, or one with a list of untracked files: the only shapes ccx has ever written (mark_run_end,
    tree_state). Anything else is damaged: read as "no end record" it would put back more, later edits too (#978)."""
    after = snap.get("after")
    return after is None or (isinstance(after, dict) and isinstance(after.get("untracked"), list))


class HalfMoved(ValueError):
    """An undo or an accept was killed while a file of the project was moved away, and only a preview was asked for."""


class UndoRecordError(ValueError):
    """A record `ccx undo` has to read cannot be used (#964, #978). Raised before any file is touched."""


def _names_of(value: object) -> set[str] | None:
    """The real names in a record's list of file names; None when it is not a list or `unquoted` cannot read one of
    its items."""
    if not isinstance(value, list) or not all(_readable(n) for n in value):
        return None
    return {unquoted(n) for n in value}


def _bad_record(run_id: str, of: str, field: str, value: object, base: object) -> UndoRecordError:
    """The refusal for `ccx undo <run_id>`: which record (`of`), which field, what is wrong, what to do by hand."""
    bad = next(((i, x) for i, x in enumerate(value) if not _readable(x)), None) if isinstance(value, list) else None
    if field == "after":                     # not an object at all: whatever it holds is not a list of names
        wrong = "`after` is not an end record (the record was damaged)"
    elif bad:
        i, item = bad
        shown = item.encode("ascii", "backslashreplace").decode() if isinstance(item, str) else repr(item)
        wrong = (f"item {i + 1} of `{field}` is not a readable file name (git wrote a name that is not UTF-8, or the "
                 f"record was damaged): {shown[:80]}")
    else:
        wrong = f"`{field}` is not a list of file names (the record was damaged)"
    short = str(base)[:12]
    return UndoRecordError(
        f"not undone, nothing was changed: in run {of}'s undo.json {wrong}. By hand: `git diff {short}` shows the "
        f"tracked changes, `git checkout {short} -- <file>` takes one back and overwrites it without a copy; move new "
        f"files yourself. To only record a verdict: `ccx verify {run_id} --ok 0`")


def _later_runs(p: Paths, run_id: str, snap: dict, repo: Path, broken: dict, left: list[str],
                joined: set[str] = frozenset()) -> str:
    """The sentence for files that are left because a later run changed them (#833): a resume that did not join this
    run's chain (`chain_broken` names the run it went on from) is a run of its own, so its work looks like anybody's.
    Names those runs, newest first, and the order to undo in. Empty when none of them accounts for a left file."""
    root = snap.get("chain_from") or run_id
    group = {root, run_id} | set(joined) | {n for n, s in broken.items() if s.get("chain_from") == root}
    later: dict[str, list[dict]] = {}                    # a later run (its chain's first id) -> its snapshots
    for name in sorted(broken):                          # ids start with the start time: predecessors come first
        s = broken[name]
        first = s.get("chain_from") or name
        if first == root or not any(f"after run {m} ended" in str(s["chain_broken"]) for m in group):
            if first not in later:
                continue
        group.add(name)
        later.setdefault(first, []).append(s)
    touched: set[str] = set()
    unknown = False
    for first in list(later):
        if _undone_here(p.runs / first):
            del later[first]
            continue
        for s in later[first]:
            if not _has_end(s):
                unknown = True
                continue
            rc, names = _git_z(repo, "diff", "--no-renames", "--name-only", git_base(s), str(s["after"]["tree"]))
            unknown = unknown or rc != 0
            touched |= {*names, *(s["after"].get("big") or ())} if rc == 0 else set()
            then, was = _names_of(s["after"]["untracked"]), _names_of(s.get("untracked") or [])
            if then is None or was is None:      # its record only feeds this sentence, never which files are touched:
                unknown = True                   # the undo goes on (#964)
                continue
            touched |= {*(then - was), *untracked_by_run(s)}
    theirs = [n for n in left if n in touched]
    if not later or not (theirs or unknown):
        return ""
    order = ", then ".join(f"`ccx undo {r} --apply`" for r in [*sorted(later, reverse=True), run_id])
    what = f"of the files left, changed there: {_names(theirs)}" if theirs else "which files they changed cannot be told"
    if theirs and unknown:                   # part of what a later run did could not be read: the list may be short
        what += "; what else they changed cannot be told"
    return (f"run(s) {', '.join(sorted(later))} went on from this one but count on their own (the folder changed in "
            f"between), so their work is left too ({what}). To take that back as well, newest first: {order} (this run "
            "can be undone again after that)")


def _kinds(repo: Path, rels: list[str]) -> dict[str, str]:
    """Only a missing path is gone. An unreadable path needs its working file and index entry left intact.
    Don't look below a blocked parent (#895): lstat would follow the link above the last component."""
    import stat
    kind: dict[str, str] = {}
    for rel in rels:
        try:
            if blocked_parents(repo, [rel], strict=True):
                kind[rel] = "blocked"
                continue
            mode = os.lstat(undo_path(repo / rel)).st_mode
            kind[rel] = "file" if stat.S_ISREG(mode) else "dir" if stat.S_ISDIR(mode) else "other"
        except FileNotFoundError:
            kind[rel] = "gone"
        except OSError:
            kind[rel] = "unknown"
    return kind


def _inside(n: str, dirs: list[str]) -> bool:
    return any(n == d or n.startswith(d.rstrip("/") + "/") for d in dirs)


def _delete_on_close(api, handle, *, readonly: bool = False) -> bool:
    """Mark this handle's entry for deletion. Windows refuses nonempty folders."""
    import ctypes
    from ctypes import wintypes as w

    # FileDispositionInfoEx supports DELETE | IGNORE_READONLY_ATTRIBUTE without changing attributes.
    # For writable files and empty folders, FileDispositionInfo also works on older systems.
    info, value = (21, w.DWORD(0x11)) if readonly else (4, w.BOOL(True))
    api.SetFileInformationByHandle.argtypes = (w.HANDLE, w.DWORD, w.LPVOID, w.DWORD)
    api.SetFileInformationByHandle.restype = w.BOOL
    return bool(api.SetFileInformationByHandle(handle, info, ctypes.byref(value), ctypes.sizeof(value)))


def _discard_windows_copy(api, tmp: Path, created: os.stat_result) -> None:
    """Delete only the file we created, by handle. Never chmod a name that might now refer to another file."""
    import stat
    from ctypes import wintypes as w

    # Open the entry itself for DELETE, sharing only reads. It cannot be swapped during the identity check.
    delete, share_read, open_existing, open_reparse_point = 0x10000, 1, 3, 0x00200000
    handle = api.CreateFileW(str(tmp), delete, share_read, None, open_existing, open_reparse_point, None)
    if handle == w.HANDLE(-1).value:
        return
    try:
        current = os.lstat(tmp)
        if (not current.st_ino or not os.path.samestat(created, current) or current.st_nlink != 1
                or not stat.S_ISREG(current.st_mode) or current.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return
        _delete_on_close(api, handle, readonly=bool(current.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY))
    finally:
        api.CloseHandle(handle)


def _check_backup_bytes(fd: int, src: Path | None, index_data: bytes | None) -> None:
    """Compare a pinned ordinary file with the worktree bytes or the blob read from the index."""
    import io
    import stat

    if src is None and index_data is None:
        raise OSError("missing backup source")
    if src is not None and not stat.S_ISREG(os.lstat(undo_path(src)).st_mode):
        raise OSError("backup source changed type")
    with (io.BytesIO(index_data) if src is None else undo_path(src).open("rb")) as original:
        while True:
            data = original.read(1024 * 1024)
            if os.read(fd, len(data) or 1) != data:
                raise OSError("incomplete recovery copy")
            if not data:
                return


def _undo_api():
    import ctypes
    from ctypes import wintypes as w

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    api.CreateFileW.restype = w.HANDLE
    api.CloseHandle.argtypes = (w.HANDLE,)
    api.CloseHandle.restype = w.BOOL
    return api


@contextmanager
def _windows_undo_target(repo: Path, src: Path | None, dst: Path, *, backup_leftovers: list[str] | None = None,
                         index_data: bytes | None = None):
    """Hold the parent folders through the write and rename. An index-only copy has no source on disk."""
    import ctypes
    import secrets
    import stat
    from ctypes import wintypes as w

    api = _undo_api()
    # FILE_LIST_DIRECTORY requests actual read access. Attribute-only handles do not block renames.
    # Share reads and writes (needed to move a child), but not delete access to the folder itself.
    list_directory, share_read_write, open_existing = 1, 3, 3
    flags = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS (directory) | OPEN_REPARSE_POINT (no follow)

    with ExitStack() as handles:
        def hold(path: Path, access: int = list_directory) -> int:
            handle = api.CreateFileW(str(path), access, share_read_write, None, open_existing, flags, None)
            if handle == w.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.callback(api.CloseHandle, handle)
            if not _real_folder(os.lstat(path)):
                raise NotADirectoryError(str(path))
            return handle

        hold(undo_path(repo))
        for leaf, create in ((src, False), (dst, True)):
            if leaf is None:
                continue
            parent = repo
            for part in leaf.parent.relative_to(repo).parts:
                parent = undo_path(parent / part)
                if create:
                    try:
                        parent.mkdir()
                    except FileExistsError:
                        pass
                hold(parent)
        if backup_leftovers is None:             # a move needs no temporary copy
            yield undo_path(dst)
            return

        # A fresh folder gives copy2 a free name even for a symlink. A sibling named <file>.ccx-tmp
        # may itself be a recovery copy. Never remove a folder by name after releasing its handle.
        folder = dst.with_name(".ccx-" + secrets.token_hex(12))
        scratch = undo_path(folder)
        scratch.mkdir()

        try:
            scratch_handle = hold(scratch, list_directory | 0x10000)  # DELETE on this new folder only
        except OSError:
            backup_leftovers.append(str(folder))
            raise

        def remove_empty() -> None:
            if not _delete_on_close(api, scratch_handle):
                backup_leftovers.append(str(folder))

        handles.callback(remove_empty)
        tmp = undo_path(scratch / "copy")
        if os.path.lexists(tmp):
            raise FileExistsError(str(tmp))
        # copy2 creates a link itself. For ordinary data, reserve the name exclusively and pin that file
        # through the write. Release it for rename, which never replaces a Windows destination.
        link = src is not None and stat.S_ISLNK(os.lstat(undo_path(src)).st_mode)
        link_text = os.readlink(undo_path(src)) if link else None
        target = undo_path(dst)
        created = None
        try:
            with (nullcontext() if link else tmp.open("xb")) as owned:
                if owned is not None:
                    created = os.fstat(owned.fileno())
                yield tmp
            if link:                              # copy2 created the link, so only now do we have its identity
                created = os.lstat(tmp)
                if not created.st_ino or not stat.S_ISLNK(created.st_mode) or os.readlink(tmp) != link_text:
                    raise OSError("could not verify the temporary link")
            with ExitStack() as publication:
                if not link:
                    # FILE_SHARE_READ | FILE_SHARE_DELETE permits the no-replace rename but no writes.
                    # After our writer closes, compare the actual contents under this new read handle.
                    handle = api.CreateFileW(str(tmp), 0x80000000, 1 | 4, None, open_existing, flags, None)
                    if handle == w.HANDLE(-1).value:
                        raise ctypes.WinError(ctypes.get_last_error())
                    import msvcrt
                    try:
                        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
                    except OSError:
                        api.CloseHandle(handle)
                        raise
                    publication.callback(os.close, fd)  # the descriptor now owns the handle
                    ready = os.fstat(fd)
                    if (created is None or not created.st_ino or not stat.S_ISREG(ready.st_mode)
                            or not os.path.samestat(ready, created)):
                        raise OSError("could not verify the temporary file")
                    _check_backup_bytes(fd, src, index_data)
                    if not os.path.samestat(os.lstat(tmp), ready):
                        raise OSError("temporary copy changed before publication")
                os.rename(tmp, target)
                # Windows can report success for two names of the same old backup.
                published = os.lstat(target)
                if (created is None or not created.st_ino or not os.path.samestat(created, published)
                        or (link and (not stat.S_ISLNK(published.st_mode) or os.readlink(target) != link_text))):
                    raise OSError("could not verify the published backup")
        except OSError:
            if not link and created is not None:
                with suppress(OSError):           # remove_empty reports any remaining scratch folder
                    _discard_windows_copy(api, tmp, created)
            raise


def _rename_new(src: Path, dst: Path) -> None:
    """macOS and Linux: move a file, a link or a folder, but never onto something that is there."""
    try:
        rename_new(src, dst)
        return
    except OSError as e:
        # macOS has two numbers for "not supported"
        if e.errno not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, errno.ENOTSUP):
            raise
    if _real_folder(os.lstat(src)):              # a folder has no second name; one with files in it is not replaced
        if os.path.lexists(dst):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dst))
        os.rename(src, dst)
        return
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError):       # a disk without second names (exFAT, some shares)
        _copy_new(src, dst)
    os.unlink(src)


def _copy_new(src: Path, dst: Path) -> None:
    """A copy of a file or a link under a name that nothing has; no half copy stays behind."""
    import stat
    was = os.lstat(src)
    if stat.S_ISLNK(was.st_mode):
        os.symlink(os.readlink(src), dst)
        return
    if not stat.S_ISREG(was.st_mode):
        raise OSError(errno.EOPNOTSUPP, "not a file, a link or a folder", str(src))
    with open(src, "rb") as old, open(dst, "xb") as new:
        try:
            shutil.copyfileobj(old, new)
            new.flush()
            os.fsync(new.fileno())
            shutil.copystat(src, dst, follow_symlinks=False)
            now = os.lstat(src)
            if not os.path.samestat(now, was) or (now.st_size, now.st_mtime_ns) != (was.st_size, was.st_mtime_ns):
                raise OSError(errno.EBUSY, "the file changed while it was copied", str(src))
        except BaseException:
            with suppress(OSError):
                if os.path.samestat(os.lstat(dst), os.fstat(new.fileno())):
                    os.unlink(dst)
            raise


def _make_parents(repo: Path, dst: Path) -> None:
    """The folders for a copy, none of them a link that leads elsewhere."""
    rel = dst.relative_to(repo).as_posix()
    if not blocked_parents(repo, [rel], strict=True):
        dst.parent.mkdir(parents=True, exist_ok=True)
    if blocked_parents(repo, [rel], strict=True):
        raise NotADirectoryError(str(dst.parent))


def _move_new(repo: Path, src: Path, dst: Path) -> None:
    """Fails if another copy has appeared at the destination."""
    if os.name == "nt":
        with _windows_undo_target(repo, src, dst) as target:
            os.rename(undo_path(src), target)
        return
    _make_parents(repo, dst)
    _rename_new(src, dst)


def _in_way(blocked: list[str]) -> str:
    return (f"paths above tracked files to put back that are not real folders now: {_names(blocked)}. A file, a "
            "symlink or a junction is there, and putting the files back would delete it or write outside the "
            "repository (#895)")


def _aside_blocked(repo: Path, new_files: list[str], named: list[str]) -> list[str]:
    """#900: what is in the way above the new files to move aside, except what is `named` already (for the files to put
    back). git lists a nested repository, or a link to one, as `dir/`: that entry is what gets moved, not a folder
    above it, so the trailing slash is dropped."""
    return [b for b in blocked_parents(repo, [n.rstrip("/") for n in new_files]) if b not in named]


def _in_the_way(blocked: list[str], aside: list[str]) -> str:
    said = [_in_way(blocked)] if blocked else []
    if aside:
        said.append(f"paths above new files to move aside that are not real folders now: {_names(aside)}. A file, a "
                    "symlink or a junction is there, and the files would be moved through it: through a link, they "
                    "would come from outside the repository (#900)")
    return ". Also: ".join(said)


def _way_out(again: str) -> str:
    return ("Move it out of the repository (for a link or junction, copy what you need and remove only the link, not "
            f"what it points to), then run {again}")


def _folded(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _one_file(repo: Path, a: str, b: str, uncertain: set[str] | None = None) -> bool:
    """Whether two names that fold alike are one file on disk: both are there, and no folder on the way lists both
    spellings (two entries are two files). By what the folders list, not st_ino, which not every file system keeps;
    a folder that cannot be listed counts as one file, so that the doubt leads to moving less."""
    # lexists also returns False on a read error. Keep both spellings together if we cannot tell, and
    # remember the failure even if the next inspection succeeds.
    if uncertain is None:
        uncertain = set()
    kinds = _kinds(repo, [a, b])
    if {"unknown", "blocked"}.intersection(kinds.values()):
        uncertain.update((a, b))
        return True
    if "gone" in kinds.values():
        return False
    above = repo
    for x, y in zip(a.split("/"), b.split("/")):
        if x != y:
            try:
                listed = set(os.listdir(undo_path(above)))
            except OSError:
                uncertain.update((a, b))
                return True
            if x in listed and y in listed:
                return False
        above = above / x
    return True


def _same_files(repo: Path, restore: list[str], new_files: list[str],
                uncertain: set[str] | None = None) -> dict[str, str]:
    """#880: which "new files" are also among the tracked files to put back: {name in new_files: name in restore}.
    git lists one file in both when it left the index and is still on disk (`git rm --cached`, made again, a reset),
    under two spellings when only case (or Unicode form) differs and the file system takes them for one."""
    exact, by_fold = set(restore), {}
    for r in restore:
        by_fold.setdefault(_folded(r), []).append(r)
    pairs: dict[str, str] = {}
    for n in new_files:
        if n in exact:
            pairs[n] = n
            continue
        for r in by_fold.get(_folded(n), []):
            if _one_file(repo, n, r, uncertain):
                pairs[n] = r
                break
    return pairs


def _copyable(repo: Path, rels: list[str], kind: dict[str, str]) -> list[str]:
    """Only regular files and links (the link itself) can be copied before checkout."""
    return [r for r in rels if kind[r] == "file" or (kind[r] == "other" and os.path.islink(undo_path(repo / r)))]


def _stamp_of(f: Path) -> list[int] | None:
    try:
        st = os.lstat(undo_path(f))
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def _undo_late(repo: Path, base: str, ends: list[dict] | None, restore: list[str],
               new_files: list[str], kind: dict[str, str], off_index: set[str], seen: list[dict] = ()) -> tuple[list, list, str, list]:
    """#833: what appeared or changed since the run ended: (tracked files, new files, what could be told: "all",
    "new" files only, or "", and which of all those the run itself had changed or made: that change stays too).
    undo leaves these as they are, in a shared folder they may be another session's. A tracked file counts when it
    differs from the end tree; not a folder (#870 refuses). One that is gone counts when it is known to have been there at the
    end (`seen`: the undo.json of these ends; the tree still has some that the run deleted), else putting it back loses nothing. `off_index`: tracked files out of the index but still on disk (#880's pairs). git compares through the
    index, so it lists them as deleted whatever is on disk; their content is compared with the end tree's (#898)."""
    if ends is None:
        return [], [], "", []
    dirs = [r for r in restore if kind[r] == "dir"]
    ended = {unquoted(n) for e in ends for n in e["untracked"]}
    new = [n for n in new_files if n not in ended and not _inside(n, dirs)]
    changed: set[str] | None = None
    for e in ends:
        rc, names = _git_z(repo, "diff", "--no-renames", "--name-only", str(e["tree"]))
        if rc != 0:                          # that tree is gone (gc): tracked files cannot be told apart
            return [], new, "new", []
        big = e.get("big") or {}                 # that tree has not their text (untracked.changed_commit)
        names = {n for n in names if n not in big or _stamp_of(repo / n) != big[n]}
        names -= {n for n in names & off_index if kind.get(n) == "file" and _same_blob(repo, str(e["tree"]), n)}
        changed = names if changed is None else changed & names
    # a path in both lists (removed from the index, then made again) is late if either says so: never checked out
    gone = {n for n in restore if n in (changed or ()) and kind[n] == "gone"
            and (keptgit.active() or any(isinstance(s.get("wrote"), dict) and s["wrote"].get(n) != [] for s in seen))}
    if gone:                                     # a repository inside: what the run left there is in no list
        gone -= {row.partition("\t")[2] for row in _git_z(repo, "ls-tree", "-r", "--full-tree", base)[1] if row.startswith("160000 ")}
    tracked = [n for n in restore if n in gone or kind[n] in ("file", "other") and (n in (changed or ()) or n in new)]
    ran: set[str] = set()
    for e in ends:
        rc, names = _git_z(repo, "diff", "--no-renames", "--name-only", base, str(e["tree"]))
        big = e.get("big") or {}
        ran |= {*names, *big} if rc == 0 else set(tracked)       # cannot tell: say it may be so
        # the run gave it to git, and since then it was only taken out of the index: still the run's
        new = [n for n in new if n in restore or n not in {*names, *big} or not (_stamp_of(repo / n) == big[n] if n in big else _same_blob(repo, str(e["tree"]), n))]
    return tracked, new, "all", [n for n in dict.fromkeys((*tracked, *new)) if n in ran]


def _after(snap: dict) -> dict:
    """How the run of this undo.json left the tree; {} when it did not say, or not in a way that can be read."""
    return snap["after"] if isinstance(snap.get("after"), dict) else {}


def _made(repo: Path, base: str, of_group: list[dict], there: set[str]) -> tuple[set[str], set[str]]:
    """What these runs (their undo.json) made, by what each left at its end: (untracked then, given to git)."""
    loose, staged = set(), set()
    for s in of_group:
        end = _after(s)
        loose |= _names_of(end.get("untracked")) or set()
        rc, names = _git_z(repo, "diff", "--no-renames", "--diff-filter=A", "--name-only", base, str(end["tree"])) if end.get("tree") else (1, [])
        staged |= {*names, *(end.get("big") or ())} if rc == 0 else set()
    return loose - there, staged - there


def _repos_in(repo: Path, tree: str | None) -> set[str] | None:
    """The repositories of their own that are entries of this tree. None when git cannot read it (never made, or gone by now)."""
    rc, rows = _git_z(repo, "ls-tree", "-r", "--full-tree", str(tree)) if tree else (1, [])
    return {row.partition("\t")[2] for row in rows if row.startswith("160000 ")} if rc == 0 else None


def _is_real_folder(path: Path) -> bool:
    try:
        return _real_folder(os.lstat(undo_path(path)))
    except OSError:                              # gone, or a name that is not text: nothing to move
        return True


def _unseen(repo: Path, base: str, names: set[str], shown: set[str], closed: tuple[str, ...]) -> list[str]:
    """Those of these files that are on disk although git shows them neither as new nor as changed: it ignores them now."""
    out = [n for n in names if n.rstrip("/") not in shown and not n.startswith(closed) and os.path.lexists(undo_path(repo / n))]
    for i in range(0, len(out), 100):                                    # not one that git has from before, and shows no change of
        shown = {*shown, *_git_z(repo, "ls-tree", "--name-only", "--full-tree", base, "--", *(n.rstrip("/") for n in out[i:i + 100]))[1]}
    return sorted(n for n in out if n.rstrip("/") not in shown)


def _undo_foreign(p: Paths, run_id: str, snap: dict, repo: Path, restore: list[str], new_files: list[str],
                  piece: str | None, kind: dict[str, str], also: tuple = ()) -> dict:
    """#833: what the preview can say about the files undo does touch. `unnamed`: not among the files the agent said
    it changed (only a hint: the agent may under-report). What another session wrote *during* the run looks like the
    run's own work and cannot be told apart, which is why every tracked file put back is copied first (`copyable`).
    `deleted`: tracked files gone now, which undo just restores. `dirs`: tracked paths that are folders now (#870):
    --apply refuses."""
    dirs = [r for r in restore if kind[r] == "dir"]
    unnamed: list[str] = []
    if piece is None and not snap.get("chain_from"):
        def said_by(rid: str) -> list:
            try:
                return ledger.load_run(p, rid).get("result", {}).get("files_changed") or []
            except (OSError, ValueError, KeyError, AttributeError):
                return []
        said = said_by(run_id)
        if said:                                      # #890: with the runs undone together, what they said too
            said = [*said, *(x for rid in also for x in said_by(rid))]
        if said:
            from .pieces import _norm, _under
            names = []
            for x in said:
                x = str(x).strip()
                if os.path.isabs(x):              # the agent may name a file by its full path
                    try:
                        x = Path(x).resolve().relative_to(repo.resolve()).as_posix()
                    except (OSError, ValueError):
                        pass
                if x:
                    names.append(x)
            declared = {_norm(x) for x in names}
            unnamed = [n for n in [*restore, *new_files] if not _inside(n, dirs) and not _under(_norm(n), declared)]
    return {"unnamed": unnamed, "dirs": dirs, "copyable": _copyable(repo, restore, kind),
            "deleted": [r for r in restore if kind[r] == "gone"]}


_BLIND = ("this run started in a repository with no commit, and its snapshot holds no copy of the tracked files (an "
          "older ccx wrote it, before #1232), so there is nothing to put back from")


def _late_staged_gone(p: Paths, runs: list[str], ends: list[dict] | None, gone: list[str], repo: Path) -> list[str]:
    """#1210: of the index entries the run seems to have added and deleted from the disk, those that were not in the
    index when the run ended (an end record has `end_index`, see mark_run_end): staged and deleted after it, by
    someone else, so left as they are like any file that appeared after the run (#833). Without an end record nothing
    is told apart, as for every other file. With one that has no `end_index` (written by an older ccx), or one git
    cannot read, none of these is known to be the run's, so all of them are left."""
    if ends is None or not gone:
        return []
    held: set[str] = set()
    for name in runs:
        rec = _json_or_none(p.runs / name / "undo.json")
        idx = rec.get("end_index") if isinstance(rec, dict) else None
        if isinstance(idx, str) and idx:
            rc, names = _git_z(repo, "ls-tree", "-r", "--name-only", "--full-tree", idx)
            if rc == 0:
                held |= set(names)
    return [x for x in gone if x not in held]


def _index_gitlink(repo: Path, rel: str) -> bool:
    """Only an exact stage-zero gitlink names a commit. A directory pathspec can list children too."""
    rc, rows = _git_z(repo, "ls-files", "-s", "--", f":(literal){rel}")
    if rc or len(rows) != 1:
        return False
    mode, _, path = rows[0].partition("\t")
    return path == rel and mode.startswith("160000 ") and mode.endswith(" 0")


def _index_conflicts(restore: list[str], kept: set[str]) -> list[str]:
    """Checkout of a file removes index entries above or below it, even with literal pathspecs."""
    if not kept:
        return []

    def parents(name: str):
        while "/" in name:
            name = name.rsplit("/", 1)[0]
            yield name

    folders = {p for name in kept for p in parents(name)}
    return [r for r in restore if r in folders or not kept.isdisjoint(parents(r))]


def _save_index_entry(repo: Path, rel: str, dst: Path, leftovers: list[str]) -> bool:
    """Save the only copy of a staged file gone from disk. False for a gitlink, OSError on failure."""
    if _index_gitlink(repo, rel):
        return False                             # a nested repository: the entry is a commit id, no content to save
    data = _index_bytes(repo, rel)
    with _backup_path(repo, dst, leftovers=leftovers, index_data=data) as tmp:
        if tmp.write_bytes(data) != len(data):
            raise OSError("incomplete index backup")
    return True


def _index_bytes(repo: Path, rel: str) -> bytes:
    r = subprocess.run([git_exe(repo), "cat-file", "blob", f":0:{rel}"], cwd=repo, capture_output=True,
                       stdin=subprocess.DEVNULL, env=real_objects())
    if r.returncode != 0:
        raise OSError(f"git cannot read the index entry of {rel}")
    return r.stdout


def _checked_index_backup(handles: ExitStack, repo: Path, rel: str, dst: Path) -> bool | None:
    """Hold the backup until the entry is removed. None means the index itself could not be read."""
    import stat

    try:
        data = _index_bytes(repo, rel)
    except OSError:
        return None
    try:
        _pin_undo_file(handles, repo, dst)
        path = undo_path(dst)
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or _reparse(info):
            return False
        with path.open("rb") as saved:
            if not os.path.samestat(os.fstat(saved.fileno()), info):
                return False
            _check_backup_bytes(saved.fileno(), None, data)
    except OSError:
        return False
    return True


def ignored_left(names: list[str]) -> str:
    return ("left as they are, because they may have been there before the run, or be somebody's work since: git ignores them, or did when "
            f"the run started, or that could not be told, or they are repositories of their own, which undo never moves: {_names(names)}")


def _same_as_left(repo: Path, names: list[str], ends: list[dict]) -> set[str]:
    """Those of these files, which a run left untracked and git tracks now, that are on disk and in the index as it left them."""
    if not names:
        return set()
    rc, rows = _git_z(repo, "ls-files", "-s", "--full-name")
    index = {n: said.split()[1] for said, _, n in (x.partition("\t") for x in rows)} if rc == 0 else {}
    later = set(undoback.written_since(repo, names, ends, in_git=True))
    return {n for n in names if n not in later and any((e.get("end_blobs") or {}).get(n, "") == index.get(n) for e in ends)}


def _not_put_back(names: list[str], copies: set, index: set, stage_only: set, conflicts: list, stuck: list) -> str:
    """Why these files are not put back, each of them once."""
    told = {*copies, *index, *stage_only, *conflicts, *stuck}
    rows = (("working file or backup changed", sorted(copies)), ("staged version changed or could not be read", sorted(index)),
            ("staged edits have no working copy", sorted(stage_only)),
            ("the file could not be read or written; only its line ends are not as before", stuck),
            ("because a safe copy could not be made first", [x for x in names if x not in told]),
            ("because checkout would remove a git index entry", conflicts))
    return ". ".join(f"NOT put back, {why}: {_names(list(dict.fromkeys(files)))}" for why, files in rows if files)


def _wrong_anyway(p: Paths, run_id: str, out: dict, wrong: bool) -> str:
    """What is said of the verdict when no file is touched. `--wrong` is about the work, not the files: it is still recorded."""
    if not wrong:
        return f"Nothing was recorded (`ccx verify {run_id} --ok 0` records a verdict)"
    if _hard_verdict(ledger.load_run(p, run_id)):
        return "No file was changed; the run already has a verdict, which stays"
    judged = verify(p, run_id, False, note="ccx undo --wrong (no file was changed)", reason="wrong")
    out["verdict"] = "recorded as wrong (undo --wrong)"
    if judged.get("learn_skipped"):
        out["learn_skipped"] = judged["learn_skipped"]
    return "No file was changed, but the run is recorded as wrong"


def _not_apart(p: Paths, run_id: str, mixed: list[str], why: str, left: list[str], apply: bool, wrong: bool, piece: str | None,
               asked: bool) -> dict:
    """The answer when this run cannot be undone as a whole and without touching what came after it: nothing is done. `asked`: to
    do it, or what doing it would answer (a grant)."""
    out = {"run_id": run_id, "restore": [], "move_aside": [], "applied": False, "changed_since": mixed}
    if others := [n for n in left if n not in mixed]:
        out["left_alone"] = others
    if piece is not None:
        out["piece"] = piece
    done = _json_or_none(p.runs / run_id / "undone.json")
    if isinstance(done, dict) and done.get("ts") and not any(done.get(k) for k in happened.UNDO_LISTS):
        said = f". {_wrong_anyway(p, run_id, out, wrong)}" if apply and wrong else ""
        return {**out, "nothing_to_undo": (f"this run was undone already, and these files were changed after that: {_names(mixed)}. They are "
                                           "left as they are (已经撤过了；这几个文件是后来才变的，没有动)" + said)}
    if not asked:
        return {**out, "apply_blocked": f"--apply is refused now: {why}"}
    said = _wrong_anyway(p, run_id, out, wrong) if apply and wrong else ""
    return {**out, "refused": f"not applied, nothing was changed: {why}" + (f". {said}" if said else "")}


def _ids(versions: dict[str, list[str]]) -> str:
    return _names([f"{n} (`git cat-file blob {x[:12]}`)" for n, ids in versions.items() for x in ids])


def _runs_since(p: Paths, repo: Path, group: set[str]) -> list[dict]:
    """The undo.json of the other runs in this folder that began after the first of these, first to last."""
    since = [d for d in sorted(p.runs.iterdir()) if d.name > min(group) and d.name not in group]
    said = {d.name: s for d in since if isinstance(s := _json_or_none(d / "undo.json"), dict) and s.get("index_began") and Path(str(s.get("repo"))) == repo}
    return _taken_back(p, said)


def _taken_back(p: Paths, runs: dict[str, dict]) -> list[dict]:
    """These (the undo.json of each run), `taken_back` where an undo took it back since it began, brought back again or not."""
    def ts(run: str, *files: str) -> list[float]:
        said = (_json_or_none(p.runs / run / f) for f in files)
        return [s["ts"] for s in said if isinstance(s, dict) and s.get("not_here") is not True and isinstance(s.get("ts"), (int, float))]
    chain = {run: s.get("began_in") or s.get("chain_from") or run for run, s in runs.items()}
    undone = {}                                  # of a whole chain one has the note
    for run, first in chain.items():
        undone[first] = max([undone.get(first, 0), *(t for x in (run, first) for t in ts(x, "undone.json", "undone-before.json"))])
    return [{**s, "taken_back": undone[chain[run]] > max(ts(run, "run.json"), default=float("inf"))} for run, s in runs.items()]


def _index_ends(repo: Path, runs: list[dict]) -> list[dict]:
    """These (the undo.json of each, first to last), where one that was cut off (`cut_off`) left the index as the next one found it, or as it is
    now, as far as anybody can tell: what is new in it may be somebody's."""
    out, end = [], _index_tree(repo) if any(not s.get("end_index") for s in runs) else None
    for s in reversed(runs):
        out.append(s if s.get("end_index") else {**s, "end_index": end, "cut_off": True})
        end = s.get("index_began") or end
    return out[::-1]


MAYBE_CUT_OFF = ("The version of these that was staged may be from the run that was cut off or is not over, too "
                 "(这几个文件暂存过的那一版，也可能是中途断掉或还没跑完的那次运行自己暂存的)")


def _by_cut_off(repo: Path, runs: list[dict]) -> set[str]:
    """The files of which one of these (from `_index_ends`) that was cut off may have staged a version, or somebody after it."""
    return {n for s in runs if s.get("cut_off") for n in undoback.staged_in(repo, s)}


def _changed_since(names: list[str], later: str, base: str, ends: list[dict]) -> str:
    """Why nothing of this run is undone: what it changed was changed again."""
    said = (f"these files were changed again after this run had worked on them: {_names(names)}. Undoing it would take that away "
            "too, or leave half of this run in, so nothing is touched (它改过的这几个文件后来又变了，撤它会带走后来的改动或者只撤一半，"
            "所以什么也没动)")
    if later:
        said += f". {later}"
    said += (". What you want to keep of a file that this run made can be moved out of the project first (a log or a report that a tool "
             "wrote again can just go); then it can be undone (它新建的文件，把要留的先挪出项目，就能撤)")
    if not keptgit.active() and ends and ends[-1].get("tree"):
        said += (f". By hand: `git diff {base[:12]} {str(ends[-1]['tree'])[:12]} -- <file>` shows what this run did to a file that git "
                 "tracks")
    return said


def _foreign_warning(run_id: str, f: dict, base: str, late_tracked: list[str], late_new: list[str],
                     told: str, listed: bool) -> str:
    """The sentences for the preview's `warning` (#833): what is left as it is because it came after the run, and what
    --apply does to the rest. Empty when there is nothing to say."""
    trash = f".ccx/undo/{run_id}/"
    out = []
    if late_tracked:
        out.append("LEFT AS THEY ARE, tracked files changed since the run ended: "
                   f"{_names(late_tracked)}; to take one back yourself: `git diff {base[:12]} -- <file>` "
                   f"shows it, `git checkout {base[:12]} -- <file>` overwrites it without a copy")
    if late_new:
        out.append(f"LEFT AS THEY ARE, new since the run ended (delete or move them yourself): {_names(late_new)}")
    if not told and listed:
        out.append("this run has no usable end-of-run record (an older run, a killed one, or one still running), so "
                   "what appeared or changed after it cannot be told apart: what is listed is put back or moved aside")
    if f["unnamed"]:
        out.append("not in the files the agent said it changed (may be another session's, or unreported): "
                   f"{_names(f['unnamed'])}")
    if f["copyable"]:
        out.append(f"--apply first copies the {len(f['copyable'])} tracked file(s) it puts back that exist now into "
                   f"{trash} (when a copy fails nothing is touched), then puts them back to their content from "
                   f"before the run: {_names(f['copyable'])}")
    if f["deleted"]:
        out.append(f"tracked files that are gone now, --apply restores them: {_names(f['deleted'])}")
    if f["dirs"]:
        out.append(f"tracked paths that are folders now: {_names(f['dirs'])}; --apply refuses to run until you move "
                   "the folder out of the repository (or copy it away), because putting the file back would delete "
                   "the folder with everything in it (#870)")
    return "; ".join(out)


def _free_root(trash: Path, rels: list[str]) -> Path:
    """Where this apply's copies and moved-aside files go: `.ccx/undo/<run>/` as always, unless any of the paths is
    taken there already (an earlier apply of the same run): then `apply-2/`, `apply-3/`, ... inside it. Nothing that
    is already there is ever overwritten. Taken also when something above a path there is not a real folder (#902: a
    link an earlier apply moved in, which the file would go through)."""
    root, n = trash, 1
    while ((root != trash and os.path.lexists(undo_path(root))) or blocked_parents(root, rels)
           or any(os.path.lexists(undo_path(root / r)) for r in rels)):
        n += 1
        root = trash / f"apply-{n}"
    return root


def _out_of_git(repo: Path) -> None:
    """The copies are no files of the project: git is not to list them, nor `git add .` to take them. Never raises."""
    with suppress(OSError):
        _make_parents(repo, note := repo / ".ccx" / "undo" / ".gitignore")
        with open(undo_path(note), "xb") as f:
            f.write(b"*\n")


@contextmanager
def _backup_path(repo: Path, dst: Path, src: Path | None = None, *, leftovers: list[str],
                 index_data: bytes | None = None):
    """Publish only a complete copy, and only where nothing is. On Windows, hold both directory chains until then."""
    if os.name == "nt":
        with _windows_undo_target(repo, src, dst, backup_leftovers=leftovers, index_data=index_data) as tmp:
            yield tmp
        return
    _make_parents(repo, dst)
    # A fresh folder: a name beside the copy (`<file>.ccx-tmp`) may itself be a recovery copy.
    scratch = Path(tempfile.mkdtemp(prefix=".ccx-", dir=dst.parent))
    tmp = scratch / "copy"
    try:
        yield tmp
        if src is not None and src.is_symlink():
            if not tmp.is_symlink() or os.readlink(tmp) != os.readlink(src):
                raise OSError("incomplete recovery copy")
        else:
            with tmp.open("rb") as copy:
                _check_backup_bytes(copy.fileno(), src, index_data)
        _rename_new(tmp, dst)
    finally:
        try:
            tmp.unlink(missing_ok=True)
            scratch.rmdir()
        except OSError:                          # something else is in there: not ours to remove
            leftovers.append(str(scratch))


def _pin_undo_file(handles: ExitStack, repo: Path, path: Path) -> None:
    """Keep verified files readable and their parent folders in place through the last comparison. macOS and Linux have
    no such hold: there the comparison alone counts, made as late as it can be."""
    if os.name != "nt":
        if blocked_parents(repo, [path.relative_to(repo).as_posix()], strict=True):
            raise NotADirectoryError(str(path.parent))
        return
    import ctypes
    from ctypes import wintypes as w

    api = _undo_api()

    def pin(path: Path, directory: bool) -> None:
        # Share edits to children, but no rename of the directory, and no writes to either file.
        access, share = (1, 3) if directory else (0x80000000, 1)
        handle = api.CreateFileW(str(undo_path(path)), access, share, None, 3, 0x02200000, None)
        if handle == w.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        handles.callback(api.CloseHandle, handle)
        if directory and not _real_folder(os.lstat(undo_path(path))):
            raise NotADirectoryError(str(path))

    pin(repo, True)
    parent = repo
    for part in path.parent.relative_to(repo).parts:
        parent /= part
        pin(parent, True)
    pin(path, False)


def _stamp(path: Path) -> tuple[int, ...] | None:
    """Changes with every write to the file, and when another one takes its name."""
    try:
        st = os.lstat(undo_path(path))
        return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
    except OSError:
        return None


def _reparse(info: os.stat_result) -> bool:
    """Windows: a file that stands for something else."""
    import stat
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _undo_index(repo: Path, names: list[str]) -> dict[str, list[str]] | None:
    """Compare the exact staged versions, including file modes and any unresolved stages."""
    if not names:
        return {}
    try:
        # An exact pathspec cannot see a newly staged parent. Include each affected subtree.
        roots = sorted({name.split("/", 1)[0] for name in names})
        rc, rows = _git_z(repo, "ls-files", "-s", "--", *(":(literal)" + name for name in roots))
    except OSError:
        return None
    if rc:
        return None
    versions: dict[str, list[str]] = {}
    for row in rows:
        entry, tab, path = row.partition("\t")
        if not tab or not path:
            return None
        versions.setdefault(path, []).append(entry)
    return versions


def _changed_index(repo: Path, before: dict[str, list[str]] | None, names: list[str],
                   *, checked_out: list[str] | None = None) -> set[str]:
    now = _undo_index(repo, names)
    if before is None or now is None:
        return set(names)
    changed = {x for x in now.keys() | before.keys() if now.get(x) != before.get(x)}
    if checked_out is not None:
        # Only a path above or below a file actually checked out can disappear as part of checkout.
        replaced = set(_index_conflicts(names, set(checked_out))) - now.keys()
        return set(names).intersection(changed) - replaced
    return set(names).intersection(changed) | set(_index_conflicts(names, changed))


def _missing_with_staged_edits(repo: Path, base: str, start: str | None,
                               missing: list[str]) -> tuple[set[str], set[str]]:
    """Missing tracked files whose index entry differs from the restore target, in two sets. The first was staged
    since the run started (or that cannot be told): the index may hold its only copy. The second has the entry the run
    started with, because the file had edits then that were not staged: only the working file has to come back, and
    the entry stays."""
    if not missing:
        return set(), set()
    changed = []
    for tree in (base, *([start] if start and start != base else [])):
        try:
            rc, names = _git_z(repo, "diff", "--cached", "--name-only", "--no-renames", tree,
                               "--", *(":(literal)" + x for x in missing))
        except OSError:
            return set(missing), set()
        if rc:
            return set(missing), set()
        changed.append(set(missing).intersection(names))
    staged = set.intersection(*changed)
    return staged, changed[0] - staged


def _working_version(handles: ExitStack, repo: Path, rel: str) -> bytes | str | None:
    """Some new entries rely entirely on a working file. A timestamp does not identify its contents."""
    import hashlib
    import stat

    try:
        src = repo / rel
        _pin_undo_file(handles, repo, src)
        path = undo_path(src)
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return os.readlink(path)
        if stat.S_ISREG(info.st_mode) and not _reparse(info):
            with path.open("rb") as stream:
                if os.path.samestat(os.fstat(stream.fileno()), info):
                    return hashlib.file_digest(stream, "sha256").digest()
    except OSError:
        pass
    return None


def _checked_working_backup(checks: ExitStack, copies: ExitStack, repo: Path, src: Path, dst: Path) -> bool:
    """Release the working file for checkout, but keep its backup through the Git operations."""
    try:
        _pin_undo_file(checks, repo, src)
        _pin_undo_file(copies, repo, dst)
        return _still_saved(src, dst)
    except OSError:
        return False


def _still_saved(src: Path, dst: Path) -> bool:
    """An edit made while saving the other files must not be lost to checkout."""
    import stat

    try:
        a, b = undo_path(src), undo_path(dst)
        left, right = os.lstat(a), os.lstat(b)
        if stat.S_ISLNK(left.st_mode):
            return stat.S_ISLNK(right.st_mode) and os.readlink(a) == os.readlink(b)
        if not stat.S_ISREG(left.st_mode) or not stat.S_ISREG(right.st_mode):
            return False
        with b.open("rb") as saved:
            if not os.path.samestat(os.fstat(saved.fileno()), right):
                return False
            _check_backup_bytes(saved.fileno(), src, None)
        return True
    except OSError:
        return False


def _copy_aside(src: Path, target: AbstractContextManager[Path]) -> None:
    """Keep a link as a link. The text it points with is what would be lost."""
    with target as tmp:
        shutil.copy2(undo_path(src), tmp, follow_symlinks=False)


def _json_or_none(f: Path):
    """A run's undo.json as a dict-or-whatever, or None when it is missing or cannot be read (also a damaged, very
    deeply nested one): the checks that ask it never fail because of it. For run.json: _look_for_undo."""
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def chain_running(p: Paths, run_id: str, patience: ledger.Patience | None = None) -> tuple[str, str | None] | None:
    """(a running run that goes on from this one, None): a resume or review fix round, by resumed_from, followed back
    a few links, or its undo snapshot's chain_from. Undoing then would change files under a working agent. Else (the
    run that may be one, the run whose record or parent link cannot be read, so that nobody can tell), or None.
    Shared by `ccx ui` (the Undo button) and `ccx undo --apply` (#888): one judgment, not two."""
    found = _chain_blocker(p, run_id, patience or ledger.Patience())
    return found[:2] if found else None


def _chain_blocker(p: Paths, run_id: str, patience: ledger.Patience) -> tuple[str, str | None, str | None] | None:
    """As chain_running, plus the reason when the job outlived its run or a readable record has a broken link.
    Keep what the scan saw: an unreadable file may age out, a record that says running does not."""
    if not p.runs.exists():
        return None
    broken = unsure = None
    for d in p.runs.iterdir():
        if d.name == run_id:
            continue
        rec, unread = _look_for_undo(d, patience)
        if unread:
            unsure = unsure or (d.name, d.name, None)
        left = None
        if rec is None or rec.get("state") != "running" and not (left := outlived({**rec, "run_id": d.name})):
            continue
        snap = _json_or_none(d / "undo.json")
        if isinstance(snap, dict) and snap.get("chain_from") == run_id:
            return d.name, None, left
        cur, current_id, seen = rec, d.name, 0
        while cur and (prev := cur.get("resumed_from")) not in (None, ""):
            if not printed.is_run_id(prev):
                # The running job may still depend on this work. Report the
                # record that lost its parent, never the untrusted value.
                who = left or f"run {d.name} is still running"
                why = (f"{who}. Run {current_id} has an invalid resumed_from link, so ccx cannot tell "
                       f"whether this job works on the files of run {run_id}")
                broken = broken or (d.name, current_id, why)
                break
            if seen >= 6:
                break
            if prev == run_id:
                return d.name, None, left
            cur, why = ledger.look_record(p.runs / prev / "run.json", patience=patience)
            current_id = prev
            if why in (ledger.REFUSED, ledger.DAMAGED):       # this run does work, on what is not known
                unsure = unsure or (d.name, prev, None)
            seen += 1
    return broken or unsure   # a known live job takes precedence over a file that can age out


def undo_blocked_by(p: Paths, run_id: str) -> tuple[str, bool, str | None, str | None] | None:
    """(the run that is running, whether it is this very run, None, None) when undoing `run_id` now would change files under
    a working agent: its run.json says `running`, or a run that goes on from it does. The third is the run whose record
    cannot be read when that is why nobody can tell (#1566), the fourth explains an agent that still runs or a broken
    link in a readable record. None when nothing is in the way.
    `ccx undo --apply` refuses then (#888), as the page's Undo button always did."""
    patience = ledger.Patience()                 # one for all the records it looks at
    rec, unread = _look_for_undo(p.runs / run_id, patience)
    if unread or rec and rec.get("state") == "running":
        return run_id, True, run_id if unread else None, None
    if rec and (said := outlived({**rec, "run_id": run_id})):
        return run_id, True, None, said
    if not (busy := _chain_blocker(p, run_id, patience)):
        return None
    running, stopped_at, detail = busy
    return running, False, None if detail else stopped_at, detail


def _undo_running_text(run_id: str, busy: str, own: bool, unread: str | None = None, left: str | None = None) -> str:
    """Why `ccx undo --apply` is refused now, and the way out: `ccx stop` ends it. It usually closes a record whose
    ccx process is gone too (a crash, a power cut, a closed window); a case it does not close is #1045."""
    again = f"run `ccx undo {run_id} --apply` again"
    if left:
        return f"{left}. End it or wait until it ends, then {again}"
    if unread and unread != busy:
        return (f"run {busy} is running and goes on from run {unread}, but {ledger.cannot_read(unread)}, so ccx cannot "
                f"tell whether run {busy} works on the files of run {run_id}. Stop it with `ccx stop {busy}` or wait "
                f"until it has ended, then {again}")
    if unread:
        from .recover import STALE_SEC
        n = STALE_SEC // 60
        return (f"{ledger.cannot_read(unread)}, and something in that run's folder changed within the last {n} "
                f"minutes: it may be working on these files now. Wait a moment and {again}. Once nothing there has "
                f"changed for {n} minutes, the record is no longer in the way")
    who = (f"run {run_id} is still running" if own
           else f"run {busy}, which goes on from run {run_id}, is still running")
    return (f"{who}: putting files back or moving them aside now would change them under a working agent. "
            f"Stop it with `ccx stop {busy}`, wait until it has ended, then {again}. "
            f"`ccx stop {busy}` usually closes a record whose process is gone (a crash, a power cut, a closed window) "
            "too; if it still says running although the process is gone, see #1045. A run that died while still "
            "preparing (before its sub-agent started) is closed only after 10 minutes without any change in it: "
            "stop it again then")


def would_undo(p: Paths, run_id: str, **args) -> dict:
    """What an --apply would do now, before anyone says yes to it."""
    return _undo(p, run_id, grant_preview=True, **args)


def undo_refused(run_id: str, blocked: tuple[str, bool, str | None, str | None]) -> dict:
    """The answer to an --apply that undo_blocked_by stands in the way of; also of a grant that asks for one.
    `running` names only a run that is known to be running, `unreadable` the one whose record cannot be read."""
    busy, _, unread, _ = blocked
    return {"run_id": run_id, "applied": False, **({"running": busy} if busy != unread else {}),
            **({"unreadable": unread} if unread else {}),
            "refused": "not applied, nothing was changed: " + _undo_running_text(run_id, *blocked)}


def undo_busy(run_id: str, e: Exception) -> dict:
    """The answer to an --apply while another merge or undo works in the same files (landing.Busy)."""
    return {"run_id": run_id, "applied": False, "busy": str(e), "refused": f"not applied, nothing was changed: {e}",
            "next": f"`ccx undo {run_id} --apply` again once the other one has finished: it looks at everything anew"}


def undo_exit(out: dict) -> int:
    """The exit code of an undo that was asked for: 2 when nothing was done, or when something of the run is still there and named."""
    return 2 if any(out.get(k) for k in ("refused", "not_restored", "not_moved", "hidden_from_git", "cannot_undo",
                                       "left_untracked", "left_ignored")) else 0


def undo(p: Paths, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *,
         authorize=None, recover_files: bool = True, still_there: tuple[str, ...] = ()) -> dict:
    """See _undo. #1234: `apply` holds the merge lock of the run's project (landing.landing, which `ccx q accept` and
    `ccx autonomy merge --apply` hold) from its first look at the files to its last record: while an accept's joint
    check runs there, putting files back would change the tree it is checking. Turned away at once then (`busy`,
    `refused`: exit 2), nothing changed. The dry run looks without it. A snapshot that cannot be read is _undo's to
    say, as before. A preview can forbid automatic recovery of interrupted file changes."""
    if apply and not recover_files:
        raise ValueError("only a preview can disable file recovery")
    if apply:
        try:
            repo = json.loads((p.runs / run_id / "undo.json").read_text(encoding="utf-8"))["repo"]
        except (OSError, ValueError, TypeError, KeyError):
            repo = None
        if isinstance(repo, str) and repo:
            from . import landing
            what = f"ccx undo {run_id} --apply"
            try:
                with landing.landing(p, Path(repo), what) as not_locked:
                    if authorize is not None:
                        return authorize(not_locked, Path(repo))
                    out = _undo(p, run_id, apply, wrong, piece, still_there=still_there)
                    return {**out, "not_locked": not_locked} if not_locked else out
            except landing.Busy as e:
                return undo_busy(run_id, e)
    if authorize is not None:
        raise ValueError("cannot lock the project without a valid undo snapshot")
    return _undo(p, run_id, apply, wrong, piece, recover_files=recover_files)


def _undo(p: Paths, run_id: str, *args, **kwargs) -> dict:
    """See _undo_in, which looks at a folder that is not in git through ccx's own copy."""
    with keptgit.kept(_json_or_none(p.runs / run_id / "undo.json")):
        return _undo_in(p, run_id, *args, **kwargs)


def _recovered(p: Paths, repo: Path, names: list[str], locked: bool) -> bool:
    """A file that a killed undo or accept had moved away for a moment is put back before anybody looks (`undoback.recover`), by a dry
    run too: it would call the file gone. Not while another call may be at that very step."""
    if locked or not names:
        return undoback.recover(repo, names, True)
    from . import landing
    with suppress(landing.Busy, OSError), landing.landing(p, repo, "a look at an undo") as not_locked:
        return not not_locked and undoback.recover(repo, names, False)
    return False


def _undo_in(p: Paths, run_id: str, apply: bool = False, wrong: bool = False, piece: str | None = None, *,
          expected_snapshot: str | None = None, check_plan=None, grant_preview: bool = False,
          recover_files: bool = True, still_there: tuple[str, ...] = ()) -> dict:
    """Put back the files a write run changed. Dry run unless apply. New files are moved aside, not deleted.
    All of it or nothing: what the run changed and somebody changed again since in the same place stops it (`changed_since`); in
    other places only the run's part goes (`joined`). What else appeared or
    changed after the run ended is left as it is and listed (`left_alone`, #833).
    Undoing is not a verdict by itself (people undo to try again, or to split the work); `wrong` says it was.
    piece: a merged run (`ccx batch --merge`): only the files that piece declared; never a verdict (a verdict is
    per run), and the run is not marked undone (its other pieces stand).
    still_there: what it changed in a second folder and is there still (undoboth.py): the record says so from its first write on.
    #888: `apply` while the run, or a run that goes on from it, is running is refused before any file is looked at or
    touched (a dry run still works and says so); `ccx stop` first, as the page's Undo button has always required."""
    busy_run = undo_blocked_by(p, run_id)
    if busy_run and apply:
        return undo_refused(run_id, busy_run)
    declared, behind = None, lead.behind()
    if piece is not None:
        if wrong:
            raise ValueError("--wrong records a verdict on the whole run; with --piece only files are put back")
        from .pieces import of_others, piece_files, restrict
        declared = functools.partial(restrict, declared=piece_files(whole := ledger.load_run(p, run_id), piece), others=of_others(whole, piece))
    f = p.runs / run_id / "undo.json"
    if not f.exists():
        copies = ledger.look_record(p.runs / run_id / "run.json")[0]
        if isinstance(copies, dict) and isinstance(copies.get("copies"), dict) and copies["copies"].get("no_copy"):
            raise FileNotFoundError(f"run {run_id} cannot be undone: it was started without a copy of the folder (--no-copy)")
        raise FileNotFoundError(f"run {run_id} has no undo snapshot (read-only run, worktree run, or not a git repo)")
    snap = json.loads(f.read_text(encoding="utf-8"))
    if expected_snapshot is not None:
        from .grants import Refused, content_hash
        if content_hash({}, snap) != expected_snapshot:
            raise Refused("changed", detail="undo snapshot changed after approval")
    repo, base = Path(snap["repo"]), git_base(snap)
    # #1237: no commit at the start and no copy of the tracked files in the snapshot (an older ccx wrote it): there is
    # nothing git can put back from, and the word HEAD may name the run's own first commit by now
    blind = _unborn(snap) and base == "HEAD"
    # what was untracked before the run. A name left out of it would be moved aside as the run's own new file, so a
    # list that cannot be read in full refuses the whole undo (#964, #978)
    at_start = _names_of(snap.get("untracked"))
    if at_start is None:
        raise _bad_record(run_id, run_id, "untracked", snap.get("untracked"), base)
    # real names, NUL-separated: with git's default core.quotepath a non-ASCII name comes back C-quoted, and the
    # checkout / move below would then fail or miss the file (#651)
    rc_d, changed, added = (128, [], set()) if blind else _added_since(repo, base, snap.get("head"),
                                                                       snap.get("start_index"))
    rc_u, untracked = _git_z(repo, "ls-files", "--others", "--exclude-standard")
    git_failed = rc_d != 0 or rc_u != 0
    # #890: runs that went on from this one and broke the chain only because untracked files were added are undone
    # with it (not with --piece); the files added in between are treated as there before the run: left as they are
    broken, joined, ends, ended_by, group = {}, {}, None, [], {snap.get("chain_from") or run_id, run_id}
    if not git_failed:
        ends = _run_ends(p, run_id, snap, broken, joined if piece is None else None, of=ended_by, group=group)
    # a record written by an older ccx holds non-ASCII names C-quoted, one written since #980 holds the real names;
    # unquoted turns the first into real names and leaves the second alone
    between = sorted({unquoted(n) for s in joined.values() for n in _gap_added(s)})
    if joined and _meets_tracked(repo, base, between):    # a later gap's names may meet what *this* run's base tracks
        broken, joined, between, group = {}, {}, [], group - set(joined)
        ends = _run_ends(p, run_id, snap, broken, of=ended_by)
    # exactly the end lists _undo_late reads below; a record it does not read is not looked at
    for name, end in zip(ended_by, ends or []):
        if _names_of(end["untracked"]) is None:
            raise _bad_record(run_id, name, "after.untracked", end["untracked"], base)
    before_untracked = at_start | set(between)
    beside = undoback.beside(repo, base, [*sorted(before_untracked), *changed], untracked) if not git_failed else []
    # A confirmation preview must neither repair an interrupted swap nor
    # interpret its missing file as the user's edit. The CLI can recover it.
    if not recover_files and any(not os.path.lexists(undoback.far(repo) / n) for n in beside):
        raise HalfMoved(f"an interrupted file change needs attention. Inspect the files first. "
                         f"The terminal command ccx undo {run_id} can restore a missing file before previewing. "
                         f"（上次文件变更中断，请先检查文件。终端里的 ccx undo {run_id} 可能在预览前放回缺失的文件。）")
    if beside and recover_files and _recovered(p, repo, beside, apply):
        rc_d, changed, added = _added_since(repo, base, snap.get("head"), snap.get("start_index"))
        rc_u, untracked = _git_z(repo, "ls-files", "--others", "--exclude-standard")
        git_failed = rc_d != 0 or rc_u != 0
    # .ccx/ is ccx's own folder (copies, moved-aside files, notes): never "new files" (#871), as in diffstat / unchanged
    # nor what is in a folder that was there and could not be looked into, or was a repository of its own
    closed = (".ccx/", *(n for n in before_untracked if n.endswith("/")))
    new_files = sorted(n for n in set(untracked) - before_untracked if not n.startswith(closed))
    all_new = list(new_files)                     # before --piece narrows it: #1222 asks whether any .gitignore is new
    # files that only got other line ends: git does not show them. What was done to one after the run stays, as elsewhere
    began_in = snap.get("began_in") or snap.get("chain_from") or run_id
    flips, others, all_seen = ({}, set(), False) if git_failed else lineends.flipped(repo, base, p.runs / began_in)
    snaps = {x: _json_or_none(f) or {} for x in sorted({*group, began_in}) if (f := p.runs / x / "undo.json").exists()}    # not one that only read
    for x, s in snaps.items():                    # an older ccx did not say when a run ended: that is when it wrote this file last
        if "after" in s:
            s.setdefault("end_ts", os.stat(p.runs / x / "undo.json").st_mtime)
    of_group = list(snaps.values())
    flips = {n: mark for n, mark in flips.items() if n not in changed}
    others.difference_update(changed)
    # git was told not to look at these, and the run changed them (without a record of what it wrote: it may have)
    hidden = [n for n in lineends.hidden(repo, others)
              if ends is None or any(s.get("wrote") is None or n in s["wrote"] for s in of_group)]
    all_seen = all_seen and not others
    ours = [n for n, mark in flips.items() if ends is None or any((s.get("wrote") or {}).get(n) == mark for s in of_group)]
    if again := [n for n in flips if n not in ours and any((s.get("wrote") or {}).get(n) for s in of_group)]:
        # saved again since the run changed its line ends; not when the run changed its text, which somebody put back
        text = {n for e in ends or [] for n in _git_z(repo, "diff", "--no-renames", "--name-only", base, str(e["tree"]))[1]}
        ours += [n for n in again if n not in text]
    restore = [x for x in changed if x] + ours
    if declared is not None:
        restore, new_files, hidden = declared(restore), declared(new_files), declared(hidden)
        flips = {n: flips[n] for n in declared(list(flips))}
    # git does not track these: they were there before, and the run changed or deleted them
    loose, mixed, after_it, no_way_back = {}, [], {}, []
    if not git_failed and not keptgit.active():
        loose, mixed, after_it = undoback.touched(repo, [(p.runs / x, s) for x, s in snaps.items()])
        # an older ccx did not mark every file (untracked.MARKS_MAX): those that were written since are only named
        no_way_back = sorted({n for s in of_group if (late := untracked_changed(s)) for n in {*late} - {unquoted(x) for x in s["untracked_marks"] if _readable(x)}})
    rules_then = {n: loose.get(n) or (after_it[n][0] if n in after_it else None) for n in {*loose, *mixed, *no_way_back} if _is_ignore_file(n)}
    if declared is not None:
        loose, mixed, no_way_back = {n: loose[n] for n in declared(list(loose))}, declared(mixed), declared(no_way_back)
    loose = {n: x for n, x in loose.items() if n in before_untracked}        # not what an earlier run of these made
    mixed = [n for n in mixed if n in before_untracked]
    # #880: one file in both lists is only a tracked file to put back (copied, checked out, never moved aside after)
    uncertain: set[str] = set()
    pairs = _same_files(repo, restore, new_files, uncertain)
    # #896: likewise a path the run added to the index that is the same file as a tracked one to put back (`git mv
    # a.txt A.txt` where case does not count): the tracked name is out of the index, but the file is on disk
    staged_pairs = _same_files(repo, [x for x in restore if x not in added],
                               [x for x in restore if x in added], uncertain)
    # A transient read failure must not turn into a deletion or an unstage. Keep the #870 directory refusal.
    kind = _kinds(repo, restore)
    for x in uncertain.intersection(restore):
        if kind[x] != "dir":
            kind[x] = "unknown"
    late_tracked, late_new, told, carried, unseen, joined_in, staged_only, index_seen, over, theirs_too = [], [], "", [], [], {}, [], {}, {}, {}
    elsewhere = ["HEAD", *undoback.end_trees(of_group), *(x for s in of_group for x in (s.get("head"), _after(s).get("head")))]           # what is there is no loss
    index_start = None if git_failed else (_index_at_start(repo, base, snap.get("head"), snap.get("start_index"))
                                           or (snaps.get(began_in) or {}).get("index_began"))
    if not git_failed:
        late_tracked, late_new, told, carried = _undo_late(repo, base, ends, restore, new_files, kind,
                                                           {*pairs.values(), *staged_pairs.values()},
                                                           last := [snaps[x] for x in ended_by])
        # #1210: an entry staged and deleted after the run ended is no different from a file that appeared after it
        late_new = sorted({*late_new, *_late_staged_gone(
            p, ended_by, ends, [x for x in restore if x in added and kind[x] == "gone"], repo)})
        # added to git since, or committed, and otherwise as the run left it: still the run's
        made = {n for e in ends or [] for n in _names_of(e["untracked"])} - before_untracked
        now_in_git = [n for n in late_tracked if n in made and n not in carried]
        same = _same_as_left(repo, now_in_git, last)
        late_tracked = [n for n in late_tracked if n not in same and n not in loose]
        if committed := {n for n in restore if n in loose}:          # its text is put back, the commit and the index stay
            committed &= {*_git_z(repo, "ls-tree", "-r", "--name-only", "--full-tree", "HEAD")[1]}
            restore = [n for n in restore if n not in committed]
        # the run changed only its line ends, which git does not show (after two rounds they may be as before)
        carried += [n for n in late_tracked if len(by := [s["wrote"][n] for s in of_group if n in (s.get("wrote") or {})]) == 1 and by[0]]
        mixed = sorted({*mixed, *carried, *(n for n in now_in_git if n not in same),
                        *undoback.written_since(repo, [n for n in new_files if n in made], last)})
        # every file that the runs made is taken along, or named, or in the way of the whole. What git ignores by now is named: a
        # run may have shown it to git for a while, or a later one written it again
        ran_loose, ran_staged = _made(repo, base, of_group, before_untracked)
        # by the index too: `git stash create` makes no tree when a repository was only added
        at_end = {n for e in ends or [] for n in _names_of(e["untracked"])} - before_untracked
        added_then = [_repos_in(repo, s.get("end_index")) for s in of_group]
        at_end.update(*(x or () for x in added_then), *(_repos_in(repo, _after(s).get("tree")) or () for s in of_group))
        unseen = _unseen(repo, base, {*ran_loose, *ran_staged, *at_end}, {n.rstrip("/") for n in (*untracked, *changed, *before_untracked)}, closed)
        if declared is not None:
            unseen = declared(unseen)
        # A repository inside this one (`sub/` to git, and `sub` once it is in the index) is never moved: git says nothing of what
        # is in it, which may be from before the run or somebody's work since. It is named, unless it surely came after the run.
        # (A new link to one, a junction, is only a link, and goes like any other)
        sure = ends is not None and None not in added_then
        repos = {n for n in restore if n in added and kind[n] == "dir" and _index_gitlink(repo, n)}
        late_tracked += sorted(n for n in repos if sure and n not in at_end and f"{n}/" not in at_end)
        repos = {n for n in repos if n not in late_tracked and not {n, f"{n}/"} & before_untracked}
        restore = [n for n in restore if n not in repos]
        unseen += [*repos, *(n for n in new_files if n.endswith("/") and _is_real_folder(repo / n[:-1])
                             and not (sure and n in late_new and n[:-1] not in at_end))]
        late_new = [n for n in late_new if n not in unseen]
        # `git add`, and then the file was put back: that version is nowhere else. A later round may have staged the file again
        in_index = [n for n in sorted({*restore, *mixed}) if (n in mixed or n not in late_tracked) and kind.get(n) not in ("gone", "dir")]
        try:
            over = undoback.staged_by_runs(repo, of_group, lambda names: _undo_index(repo, names))
            if declared is not None:
                over = {n: over[n] for n in declared(list(over))}
            work_in = [n for n in undoback.with_work_in(repo, base, over) if n not in {*restore, *mixed, *new_files}]
            in_index, theirs_too = [*in_index, *work_in], undoback.staged_at(repo, index_start or base, work_in)
            index_seen = _undo_index(repo, in_index) or {}
            staged_only = undoback.only_staged(repo, base, in_index, [*elsewhere, index_start], of_group, over, lambda: _index_tree(repo))
        except (OSError, subprocess.CalledProcessError):
            staged_only = in_index
        after_it |= undoback.as_left(of_group, {n: loose[n] for n in staged_only if n in loose})
        mixed = sorted({*mixed, *staged_only})
    # late on either side: the whole file is left, under its tracked name (and a staged other name: its index entry)
    held = {r for n, r in pairs.items() if r in late_tracked or n in late_new}
    held |= {r for n, r in staged_pairs.items() if r in late_tracked or n in late_tracked}
    held |= {n for n, r in staged_pairs.items() if r in held}
    # the run's change, and since then a file of the other spelling: named as git has it
    mixed = sorted({*(pairs.get(n, n) for n in mixed), *(held - {*late_tracked, *staged_pairs})})
    late_tracked = [r for r in restore if r in held or r in late_tracked]
    late_new = [n for n in late_new if n not in pairs and n not in late_tracked]
    # where case does not count: a file from before the run under another spelling is no new one, and stays
    respelled = _same_files(repo, [n for n in before_untracked if n[-1:] != "/"], [n for n in new_files if n not in late_new])
    new_files = [n for n in new_files if n not in pairs and n not in respelled]
    left = sorted({*late_tracked, *late_new})
    left_ends = sorted(set(flips) - set(ours))
    # a later run may have changed a left file under its other spelling
    other_names = [n for n, r in pairs.items() if r in held and n != r]
    if mixed := [n for n in mixed if kind.get(n) != "dir"]:              # changed again since: what fits together is taken out all the same
        join = undoback.Join(repo, base, ends, of_group, p.runs / began_in, index_start, after_it,
                             {n: over[n] for n in staged_only if n in over}, apply=apply)
        joined_in, out_already = join.each([n for n in mixed if n not in {*pairs, *pairs.values(), *staged_pairs, *staged_pairs.values(), *hidden}])
        mixed = [n for n in mixed if n not in joined_in and n not in out_already]
        left, late_tracked, late_new = ([n for n in x if n not in joined_in] for x in (left, late_tracked, late_new))
        loose = {n: x for n, x in loose.items() if n not in joined_in and n not in out_already}
    if mixed:
        later = _later_runs(p, run_id, snap, repo, broken, sorted({*left, *mixed, *other_names}), set(joined))
        if staged_only := [n for n in staged_only if n in mixed]:
            said = [f"Of these a version is only in the git index (`git diff --cached` shows it): {_names(x)}: commit it, or take it out with "
                    "`git restore --staged <file>` (有一版只在暂存区里：先提交，或者取消暂存)"] if (x := [n for n in staged_only if n not in over]) else []
            said += [f"Of these a version was only in the git index until this work staged the file again: {_ids(x)}. Save it if you want it, then take "
                     "the file out with `git restore --staged <file>` (有一版本来只在暂存区里，后来又被这件活暂存了一遍：要的话先存下来，再取消暂存)"] if (
                x := {n: [over[n][0].split()[1]] for n in staged_only if n in over}) else []
            said += [f"{MAYBE_CUT_OFF}: {_names(x)}"] if (x := sorted({*staged_only} & _by_cut_off(repo, _index_ends(repo, of_group)))) else []
            later = ". ".join([*said, *([later] if later else [])])
        return _not_apart(p, run_id, mixed, _changed_since(mixed, later, base, ends), left, apply, wrong, piece, apply or grant_preview)
    restore = [x for x in restore if x not in left and x not in joined_in]
    new_files = [x for x in new_files if x not in left]
    # #1222: the run changed a .gitignore: a file it ignored when the run started was not in the snapshot's list, and
    # looks new now. Judged by the rules of the start (also for what the run put into the index, below); one such
    # file is left where it is, and said
    # (a tracked one edited or deleted, a new one the run made, an untracked one of the start that was edited or is gone now)
    own_then = (snaps.get(began_in) or snap).get("rules", {})
    rules_changed = (any(_is_ignore_file(x) for x in [*changed, *all_new, *rules_then])
                     or own_then is None or own_then != _unlisted_rules(repo)
                     or any(_is_ignore_file(n) and not n.endswith("/") and not os.path.lexists(repo / n)
                            for n in before_untracked))

    def at_start(paths: list[str]) -> set[str]:
        return _ignored_at_start(repo, base, before_untracked, paths, rules_then, own_then) if rules_changed and paths else set()
    ignored_then = sorted({*at_start(new_files), *unseen})
    new_files = [x for x in new_files if x not in ignored_then]
    # Checkout under the old spelling writes the same file as the staged spelling. If either inspection
    # failed, leave both alone. A known directory on the tracked side still refuses the whole undo (#870).
    for new, old in staged_pairs.items():
        if kind[old] != "dir" and {kind[new], kind[old]} & {"unknown", "blocked"}:
            kind[new] = kind[old] = "unknown"
    unknown = [x for x in restore if kind[x] == "unknown"]
    # #896: in the index now, not in the run's base (`git add` of a new file, the new name of a `git mv`): nothing to
    # check out. Each is taken out of the index; then a file from before the run (untracked then) stays as it is, a
    # second spelling of a tracked file put back is that file (#880's rule), and any other is the run's new file and
    # is moved aside with the others
    unstage = [x for x in restore if x in added]
    restore = [x for x in restore if x not in added]
    staged_pairs = {n: r for n, r in staged_pairs.items() if n in unstage and r in restore}
    pairs.update(staged_pairs)
    # #1210: and one the run also deleted from the disk: no file to move, only the index entry goes
    gone = [x for x in unstage if x not in staged_pairs and kind[x] == "gone"]
    # A directory can be a nested repository, or it can have replaced the only working copy of a staged file.
    folders = [x for x in unstage if kind[x] == "dir" and not _index_gitlink(repo, x)]
    unpaired = [x for x in unstage if x not in staged_pairs and x not in gone and x not in unknown and x not in folders]
    keep = _maybe_there_before(repo, unpaired, before_untracked, at_start)
    new_files = sorted({*new_files, *(x for x in unpaired if x not in keep)})
    # A blocked move refuses the whole undo (#900). A file we would leave in place has no such check:
    # if its parent is blocked, we cannot assume the staged content is also on disk.
    unknown.extend(x for x in keep if kind[x] == "blocked")
    kept_as_is = [x for x in keep if kind[x] != "blocked"]
    restaged = {}
    if piece is None and ends and _git(repo, "rev-parse", "HEAD")[1] == snap.get("head"):         # `git add -A`, say, of what it did not write
        # what somebody staged with nothing but the runs' own work in it goes back to what was staged before them
        restaged = {n: theirs_too.get(n, x) for n, (x, _) in over.items() if n not in {*restore, *unstage, *joined_in, *left}}
    stays_staged = "" if not restaged or restore or new_files or unstage or loose or joined_in else (          # nothing is touched for that alone
        f"what the run staged stays staged, `git restore --staged <file>` takes it out: {_names(sorted(restaged))}")
    restaged = {} if stays_staged else restaged
    planned = [x for x in unstage if x not in unknown and x not in folders]
    # Include entries left alone after the run and entries outside --piece. Their paths are still in the index.
    conflicts = _index_conflicts([r for r in restore if r not in unknown], added.difference(planned))
    aliases = {n: r for n, r in pairs.items() if n != r}
    back = sorted((set(pairs.values()) & set(restore)) - set(unknown) - set(conflicts))  # checkout re-adds these
    # what --apply still takes although nobody can say it is the run's own
    scope = {"all": "files that appeared and tracked files that changed since the run ended are left as they are; "
                    "what was written during the run, by anyone, cannot be told apart and is undone",
             "new": "files that appeared since the run ended are left as they are, but which tracked files changed "
                    "since then cannot be told (git no longer has the tree the run left): every changed tracked file "
                    "is put back, later edits included (copied first)",
             "": "also reverts any edits you made to these files after the run"}[told]
    lost = [*no_way_back, *(f"{n} (now {new})" for new, n in respelled.items())]
    if loose:
        known, gone_copies = undoback.fetch(repo, loose)
        lost += gone_copies
        loose = {n: loose[n] for n in known}
        kept_as_is = [x for x in kept_as_is if x not in loose]
    own_hand = [*loose, *joined_in]                # what ccx writes itself, not git
    out = {"run_id": run_id, "restore": sorted([*restore, *own_hand]) if own_hand else restore, "move_aside": new_files, "applied": False,
           "warning": scope, **({"untracked": sorted(loose)} if loose else {}), **({"joined": sorted(joined_in)} if joined_in else {})}
    if joined_in:
        out["joined_note"] = without.note(_names(sorted(joined_in)))
        if x := sorted({*joined_in} & {*staged_only} & {*over} & _by_cut_off(repo, _index_ends(repo, of_group))):
            out["joined_note"] += f". {MAYBE_CUT_OFF}: {_names(x)}"
    if busy_run:                                  # #888: the preview works, and says what --apply would meet now
        out["apply_blocked"] = "--apply is refused now: " + _undo_running_text(run_id, *busy_run)
    if left:
        out["left_alone"] = left
    if ours := [x for x in ours if x in restore]:
        out["line_ends"] = ours
    if left_ends:
        out["line_ends_left"] = left_ends
    if hidden:
        out["hidden_from_git"] = hidden
        not_looked_at = ("NOT put back, because git was told to take them for unchanged (`git ls-files -v` marks them S or in "
                         f"small letters), and they were written or removed since the run began: {_names(hidden)}")
    if unstage:
        out["unstage"] = unstage
    if ignored_then:                              # #1222
        out["left_ignored"] = ignored_then
    if aliases:
        out["aliases"] = aliases
    if piece is not None:
        out["piece"] = piece
    if snap.get("chain_from"):
        out["chain_from"] = snap["chain_from"]
        out["warning"] = (f"this run went on from run {snap['chain_from']}: undo puts back what the whole chain "
                          f"changed since that run started (the earlier runs' work too); {scope}")
        if wrong:
            out["wrong_scope"] = f"only {run_id} is recorded as wrong; `ccx verify` the earlier runs yourself"
    if joined:                                    # #890
        out["also_undone"] = sorted(joined)
        kept = [n for n in between if os.path.lexists(repo / n)]
        out["warning"] += (f". Run(s) {', '.join(sorted(joined))} went on from this one and counted on their own only "
                           "because untracked files appeared in between (a tool cache that is not ignored, a file from "
                           "another session): --apply undoes them together with this run. That reaches what another "
                           "session wrote while they were running too (it cannot be told apart from their own work): "
                           "new files are moved aside, tracked files are copied first, then put back"
                           + (f"; the files that appeared in between are left as they are: {_names(kept)}" if kept else ""))
        if wrong:
            out["wrong_scope"] = (out.get("wrong_scope") or f"only {run_id} is recorded as wrong") + (
                "; the runs undone with it are recorded as undone, not as wrong")
    foreign = (_undo_foreign(p, run_id, snap, repo, restore, new_files, piece, kind, tuple(sorted(joined)))
               if not git_failed else None)
    blocked = blocked_parents(repo, [*restore, *own_hand])
    aside = _aside_blocked(repo, new_files, blocked)              # #900: moving them goes through their folders too
    if foreign and (blocked or conflicts):        # don't promise to restore paths we already know we'll skip
        foreign["deleted"] = [r for r in foreign["deleted"] if not _inside(r, blocked) and r not in conflicts]
        foreign["copyable"] = [r for r in foreign["copyable"] if r not in conflicts]
    note = (_foreign_warning(run_id, foreign, base, late_tracked, late_new, told, bool(restore or new_files))
            if foreign else "")
    if note and "warning" in out:
        out["warning"] += ". " + note
    one_file = ("Git lists one file on disk under two spellings, so it is handled once, as the tracked file: "
                f"{_names([f'{n} = {r}' for n, r in aliases.items()])}") if aliases else ""
    if one_file:
        out["warning"] += ". " + one_file
    if back:
        out["warning"] += (". --apply's checkout also puts back into the git index what was removed from it (the file "
                           f"is still on disk): {_names(back)}")
    if planned:
        moved_new = [x for x in planned if x in new_files]
        said = [f"in the git index now but not before the run, so there is nothing to put back: --apply takes them "
                f"out of the index: {_names(planned)}"]
        if moved_new:
            said.append(f"new from the run, also moved aside with the other new files: {_names(moved_new)}")
        if gone:                                  # #1210
            said.append("already gone from the disk (added to the index by the run, then deleted), so nothing is moved: "
                        "--apply first saves what the index holds for each into the same folder as the moved files, "
                        f"then takes the entry out of the index: {_names(gone)}")
        if kept_as_is:
            said.append("may have been there before the run (untracked then; ignored by git, so that it cannot be "
                        "told, by the .gitignore the run started with when it changed one; git could not say which are "
                        "ignored; or in ccx's own .ccx/ folder): left on disk as they are (undo has no copy of them from "
                        f"before the run, so a change the run made in them stays): {_names(kept_as_is)}")
        if paired := sorted(set(staged_pairs).intersection(planned)):
            said.append("another spelling of a tracked file that is put back, only that index entry goes: "
                        f"{_names(paired)}")
        out["warning"] += ". " + "; ".join(said)
    if ignored_then:                              # #1222
        out["warning"] += (f". {ignored_left(ignored_then)}. Undo cannot tell them from the run's own files (delete or move them "
                           "yourself if they are)")
    if unknown:
        out["warning"] += f". --apply cannot inspect these paths, so it refuses: {_names(unknown)}"
    if folders:
        out["warning"] += f". Folders now occupy these staged paths, so --apply refuses: {_names(folders)}"
    if conflicts:
        out["warning"] += f". --apply refuses, because putting these back would remove a git index entry that is to stay: {_names(conflicts)}"
    if restaged and "warning" in out:
        out["warning"] += f". The run staged these files besides its own; what was staged of them before is staged again, the files stay as they are: {_names(sorted(restaged))}"
        if x := sorted(({*restaged} - {*theirs_too}) & _by_cut_off(repo, _index_ends(repo, of_group))):
            out["warning"] += f". {MAYBE_CUT_OFF}: {_names(x)}"
    odd = [r for r in restore if kind[r] == "other" and foreign and r not in foreign["copyable"]]
    if odd:
        out["warning"] += (". There is something at these tracked paths that is neither a file nor a link, so it cannot "
                           f"be copied first and --apply does not put back: {_names(odd)}")
    if blocked or aside:
        out["warning"] += (f". {_in_the_way(blocked, aside)}; --apply refuses to run until you move it out of the "
                           "repository (for a link or junction, remove only the link, not what it points to)")
    index_at_plan, stage_only, same_entry, working_at_plan, first, lost_in_index = None, set(), set(), {}, {}, {}
    if not git_failed:
        index_at_plan = _undo_index(repo, [*restore, *planned, *joined_in, *restaged])
        if missing := [r for r in restore if kind[r] == "gone" and r in (index_at_plan or {})]:
            stage_only, same_entry = _missing_with_staged_edits(repo, base, index_start, missing)
        # another version was staged as the run began: the file comes back, and that version to the index
        try:
            first = undoback.staged_before(repo, base, index_start, [r for r in restore if r not in stage_only and r not in ours])
        except (OSError, subprocess.CalledProcessError):       # git has cleaned that up
            stage_only |= {*restore}
        same_entry |= {*first}
        # staged since it was looked at above
        stage_only |= {n for n, was in index_seen.items() if n in {*restore, *planned, *joined_in} and (index_at_plan or {}).get(n) != was}
        to_be = first | restaged | {n: x[3] for n, x in joined_in.items() if x[3]}
        touches = {*restore, *planned, *own_hand, *new_files}
        own, others = _index_ends(repo, _taken_back(p, snaps)), _index_ends(repo, _runs_since(p, repo, group)) if touches else []
        with suppress(OSError, subprocess.CalledProcessError):
            lost_in_index = undoback.replaced(repo, own, others, touches,
                                                ["HEAD", *(x for s in (*own, *others) for x in (s.get("head"), git_base(s), *map(_after(s).get, ("head", "tree"))))],
                                                lambda names: {n: x[0] for n, x in (_undo_index(repo, names) or {}).items()} | to_be)
        # of these that version is put back, without what the runs had done in it
        back_in = {n: (over[n] if n in staged_only and n in over else index_seen.get(n) or [""])[0].split()[1:2] for n in joined_in}
        lost_in_index = {n: x for n, ids in lost_in_index.items() if (x := [i for i in ids if i not in back_in.get(n, ())]) and (declared is None or declared([n]))}
        if lost_in_index:
            unsure = _by_cut_off(repo, [*own, *others]) & {*lost_in_index}
            note = (f"Somebody{' (or a run that was cut off or is not over)' if unsure else ''} had staged another version of these files, they were staged again after "
                    f"that, and that version is not put back: {_ids(lost_in_index)} "
                    f"(有人{'（也可能是中途断掉或还没跑完的那次运行）' if unsure else ''}暂存过的一版被后来的暂存盖掉了，不会放回去，用这条命令能看到)")
            if restore or new_files or unstage or own_hand:
                out["staged_lost_note"] = note
            else:                                            # all that there is to say then
                stays_staged = f"{stays_staged}. {note}".lstrip(". ")
    if apply:
        for rel in unpaired:
            if kind[rel] in ("file", "other"):
                with ExitStack() as reading:
                    working_at_plan[rel] = _working_version(reading, repo, rel)
    no_copy, stay = notkept.not_back([p.runs / x for x in sorted({*group, began_in})], between, {*all_new, *left} - {*ignored_then},
                               lambda: _git_z(repo, "ls-tree", "-r", "--name-only", "--full-tree", base)[1], lost)
    if piece is not None:
        no_copy = {k: f"{x} (said of the whole run, not of this piece alone)" for k, x in no_copy.items()}
    out |= no_copy
    if check_plan is not None:
        # The lists are final, but even the no-files --wrong path hasn't recorded a verdict yet.
        check_plan(out)
    if blind:                                     # #1237: not a failure of git: this snapshot cannot be undone from
        out["git_error"] = (f"{_BLIND}; the lists above are not what --apply would do: it is refused")
    elif git_failed:
        # git could not list them (base commit gone after a gc or rebase, repo moved): say so, never "nothing to undo"
        out["git_error"] = (f"git could not list the run's files (diff exit {rc_d}, ls-files exit {rc_u}; base "
                            f"{base[:12]}): the lists above may be incomplete")
    elif not (restore or new_files or unstage or own_hand) and (left or left_ends or hidden or "cannot_undo" in no_copy):
        # everything that differs came after the run, or git was told not to look at it: no file is touched, and the run is not recorded as undone.
        del out["warning"]
        out.pop("also_undone", None)             # nothing is touched, so nothing is undone with it
        msg = ("nothing to put back or move: " + ("what differs from before the run appeared or changed after it ended and "
               f"is left as it is: {_names([*left, *left_ends])}. " if left or left_ends else "")
               + (not_looked_at + ". " if hidden else "") + (one_file + ". " if one_file else "")
               + "".join(x + ". " for x in (ignored_left(ignored_then) if ignored_then else "", *no_copy.values(), stays_staged) if x))
        msg += _wrong_anyway(p, run_id, out, apply and wrong)
        out["nothing_to_undo"] = msg
        if (apply or grant_preview) and (hidden or "cannot_undo" in no_copy):         # asked to, and it left something that stays
            out["refused"] = f"not applied, nothing was changed: {msg}"
        return out
    elif not (restore or new_files or unstage or own_hand):
        # nothing to put back: one line instead of a warning about files that are not there (walkthrough 2026-10-29)
        del out["warning"]
        said = [*no_copy.values(), *([ignored_left(ignored_then)] if ignored_then else []), *([stays_staged] if stays_staged else [])]
        out["nothing_to_undo"] = (". ".join(["nothing to put back or move", *said]) if said else
                                  "this run left no changed or new files: there is nothing to undo")
        if not all_seen:
            out["nothing_to_undo"] += ". Not every file could be compared: one with other line ends alone would not show here"
    why = []
    if blind:
        why.append(f"{_BLIND}. Look at `git status` and `git diff --cached`, and put files back by hand. To only record a "
                   f"verdict: `ccx verify {run_id} --ok 0`")
    elif git_failed:                              # #1390: as in the page's preview, never apply a partial list
        why.append(f"{out['git_error']}. Run it again once git works here; if the base commit is gone, put files back by "
                   f"hand. To only record a verdict: `ccx verify {run_id} --ok 0`")
    named = None if piece is None else printed.option("--piece", piece)      # shown inside JSON: no double quotes
    which = "" if piece is None else f" {named or '--piece <id>'}"
    again = f"`ccx undo {run_id} --apply{which}` again"
    if piece is not None and named is None:
        again += " (<id> is the value you gave --piece)"
    if foreign and foreign["dirs"]:
        # #870: a tracked path that is a folder now: `git checkout` would delete the folder and what is in it, and
        # the files inside could not be moved aside afterwards. Touch nothing, record nothing; the person moves it away
        why.append(f"these tracked paths are folders now: {_names(foreign['dirs'])}. Putting the file back would "
                   "delete the folder with everything in it. Move the folder out of the repository (or copy it away), "
                   f"then run {again}")
    if dirs := [n for n in loose if os.path.isdir(undo_path(repo / n)) and not os.path.islink(undo_path(repo / n))]:
        why.append(f"these files, which git does not track, are folders now: {_names(dirs)}. Move the folder out of the repository "
                   f"(or copy it away), then run {again}")
    if blocked or aside:                           # #895, #900: the same, the other way round
        why.append(f"{_in_the_way(blocked, aside)}. {_way_out(again)}")
    # _free_root checks paths *inside* the recovery folder. Check the path to it for copies and moves alike.
    over = [n for n in own_hand if os.path.lexists(undo_path(repo / n))]           # what is there now is kept first
    needs_recovery = new_files or gone or over or (foreign and foreign["copyable"])
    check_recovery = bool(needs_recovery)
    if check_recovery and (obstacles := blocked_parents(repo, [f".ccx/undo/{run_id}/"])):
        why.append(f"the recovery path goes through a file or link: {_names(obstacles)}. {_way_out(again)}")
    if cannot := list(dict.fromkeys([*unknown, *folders, *sorted(stage_only), *conflicts])):
        why.append(f"{_not_put_back(cannot, set(), set(), stage_only, conflicts, [])}. Undoing the rest alone would leave that part of this run in")
    if why and not (apply or grant_preview):
        out.setdefault("apply_blocked", f"--apply is refused now: {'. Also: '.join(why)}")
    if (apply or grant_preview) and why:
        if cannot:
            out["not_restored"] = cannot
        out["refused"] = "not applied, nothing was changed: " + ". Also: ".join(why)
        return out
    if apply:
        backed_up: list[str] = []
        leftovers: list[str] = []
        # Recheck at backup time. Only confirmed deletions can go to checkout without a copy.
        candidates = [r for r in restore if kind[r] != "unknown" and r not in conflicts]
        current = _kinds(repo, [*candidates, *gone])
        copyable = _copyable(repo, candidates, current)
        can_copy = set(copyable)
        not_restored: list[str] = []
        # A file moved after preview may have its only surviving version in the index.
        not_restored.extend(r for r in candidates if r not in can_copy and r not in stage_only
                            and (current[r] != "gone" or kind[r] != "gone"))
        # #833: a tracked file put back loses what is in it now, and nothing tells which of that is the run's own
        # work (another session may have written there during the run): every such file is copied first, next to
        # the files moved aside. One whose copy fails stops it all.
        trash = _free_root(repo / ".ccx" / "undo" / run_id, [*copyable, *new_files, *gone, *over])
        if needs_recovery:
            _out_of_git(repo)
        for rel in copyable:
            try:
                src = repo / rel
                _copy_aside(src, _backup_path(repo, trash / rel, src, leftovers=leftovers))
                backed_up.append(rel)
            except OSError:
                not_restored.append(rel)
        for rel in gone:                         # #1210: the index holds the only copy: keep it before the entry goes
            if current[rel] != "gone":
                not_restored.append(rel)
                continue
            try:
                if _save_index_entry(repo, rel, trash / rel, leftovers):
                    backed_up.append(rel)
            except OSError:
                not_restored.append(rel)
        work = p.runs / run_id / "undo-work"
        try:
            for rel in over:
                _copy_aside(repo / rel, _backup_path(repo, trash / rel, repo / rel, leftovers=leftovers))
            back = undoback.Back(repo, loose, joined_in, work, trash, base, [x for x in candidates if x not in ours and x not in not_restored])
        except (OSError, swap.Cannot, subprocess.CalledProcessError) as e:
            undoback.clear(work)
            return {**out, "refused": f"not applied, no file was put back or moved: {e}" + (f". The copies already made are in {trash}" if backed_up or over else "")}
        backed_up += over
        if leftovers:
            out["warning"] += f". Could not remove temporary backup folders: {_names(leftovers)}"
        # #895: the copies can take seconds: look again right before the checkout. All of `restore`, not only what
        # was copied: a blocker that made a copy fail refuses the whole apply too. #900: the new files as well.
        # Only copies exist so far. #902: and the folder the files are moved into
        late = blocked_parents(repo, [*restore, *own_hand])
        late_aside = _aside_blocked(repo, new_files, late)
        late_root = blocked_parents(repo, [trash.relative_to(repo).as_posix() + "/"]) if check_recovery else []
        late_trash = late_root or blocked_parents(trash, [n.rstrip("/") for n in [*copyable, *new_files, *gone]])
        if late or late_aside or late_trash:
            undoback.clear(work)
            said = [f"{_in_the_way(late, late_aside)}. {_way_out(again)}"] if late or late_aside else []
            if late_root:
                said.append(f"the recovery path now goes through a file or link: {_names(late_root)}. {_way_out(again)}")
            elif late_trash:
                said.append(f"paths under {trash} that are not real folders now: {_names(late_trash)}. The files would "
                            f"be moved through them (#902). Run {again}: it picks another folder")
            out["refused"] = (f"not applied, no file was put back or moved: {'. Also: '.join(said)}"
                              + (f". The copies already made are in {trash}" if backed_up else ""))
            return out
        # For these entries undo relies on the working file instead of a backup. A folder that replaced
        # it during the copies must neither stand in for the staged data nor be moved as the run's file.
        working = _kinds(repo, [x for x in unpaired if x not in unknown])
        changed_kind = [x for x in working if working[x] != kind[x]]
        if changed_kind:
            not_restored.extend(changed_kind)
        # A case-only rename relied on the tracked spelling for its backup. Recheck after copying:
        # a missing working file can leave the index as the only remaining copy.
        saved = set(backed_up)
        changed_copies = set()
        changed_index = set()
        stamps: dict[str, list] = {}
        steps = None                             # from here on it is all or nothing: what goes wrong takes back what was done
        try:
            with ExitStack() as copies_held:
                for rel in gone:
                    if rel not in saved:
                        continue
                    stamps[rel] = [_stamp(repo / rel), _stamp(trash / rel)]
                    matches = _checked_index_backup(copies_held, repo, rel, trash / rel)
                    if matches is not True:
                        if matches is None:
                            changed_index.add(rel)
                        else:
                            changed_copies.add(rel)
                        not_restored.append(rel)
                with ExitStack() as checks:
                    # Compare each saved file under a read handle. Keep earlier files stable until all of
                    # the potentially slow comparisons finish. Git needs write access at checkout.
                    for rel in copyable:
                        stamps[rel] = [_stamp(repo / rel), _stamp(trash / rel)]
                        if rel in saved and not _checked_working_backup(checks, copies_held, repo, repo / rel, trash / rel):
                            changed_copies.add(rel)
                            not_restored.append(rel)
                    # Only a path which is still missing can be restored without a backup.
                    bare = [x for x in candidates if x not in saved and x not in not_restored]
                    for rel, state in _kinds(repo, bare).items():
                        if state != "gone":
                            changed_copies.add(rel)
                            not_restored.append(rel)
                    # Where nothing holds them (macOS, Linux), one compared early may have changed since.
                    for rel, was in stamps.items():
                        if rel in saved and rel not in not_restored and [_stamp(repo / rel), _stamp(trash / rel)] != was:
                            changed_copies.add(rel)
                            not_restored.append(rel)
                    failed_pairs = set()
                    for new, old in staged_pairs.items():
                        if new not in planned:
                            continue
                        uncertain = set()
                        # A failed copy already blocks both spellings via drop below. Report it once if
                        # they still name the same working file, and both paths if the pair disappeared.
                        missing = old not in saved and old not in not_restored
                        if missing or old in changed_copies or not _one_file(repo, new, old, uncertain) or uncertain:
                            failed_pairs.add(new)
                    # Read the index last, after all filesystem checks, including both spellings of a rename.
                    changed_index.update(_changed_index(repo, index_at_plan, [*candidates, *planned, *joined_in, *restaged]))
                    # A different staged blob also differs from its backup. Report the index change.
                    changed_copies.difference_update(changed_index.intersection(gone))
                    not_restored.extend(x for x in sorted(changed_index) if x not in not_restored)
                    for new, old in staged_pairs.items():
                        if new in planned and (new in failed_pairs or {new, old} & changed_index):
                            not_restored.extend(x for x in (new, old) if x not in not_restored)
                    # The index may already have gained entries between listing additions and taking
                    # the first snapshot. Only a planned, successful removal may give way to checkout.
                    todo = [x for x in candidates if x not in not_restored]
                    retained_entries = set(planned).intersection(not_restored)
                    if index_at_plan:
                        retained_entries.update(index_at_plan.keys() - set(planned))
                    conflicts.extend(_index_conflicts(todo, retained_entries))
                    not_restored.extend(conflicts)
                if not_restored:                      # the last look before anything is written: all of it, or nothing
                    why = _not_put_back(not_restored, changed_copies, changed_index, set(), conflicts, [])
                    return {**out, "not_restored": not_restored, **({"backed_up": backed_up} if backed_up else {}), "refused": f"not applied, no file was put back or moved: undoing only a part would leave the rest of this run in. "
                                              f"{why}. Run {again} once that is dealt with"
                                              + (f". The copies already made are in {trash}" if backed_up else "")}
                steps = undoback.Steps(repo, base, trash, todo, planned, lambda: _undo_index(repo, [*todo, *planned, *joined_in, *restaged]), back,
                                       {**{n: x for n, x in {**{n: first[n] for n in todo if n in first}, **restaged}.items()
                                           if (index_at_plan or {}).get(n) != [x]},
                                        **{n: x[3] for n, x in joined_in.items() if x[3]}}, [x for x in todo if x not in same_entry])
                if steps.entries is None:
                    raise undoback.Stop("git could not say what is in its index")
                # that took time: is there still what was copied, and nothing where nothing was?
                # Of what only the index has, undo takes the entry out and no more: a file that is back may be in a folder of that name, or be it (case)
                for done, copy_only in (((), ()), (back.git_has, gone)):
                    if saved_since := [*(x for x, was in stamps.items() if x not in done and (
                                           _stamp(trash / x) != was[1] or x not in copy_only and _stamp(repo / x) != was[0])),
                                       *(x for x, state in _kinds(repo, [x for x in bare if x not in done]).items() if state != "gone"), *back.saved_since()]:
                        raise undoback.Stop(_not_put_back(saved_since, set(saved_since), set(), set(), [], []), not_restored=saved_since)
                    if not back.done:
                        back.do()
                steps.git_wrote = True
                steps.join_index()
                # what is left for git: links, and repositories inside this one
                for act, names in ((("restore", f"--source={base}", "--worktree"), [x for x in todo if x in same_entry and x not in ours and x not in back.git_has]),
                                   (("checkout", base), [x for x in todo if x not in same_entry and x not in ours and x not in back.git_has])):
                    # a name git does not know (#896) or a locked index stops it before it writes anything, a file in use half-way
                    if names and (said := _git_said(repo, "--literal-pathspecs", *act, "--", *names))[0]:
                        raise undoback.Stop(f"git {act[0]} failed: {said[1] or f'exit {said[0]}, git said nothing'}")
                not_compared = lineends.put_back(repo, base, todo, p.runs / began_in, steps.again, back.git_has)
                # one that only had to get its line ends back, and did not (in use, on Windows), is as the run left it
                if stuck := [x for x in not_compared if x in ours]:
                    raise undoback.Stop(_not_put_back(stuck, set(), set(), set(), [], stuck), not_restored=stuck)
                # #896: what goes out of the index goes after the checkout, which may still find the other spelling's entry.
                # Some of these have no recovery copy, only the working file that was looked at before it.
                relied_on = [x for x in planned if x in working and x not in loose]
                moved_on = {x for x, state in _kinds(repo, relied_on).items() if state != working[x] or x in working_at_plan and (
                    working_at_plan[x] is None or _working_version(copies_held, repo, x) != working_at_plan[x])}
                # Check after the potentially slow file reads and any unrelated checkout.
                later_index = _changed_index(repo, index_at_plan, planned, checked_out=todo)
                if moved_on or later_index:
                    raise undoback.Stop(_not_put_back([], moved_on, later_index, set(), [], []), not_restored=sorted(moved_on | later_index))
                steps.unstaged = True
                if planned and (said := _git_said(repo, "update-index", "--force-remove", "--", *planned))[0]:
                    raise undoback.Stop(f"git update-index failed: {said[1] or f'exit {said[0]}, git said nothing'}")
            stuck_new = {}
            for rel in new_files:
                steps.moved.append(rel)
                try:
                    _move_new(repo, repo / rel, trash / rel)
                except OSError as exc:
                    steps.moved.pop()
                    code = getattr(exc, "winerror", None)
                    stuck_new[rel] = f"{rel}: {type(exc).__name__}" + (f" [WinError {code}]" if code is not None else "")
            if stuck_new:
                raise undoback.Stop(f"NOT moved aside, in use by another program or in the way under {trash}: {_names(list(stuck_new.values()))}",
                                    not_moved=list(stuck_new))
        except BaseException as e:
            if steps is None:
                raise
            with swap.no_stop():
                left = steps.back(lambda src, dst: _move_new(repo, src, dst))
            if left or isinstance(e, swap.Halfway):
                raise RuntimeError(f"undo stopped half-way: {e or type(e).__name__}. " + (
                    f"These could not be put back to what they were just before: {_names(left)}. " if left else "")
                    + f"The copies made before anything was written are in {trash}") from e
            if not isinstance(e, (undoback.Stop, swap.Cannot, OSError)):
                raise
            return {**out, **getattr(e, "names", {}), **({"backed_up": backed_up} if backed_up else {}),
                    "refused": f"not applied, every file is as it was: {e}. Run {again} once that is dealt with"
                               + (f". The copies already made are in {trash}" if backed_up else "")}
        finally:
            undoback.clear(work)
        out.update(applied=True, moved_to=str(trash) if new_files or backed_up else None)
        if not_compared:
            out["not_compared"] = not_compared
            out["warning"] += (". Put back by git, but not known to be byte for byte as before the run (line ends, a repository of "
                               f"its own, or git was told not to look at it when the run started): {_names(not_compared)}")
        if left_ends:
            out["warning"] += f". Other line ends since the run ended, left as they are: {_names(left_ends)}"
        if hidden:
            out["warning"] += f". {not_looked_at}"
        if backed_up:
            out["backed_up"] = backed_up
        if kept_as_is:
            out["left_untracked"] = kept_as_is
        if piece is not None:            # one piece of a merged run: the run itself stands, no verdict
            ledger.append_event(p, {"type": "undo", "run_id": run_id, "piece": piece, "reason": "undone",
                                    "wrong": False, "ts": time.time()})
            happened.note(p.runs / run_id, whole, "undo", {"piece": piece}, behind)
            return out
        # #969: only recorded, no file decision hangs on it
        done = {"ts": time.time(), "wrong": wrong, "not_compared": not_compared, **behind}
        # `left_untracked` (#896): taken out of the index only, left on disk, maybe with the run's change still in them
        done.update({k: v for k, v in (("not_restored", [*hidden, *(n for n in stay if n not in kept_as_is)]), ("left_untracked", kept_as_is), ("left_ignored", ignored_then)) if v})
        # the page says "as before the work" only by this: nothing is left, and what was put back is the same byte for byte
        if joined_in:
            done["joined"] = sorted(joined_in)
        done["as_before"] = all_seen and not joined_in and not (set(done) - {"ts", "wrong", "not_compared", *behind} or not_compared or no_copy or left
                                              or left_ends) and all(
            all((s.get("untracked_marks") or {}).get(n) is not None for n in s.get("untracked") or [] if not n.startswith(".ccx/"))
            and not set(untracked_changed(s)).difference(new_files) for s in of_group)
        if still_there:
            done.update(as_before_here=done["as_before"], as_before=False, not_restored=[*done.get("not_restored", []), *still_there])
        atomic_json(p.runs / run_id / "undone.json", done)
        waitlist.settled(p, run_id)
        ledger.append_event(p, {"type": "undo", "run_id": run_id, "reason": "undone", "wrong": wrong,
                                "ts": time.time()})
        for other in sorted(joined):             # #890: undone with this one: recorded as undone, never as wrong. What
            # was left (the files the group changed that are left as they are, what was not moved or put back) is copied
            # from this run's own record, so the file stays true about it. The page reads these lists to say "partly
            # undone"; a later undo does not read them, so no file decision hangs on them (#943, #969). They are the
            # whole group's lists, not this run's alone: `lists_scope` says so (written only when there is a list)
            kept = {k: v for k, v in done.items() if k in happened.UNDO_LISTS}
            atomic_json(p.runs / other / "undone.json",
                        {"ts": time.time(), "wrong": False, "undone_with": run_id, "as_before": done["as_before"], **behind, **kept,
                         **({"as_before_here": done["as_before_here"]} if still_there else {}),
                         **({"lists_scope": "group"} if kept else {})})
            waitlist.settled(p, other)
            ledger.append_event(p, {"type": "undo", "run_id": other, "reason": "undone", "wrong": False,
                                    "with": run_id, "ts": time.time()})
        for x in (run_id, *joined):
            ledger.keep_told(p.runs / x)
        if wrong and not _hard_verdict(ledger.load_run(p, run_id)):
            judged = verify(p, run_id, False, note="undone with ccx undo --wrong", reason="wrong")
            out["verdict"] = "recorded as wrong (undo --wrong)"
            if judged.get("learn_skipped"):
                out["learn_skipped"] = judged["learn_skipped"]
        elif not wrong:
            out["verdict"] = "none: waits for yours (`ccx verify` or `ccx undo --wrong`)"
    return out
