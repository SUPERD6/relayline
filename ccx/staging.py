"""What ccx puts into a commit it makes for somebody (a piece's work, the automatic merge, `ccx q accept`): everything in
the worktree that git does not ignore, except new files that look like they hold a key (ccx/keyfiles.py). Those stay on
disk, uncommitted, and every answer names them. A file git has already is committed as before, also one that was only moved.
And which files of that kind the commits of a branch bring that ccx did not make itself (`committed`)."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Callable, Iterable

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


def _on_disk(top: Path, names: list[str], env: dict | None) -> dict[str, str]:
    """path -> the id git would give the file's content now. Nothing is written; one that cannot be read is absent."""
    ask = [n for n in names if "\n" not in n and "\r" not in n and not n.startswith('"')
           and (top / n).is_file() and not (top / n).is_symlink()]
    if not ask:
        return {}
    r = subprocess.run([git_exe(top), "hash-object", "--stdin-paths"], cwd=top, capture_output=True,
                       input="".join(n + "\n" for n in ask).encode("utf-8", "surrogateescape"), env=real_objects(env))
    ids = r.stdout.decode("ascii", "replace").split()
    if r.returncode == 0 and len(ids) == len(ask):
        return dict(zip(ask, ids))
    if len(ask) == 1:
        return {}
    return {k: v for n in ask for k, v in _on_disk(top, [n], env).items()}      # one that cannot be read ends them all


def _full(blobs: Iterable[str]) -> list[str]:
    """Without the empty file: being the same as that one says nothing."""
    empty = {hashlib.new(kind, b"blob 0\0").hexdigest() for kind in ("sha1", "sha256")}
    return [x for x in blobs if x not in empty]


def _new_to_git(wt: Path, names: set[str], env: dict | None, *, staged: bool = False) -> set[str] | None:
    """Those that git does not have. It has a path that is in the worktree's last commit or in the commit being merged
    into it, and a file of this kind that was only moved: the very content of one that is gone now, one new place for
    each. Leaving that one out would take the file out of the project. A copy is new, and so is one that was moved and
    changed: nobody can tell that from another key under the same name, and a key that got out cannot be taken back.
    `staged`: ask about what is staged, not what is on disk."""
    if not names:
        return names
    have = _blobs(wt, env, "ls-tree", "-r", "-z", "--full-tree", "HEAD")
    if have is None:
        return None
    names = names - set(have)
    if names:
        names = names - set(_names(wt, env, "ls-tree", "-r", "-z", "--name-only", "--full-tree", "MERGE_HEAD") or ())
    if not names or not any(is_key(n) for n in have):
        return names
    top = Path((_names(wt, env, "rev-parse", "--show-toplevel") or [str(wt)])[0].rstrip("\r\n"))
    # by git, for a file a sparse checkout left out is not gone; and on disk, for one only taken out of the index is not,
    # but a name that changed only its case is still found on some disks
    here = {n.casefold() for n in names}
    gone = [have[n] for n in _names(wt, env, "diff", "--no-relative", "--no-renames", "--diff-filter=D", "--name-only", "-z",
                                    "HEAD") or () if n in have and is_key(n)
            and (n.casefold() in here or not os.path.lexists(top / n))]
    gone = _full(gone)
    if not gone:
        return names
    ask = sorted(names)
    now = (_blobs(wt, env, "ls-files", "-s", "-z", "--full-name", "--", ":/") or {}) if staged else _on_disk(top, ask, env)
    for n in ask:
        if now.get(n) in gone:
            gone.remove(now[n])
            names = names - {n}
    return names


def committed(repo: Path, tip: str, sha: str) -> list[str] | None:
    """The files that look like keys and that merging `sha` into `tip` would bring in new, in any commit that `tip` does
    not have yet: one that a later commit took out again comes along in the history. As in `_new_to_git`, one that git
    had wherever these commits began is not new, whatever they do to it, nor is one that was only moved. One that `tip`
    got since is new when it had other content here. None: git cannot say."""
    r = subprocess.run([git_exe(repo), "rev-list", "--boundary", "--parents", sha, f"^{tip}", "--"], cwd=repo,
                       capture_output=True, stdin=subprocess.DEVNULL, env=real_objects(None))
    if r.returncode != 0:
        return None
    lines = [x.split() for x in r.stdout.decode("ascii", "replace").splitlines()]
    here, began = [x for x in lines if not x[0].startswith("-")], [x[0][1:] for x in lines if x[0].startswith("-")]
    r = subprocess.run([git_exe(repo), "diff-tree", "--stdin", "-r", "-c", "--root", "--raw", "--no-abbrev", "-z",
                        "--no-renames", "--no-relative", "--no-commit-id"], cwd=repo, capture_output=True,
                       input="".join(x[0] + "\n" for x in here).encode(), env=real_objects(None))
    if r.returncode != 0:
        return None
    rows = z_names(r.stdout)
    added, had = set(), {}                      # `had`: every content each of them has in these commits
    for about, name in zip(rows[::2], rows[1::2]):
        if is_key(name):
            *_, blob, how = about.split()
            if set(how) == {"A"}:               # of a merge: in none of its parents
                added.add(name)
            if set(blob) != {"0"}:
                had.setdefault(name, set()).add(blob)
    if not added:
        return []
    trees = [_blobs(repo, None, "ls-tree", "-r", "-z", "--full-tree", x) for x in (sha, tip, *began)]
    if None in trees:
        return None
    after, before, *starts = trees
    if any(len(x) == 1 for x in here):          # a first commit: nothing was there before it
        starts.append({})
    there = {}                                  # what the project's history has: path -> its contents
    for tree in (before, *starts):
        for n in filter(is_key, tree):
            there.setdefault(n, set()).update(_full([tree[n]]))
    known, gone, out = set().union(*there.values()), [x for n, x in there.items() if n not in after], []
    for n in sorted(added):
        if n in before and (all(n in x for x in starts) or had[n] == {before[n]}):
            continue
        if had[n] <= known:
            if n not in after:
                continue
            if old := next((x for x in gone if after[n] in x), None):
                gone.remove(old)
                continue
        out.append(n)
    return out


def changed(repo: Path, a: str, b: str) -> set[str] | None:
    """The files that both commits have, with other content. None: git cannot say."""
    names = _names(repo, None, "diff-tree", "-r", "--no-renames", "--no-relative", "--diff-filter=MT", "--name-only", "-z", a, b)
    return None if names is None else set(names)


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
        late |= {*out} & {*staged}      # one that was staged with other content than it has on disk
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


def title(wt: Path, run_id: str) -> str:
    """The title of the commit ccx makes of what is staged: the files, never the name a lead gave the work, which may say
    more than the person wants to push. ccx finds its commits again by what stands before the files (accept._gone)."""
    names = [" ".join("".join(c if c.isprintable() else " " for c in n).split())
             for n in _names(wt, None, "diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", "--") or []]
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return f"ccx run {run_id}: {', '.join(names[:3]) or 'changes'}{more}"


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
                   "project, add it there yourself (该进项目的，自己加进项目里)"}
