"""#2251: an opt-in destination for a single write run. A preview is local and reserves nothing.
Git's administration folder travels with 'git worktree move'. Its owner file, the record and
the live checkout must agree before we use the destination again.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

from .gitpaths import SIBLING_WORKTREE_DIR, canonical, is_link_or_reparse, path_stays_inside, worktree_repo
from .runners import git_exe, real_objects

OPTIONS = ("worktree_dir", "new_branch", "confirm_worktree")
BASE = ("worktree_base", "base_ref", "base_sha")
_MARK = "ccx-named-worktree"
_RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{4}", re.I)  # ledger._run_id, including Windows case aliases
_DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\.|$)", re.I)


def refuse_plan(task: dict) -> None:
    if isinstance(task, dict) and any(k in task for k in (*OPTIONS, "worktree_preview")):
        raise ValueError("a named destination needs ccx run --worktree --dry-run, not a queue or batch plan")


def _git(at: Path, *args: str) -> str:
    env = real_objects({**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none",
                        "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    if any(k in env for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                              "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")):
        raise ValueError("unset Git repository overrides before choosing a worktree")
    result = subprocess.run([git_exe(at), *args], cwd=at, env=env, capture_output=True, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout.decode("utf-8").removesuffix("\n")


def _component(name: str) -> bool:
    # One portable component. No alternate streams, short-name aliases, trailing dots or device files.
    return bool(re.fullmatch(r"[\w][\w.-]*", name) and not _DEVICE.match(name)
                and not name.casefold().endswith((".", ".lock")) and len(name.encode("utf-8")) <= 180)


def _destination(root: Path, location: str, leaf: str) -> Path:
    if _RUN_ID.fullmatch(leaf):
        raise ValueError("--worktree-dir: run IDs are reserved for automatic checkouts, even after cleanup")
    if not _component(leaf):
        raise ValueError("--worktree-dir needs a single new folder name (letters, numbers, _, . and -)")
    if location == "inside":
        parent, dest = root, root / ".ccx" / "worktrees" / leaf
    else:
        parent, dest = root.parent, root.parent / SIBLING_WORKTREE_DIR / root.name / leaf
    if not path_stays_inside(dest, parent) or canonical(dest) != dest:
        raise ValueError(f"worktree destination is redirected: {dest}")
    for folder in (dest.parent.parent, dest.parent):
        if os.path.lexists(folder) and not folder.is_dir():
            raise ValueError(f"worktree parent is not a directory: {folder}")
    return dest


def _free(root: Path, common: Path, dest: Path, branch: str) -> None:
    if os.path.lexists(dest):
        raise ValueError(f"worktree destination already exists: {dest}")
    if branch.casefold() in ("main", "master"):
        raise ValueError("--new-branch: main and master are reserved for the repository")
    if branch.casefold().startswith("ccx/") and _RUN_ID.fullmatch(branch[4:]):
        raise ValueError("--new-branch: ccx/<run_id> is reserved for automatic checkouts")
    if (branch.casefold() == "ccx" or branch.casefold().startswith("refs/")
            or branch.upper() in {"HEAD", "FETCH_HEAD", "ORIG_HEAD", "MERGE_HEAD", "REBASE_HEAD",
                                  "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_HEAD", "AUTO_MERGE"}
            or not all(map(_component, branch.split("/"))) or ".." in branch):
        raise ValueError("--new-branch needs a new local branch name, e.g. feature/parser")
    if _git(root, "check-ref-format", "--branch", branch) != branch:
        raise ValueError("invalid --new-branch")
    # An unborn branch has no ref yet. A removed checkout can also still be registered.
    head = "refs/heads/" + branch
    for field in _git(root, "worktree", "list", "--porcelain", "-z").split("\0"):
        if field.startswith("worktree ") and canonical(field[9:]) == dest:
            raise ValueError(f"worktree destination already registered: {dest}")
        if field.casefold() == "branch " + head.casefold():
            raise ValueError(f"branch already checked out: {branch}")
    # Loose refs include dangling symbolic refs, which Git can otherwise follow on creation.
    ref, log = common / head, common / "logs" / head
    if (os.path.lexists(ref) or os.path.lexists(log)
            or not all(path_stays_inside(path, common) for path in (ref, log, common / "worktrees"))):
        raise ValueError(f"branch exists or is redirected: {branch}")
    want = head.casefold()
    aliases = {"refs/" + branch, "refs/tags/" + branch, "refs/remotes/" + branch, f"refs/remotes/{branch}/HEAD"}
    conflicts = {want, *(name.casefold() for name in aliases)}
    for name in _git(root, "for-each-ref", "--format=%(refname)").casefold().split("\n"):
        if name in conflicts or name.startswith(want + "/") or want.startswith(name + "/"):
            raise ValueError(f"branch already exists or conflicts with another ref: {branch}")


def _identity(path: Path) -> list[int]:
    st = path.stat()
    return [st.st_dev, st.st_ino]


def _repo(root: Path) -> tuple[Path, list[int]]:
    common = canonical(root / _git(root, "rev-parse", "--git-common-dir"))
    return common, _identity(common)


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preview(cwd: Path, location: str, leaf: str | None, branch: str | None, start: dict | None) -> dict:
    root = canonical(_git(cwd, "rev-parse", "--show-toplevel"))
    common, repo = _repo(root)
    if start is None:
        sha = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
        ref = _git(root, "rev-parse", "--symbolic-full-name", "HEAD")
        start = {"worktree_base": "head", "base_ref": ref, "base_sha": sha}
    if leaf is None:
        leaf = "named-" + _digest({"branch": branch})[:16]
    if branch is None:
        branch = "ccx/" + leaf
    dest = _destination(root, location, leaf)
    _free(root, common, dest, branch)
    plan = {**start, "root": str(root), "repo_id": repo, "location": location, "worktree": str(dest), "branch": branch}
    # A plan fingerprint, not a grant. Keep it short enough to survive the normal receipt secret filter.
    return {**plan, "confirm": _digest(plan)[:32]}


def _admin(wt: Path) -> Path:
    link = wt / ".git"
    if is_link_or_reparse(link) or not link.is_file():
        raise ValueError("no worktree .git file")
    text = link.read_text(encoding="utf-8").rstrip("\r\n")
    if not text.startswith("gitdir: "):
        raise ValueError("invalid worktree .git file")
    return canonical(wt / text[8:])


def owner(wt: Path) -> str | None:
    """An owner hint for pruning, never proof. Empty means an unreadable mark, None means no mark."""
    try:
        mark = _admin(wt) / _MARK
    except (OSError, ValueError, RuntimeError):
        return None
    if not os.path.lexists(mark):
        return None
    try:
        return mark.read_text(encoding="ascii") if not is_link_or_reparse(mark) and mark.is_file() else ""
    except (OSError, ValueError):
        return ""


def _check(plan: dict, wt: Path) -> Path:
    root, branch = Path(plan["root"]), plan["branch"]
    if (str(wt) != plan["worktree"] or wt != _destination(root, plan["location"], wt.name)
            or canonical(root) != root or not wt.is_dir()):
        raise ValueError("destination changed")
    common, repo = _repo(root)
    admin = _admin(wt)
    ref = "refs/heads/" + branch
    if (repo != plan["repo_id"] or admin.parent != common / "worktrees"
            or not all(path_stays_inside(path, common) for path in
                       (admin / "gitdir", admin / "commondir", admin / "HEAD", common / ref, common / "logs" / ref))
            or canonical(admin / (admin / "gitdir").read_text(encoding="utf-8").rstrip("\r\n")) != wt / ".git"
            or canonical(_git(wt, "rev-parse", "--show-toplevel")) != wt or _repo(wt)[0] != common
            or _git(wt, "symbolic-ref", "--no-recurse", "HEAD") != ref
            or _git(wt, "for-each-ref", "--format=%(refname)%09%(symref)%09%(objecttype)", ref) != ref + "\t\tcommit"):
        raise ValueError("repository or branch changed")
    return admin


def check_automatic(wt: Path) -> None:
    # A git worktree move can still put a named copy at an old automatic path.
    if _RUN_ID.fullmatch(wt.name) and worktree_repo(wt, root_only=True) and owner(wt) is not None:
        raise ValueError("a named worktree has replaced the automatic checkout of this run")


def require(record: dict, wt: Path | None = None) -> None:
    if "named_worktree" not in record:
        if isinstance(previous := record.get("cwd"), (str, Path)):
            check_automatic(Path(previous))
        return
    try:
        plan = record["named_worktree"]
        if not isinstance(plan, dict) or any(record.get(k, plan[k]) != plan[k] for k in BASE):
            raise ValueError("inconsistent starting revision")
        proposal = {k: v for k, v in plan.items() if k not in ("confirm", "owner", "folder_id")}
        if plan["confirm"] != _digest(proposal)[:32]:
            raise ValueError("inconsistent destination record")
        wt = wt or Path(record["cwd"])
        _check(plan, wt)
        if (record["cwd"] != str(wt) or record["branch"] != plan["branch"] or _identity(wt) != plan["folder_id"]
                or not plan["owner"] or owner(wt) != plan["owner"]):
            raise ValueError("checkout replaced")
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("named worktree moved, changed or unavailable; check the original checkout") from exc


def _unlock(plan: dict, wt: Path, folder: list[int], reason: str) -> None:
    """A path by itself is not ownership: somebody may have replaced the checkout or put a new lock on it."""
    root = Path(plan["root"])
    if (_repo(root)[1] == plan["repo_id"] and wt == _destination(root, plan["location"], wt.name)
            and _identity(wt) == folder):
        for entry in _git(root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
            place, *fields = entry.split("\0")
            if (place.startswith("worktree ") and canonical(place[9:]) == wt
                    and "branch refs/heads/" + plan["branch"] in fields and "locked " + reason in fields):
                _git(root, "worktree", "unlock", str(wt))
                return
    raise ValueError("cannot verify the worktree creation lock")


def create(plan: dict, run_id: str) -> dict:
    """Called under the repository lock after a second preview. Never retry with an existing branch or folder."""
    root, wt = Path(plan["root"]), Path(plan["worktree"])
    wt.parent.mkdir(parents=True, exist_ok=True)
    if wt != _destination(root, plan["location"], wt.name):
        raise ValueError("worktree destination changed")
    wt.mkdir()  # Git accepts existing empty folders. Only hand it the one we just reserved ourselves.
    folder = _identity(wt)
    reason = f"ccx preparing named worktree {run_id} {secrets.token_hex(12)}"
    added = False
    try:
        _git(root, "worktree", "add", "--no-track", "--lock", "--reason", reason,
             "-b", plan["branch"], str(wt), plan["base_sha"])
        added = True
        admin = _check(plan, wt)
        if _identity(wt) != folder or _git(wt, "rev-parse", "HEAD") != plan["base_sha"]:
            raise ValueError("worktree did not start in the confirmed directory at the confirmed commit")
        with (admin / _MARK).open("x", encoding="ascii") as f:
            f.write(run_id)
        _unlock(plan, wt, folder, reason)
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
        try:
            _unlock(plan, wt, folder, reason)
            note = "The creation lock was released."
        except (OSError, ValueError, RuntimeError):
            note = f"Only use 'git worktree unlock PATH' if the checkout and lock reason '{reason}' still match."
        if not added:
            # A concurrent branch creation can leave our empty reservation. Never remove a ref or a populated folder.
            try:
                if wt == _destination(root, plan["location"], wt.name) and _identity(wt) == folder:
                    wt.rmdir()
            except (OSError, ValueError, RuntimeError):
                pass
        message = (f"Could not finish creating {wt} on {plan['branch']}: {exc}. Check 'git worktree list --porcelain' "
                   f"and 'git status' in the checkout. {note} Keep any files and branch. Preview new names to retry.")
        if isinstance(exc, KeyboardInterrupt):
            print(message, file=sys.stderr)
            raise
        raise ValueError(message) from exc
    return {**plan, "owner": run_id, "folder_id": folder}
