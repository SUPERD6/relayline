"""Is a folder in git, and does it have uncommitted work? Shared by `ccx q run` and `ccx batch`, which only give
parallel writers their own worktree when the project is clean: a worktree starts from the last commit, so with
uncommitted work (an earlier piece that ran in the project folder, the lead's own edits) a writer there would start
from code that lacks it."""
from __future__ import annotations

import subprocess
from pathlib import Path
from .osproc import git_exe

# what `ccx q run` and `ccx batch` print (under "shared_folder") when they kept writers in the project folder
TURNS_WHY = ("the project has uncommitted changes, which a worktree (made from the last commit) would not see: these writers "
             "worked in the project folder, one after the other, so each one's review and undo can also see the edits before "
             "it; keep pieces on separate files, and commit first to give each its own worktree and run them at once")
# what `ccx batch` prints (under "stale_base") for a task that asked for a worktree while the project was dirty
STALE_WHY = ("these tasks asked for a worktree, which starts from the last commit and lacks the project's "
             "uncommitted changes; commit first if they need them")
# what `ccx run --worktree` records (run.json "base_note", its JSON "base") when the project was dirty: the run
# itself is unchanged (a worktree from HEAD, as git's and Claude's own --worktree do), but its check ran on code
# without those changes
BASE_NOTE = "base: HEAD, uncommitted changes not included: commit first"


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([git_exe(root), *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL)


def git_z(root: Path, *args: str) -> subprocess.CompletedProcess:
    """Like `git` for a `-z` command: stdout stays bytes. Text mode would turn a CR inside a name into LF
    (#1018, like #1007); `gitpaths.z_names` does the same split."""
    return subprocess.run([git_exe(root), *args], cwd=root, capture_output=True, stdin=subprocess.DEVNULL)


def in_git(root: Path) -> bool:
    return git(root, "rev-parse", "--is-inside-work-tree").returncode == 0


def base_note(cwd: Path) -> str | None:
    """A worktree starts from a commit: what to say when the project has work it will not see. Never stops the run."""
    try:
        return BASE_NOTE if in_git(cwd) and not clean(cwd) else None
    except Exception:  # noqa: BLE001 — a note only
        return None


def left_behind(cwd: Path, ref: str) -> str | None:
    """What a worktree started from the branch `ref` does not get: what is changed and not committed where that branch is
    checked out, as a single run leaves its work. Never stops the run."""
    try:
        at = git(cwd, "for-each-ref", "--format=%(worktreepath)", ref).stdout.strip()
        return f"base: {ref}, without the uncommitted changes in {at}: commit them there first" if at and not clean(Path(at)) else None
    except Exception:  # noqa: BLE001 — a note only
        return None


def links_out(root: Path, home: Path | None = None) -> list[str]:
    """The links the repository itself brings that lead out of it ("name -> target"), at and below `root`, submodules
    included. A program that only looks at the name of a path writes through them. The person's own untracked ones (a
    linked node_modules, a virtual environment) are left alone. ValueError when this is a repository and git cannot
    list it: that is not "no links"."""
    r = git_z(root, "ls-files", "-s", "-z")         # not --recurse-submodules: before git 2.36 it refuses -s
    if r.returncode != 0:
        if home is None and not any((d / ".git").exists() for d in (root.resolve(), *root.resolve().parents)):
            return []
        raise ValueError(f"git could not list the files of {root}: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    out = []
    home = home or Path(git(root, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    for entry in r.stdout.split(b"\0"):
        name = entry.partition(b"\t")[2].decode("utf-8", "surrogateescape")
        if entry.startswith(b"160000 ") and (root / name / ".git").exists():
            out += [f"{name}/{x}" for x in links_out(root / name, home)]
        elif entry.startswith(b"120000 "):
            try:
                target = (root / name).resolve()
            except (OSError, RuntimeError):              # a circle leads nowhere
                continue
            if not target.is_relative_to(home):
                out.append(f"{name} -> {target}".encode("utf-8", "replace").decode("utf-8"))
    return out


def clean(root: Path, ignore: tuple[Path, ...] = ()) -> bool:
    """No uncommitted change in the repository (ccx's own .ccx folders aside, and the files in `ignore`, such as
    the plan file `ccx batch` was given)."""
    # -z: paths come back raw (no quoting of spaces or non-ASCII names), NUL-separated; a rename's or copy's
    # entry is followed by its old path as a field of its own
    args = ["status", "--porcelain", "-z"] + (["--untracked-files=all"] if ignore else [])
    r = git_z(root, *args)
    if r.returncode != 0:
        return False
    skip: set[Path] = set()
    top = None
    if ignore:
        t = git(root, "rev-parse", "--show-toplevel")
        if t.returncode == 0 and t.stdout.strip():
            top = Path(t.stdout.strip()).resolve()
            skip = {Path(f).resolve() for f in ignore}
    fields = [x.decode("utf-8", "replace") for x in r.stdout.split(b"\0")]
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        paths = [entry[3:]]
        if entry[0] in "RC":                      # the old path follows
            if i < len(fields):
                paths.append(fields[i])
            i += 1
        for path in paths:
            if ".ccx" in path.replace("\\", "/").split("/"):
                continue
            if top is not None and (top / path).resolve() in skip:
                continue
            return False
    return True
