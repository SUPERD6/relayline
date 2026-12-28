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
from .jsonfile import read_json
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


def checkout_id(wt: Path) -> tuple[list[int], list[int]]:
    """Identify both sides of a linked checkout, including automatic and detached ones."""
    admin = _admin(wt)
    if (canonical(wt) != wt or not wt.is_dir()
            or canonical(admin / (admin / "gitdir").read_text(encoding="utf-8").rstrip("\r\n")) != wt / ".git"):
        raise ValueError("worktree directory changed")
    return _identity(wt), _identity(admin)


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


def enclosing(cwd: Path) -> Path | None:
    """The ccx worktree, also for a run started with --cwd in one of its subdirectories."""
    if not worktree_repo(cwd):
        return None
    at = canonical(cwd)
    return next((d for d in (at, *at.parents) if worktree_repo(d, root_only=True)), None)


def existing(p, cwd: Path) -> dict:
    """Bind an independent run in a named checkout to its creator without making it a resume of that job."""
    wt = enclosing(cwd)
    if wt is None or (mark := owner(wt)) is None:
        return {}
    if _RUN_ID.fullmatch(mark):
        record, _ = read_json(p.runs / mark / "run.json")
        if isinstance(record, dict) and record.get("run_id") == mark and "named_worktree" in record:
            require(record, wt)
            return {"named_worktree": record["named_worktree"]}
    raise ValueError("cannot verify the owner of this named worktree")


def check_automatic(cwd: Path) -> None:
    # Old runs have no proof. A named copy can also be moved to an old automatic path.
    if (wt := enclosing(cwd)) and owner(wt) is not None:
        raise ValueError("a named worktree occupies the path of a run without matching ownership")


def separate(a: dict, b: dict) -> bool:
    """Two recorded copies at the same path. With incomplete or old records, keep shared-copy protections."""
    left, right = a.get("named_worktree"), b.get("named_worktree")
    for plan in (left, right):
        if not (isinstance(plan, dict) and isinstance(plan.get("owner"), str) and plan["owner"]
                and isinstance(plan.get("folder_id"), list) and len(plan["folder_id"]) == 2):
            return False
    return left["owner"] != right["owner"] and left["folder_id"] != right["folder_id"]


def require(record: dict, wt: Path | None = None) -> None:
    if "named_worktree" not in record:
        previous = record.get("cwd")
        if wt is not None:
            check_automatic(wt)
        if isinstance(previous, (str, Path)) and Path(previous) != wt:
            check_automatic(Path(previous))
        if "automatic_copy" in record:
            try:
                cwd = Path(previous)
                copy = Running(cwd)
                if (copy.root is None or (wt is not None and wt not in (cwd, copy.root))
                        or copy.identity() != record["automatic_copy"]):
                    raise ValueError("different checkout")
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                raise ValueError("automatic worktree changed; check the original checkout") from exc
        return
    try:
        plan = record["named_worktree"]
        if not isinstance(plan, dict) or any(record.get(k, plan[k]) != plan[k] for k in BASE):
            raise ValueError("inconsistent starting revision")
        proposal = {k: v for k, v in plan.items() if k not in ("confirm", "owner", "folder_id")}
        if plan["confirm"] != _digest(proposal)[:32]:
            raise ValueError("inconsistent destination record")
        cwd, root = Path(record["cwd"]), Path(plan["worktree"])
        if ((wt is not None and wt not in (root, cwd)) or record["cwd"] != str(cwd)
                or not cwd.is_dir() or canonical(cwd) != cwd or enclosing(cwd) != root
                or (cwd != root and (record.get("run_id") == plan["owner"]
                                     or canonical(_git(cwd, "rev-parse", "--show-toplevel")) != root))):
            raise ValueError("working directory changed")
        _check(plan, root)
        if (record["branch"] != plan["branch"] or _identity(root) != plan["folder_id"]
                or not plan["owner"] or owner(root) != plan["owner"]):
            raise ValueError("checkout replaced")
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("named worktree moved, changed or unavailable; check the original checkout") from exc


def require_undo(record: dict, snap: dict, *, project_only: bool = False) -> None:
    """Both the merge and the local undo must validate the same checkout before touching files."""
    if "named_worktree" in record or "named_worktree" in snap:
        plan = record.get("named_worktree")
        if (not isinstance(plan, dict) or snap.get("named_worktree") != plan or not isinstance(snap.get("repo"), str)
                or Path(snap["repo"]) != Path(str(plan.get("worktree")))):
            raise ValueError("named worktree and undo snapshot disagree")
        require(record, Path(snap["repo"]))
    elif "automatic_copy" in record or "automatic_copy" in snap:
        if (not record.get("automatic_copy") or snap.get("automatic_copy") != record["automatic_copy"]
                or not isinstance(snap.get("repo"), str)):
            raise ValueError("automatic worktree and undo snapshot disagree")
        repo = Path(snap["repo"])
        # An accepted merge is undone *in the project*. A removed automatic copy has no files to touch.
        # If the project moved, landed.look can still explain the recorded merge. A replacement is not
        # a removal. The separate workspace undo below that route always requires a live matching copy.
        if (project_only and repo == canonical(repo) and enclosing(Path(record.get("cwd") or "")) == repo
                and (project := worktree_repo(repo)) and not is_link_or_reparse(repo)):
            try:
                project.stat()
                repo.stat()
            except FileNotFoundError:
                return
        require(record, repo)
    elif isinstance(cwd := snap.get("repo") or record.get("cwd"), str):
        check_automatic(Path(cwd))


def removed_automatic(record: dict, worktree: str | None) -> bool:
    """#2053: check for deletion, including evidence of a Git move or a rename in the same folder."""
    copy = record.get("automatic_copy")
    if (not worktree or worktree != record.get("cwd") or record.get("worktree_changed")
            or "named_worktree" in record or not isinstance(copy, list) or len(copy) != 3
            or not all(isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair) for pair in copy)):
        return False
    wt = Path(worktree)
    try:
        if (record.get("branch") != f"ccx/{wt.name}" or canonical(wt) != wt
                or not (project := worktree_repo(wt, root_only=True))):
            return False
        try:
            wt.lstat()
        except FileNotFoundError:
            # Renaming a directory outside Git does not change the registration. Compare the
            # sibling folder IDs without following links or searching outside the worktree area.
            for sibling in wt.parent.iterdir():
                st = sibling.lstat()
                if sibling == wt or [st.st_dev, st.st_ino] == copy[0]:
                    return False
            # A directory removed by hand still has a Git registration. If Git moved it, that
            # registration follows it and now names a different directory.
            common, _ = _repo(project)
            try:
                entries = list((common / "worktrees").iterdir())
            except FileNotFoundError:
                return True
            for admin in entries:
                if _identity(admin) == copy[1]:
                    link = (admin / "gitdir").read_text(encoding="utf-8").rstrip("\r\n")
                    return canonical(admin / link) == wt / ".git" and _on_branch(admin, record["branch"])
            return True  # git worktree remove also removes the registration
    except (OSError, RuntimeError, ValueError):
        pass
    return False


def _on_branch(admin: Path, branch: str | None) -> bool:
    head = admin / "HEAD"
    return bool(branch and not is_link_or_reparse(head) and head.is_file()
                and head.read_text(encoding="utf-8").rstrip("\r\n") == f"ref: refs/heads/{branch}")


def check_copy(record: dict, repo: Path) -> None:
    """Between full undo checks, detect a replacement without starting Git for each file."""
    if "named_worktree" not in record:
        require(record, repo)
        return
    plan = record["named_worktree"]  # already checked against the undo snapshot
    try:
        if (canonical(repo) != repo or _identity(repo) != plan["folder_id"]
                or owner(repo) != plan["owner"]):
            raise ValueError("checkout replaced")
        # Git can store refs another way. Only the usual symbolic HEAD saves the round trip.
        if not _on_branch(_admin(repo), plan["branch"]):
            require(record, repo)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("named worktree moved, changed or unavailable; check the original checkout") from exc


class Changed(RuntimeError):
    """End a live run without inspecting or writing the replacement checkout."""


class Running:
    """Bind a run to the directory it started in, also for an automatic checkout."""
    def __init__(self, cwd: Path, *, queue: bool = False):
        self.cwd, self.root = cwd, enclosing(cwd)
        self.queue = queue
        if self.root is not None:
            self.start = checkout_id(self.root), _identity(cwd)

    def identity(self) -> list[list[int]]:
        """On-disk form: checkout root, Git registration and actual working directory, including subdirectories."""
        return [*self.start[0], self.start[1]] if self.root is not None else []

    def check(self, record: dict, *, full: bool = False) -> None:
        try:
            if self.root is None and "named_worktree" not in record and "automatic_copy" not in record:
                if self.queue and canonical(self.cwd) != self.cwd:
                    raise ValueError("queue directory redirected")
                return
            if (self.root is None or (checkout_id(self.root), _identity(self.cwd)) != self.start
                    or canonical(self.cwd) != self.cwd):
                raise ValueError("worktree replaced")
            if record.get("git_held"):    # #1656: no Git call, including check_copy's fallback
                if owner(self.root) != (record.get("named_worktree") or {}).get("owner"):
                    raise ValueError("worktree owner changed")
            elif "named_worktree" not in record:
                if owner(self.root) is not None:
                    raise ValueError("worktree owner changed")
                if self.queue and not _on_branch(_admin(self.root), record.get("branch")):
                    raise ValueError("queue worktree branch changed")
            elif full:
                require(record, self.cwd)
            else:
                check_copy(record, self.root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise Changed("worktree moved, changed or unavailable; result unverified; check the original checkout") from exc


def unavailable(record: dict, checkout: Path | None = None) -> bool:
    """A queue, lane or late snapshot must not use a different checkout, even after a restart."""
    if record.get("worktree_changed") or ("automatic_copy" in record and not record.get("branch")):
        return True
    try:
        require(record, checkout)
        if ("named_worktree" not in record and (branch := record.get("branch"))
                and (wt := enclosing(Path(record.get("cwd") or "")))):
            # A hand-started resume may intentionally switch branches (#1217). A queue or background
            # snapshot must never pick up edits on such a branch on behalf of a previous attempt.
            return not _on_branch(_admin(wt), branch)
    except (OSError, RuntimeError, ValueError):
        return True
    return False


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
