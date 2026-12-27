"""Files that come into the project folder at the person's word: what a job made in a copy of its own (`take`), and what an
undo took away (`bring_back`). What the folder will hold is made beside it first; then every file is looked at once more and
they are all changed (`swap`), each with a copy of what was there. What goes wrong half-way is put back, and what was cut off
goes on when it is asked for again. Nothing is committed, and no edit made since is written over."""
from __future__ import annotations

import contextlib
import os
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from . import holds, landing, ledger, nested, undoback, without
from .gitpaths import remove_tree, unquoted, worktree_repo
from .jsonfile import atomic_json, read_json
from .logfile import replace
from .runners import git_exe, real_objects
from .swap import Cannot, Halfway, copy_file, few, print_of, recover, swap
from .untracked import untracked_by_run
from .workspace import _names_of, full_tree, git_base, run_snapshot

TAKEN, ALONG, UNDONE = "taken.json", "taken-with.json", "undone.json"          # ALONG: {run: the later round that took it in}
WAS, NOW = "taken-was", "taken-now"        # folders in the run's own: what the project had, and what it has after a take
MOVING = "taken-moving"                    # the same for a move that is not just one of the two for the other
NAMES = 200                                # names kept for the page
COPY_GONE = "the copy it worked in is not there any more"
NO_FILE = "no such file"
INNER = "it changed a repository inside this one, which ccx does not bring in; it is still in its copy: "


class Busy(Cannot):
    """Somebody else is at these files: it can be asked again in a moment."""


def _json(f: Path) -> dict:
    return read_json(f)[0] or {}


def _git(cwd: Path, *args: str, data: bytes | None = None, index: Path | None = None) -> bytes:
    env = real_objects({**os.environ, "GIT_INDEX_FILE": str(index)} if index else None)
    r = subprocess.run([git_exe(cwd), *args], cwd=cwd, input=data, capture_output=True, env=env,
                       **({"stdin": subprocess.DEVNULL} if data is None else {}))
    if r.returncode:
        said = (r.stderr or r.stdout).decode("utf-8", "replace").strip().splitlines()
        raise Cannot("git: " + ("; ".join(said[:3])[:400] or f"exit {r.returncode}"), said=said)
    return r.stdout


def _top(folder: Path) -> Path:
    return Path(os.fsdecode(_git(folder, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()


@contextlib.contextmanager
def _alone(p, top: Path, what: str, copy: Path | None = None):
    """Nobody else merges, undoes or changes files here, or in the copy they come from, meanwhile."""
    if hold := holds.held(top, "git"):
        cmd = holds.to_type(hold, "git")
        raise Cannot(holds.said(hold, "git"), cmd and "held", cmd=cmd, look=holds.plain(hold["look_at"]) + (f" ({holds.listed(hold['names'])})" if hold["names"] else ""))
    try:
        with landing.landing(p, top, what):
            jobs, unread = nested.look(p)
            here = [r["run_id"] for r in jobs if r.get("mode") == "write" and r.get("cwd") and _within(r["cwd"], top, copy)]
            if here or unread:
                raise Busy(f"{(here or unread)[0]} is changing files in this folder, or may be; try again when it has ended", "busy_files")
            yield
    except landing.Busy as exc:
        raise Busy(str(exc), "busy_landing") from None


def _within(cwd: str, top: Path, copy: Path | None) -> bool:
    at = Path(cwd).resolve()
    return copy is not None and at.is_relative_to(copy) or not worktree_repo(cwd) and at.is_relative_to(top)


# ---- what a job made in a copy ----

def taken(p, rec: dict) -> dict:
    """{ts, files, names, tree, in, to} of what a job's round left in its copy and was brought into the project. `in`: it is
    there; `to` is only there while files are moved, or when that was cut off; `moved`: when it was taken out or in again;
    `left`: files the person had saved meanwhile, which stayed as they were as the rest went out; `joined`: files that others had changed too, so that
    only this job's part of them went; `rounds`: the earlier rounds that were moved with it; `again`: the earlier round that was
    in already, True when git had merged that one."""
    return _json(p.runs / str(rec["run_id"]) / TAKEN)


def unread(p, runs: list[dict]) -> Path | None:
    """The note of one of these rounds that does not say whether its files are in the project: damaged, or gone while that of a
    later round tells that there was one."""
    for r in runs:
        said, why = read_json(at := p.runs / str(r["run_id"]) / TAKEN)
        if why or said is not None and not (isinstance(said.get("in"), bool) and isinstance(said.get("items"), list)):
            return at
        for rid in (*(said.get("rounds") or []), said.get("again")) if said else ():
            if isinstance(rid, str) and not (gone := p.runs / rid / TAKEN).exists():
                return gone
    return None


def _sure(p, runs: list[dict]) -> None:
    if at := unread(p, runs):
        raise Cannot(f"whether an earlier round is in the project cannot be told, because this note is damaged or gone: {at}", "unread", file=at)


def in_project(p, runs: list[dict], landed=()) -> list[dict] | None:
    """The rounds of a job whose files were taken in and are there, the newest first; None when git merged one before them, which
    only a commit takes out. `landed`: runs a queue says so of."""
    out = []
    for r in reversed(runs):
        if taken(p, r).get("in"):
            out.append(r)
        elif _in_already(p, r, landed):
            return None
    return out


def _all_of_it(p, rounds: list[dict]) -> None:
    """Cannot when one more round is under these in the project: the record of it cannot be read, so the job does not know of it."""
    going = [r["run_id"] for r in rounds]
    for was in (taken(p, r).get("again") for r in rounds):
        if isinstance(was, str) and was not in going and taken(p, {"run_id": was}).get("in"):
            raise Cannot(f"an earlier round of it is in the project too and would stay, because its record cannot be read: {p.runs / was / 'run.json'}: "
                         "put that file back from a backup, or take the changes out yourself", "round_lost", at=p.runs / was / "run.json")


def names_in(p, rounds: list[dict]) -> list[str]:
    return sorted({n for r in rounds for n, *_ in taken(p, r).get("items") or []})


def also_changed(p, rec: dict, older: list[dict]) -> list[str]:
    """What others changed since in the files that `move_taken` would take out: of these only this job's part goes. Cannot when one
    does not fit. Nothing is moved."""
    state, d = taken(p, rec), p.runs / rec["run_id"]
    if "to" in state:                                      # cut off: that is finished
        return state.get("moving_joined") or []
    _all_of_it(p, [rec, *older])
    rounds = [(d, state.get("items") or []), *((p.runs / r["run_id"], taken(p, r).get("items") or []) for r in older)]
    with tempfile.TemporaryDirectory(prefix="ccx-look-") as work:
        return sorted(_planned(Path(work), _top(Path(worktree_repo(rec["cwd"]) or "")), rounds, False, set(state.get("left") or []), False)[1])


def _planned(work: Path, top: Path, rounds: list[tuple], into: bool, leave: set[str], cut: bool) -> tuple[list[tuple], set[str], set[str]]:
    """(the moves as ccx/swap.py takes them, the names of those with others' changes in them too, of those that stay) for these
    rounds one after the other, [(folder, items)]. `leave`: what stays when it does not fit; `cut`: anything does. `work`: where new texts are made."""
    moves, joined, stay, own = {}, set(), set(), None
    for at, items in rounds:
        for i, (n, was, now) in enumerate(items):
            here, there = ((was, at / WAS / str(i)), (now, at / NOW / str(i)))[::1 if into else -1]
            if n not in moves:
                disk = print_of(top / n) or None
                moves[n] = (n, *here, *here) if disk == here[0] else (n, *there, *there) if disk == there[0] else (n, disk, top / n, disk, top / n)
            first, (is_now, text) = moves[n][:3], moves[n][3:]
            if is_now == here[0]:
                moves[n] = (*first, *there)
            elif is_now != there[0]:
                if own is None:
                    own = _own_way(top, sorted({n for _, items in rounds for n, *_ in items}))
                made = None if cut or n in own or n in stay else without.fit((is_now, text), here, there, work / f"{at.name}-{i}")
                if made:
                    joined.add(n)
                    moves[n] = (n, *(first[1:] if first[2] != top / n else (is_now, made[0])), *made[1:])
                elif cut or n in leave:
                    stay.add(n)
                else:
                    raise Cannot("changed since in the same place or in a way that ccx does not take apart (line ends, no text, rules of its own in .gitattributes), or in the way: " + n, "clash", files=n)
    return [m for n, m in moves.items() if n not in stay], joined - stay, stay


def _own_way(top: Path, names: list[str]) -> set[str]:
    try:
        return without.own_way(top, names)
    except subprocess.CalledProcessError as exc:
        raise Cannot(f"git check-attr failed: {exc.stderr.decode('utf-8', 'replace').strip()[:200]}") from None


def _move(p, rec: dict, top: Path, state: dict, into: bool, older: list[dict] | None = None) -> None:
    """All of them in or out, with a note beforehand, so that a call that is cut off can be finished. `older`: the earlier
    rounds that go with it, the newest first; else those that went with it the last time."""
    d = p.runs / rec["run_id"]
    before, cut = (d / TAKEN).exists(), "to" in state
    with_it = [r["run_id"] for r in older] if older is not None and not cut else state.get("rounds") or []
    others = [(p.runs / r, _json(p.runs / r / TAKEN)) for r in with_it]
    joined = set(state.get("moving_joined") or [])
    known = {}                                             # before anybody looks: a file may be beside its place
    for n, was, to in [*((n, was, to) for note in (state, *(x for _, x in others)) for n, was, to in note.get("items") or []),
                       *((n, was, to) for n, was, _, to, _ in state.get("moves") or [])]:
        known[n] = (*known.get(n, ()), was, to)
    try:
        recover(top, known)
    except OSError as exc:
        raise Cannot(f"{exc.strerror or type(exc).__name__}: {exc.filename}") from exc
    if "moves" in state:                                   # it was cut off before, and these say how far it may have come
        moves = [(n, *a, *b) for n, a, b in ((n, *((was, p.runs / old), (to, p.runs / new))[::1 if state["to"] is into else -1])
                                             for n, was, old, to, new in state["moves"])]
        every = moves
        stay = {n for n, was, _, to, _ in moves if (print_of(top / n) or None) not in (was, to)} | set(state.get("left") or [])
        moves, joined = [m for m in moves if m[0] not in stay], joined - stay
    else:
        rounds = [(d, state["items"]), *((at, note["items"]) for at, note in others)]
        remove_tree(d / MOVING)
        moves, joined, stay = _planned(d / MOVING, top, rounds[::-1] if into else rounds, into, set() if into else set(state.get("left") or []), cut)
        every = [(n, was, d / WAS / str(i), now, d / NOW / str(i)) for i, (n, was, now) in enumerate(state["items"])]      # cut off without moves: one round
    if into and stay:                                      # on its way out it leaves what is the person's by now; in comes all of it or nothing
        if "moves" in state and state.get("left"):
            raise Cannot("these were left as you have them the last time; undo the job first: " + few(sorted(stay)), "left_out", files=few(sorted(stay)))
        n, was, old, to, new = next(m for m in every if m[0] in stay)
        old, new = old if was else NO_FILE, new if to else NO_FILE
        raise Cannot(f"saved since it was cut off: {few(sorted(stay))}. Nothing was moved now. Keep your version somewhere else, make that file one of these two "
                     "again, and ask again. "
                     f"{n} without the job: {old}; with it: {new}", "saved_since", files=few(sorted(stay)), file=n, old=old, new=new)
    left = sorted(stay)                                    # the person's by now, and stays
    kept = {k: v for k, v in state.items() if k not in ("to", "left", "moves", "moving_joined", "joined", "rounds")} | ({"rounds": with_it} if with_it else {})
    told = {"moves": [[n, was, old.relative_to(p.runs).as_posix(), to, new.relative_to(p.runs).as_posix()] for n, was, old, to, new in moves],
            "moving_joined": sorted(joined)} if joined or with_it else {}
    atomic_json(d / TAKEN, {**kept, **told, **({"left": left} if left else {}), "to": into})         # no moves that went the other way
    try:
        swap(top, moves)
    except (Cannot, OSError):                              # an OSError here is one from before any file was moved
        with contextlib.suppress(OSError):
            if before:
                atomic_json(d / TAKEN, state)
            else:
                (d / TAKEN).unlink()
        raise
    with _afterwards():
        for at, note in others:
            atomic_json(at / TAKEN, {**note, "in": into, "moved": time.time()})
        atomic_json(d / TAKEN, {**kept, "in": into, **({"left": left} if left else {}), **({"joined": sorted(joined)} if joined else {}),
                                **({"moved": time.time()} if "moved" in state or not into else {})})
        remove_tree(d / MOVING)


@contextlib.contextmanager
def _afterwards():
    """What is written down once the files are in place."""
    try:
        yield
    except OSError as exc:
        why = exc.strerror or type(exc).__name__
        raise Halfway(f"the files are in place, but ccx could not write that down ({why}); ask for it again", "not_written_down", why=why) from exc


def _as_left(copy: Path, base: str, tree: str, snap: dict) -> list[str]:
    """The files that are new in the copy since the job ended (a review that ran its tests leaves some). Cannot when one that
    was there is not as it left it, or that cannot be told."""
    late, edited, unsure = changed_since(copy, base, tree, snap)
    if edited:
        raise Cannot(f"changed in its copy after it ended: {few(edited)}", "copy_edited", files=few(edited))
    if unsure:
        raise Cannot(f"ccx has no record of what was in these files when it ended (an older ccx, or they could not be read then): {few(unsure)}. "
                     f"Look at them in {copy}, and copy into the project yourself what is right", "copy_unsure", files=few(unsure), at=copy)
    return late


def changed_since(copy: Path, base: str, tree: str, snap: dict) -> tuple[list[str], list[str], list[str]]:
    """(the files that are new in the copy since the job of this snapshot ended, those that were changed or removed since, those of
    which nobody can tell). `base`: a tree from before the job, `tree`: the copy as it is now."""
    after, texts = snap["after"], {**(snap.get("end_big") or {}), **(snap.get("end_blobs") or {})}
    new = _names_of(after.get("untracked"))
    if new is None:
        raise Cannot("ccx cannot read the names of the files it left")
    diff = _changes(copy, after["tree"], tree)
    there = {n: c for n, c in diff.items() if n in new and c[0] == "000000"}
    texts = {unquoted(n): blob for n, blob in texts.items()}
    edited = [n for n, c in diff.items() if n not in there and c[0] != "000000"
              and not (c[1] == "000000" and (any(x.startswith(n + "/") for x in new)       # git's own note missed that it became a folder,
                                             or any(up.as_posix() in new for up in Path(n).parents)))]                # or its folder a link
    edited += [n for n in new if ".ccx" not in n.split("/")[:-1] and (n not in there or texts.get(n, there[n][3]) != there[n][3])]
    late = [n for n in diff if n not in there and n not in edited]
    if late:                                               # one that the job had deleted is there again
        edited += [n for n, c in _changes(copy, base, after["tree"]).items() if c[1] == "000000" and n in late]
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


def _changes(repo: Path, a: str, b: str) -> dict[str, tuple[str, str, str, str]]:
    """{name: (mode, mode, blob, blob)} between two trees."""
    got = _git(repo, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--ignore-submodules=none", a, b, "--").split(b"\0")
    return {os.fsdecode(name): tuple(said.decode("ascii")[1:].split()[:4]) for said, name in zip(got[::2], got[1::2])}


def _in_already(p, rec: dict, landed) -> bool:
    """Are the files of this round in the project, taken in here or merged by git? `landed`: runs a queue says so of."""
    return bool(taken(p, rec).get("in")) or rec["run_id"] in landed or (p.runs / rec["run_id"] / "merge.json").exists()


def _made(p, copy: Path, runs: list[dict], landed) -> tuple[str, str, str, str | bool]:
    """(the tree before the rounds in this copy that are not in the project yet, the tree with what they changed, all that is
    there now, the earlier round that is in already: True for one that git merged, False for none)"""
    known = [r for r in runs if (p.runs / r["run_id"] / "undo.json").exists()]
    i = next((i for i in range(len(known) - 1, -1, -1) if _in_already(p, known[i], landed)), -1)
    merged = i >= 0 and not taken(p, known[i]).get("in")
    rounds = known[i + 1:]
    snaps, tree = [run_snapshot(p, r) or {} for r in rounds], full_tree(copy)
    if not snaps or not tree or not isinstance(snaps[-1].get("after"), dict) or not snaps[-1]["after"].get("tree"):
        raise Cannot("ccx cannot tell what it changed; its files are in its copy")
    if subprocess.run([git_exe(copy), "cat-file", "-e", snaps[-1]["after"]["tree"]], cwd=copy, env=real_objects(None), capture_output=True, stdin=subprocess.DEVNULL).returncode:
        raise Cannot("git has cleaned up what was kept to tell what it changed; its files are still in its copy")
    if merged:                                             # new is what the project's history does not have, as it is now
        said = _json(p.runs / known[i]["run_id"] / "merge.json")
        if said.get("result") == "by_hand" and not said.get("at"):         # a squash, on the person's word
            base = git_base(snaps[0])
        else:
            now = _git(_top(worktree_repo(copy)), "rev-parse", "HEAD").decode("ascii").strip()
            both = _git(copy, "merge-base", now, "HEAD").decode("ascii").strip()
            base = _git(copy, "rev-parse", both + "^{tree}").decode("ascii").strip()
    else:
        base = taken(p, known[i])["tree"] if i >= 0 else git_base(snaps[0])
    drop = _as_left(copy, base, tree, snaps[-1])
    if i < 0 or merged:
        given = _names_of(snaps[0].get("untracked") or [])
        if given is None:
            raise Cannot("ccx cannot read the names of the files that were in its copy before")
        for snap in snaps:                                 # there before it began, and not touched by it
            given -= set(untracked_by_run(snap))
        drop += given
    made = tree
    if drop := sorted(set(drop) & set(_changes(copy, base, tree))):
        index = p.runs / rounds[-1]["run_id"] / "taken.index"
        try:
            _git(copy, "read-tree", tree, index=index)
            _git(copy, "update-index", "-z", "--index-info", index=index,
                 data=b"".join(b"0 " + b"0" * len(tree) + b"\t" + os.fsencode(n) + b"\0" for n in drop))
            made = _git(copy, "write-tree", index=index).decode("ascii").strip()
        finally:
            index.unlink(missing_ok=True)
    return base, made, tree, merged or i >= 0 and known[i]["run_id"]


def take(p, runs: list[dict], landed=()) -> int:
    """Bring what the rounds of one job left in its copy into the project folder, as changes that are not committed; how many
    files. Asked again it does nothing more."""
    rec = runs[-1]
    copy, d = Path(rec["cwd"]), p.runs / rec["run_id"]
    repo, copy = worktree_repo(copy), _top(copy) if copy.is_dir() else None
    if not repo or not copy and not taken(p, rec):
        raise Cannot(COPY_GONE, "no_folder")
    top = _top(repo)
    with _alone(p, top, f"taking what {rec['run_id']} made", copy):
        _sure(p, runs)
        state = taken(p, rec)
        if "to" not in state and not state.get("in"):      # else all that it takes is in the run's own folder
            if not copy:
                raise Cannot(COPY_GONE, "no_folder")
            here = [r for r in runs if r.get("mode") == "write" and r.get("cwd") and Path(r["cwd"]).resolve().is_relative_to(copy)]
            for r in here[:-1]:                            # an earlier round's files were cut off on their way: those first
                if "to" in (cut := taken(p, r)):
                    _move(p, r, top, cut, cut["to"])
            base, made, tree, again = _made(p, copy, here, landed)
            items = _stage(d, top, copy, base, made)
            along = []
            for r in reversed(here[:-1]):                  # what is in already is not a part of this
                if _in_already(p, r, landed):
                    break
                if not (p.runs / r["run_id"] / UNDONE).exists():       # else `ccx undo` had put it back in the copy before
                    atomic_json(p.runs / r["run_id"] / ALONG, {"run": rec["run_id"]})
                    along.append(r["run_id"])
            state = {"ts": time.time(), "files": len(items), "names": [n for n, _, _ in items[:NAMES]], "tree": tree, "in": False,
                     "again": again, "with": along, "items": items}
        if not state["in"] or "to" in state:
            _move(p, rec, top, state, True)
        return state["files"]


def _stage(d: Path, top: Path, copy: Path, base: str, made: str) -> list[list]:
    """Put what the project has at the changed places into WAS and what it is to have into NOW: git merges the job's changes
    into copies of the files. [[name, its print in WAS, its print in NOW]]"""
    changes = _changes(copy, base, made)
    if inner := [n for n, c in changes.items() if "160000" in c[:2]]:
        raise Cannot(INNER + few(inner), "inner_repo", files=few(inner))
    names, work, new = sorted(changes), d / "taken-work", d / "taken-new"      # those of an earlier time stay until these are whole
    for folder in (work, new, new / WAS, new / NOW):
        remove_tree(folder)
        folder.mkdir()
    try:
        was = []
        for i, name in enumerate(names):
            if there := print_of(top / name):
                copy_file(top / name, new / WAS / str(i))
                there = print_of(new / WAS / str(i))
                copy_file(new / WAS / str(i), work / name)
            was.append(there or None)
        for folder in {up for n in names for up in Path(n).parents}:        # how git reads line ends there
            rules = folder / ".gitattributes"
            if rules.as_posix() not in changes and (top / rules).is_file() and not (work / folder).is_file():
                copy_file(top / rules, work / rules)
        store = os.fsdecode(_git(top, "rev-parse", "--absolute-git-dir").rstrip(b"\r\n"))
        patch = _git(copy, "diff", "--binary", "-U3", "--no-renames", "--no-color", "--no-ext-diff", "--no-textconv",
                     "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/", base, made, "--")
        if patch:
            try:
                _git(work, f"--git-dir={store}", f"--work-tree={work}", "apply", "--binary", "--whitespace=nowarn", "-", data=patch)
            except Cannot as exc:                          # it names the places that are not as they were
                if clash := [n for n in names if any(x.startswith((f"error: {n}: ", f"error: patch failed: {n}:")) for x in exc.words.get("said", ()))]:
                    raise Cannot(str(exc), "clash", files=few(clash)) from None
                raise
        items = []
        for i, name in enumerate(names):
            if now := print_of(work / name) or None:
                copy_file(work / name, new / NOW / str(i))
                if was[i] and not was[i].startswith("link ") and not now.startswith("link "):       # its mode stays the person's
                    mode = stat.S_IMODE(os.lstat(new / WAS / str(i)).st_mode) & ~0o111
                    os.chmod(new / NOW / str(i), mode | ((mode & 0o444) >> 2 if now.endswith("+x") else 0))
            items.append([name, was[i], now])
        for kept in (WAS, NOW):
            remove_tree(d / kept)
            replace(new / kept, d / kept)
        return items
    finally:
        for folder in (work, new):
            remove_tree(folder)


def move_taken(p, rec: dict, into: bool, older: list[dict] | None = None) -> int:
    """Take what `take` brought back out of the project folder (into: False), or in once more; how many files. `older`: the
    earlier rounds of the job that go out with it (`in_project`); they come in with it by themselves."""
    top = _top(Path(worktree_repo(rec["cwd"]) or ""))
    with _alone(p, top, f"moving what {rec['run_id']} made"):
        state = taken(p, rec)
        _sure(p, [rec, *(older or []), *({"run_id": r} for r in state.get("rounds") or [])])
        if older and not into and state.get("to") is True:
            raise Cannot("bringing in its last round was cut off; finish that first")
        if not into and state["in"] and "to" not in state:
            _all_of_it(p, [rec, *(older or []), *({"run_id": r} for r in state.get("rounds") or [])])
        if state["in"] is not into or "to" in state:
            _move(p, rec, top, state, into, older)
            state = taken(p, rec)
        return len(names_in(p, [rec, *({"run_id": r} for r in state.get("rounds") or [])])) - len(state.get("left") or [])


# ---- after `ccx undo` ----

def note_undo(p, run_id: str, out: dict, repo: Path) -> None:
    """Keep what `bring_back` has to know, right after `ccx undo --apply` answered `out`. How the copies are comes last: they are read
    for it, and one that cannot be read, or a ccx that ends meanwhile, leaves a note as good as an older one's."""
    kept, left, copies = set(out.get("backed_up") or []), set(out.get("not_restored") or []), Path(out.get("moved_to") or "")
    f, note = p.runs / run_id / "back.json", {
        "of": _json(p.runs / run_id / UNDONE).get("ts"),
        "repo": str(repo), "copies": out.get("moved_to"), "moved": out["move_aside"], "with": out.get("also_undone") or [],
        "put_back": {n: [n in kept, print_of(repo / n)] for n in out["restore"] if n not in left}}
    atomic_json(f, note)
    are = {}
    for n in (*(n for n, (have, _) in note["put_back"].items() if have), *out["move_aside"]):
        with contextlib.suppress(OSError):
            are[n] = print_of(copies / n)
    with contextlib.suppress(OSError):
        atomic_json(f, {**note, "copies_are": are})


def _as_the_run_left(p, runs: list[str], repo: Path, name: str, copy: Path) -> bool:
    """Is this copy, byte for byte, what one of these runs left at `name`?"""
    first = _json(p.runs / runs[0] / "undo.json").get("chain_from")
    for rid in sorted({*runs, *([first] if first else [])}, reverse=True):                           # the last one that knows of it
        snap = _json(p.runs / rid / "undo.json")
        size, raw = (snap.get("wrote") or {}).get(name), (snap.get("end_raw") or {}).get(name) or (snap.get("end_blobs") or {}).get(name)
        with contextlib.suppress(OSError, Cannot):
            if copy.is_symlink() or snap.get("end_raw") is None and not size:                  # then its line ends are not known
                continue
            if raw:
                return _git(repo, "hash-object", "--no-filters", "--", str(copy)).decode("ascii").strip() == raw
            tree = (snap.get("after") or {}).get("tree")
            row = _git(repo, "ls-tree", "-z", "--full-tree", str(tree), "--", name).split() if tree and size else []
            if row and row[0] in (b"100644", b"100755") and copy.stat().st_size == size[0]:
                return _git(repo, "hash-object", "--path", name, "--", str(copy)).split()[0] == row[2]
    return False


def _undo_note(p, run_id: str) -> dict:
    """What `note_undo` kept, when the last undo was that one."""
    d = p.runs / run_id
    note = _json(d / "back.json")
    return note if note.get("of") and _json(d / UNDONE).get("ts") in (None, note["of"]) else {}


def can_bring_back(p, run_id: str) -> bool:
    return bool(_undo_note(p, run_id)) and (p.runs / run_id / UNDONE).exists()


def bring_back(p, run_id: str) -> int:
    """Take an undo back: the files are again as the job left them; how many."""
    d = p.runs / run_id
    if not (note := _undo_note(p, run_id)):
        raise Cannot("this undo was not made here, so ccx does not know enough to take it back; the copies are under .ccx/undo in the project")
    repo, copies = Path(note["repo"]), Path(note["copies"] or "")
    with _alone(p, repo, f"taking the undo of {run_id} back"):
        if not (d / UNDONE).exists():
            return len(note["put_back"]) + len(note["moved"])
        there = {n: now for n, (_, now) in note["put_back"].items()}
        # not kept: the job had deleted it, and git still has what the undo put there
        kept = [*(n for n, (kept, _) in note["put_back"].items() if kept), *note["moved"]]
        moves = []
        for i, name in enumerate(dict.fromkeys((*there, *note["moved"]))):
            was, old = there.get(name), d / "undone-was" / str(i)
            if was and print_of(repo / name) == was != print_of(old):
                copy_file(repo / name, old)
            if (to := print_of(copies / name) if name in kept else None) or name not in kept:
                moves.append((name, was, old, to, copies / name))
            else:
                raise Cannot(f"the copy of {name} is not there any more")
        are = note.get("copies_are") or {}
        # no word of it: an older ccx, or it could not be read then. What git keeps of the end of the run tells it then
        if unsure := [n for n, *_ in moves if n in kept and n not in are and not _as_the_run_left(p, [run_id, *note["with"]], repo, n, copies / n)]:
            raise Cannot(f"nobody can tell whether these copies are still what the undo took out, so nothing was brought back: {few(unsure)}. All copies "
                         f"are in {copies}: look at them, and copy what you want into the project yourself", "undo_copy_unsure", files=few(unsure), at=copies)
        if edited := [n for n, _, _, to, _ in moves if n in are and to != are[n]]:
            raise Cannot(f"these copies were changed after the undo, so nothing was brought back: {few(edited)}. All copies are in {copies}: copy what "
                         "you want into the project yourself", "undo_copy_edited", files=few(edited), at=copies)
        swap(repo, moves)
        with _afterwards():
            for rid in (*note["with"], run_id):
                with contextlib.suppress(FileNotFoundError):
                    os.replace(p.runs / rid / UNDONE, p.runs / rid / "undone-before.json")
                ledger.append_event(p, {"type": "undo_back", "run_id": rid, "ts": time.time()})
    return len(moves)
