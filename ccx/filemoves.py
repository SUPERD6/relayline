"""Files that come into the project folder at the person's word: what a job made in a copy of its own (`take`), and what an
undo took away (`bring_back`). Each looks at everything first and then does all of it or nothing, so no edit made since is
written over. Nothing is committed and nothing is deleted without a copy."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import handdown, holds, landing, ledger, nested
from .gitpaths import worktree_repo
from .jsonfile import atomic_json
from .runners import real_objects
from .workspace import full_tree, git_base, git_exe, run_snapshot

TAKEN, PATCH, UNDONE = "taken.json", "taken.patch", "undone.json"
NAMES = 200                     # files named to one git command


class Cannot(Exception):
    """Nothing was changed; the words say why."""


def _json(f: Path) -> dict:
    try:
        got = json.loads(f.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _git(cwd: Path, *args: str, data: bytes | None = None) -> bytes:
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, input=data, capture_output=True, env=real_objects(),
                       **({"stdin": subprocess.DEVNULL} if data is None else {}))
    if r.returncode:
        said = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
        raise Cannot("git: " + ("; ".join(said[:3])[:400] or f"exit {r.returncode}"))
    return r.stdout


@contextlib.contextmanager
def _alone(p, top: Path, what: str):
    """Nobody else merges, undoes or changes files here meanwhile."""
    if hold := holds.held(top, "git"):
        raise Cannot(holds.said(hold, "git"))
    try:
        with landing.landing(p, top, what):
            jobs, unread = nested.look(p)
            here = [r["run_id"] for r in jobs if r.get("mode") == "write" and r.get("cwd") and not worktree_repo(r["cwd"])
                    and (top == (at := Path(r["cwd"]).resolve()) or top in at.parents)]
            if here or unread:
                raise Cannot(f"{(here or unread)[0]} is changing files in this folder, or may be; try again when it has ended")
            yield
    except landing.Busy as exc:
        raise Cannot(str(exc)) from None


def taken(p, rec: dict) -> dict:
    """{ts, files, tree, in} of a job's copy that was brought into the project; `in` is False after an undo."""
    return _json(p.runs / str(rec["run_id"]) / TAKEN)


def take(p, runs: list[dict]) -> int:
    """Bring what the last of these runs of one job left in its copy into the project folder, as changes that are not
    committed; how many files. Asked again it does nothing more."""
    rec = runs[-1]
    copy, d = Path(rec["cwd"]), p.runs / rec["run_id"]
    if not copy.is_dir() or not (repo := worktree_repo(copy)):
        raise Cannot("the copy it worked in is not there any more")
    top, copy = (Path(os.fsdecode(_git(x, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve() for x in (repo, copy))
    with _alone(p, top, f"taking what {rec['run_id']} made"):
        if taken(p, rec).get("in"):
            return taken(p, rec)["files"]
        before = next((t for r in reversed(runs[:-1]) if (t := taken(p, r)).get("in")), {})        # an earlier round is in already
        snap, tree = run_snapshot(p, rec) or {}, full_tree(copy)
        base = before.get("tree") or snap.get("base") and git_base(snap)
        if not base or not tree:
            raise Cannot(f"ccx cannot tell what it changed; its files are in {copy}")
        names, source = handdown.files_of(p, rec, top)
        if before:
            names = [os.fsdecode(n) for n in _git(copy, "diff", "--no-renames", "--name-only", "-z", base, tree).split(b"\0") if n]
        elif source and not source.startswith("git now"):
            raise Cannot(f"ccx cannot tell what it changed; its files are in {copy}")
        patch = b"".join(_git(copy, "--literal-pathspecs", "diff", "--binary", "--no-renames", "--no-color", "--no-ext-diff",
                              "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", base, tree, "--", *names[i:i + NAMES])
                         for i in range(0, len(names), NAMES))
        again = (d / PATCH).exists() and (d / PATCH).read_bytes() == patch and _fits(top, patch, "-R")   # cut off after it was in
        if patch and not again:
            _apply(top, patch, "--check")
            (d / PATCH).write_bytes(patch)
            _apply(top, patch)
        atomic_json(d / TAKEN, {"ts": time.time(), "files": len(names), "names": names[:NAMES], "tree": tree, "in": True, "again": bool(before)})
        return len(names)


def _apply(top: Path, patch: bytes, *how: str) -> None:
    _git(top, "apply", "--binary", "--whitespace=nowarn", *how, "-", data=patch)


def _fits(top: Path, patch: bytes, *how: str) -> bool:
    try:
        _apply(top, patch, "--check", *how)
        return True
    except Cannot:
        return False


def move_taken(p, rec: dict, into: bool) -> int:
    """Take what `take` brought back out of the project folder (into: False), or in once more; how many files."""
    d, was = p.runs / rec["run_id"], taken(p, rec)
    top = Path(os.fsdecode(_git(Path(worktree_repo(rec["cwd"]) or ""), "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()
    with _alone(p, top, f"moving what {rec['run_id']} made"):
        if was["in"] is not into and (patch := (d / PATCH).read_bytes()):
            how = () if into else ("-R",)
            if _fits(top, patch, *how) or not _fits(top, patch, *(() if how else ("-R",))):         # else cut off after it was done
                _apply(top, patch, *how)
        atomic_json(d / TAKEN, {**was, "in": into, "moved": time.time()})
    return was["files"]


# ---- after `ccx undo` ----

def _print(f: Path) -> str | None:
    """What is at this place: None when nothing is, "" when it is neither a file nor a link."""
    if f.is_symlink():
        return "link " + os.readlink(f)
    if not os.path.lexists(f):
        return None
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else ""


def note_undo(p, run_id: str, out: dict, repo: Path) -> None:
    """Keep what `bring_back` has to know, right after `ccx undo --apply` answered `out`."""
    kept, left = set(out.get("backed_up") or []), set(out.get("not_restored") or [])
    atomic_json(p.runs / run_id / "back.json", {
        "repo": str(repo), "copies": out.get("moved_to"), "moved": out["move_aside"], "with": out.get("also_undone") or [],
        "put_back": {n: [n in kept, _print(repo / n)] for n in out["restore"] if n not in left}})


def bring_back(p, run_id: str) -> int:
    """Take an undo back: the files are again as the job left them; how many."""
    d = p.runs / run_id
    if not (note := _json(d / "back.json")):
        raise Cannot("this undo was not made here, so ccx does not know enough to take it back; the copies are under .ccx/undo in the project")
    repo, copies, back, moved = Path(note["repo"]), Path(note["copies"] or ""), note["put_back"], note["moved"]
    with _alone(p, repo, f"taking the undo of {run_id} back"):
        if not (d / UNDONE).exists():
            return len(back) + len(moved)
        def there(name):                                   # done already, by a call that was cut off
            return _print(repo / name) == _print(copies / name) is not None
        other = [n for n, (kept, now) in back.items() if _print(repo / n) != now and not (there(n) if kept else _print(repo / n) is None)]
        other += [n for n in moved if _print(repo / n) is not None and not there(n)]
        if other:
            raise Cannot("changed since the undo: " + ", ".join(other[:5]) + ("…" if len(other) > 5 else ""))
        if lost := [n for n in (*(n for n, (kept, _) in back.items() if kept), *moved) if not _print(copies / n)]:
            raise Cannot(f"the copy of {lost[0]} is not there any more")
        for name in (*(n for n, (kept, _) in back.items() if kept), *moved):
            target = repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            new = target.with_name(f".{target.name}.ccx-back")
            shutil.copy2(copies / name, new, follow_symlinks=False)
            os.replace(new, target)
        for name, (kept, _) in back.items():
            if not kept:                                   # the job had deleted it, and git still has what the undo put there
                (repo / name).unlink(missing_ok=True)
        for rid in (*note["with"], run_id):
            with contextlib.suppress(FileNotFoundError):
                os.replace(p.runs / rid / UNDONE, p.runs / rid / "undone-before.json")
            ledger.append_event(p, {"type": "undo_back", "run_id": rid, "ts": time.time()})
    return len(back) + len(moved)
