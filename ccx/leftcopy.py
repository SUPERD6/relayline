"""Is the copy that a job worked in still as its last round left it? Asked before what is in it is taken in, by the queue as by the pages."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .gitpaths import unquoted
from .runners import git_exe, real_objects
from .swap import Cannot, few
from .workspace import _names_of as names_of, full_tree, git_base, run_snapshot

INNER = "it changed a repository inside this one, which ccx does not bring in; it is still in its copy: "


def git_out(cwd: Path, *args: str, data: bytes | None = None, index: Path | None = None) -> bytes:
    env = real_objects({**os.environ, "GIT_INDEX_FILE": str(index)} if index else None)
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, input=data, capture_output=True, env=env,
                       **({"stdin": subprocess.DEVNULL} if data is None else {}))
    if r.returncode:
        said = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
        raise Cannot("git: " + ("; ".join(said[:3])[:400] or f"exit {r.returncode}"), said=said)
    return r.stdout


def changed_since(copy: Path, base: str, tree: str, snap: dict) -> tuple[list[str], list[str], list[str]]:
    """(the files that are new in the copy since the job of this snapshot ended, those that were changed or removed since, those of
    which nobody can tell). `base`: a tree from before the job, `tree`: the copy as it is now."""
    after, texts = snap["after"], {**(snap.get("end_big") or {}), **(snap.get("end_blobs") or {})}
    new = names_of(after.get("untracked"))
    if new is None:
        raise Cannot("ccx cannot read the names of the files it left")
    diff = changes_between(copy, after["tree"], tree)
    there = {n: c for n, c in diff.items() if n in new and c[0] == "000000"}
    texts = {unquoted(n): blob for n, blob in texts.items()}
    edited = [n for n, c in diff.items() if n not in there and c[0] != "000000"
              and not (c[1] == "000000" and (any(x.startswith(n + "/") for x in new)       # git's own note missed that it became a folder,
                                             or any(up.as_posix() in new for up in Path(n).parents)))]                # or its folder a link
    edited += [n for n in new if ".ccx" not in n.split("/")[:-1] and (n not in there or texts.get(n, there[n][3]) != there[n][3])]
    late = [n for n in diff if n not in there and n not in edited]
    if late:                                               # one that the job had deleted is there again
        edited += [n for n, c in changes_between(copy, base, after["tree"]).items() if c[1] == "000000" and n in late]
    unsure = [n for n in new if n in there and n not in texts and n not in edited]
    if inner := [n for n in edited if "160000" in diff.get(n.rstrip("/"), ())[:2]]:
        raise Cannot(INNER + few(inner), "inner_repo", files=few(inner))
    return sorted(late), sorted(edited), sorted(unsure)


def as_it_ended(p, copy: Path, rec: dict | None) -> None:
    """Cannot when this copy is not as this round, the last that worked there, left it; a file that is new since counts too."""
    snap, tree = run_snapshot(p, rec) or {} if rec else {}, full_tree(copy)
    if not tree or not isinstance(snap.get("after"), dict) or not snap["after"].get("tree"):
        raise Cannot(f"ccx has no record of how the last run left {copy}, so it cannot tell whether anything was changed there since", "copy_no_record", at=copy)
    late, edited, unsure = changed_since(copy, git_base(snap), tree, snap)
    if late or edited:
        raise Cannot(f"new or changed in its copy after it ended: {few([*edited, *late])}", "copy_edited", files=few([*edited, *late]))
    if unsure:                                             # (an older ccx, or they could not be read then)
        raise Cannot(f"whether these were changed in its copy after it ended cannot be told: {few(unsure)}", "copy_not_told", files=few(unsure))


def changes_between(repo: Path, a: str, b: str) -> dict[str, tuple[str, str, str, str]]:
    """{name: (mode, mode, blob, blob)} between two trees."""
    got = git_out(repo, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--ignore-submodules=none", a, b, "--").split(b"\0")
    return {os.fsdecode(name): tuple(said.decode("ascii")[1:].split()[:4]) for said, name in zip(got[::2], got[1::2])}
