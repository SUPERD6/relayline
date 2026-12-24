"""What ccx puts into a commit it makes for somebody (a piece's work, the automatic merge, `ccx q accept`): everything in
the worktree that git does not ignore, except new files that look like they hold a key (ccx/keyfiles.py). Those stay on
disk, uncommitted, and every answer names them. A file git has already is committed as before, moved ones too."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable

from .gitpaths import z_names
from .keyfiles import is_key
from .runners import git_exe, real_objects

SHOWN = 20
ARGS_MAX = 20_000         # characters of paths given to one git: Windows takes about 32,000 for the whole command line


def _names(wt: Path, env: dict | None, *args: str) -> list[str] | None:
    """The names a `-z` git command prints, or None when it fails."""
    r = subprocess.run([git_exe(wt), *args], cwd=wt, capture_output=True, stdin=subprocess.DEVNULL,
                       env=real_objects(env))
    return z_names(r.stdout) if r.returncode == 0 else None


def _too_long(specs: list[str]) -> bool:
    return sum(len(s) + 3 for s in specs) > ARGS_MAX       # a space, and the quotes Windows puts around some


def _staged(wt: Path, env: dict | None) -> list[str] | None:
    return _names(wt, env, "diff", "--cached", "--no-relative", "--no-renames", "--diff-filter=A", "--name-only", "-z", "HEAD")


def _blobs(wt: Path, env: dict | None, *args: str) -> dict[str, str] | None:
    """path -> id of its content, from `git ls-tree -r -z` or `git ls-files -s -z`."""
    rows = _names(wt, env, *args)
    if rows is None:
        return None
    split = [row.partition("\t") for row in rows]
    return {name: next(x for x in about.split() if len(x) >= 40) for about, _, name in split}


def _on_disk(top: Path, names: set[str], env: dict | None) -> dict[str, str]:
    """path -> the id git would give the file's content now. Nothing is written; one that cannot be read is absent."""
    ask = sorted(n for n in names if "\n" not in n and not n.startswith('"')
                 and (top / n).is_file() and not (top / n).is_symlink())
    if not ask:
        return {}
    r = subprocess.run([git_exe(top), "hash-object", "--stdin-paths"], cwd=top, capture_output=True,
                       input="".join(n + "\n" for n in ask).encode("utf-8", "surrogateescape"), env=real_objects(env))
    ids = r.stdout.decode("ascii", "replace").split()
    return dict(zip(ask, ids)) if r.returncode == 0 and len(ids) == len(ask) else {}


def _new_to_git(wt: Path, names: set[str], env: dict | None, *, staged: bool = False) -> set[str] | None:
    """Those that git does not have: leaving out one it has would take the file out of the project. It has a path that is
    in the worktree's last commit, in the commit being merged into it, in the project's, or in the one the worktree
    started from (a run may have taken it out of git since); the same content at any path there; and a file of the same
    name whose old place is empty now, which was moved. `staged`: ask about what is staged, not what is on disk."""
    if not names:
        return names
    began = (_names(wt, env, "log", "-g", "-z", "--format=%H", "HEAD") or [""])[-1].strip()
    content: set[str] = set()
    was: set[str] = set()                    # paths that were in the worktree itself
    for ref in dict.fromkeys(x for x in ("HEAD", "MERGE_HEAD", "main-worktree/HEAD", began) if x):
        have = _blobs(wt, env, "ls-tree", "-r", "-z", "--full-tree", ref)
        if have is None:
            if ref == "HEAD":
                return None
            continue
        names = names - set(have)
        if not names:
            return names
        content.update(have.values())
        if ref in ("HEAD", began):
            was.update(n for n in have if is_key(n))
    top = Path((_names(wt, env, "rev-parse", "--show-toplevel") or [str(wt)])[0].rstrip("\r\n"))
    now = (_blobs(wt, env, "ls-files", "-s", "-z", "--full-name", "--", ":/") or {}) if staged else _on_disk(top, names, env)
    moved = {n.rpartition("/")[2] for n in was if not os.path.lexists(top / n)}
    return {n for n in names if now.get(n) not in content and n.rpartition("/")[2] not in moved}


def left_out(wt: Path, env: dict | None = None) -> list[str] | None:
    """The files in `wt` that ccx does not commit, by their paths from the top of the worktree: they look like keys and
    are new to git, `git add`ed or not. None: git cannot say. `env`: with another index file."""
    loose = _names(wt, env, "ls-files", "-z", "--others", "--exclude-standard", "--full-name", "--", ":/")
    staged = _staged(wt, env)
    if loose is None or staged is None:
        return None
    new = _new_to_git(wt, {n for n in (*loose, *staged) if is_key(n)}, env)
    return None if new is None else sorted(new)


def add_all(git: Callable[..., tuple[int, str]], wt: Path, env: dict | None = None) -> tuple[int, str, list[str]]:
    """`git add -A` without them -> (git's exit code, why it failed, the files left out). `git(wt, *args)`: the caller's
    way to run git. One that was staged already, or came while git was adding, is taken out of the index again."""
    out = left_out(wt, env)
    if out is None:
        return 1, "cannot list the files git does not have yet", []
    but = [f":(top,exclude,literal){n}" for n in out]
    if _too_long(but):
        return 1, f"{len(out)} new files look like they hold a key, the first {out[0]}: too many to leave out", out
    kw = {"env": env} if env is not None else {}
    rc, said = git(wt, "add", "-A", *(("--", ":/", *but) if but else ()), **kw)
    if rc != 0:
        return rc, said, out
    for again in (True, False):
        staged = _staged(wt, env)
        late = None if staged is None else _new_to_git(wt, {n for n in staged if is_key(n)}, env, staged=True)
        if late is None:
            return 1, "cannot list what was staged", out
        out = sorted({*out, *late})
        if not late:
            break
        them = [f":(top,literal){n}" for n in sorted(late)]
        if not again or _too_long(them):
            return 1, f"cannot leave {sorted(late)[0]} out, which looks like it holds a key", out
        rc, said = git(wt, "rm", "--cached", "-f", "-q", "--", *them, **kw)
        if rc != 0:
            return rc, said, out
    return 0, "", out


def dirty(wt: Path) -> bool | None:
    """Is anything uncommitted besides the files ccx leaves out? None: git cannot say."""
    rows = _names(wt, None, "status", "--porcelain", "-z", "--untracked-files=all")
    if not rows:
        return None if rows is None else False
    out = left_out(wt)
    return None if out is None else any(row[3:] not in out for row in rows)


def same_but(wt: Path, checked: str, have: str, out: list[str]) -> bool | None:
    """Does tree `have` hold what tree `checked` does, the files `out` aside, which it may lack? None: git cannot say."""
    if checked == have:
        return True
    if not out or not checked:
        return False
    rows = _names(wt, None, "diff-tree", "-r", "--no-renames", "--no-relative", "--name-status", "-z", checked, have)
    return None if rows is None else (set(rows[::2]) == {"D"} and set(rows[1::2]) <= set(out))


def said(out: list[str] | None) -> dict | None:
    """What an answer says about the files left out; None when there are none."""
    if not out:
        return None
    return {"files": out[:SHOWN], **({"more": len(out) - SHOWN} if len(out) > SHOWN else {}),
            "why": "new, and by the name it may hold a key: not committed, still in the worktree, where the run "
                   "and its check could use it (像密钥的新文件，没有提交，还在工作文件夹里，检查时它也在). If it belongs in the "
                   "project, commit it yourself"}
